"""Exécuteur A5 : pipeline déterministe et machine à états (architecture §5-§6, D-018, D-026, D-027).

Ordre : lookup d'idempotence (lecture seule) → lecture de la cible → porte S01 →
préflight S06 (verrou + jeton) → réservation atomique de la clé → revérification
juste avant RUNNING (Policy comprise) → playbook allowlisté → vérification →
reçu + outbox → complétion de la clé → libération du verrou (``finally``).

Invariants : un refus ne mute rien et n'est pas stocké sous la clé ; un effet
incertain donne ``UNKNOWN`` sans relance aveugle ; ``RECOVERED`` n'existe que
sur verdict ``RECOVERED`` du vérificateur ; une clé réservée n'est **jamais**
laissée orpheline (abandonnée avant RUNNING, ``UNKNOWN`` après). Aucun LLM, aucun shell.
"""

from __future__ import annotations

import logging
import random
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any, get_args

from a5 import playbooks, saga
from a5.health import REQUIRED_WINDOWS, STABILIZATION_S, WINDOW_S, MetricsSource
from a5.llm import IncidentReport, LlmAdvisor, ReportContext, template_report
from a5.adapters.base import (
    AccessDeniedError,
    DryRunUnsupportedError,
    SnapshotIntegrityError,
    ImageNotFoundError,
    InfraAdapter,
    InfraPermanentError,
    InfraUncertainError,
    TargetNotFoundError,
)
from a5.adapters.ci import CiAdapter
from a5.audit import AuditSink, build_receipt, deliver, receipt_id
from a5.clock import Clock
from a5.circuit import CircuitBreaker
from a5.gate import GateCheck, Refusal, authorize, recheck
from a5.policy_client import PolicyDecision, PolicyService
from a5.preflight import LOCK_GRACE_S, preflight
from a5.retry import (
    JitterSource,
    Retrier,
    RetryAbortedError,
    RetryExhaustedError,
    RetryOutcome,
    RetryPolicy,
)
from a5.schemas import (
    ActionResult,
    ApprovedAction,
    AuditStatus,
    CancelReceipt,
    CiRunStatus,
    CanaryDecision,
    CanaryOutcome,
    CanaryRolloutAction,
    DeployImageAction,
    ExecutionPermit,
    OperationStatus,
    PreflightStatus,
    PreviewResult,
    ReasonCode,
    RecoveryVerdict,
    TERMINAL_STATES,
    RerunCiJobAction,
    RestoreConfigAction,
    RollbackDeploymentAction,
    SagaStepStatus,
    StopRequest,
    StopStatus,
    TargetState,
    parse_approved_action,
    payload_hash,
)
from a5.store import Conflict, Existing, KeyState, SqliteStateStore, target_key
from a5.verifier import VERDICT_TO_STATUS, StateVerifier, VerificationOutcome, Verifier

__all__ = ["MAX_RESUMES", "Executor", "InvalidActionError", "NothingToReconcileError"]

_log = logging.getLogger(__name__)
_S = OperationStatus
_ACTION_TYPES: tuple[type, ...] = get_args(get_args(ApprovedAction)[0])
"""Les variantes de l'union discriminée ``ApprovedAction`` (aucune liste dupliquée)."""
_S05_BUDGET_S = STABILIZATION_S + REQUIRED_WINDOWS * WINDOW_S
"""Temps réservé à la vérification S05 après un canary (stabilisation + fenêtres)."""

MAX_RESUMES = 1
"""Reprises automatiques (``RECONCILING → RUNNING``) autorisées par opération ; au-delà : revue humaine (B08, V5)."""
_RECONCILABLE = frozenset({_S.UNKNOWN, _S.RECONCILING})
"""Statuts d'origine réconciliables : ``RECONCILING`` = réconciliation précédente interrompue."""


class _Seen(StrEnum):
    """Observation de la cible lors d'une réconciliation (B08)."""

    APPLIED = "APPLIED"
    NOT_APPLIED = "NOT_APPLIED"
    DIVERGED = "DIVERGED"
    UNSUPPORTED = "UNSUPPORTED"


def _observe(action: ApprovedAction, live: TargetState) -> _Seen:
    """Effet appliqué, cible intacte, ou cible divergente ; canary et saga ne sont jamais repris automatiquement."""
    if isinstance(action, RollbackDeploymentAction):
        if live.revision == action.rollback_revision and live.image_digest == action.rollback_digest:
            return _Seen.APPLIED
    elif isinstance(action, DeployImageAction):
        if (
            live.revision == action.target.revision
            and live.image_digest == action.image_digest
            and live.uid == action.expected_uid
        ):
            return _Seen.APPLIED
    else:
        return _Seen.UNSUPPORTED
    # « Rien appliqué » exige la resourceVersion attendue : la révision seule peut être lue en retard
    # (contrôleur asynchrone) et conduirait à une 2ᵉ mutation ; sans elle → DIVERGED (revue humaine).
    untouched = (
        live.revision == action.expected_current_revision
        and action.expected_resource_version is not None
        and action.expected_resource_version == live.resource_version
        and action.expected_uid in (None, live.uid)
    )
    return _Seen.NOT_APPLIED if untouched else _Seen.DIVERGED


_PREFLIGHT_REFUSALS: Mapping[PreflightStatus, tuple[OperationStatus, ReasonCode, GateCheck | None]] = {
    PreflightStatus.STALE: (_S.STALE_TARGET, ReasonCode.STALE_TARGET, GateCheck.RESOURCE_VERSION_CHANGED),
    PreflightStatus.BUSY: (_S.DENIED, ReasonCode.BUSY, None),
    PreflightStatus.DENIED: (_S.DENIED, ReasonCode.DENIED, GateCheck.MAX_TARGETS),
}


class InvalidActionError(ValueError):
    """Entrée qui n'est pas un ``ApprovedAction`` valide (aucun appel d'adaptateur, EV-032)."""


class NothingToReconcileError(LookupError):
    """Aucune clé d'idempotence pour cette action : rien à réconcilier (B08)."""


@dataclass(frozen=True)
class _Op:
    """Contexte d'une opération en cours (évite de répéter action / id / hash)."""

    action: ApprovedAction
    op_id: str
    payload_hash: str

    @property
    def key(self) -> str:
        return self.action.idempotency_key


@dataclass(frozen=True)
class _Outcome:
    """Résultat en construction (avant audit)."""

    status: OperationStatus
    reason_code: ReasonCode | None = None
    verdict: RecoveryVerdict | None = None
    before_revision: str | None = None
    after_revision: str | None = None
    evidence_ids: tuple[str, ...] = ()
    no_effect: bool = False
    """Issue certaine sans aucun effet (précondition refusée) : jamais comptée comme échec par le coupe-circuit."""


def _gate_evidence(detail: GateCheck | None) -> tuple[str, ...]:
    return (f"GATE-{detail.value}",) if detail is not None else ()


class Executor:
    """Exécute un ``ApprovedAction`` une seule fois, ou le refuse sans aucune mutation."""

    def __init__(
        self,
        policy: PolicyService,
        infra: InfraAdapter,
        store: SqliteStateStore,
        audit: AuditSink,
        clock: Clock,
        verifier: Verifier,
        owner: str = "a5-worker-1",
        *,
        metrics: MetricsSource | None = None,
        rng: JitterSource | None = None,
        retry_policy: RetryPolicy | None = None,
        circuit: CircuitBreaker | None = None,
        ci: CiAdapter | None = None,
        advisor: LlmAdvisor | None = None,
    ) -> None:
        self._advisor = advisor
        self._ci = ci
        self._circuit = circuit
        self._metrics = metrics
        self._rng = rng if rng is not None else random.Random()  # noqa: S311 - jitter, pas de cryptographie
        self._retry_policy = retry_policy if retry_policy is not None else RetryPolicy()
        self._policy = policy
        self._infra = infra
        self._store = store
        self._audit = audit
        self._clock = clock
        self._verifier = verifier
        self._owner = owner

    # ------------------------------------------------------------------ entrées
    def execute_payload(self, raw: Mapping[str, Any] | str | bytes) -> ActionResult:
        """Valide un payload brut puis l'exécute ; payload invalide → ``InvalidActionError``."""
        try:
            action = parse_approved_action(raw)
        except (ValueError, TypeError) as exc:
            raise InvalidActionError("payload ApprovedAction invalide") from exc
        return self.execute(action)

    def execute(self, action: object) -> ActionResult:
        """Pipeline complet ; n'accepte qu'un ``ApprovedAction`` déjà validé (D-003)."""
        if not isinstance(action, _ACTION_TYPES):
            raise InvalidActionError("A5 n'agit que sur un ApprovedAction (D-003)")
        approved: ApprovedAction = action  # type: ignore[assignment]  # garanti par isinstance
        ph = payload_hash(approved)

        record = self._store.lookup(approved.idempotency_key)
        if record is not None:
            if record.payload_hash != ph:
                return self._refuse_new(approved, ph, ReasonCode.KEY_CONFLICT, GateCheck.KEY_CONFLICT)
            if record.state is not KeyState.RESERVED and record.result is not None:
                return record.result  # doublon : résultat stocké, aucun effet (EV-007, EV-010)
            return self._refuse_new(approved, ph, ReasonCode.BUSY, GateCheck.DUPLICATE_IN_FLIGHT)

        run = _Op(approved, self._store.create_operation(approved, ph, self._clock.now()), ph)
        self._move(run, _S.RECEIVED, _S.VALIDATING)
        try:
            live = self._infra.read_target(approved.target)
        except TargetNotFoundError:
            return self._close_refusal(run, _S.VALIDATING, _S.DENIED, ReasonCode.DENIED, GateCheck.TARGET_NOT_FOUND)
        except Exception:  # noqa: BLE001 - cible illisible : fail closed
            _log.warning("lecture de la cible impossible, refus", exc_info=True)
            return self._close_refusal(run, _S.VALIDATING, _S.DENIED, ReasonCode.DENIED, GateCheck.TARGET_NOT_FOUND)

        gate = authorize(approved, live, self._policy, self._clock)
        if isinstance(gate, Refusal):
            return self._close_refusal(run, _S.VALIDATING, gate.status, gate.reason_code, gate.detail)
        if isinstance(approved, RerunCiJobAction) and self._ci is None:
            # B01 : sans port CI, refus avant verrou et RUNNING (jamais un UNKNOWN trompeur).
            return self._close_refusal(run, _S.VALIDATING, _S.DENIED, ReasonCode.DENIED, GateCheck.CI_UNAVAILABLE)

        # B03 : après la porte (Policy consultée), avant le préflight et le verrou.
        family: str | None = None
        if self._circuit is not None:
            family = self._circuit.family_key(approved)
            try:
                refused = self._circuit.admit(family, run.op_id) is not None
            except Exception:  # noqa: BLE001 - coupe-circuit illisible : fail closed
                _log.warning("coupe-circuit illisible, refus", exc_info=True)
                refused = True
            if refused:
                return self._close_refusal(
                    run, _S.VALIDATING, _S.DENIED, ReasonCode.CIRCUIT_OPEN, GateCheck.CIRCUIT_OPEN
                )
        try:
            pre = preflight(approved, live, self._store, self._clock, self._owner)
            if pre.status is not PreflightStatus.READY or pre.fencing_token is None:
                status, reason, detail = _PREFLIGHT_REFUSALS[pre.status]
                return self._close_refusal(run, _S.VALIDATING, status, reason, detail)

            token = pre.fencing_token
            try:
                return self._run_locked(run, gate, token)
            finally:
                self._store.release_lock(target_key(approved.target), self._owner, token)
        finally:
            if family is not None and not self._reached_running(run.op_id):
                self._circuit_release(family, run.op_id)
            self._settle_stop_if_final(run.op_id)

    # ------------------------------------------------------------------ rapport (D-039)
    def explain(self, result: ActionResult) -> IncidentReport:
        """Rapport d'incident pour les humains et les autres agents ; n'écrit rien, ne modifie pas le résultat.

        Le LLM ne reçoit que des codes et identifiants (jamais de paramètres d'action) ; panne, texte vide
        ou type inattendu → gabarit déterministe.
        """
        ctx = ReportContext.from_result(result)
        if self._advisor is not None:
            try:
                text = self._advisor.write_report(ctx)
            except Exception:  # noqa: BLE001 - LLM indisponible : gabarit déterministe
                _log.warning("conseiller LLM indisponible pour le rapport, gabarit utilisé", exc_info=True)
                text = None
            if isinstance(text, str) and text.strip():
                return IncidentReport(text=text.strip()[:2000], source="LLM")
        return IncidentReport(text=template_report(ctx), source="TEMPLATE")

    # ------------------------------------------------------------------ aperçu B02
    def preview(self, action: object) -> PreviewResult:
        """B02 : porte complète puis dry-run côté serveur ; **aucune** écriture (ni store, ni infra, ni audit).

        Méthode séparée d'``execute`` (Q3) : aucun chemin d'écriture partagé, aucun cache.
        """
        if not isinstance(action, _ACTION_TYPES):
            raise InvalidActionError("A5 n'agit que sur un ApprovedAction (D-003)")
        approved: ApprovedAction = action  # type: ignore[assignment]  # garanti par isinstance

        def result(
            reason: ReasonCode, detail: str | None = None, would: tuple[str, ...] = (), diff: tuple[Any, ...] = ()
        ) -> PreviewResult:
            return PreviewResult(
                action_id=approved.action_id, reason_code=reason, detail=detail, would_change=would, diff=diff
            )

        try:
            live = self._infra.read_target(approved.target)
        except Exception:  # noqa: BLE001 - cible illisible : refus
            _log.warning("lecture de la cible impossible pour l'aperçu", exc_info=True)
            return result(ReasonCode.DENIED, GateCheck.TARGET_NOT_FOUND.value)
        gate = authorize(approved, live, self._policy, self._clock)
        if isinstance(gate, Refusal):
            return result(gate.reason_code, gate.detail.value)
        if isinstance(approved, RerunCiJobAction):
            return result(ReasonCode.PREVIEW)  # le CI n'est pas l'infrastructure : rien à prévisualiser
        if isinstance(approved, RestoreConfigAction):
            try:
                playbooks.verify_snapshot(approved, self._infra)
            except SnapshotIntegrityError as exc:
                return result(ReasonCode.INVALID, exc.reason)
        planned = playbooks.planned_changes(approved, live)
        try:
            dry = self._infra.server_dry_run(approved.target, planned)
        except DryRunUnsupportedError:
            return result(ReasonCode.INVALID, "DRY_RUN_UNSUPPORTED")
        except InfraPermanentError as exc:
            return result(ReasonCode.INVALID, type(exc).__name__)
        except Exception:  # noqa: BLE001 - dry-run en panne : jamais un aperçu « accepté »
            _log.warning("dry-run en échec", exc_info=True)
            return result(ReasonCode.INVALID, "DRY_RUN_ERROR")
        if set(dry.changed_targets) - {target_key(approved.target)}:
            return result(ReasonCode.DENIED, "PREVIEW_OUT_OF_SCOPE")
        # Seuls les champs prévus sont rendus : un adaptateur ne peut pas faire fuiter un autre champ (secret…).
        allowed = set(planned) - {"resource_version"}
        diff = tuple(entry for entry in dry.diff if entry.field in allowed)
        return result(ReasonCode.PREVIEW, None, dry.changed_targets, diff)

    # ------------------------------------------------------------------ arrêt d'urgence B05
    def request_stop(self, request: StopRequest) -> CancelReceipt:
        """B05 : arrêt coopératif. Droit d'arrêt vérifié par Policy ; aucun appel à l'infrastructure.

        Une écriture engagée n'est jamais interrompue ni « annulée » : l'arrêt est honoré au prochain
        point sûr (avant RUNNING, entre deux paliers canary, entre les étapes de la saga), sinon le
        résultat porte ``STOP-NOT-HONORED``.
        """

        def receipt(
            status: StopStatus, op: str | None = None, detail: str | None = None, evidence: tuple[str, ...] = ()
        ) -> CancelReceipt:
            return CancelReceipt(
                status=status, operation_id=op, action_id=request.action_id, detail=detail, evidence_ids=evidence
            )

        try:
            decision = self._policy.verify_stop(request)
        except Exception:  # noqa: BLE001 - fail closed : droit d'arrêt non vérifiable
            _log.warning("Policy injoignable pour une demande d'arrêt, refus", exc_info=True)
            return receipt(StopStatus.DENIED, detail="POLICY_UNREACHABLE")
        if decision is not PolicyDecision.VALID:
            return receipt(StopStatus.DENIED, detail=f"POLICY_{decision.value}")
        record = self._store.lookup(request.idempotency_key)
        if record is None:
            return receipt(StopStatus.NOT_FOUND)
        op = record.operation_id
        if self._store.operation_action_id(op) != request.action_id:
            # La demande vise une autre action que celle de la clé : refus, rien n'est révélé ni écrit.
            return receipt(StopStatus.DENIED, detail="ACTION_MISMATCH")
        status = self._store.get_status(op)
        if record.state is KeyState.COMPLETED or status in TERMINAL_STATES:
            evidence = record.result.evidence_ids if record.result is not None else ()
            return receipt(StopStatus.ALREADY_FINISHED, op, "OPERATION_TERMINAL", evidence)
        self._store.request_stop(op, request.stop_ref, request.requested_by, self._clock.now())
        status = self._store.get_status(op)  # relu : l'opération a pu se terminer entre-temps
        if status in TERMINAL_STATES:
            self._store.settle_stop(op, "NOT_HONORED", self._clock.now())
            return receipt(StopStatus.ALREADY_FINISHED, op, "OPERATION_TERMINAL")
        before_running = status in (_S.RECEIVED, _S.VALIDATING, _S.READY)
        return receipt(StopStatus.STOP_REQUESTED if before_running else StopStatus.STOP_PENDING, op)

    def _honor_stop(self, run: _Op, pb: playbooks.PlaybookOutcome) -> _Outcome:
        """Point sûr atteint après RUNNING : ``RUNNING → CANCELLED`` ; aucune compensation, aucun rollback (Q6)."""
        self._move(run, _S.RUNNING, _S.CANCELLED)
        self._store.settle_stop(run.op_id, "HONORED", self._clock.now())
        # Des écritures ont eu lieu avant le point sûr : l'état partiel est laissé tel quel, et dit.
        partial = ("STOP-PARTIAL-STATE-LEFT",) if pb.applied else ()
        return _Outcome(
            _S.CANCELLED, None, RecoveryVerdict.INCONCLUSIVE,
            before_revision=pb.before_revision, after_revision=pb.after_revision,
            evidence_ids=(*pb.evidence_ids, "STOP-HONORED", *partial),
        )

    def _settle_pending_stop(self, run: _Op, outcome: _Outcome) -> _Outcome:
        """Demande encore en attente à la fin (aucun point sûr) : preuve ``STOP-NOT-HONORED``, statut réel conservé."""
        if self._store.stop_state(run.op_id) != "REQUESTED":
            return outcome
        self._store.settle_stop(run.op_id, "NOT_HONORED", self._clock.now())
        return replace(outcome, evidence_ids=(*outcome.evidence_ids, "STOP-NOT-HONORED"))

    # ------------------------------------------------------------------ coupe-circuit B03
    def _reached_running(self, operation_id: str) -> bool:
        try:
            return any(dst is _S.RUNNING for _, dst in self._store.events(operation_id))
        except Exception:  # noqa: BLE001 - incertain : ne pas libérer l'essai (son bail expirera)
            _log.exception("lecture des événements impossible")
            return True

    def _settle_stop_if_final(self, operation_id: str) -> None:
        """Demande d'arrêt encore en attente sur une opération terminée (refus, etc.) : soldée NOT_HONORED."""
        try:
            if self._store.stop_state(operation_id) == "REQUESTED" and (
                self._store.get_status(operation_id) in TERMINAL_STATES
            ):
                self._store.settle_stop(operation_id, "NOT_HONORED", self._clock.now())
        except Exception:  # noqa: BLE001 - meilleur effort
            _log.exception("impossible de solder la demande d'arrêt")

    def _circuit_record(self, run: _Op, status: OperationStatus) -> None:
        if self._circuit is None:
            return
        try:
            self._circuit.record(self._circuit.family_key(run.action), run.op_id, status)
        except Exception:  # noqa: BLE001 - meilleur effort : l'issue de l'opération n'en dépend pas
            _log.exception("impossible d'enregistrer l'issue dans le coupe-circuit")

    def _circuit_release(self, family: str, operation_id: str) -> None:
        try:
            self._circuit.release(family, operation_id)  # type: ignore[union-attr]  # appelé seulement si circuit
        except Exception:  # noqa: BLE001 - meilleur effort ; l'essai reste HALF_OPEN (refus fail closed)
            _log.exception("impossible de libérer l'essai half-open du coupe-circuit")

    # ------------------------------------------------------------------ reprise B08
    def reconcile(self, action: object) -> ActionResult:
        """B08 : réconcilie une opération ``UNKNOWN`` d'après l'état réel de la cible (V1 : action complète).

        Effet constaté → vérification sans mutation ; cible intacte → revalidation complète (Policy
        comprise, V3) puis reprise bornée (``MAX_RESUMES``) ; tout le reste → revue humaine, zéro mutation.
        """
        if not isinstance(action, _ACTION_TYPES):
            raise InvalidActionError("A5 n'agit que sur un ApprovedAction (D-003)")
        approved: ApprovedAction = action  # type: ignore[assignment]  # garanti par isinstance
        ph = payload_hash(approved)
        record = self._store.lookup(approved.idempotency_key)
        if record is None:
            raise NothingToReconcileError("aucune opération à réconcilier pour cette clé")
        if record.payload_hash != ph:
            return self._refuse_new(approved, ph, ReasonCode.KEY_CONFLICT, GateCheck.KEY_CONFLICT)
        if record.state is KeyState.COMPLETED and record.result is not None:
            return record.result  # déjà réconciliée ou terminée : idempotent, aucun effet
        if record.state is not KeyState.UNKNOWN or self._store.get_status(record.operation_id) not in _RECONCILABLE:
            return self._refuse_new(approved, ph, ReasonCode.BUSY, GateCheck.DUPLICATE_IN_FLIGHT)

        tkey = target_key(approved.target)
        token = self._store.acquire_lock(tkey, self._owner, approved.max_duration_s + LOCK_GRACE_S, self._clock.now())
        if token is None:
            return self._refuse_new(approved, ph, ReasonCode.BUSY, None)
        try:
            return self._reconcile_locked(_Op(approved, record.operation_id, ph), token)
        finally:
            self._store.release_lock(tkey, self._owner, token)

    def _reconcile_locked(self, run: _Op, token: int) -> ActionResult:
        # Revérifié sous verrou : un autre réconciliateur a pu terminer entre-temps.
        record = self._store.lookup(run.key)
        status = self._store.get_status(run.op_id)
        if record is None or record.operation_id != run.op_id or record.state is not KeyState.UNKNOWN:
            if record is not None and record.state is KeyState.COMPLETED and record.result is not None:
                return record.result
            return self._refuse_new(run.action, run.payload_hash, ReasonCode.BUSY, GateCheck.DUPLICATE_IN_FLIGHT)
        if status not in _RECONCILABLE:
            return self._refuse_new(run.action, run.payload_hash, ReasonCode.BUSY, GateCheck.DUPLICATE_IN_FLIGHT)
        if status is _S.UNKNOWN:
            self._move(run, _S.UNKNOWN, _S.RECONCILING)  # persisté avant toute lecture (point de reprise)
        rounds = sum(1 for event in self._store.events(run.op_id) if event == (_S.UNKNOWN, _S.RECONCILING))
        try:
            outcome = self._settle_pending_stop(run, self._reconcile_outcome(run, token))
            result = self._finalize(run, outcome, rid=f"{receipt_id(run.op_id)}-R{rounds}")
            state = KeyState.UNKNOWN if outcome.status is _S.UNKNOWN else KeyState.COMPLETED
            self._store.settle_unknown(run.key, run.op_id, result, state)
            self._circuit_record(run, outcome.status)
            return result
        except BaseException:
            self._after_reconcile_error(run)
            raise

    def _after_reconcile_error(self, run: _Op) -> None:
        """Meilleur effort après une erreur de réconciliation : jamais de clé bloquée sans issue.

        ``RUNNING`` → ``UNKNOWN`` (clé UNKNOWN, réconciliable) ; statut déjà terminal avec clé encore
        ``UNKNOWN`` (finalisation en échec) → clé soldée en revue humaine (``RECON-FINALIZE-FAILED``).
        """
        try:
            status = self._store.get_status(run.op_id)
            if status is _S.RUNNING:
                self._move(run, _S.RUNNING, _S.UNKNOWN)
            elif status in TERMINAL_STATES:
                result = self._build_result(
                    run,
                    _Outcome(
                        _S.HUMAN_REVIEW, ReasonCode.RECONCILE_FIRST, RecoveryVerdict.INCONCLUSIVE,
                        evidence_ids=("RECON-FINALIZE-FAILED",),
                    ),
                    AuditStatus.INCOMPLETE,
                    None,
                )
                self._store.settle_unknown(run.key, run.op_id, result, KeyState.COMPLETED)
        except Exception:  # noqa: BLE001 - meilleur effort ; l'erreur d'origine est relancée
            _log.exception("impossible de solder l'opération après une erreur de réconciliation")

    def _reconcile_outcome(self, run: _Op, token: int) -> _Outcome:
        action = run.action

        def human(reason: ReasonCode, evidence: tuple[str, ...], before: str | None = None) -> _Outcome:
            self._move(run, _S.RECONCILING, _S.HUMAN_REVIEW)
            return _Outcome(
                _S.HUMAN_REVIEW, reason, RecoveryVerdict.INCONCLUSIVE, before_revision=before, evidence_ids=evidence
            )

        try:
            live = self._infra.read_target(action.target)
        except Exception:  # noqa: BLE001 - état réel illisible : jamais de reprise à l'aveugle
            _log.warning("lecture de la cible impossible pendant la réconciliation", exc_info=True)
            return human(ReasonCode.RECONCILE_FIRST, ("RECON-READ-FAILED",))
        seen, resume_step = self._observe_for(run, live)
        if seen is _Seen.APPLIED:
            if isinstance(action, RestoreConfigAction):
                self._settle_applied_steps(run, live)
            pb = playbooks.PlaybookOutcome(
                applied=True,
                reason_code=None,
                before_revision=action.expected_current_revision,
                after_revision=live.revision,
                evidence_ids=("RECON-APPLIED",),
            )
            return self._verify(run, pb, token, self._judge(action), src=_S.RECONCILING)
        if seen is not _Seen.NOT_APPLIED:
            return human(ReasonCode.RECONCILE_FIRST, (f"RECON-{seen.value}",), live.revision)
        if self._store.resume_count(run.op_id) >= MAX_RESUMES:
            return human(ReasonCode.RECONCILE_FIRST, ("RECON-RESUME-LIMIT",), live.revision)
        # V3 : Policy redemandée avant toute reprise (porte + revérification, étape de reprise comprise).
        gate = authorize(action, live, self._policy, self._clock, resume_step=resume_step)
        if isinstance(gate, Refusal):
            return human(gate.reason_code, ("RECON-NOT-APPLIED", *_gate_evidence(gate.detail)), live.revision)
        checked = self._recheck(action, gate, token, resume_step)
        if isinstance(checked, Refusal):
            return human(checked.reason_code, ("RECON-NOT-APPLIED", *_gate_evidence(checked.detail)), live.revision)
        tag = "RECON-RESUMED"
        if isinstance(action, RestoreConfigAction):
            self._reopen_started_steps(run)
            tag = f"RECON-RESUMED-FROM-{resume_step}"
        self._move(run, _S.RECONCILING, _S.RUNNING)  # persisté AVANT la mutation
        outcome = self._run_playbook(run, checked, token, resume_step)
        return replace(outcome, evidence_ids=(tag, *outcome.evidence_ids))

    def _observe_for(self, run: _Op, live: TargetState) -> tuple[_Seen, int]:
        """Observation B08 et étape de reprise ; la saga se lit avec son journal (D-036)."""
        action = run.action
        if not isinstance(action, RestoreConfigAction):
            return _observe(action, live), 1
        seen = saga.observe_restore_config(action, live, self._store.steps(run.op_id))
        return {
            saga.SagaObservation.APPLIED: (_Seen.APPLIED, 1),
            saga.SagaObservation.NOT_APPLIED: (_Seen.NOT_APPLIED, 1),
            saga.SagaObservation.RESUME_STEP_2: (_Seen.NOT_APPLIED, 2),
            saga.SagaObservation.DIVERGED: (_Seen.DIVERGED, 1),
        }[seen]

    def _settle_applied_steps(self, run: _Op, live: TargetState) -> None:
        """Redémarrage constaté appliqué : l'étape 2 en suspens passe ``DONE`` (RV live)."""
        for record in self._store.steps(run.op_id):
            if record.step_no == 2 and record.status in (SagaStepStatus.STARTED, SagaStepStatus.UNCERTAIN):
                self._store.step_finish(
                    run.op_id, 2, SagaStepStatus.DONE, rv_after=live.resource_version, now=self._clock.now()
                )

    def _reopen_started_steps(self, run: _Op) -> None:
        """Un ``STARTED`` laissé par un arrêt brutal devient ``UNCERTAIN`` avant sa relance (``step_start``)."""
        for record in self._store.steps(run.op_id):
            if record.status is SagaStepStatus.STARTED:
                self._store.step_finish(run.op_id, record.step_no, SagaStepStatus.UNCERTAIN, now=self._clock.now())

    def _judge(self, action: ApprovedAction) -> Callable[[TargetState], VerificationOutcome]:
        """Juge S05 du chemin normal : état explicite pour un déploiement, vérificateur sinon."""
        if isinstance(action, DeployImageAction):
            return lambda after: self._state_check(action, after, action.target.revision, action.image_digest)
        if isinstance(action, RestoreConfigAction):
            restore = action

            def judge(after: TargetState) -> VerificationOutcome:
                # Invariant S09 d'abord : la config live est celle approuvée, sinon FAILED sans autre avis.
                if after.config_digest != restore.config_digest:
                    return VerificationOutcome(verdict=RecoveryVerdict.FAILED, evidence_ids=("VERIF-CONFIG-MISMATCH",))
                return self._verifier.verify(restore, after)

            return judge
        return lambda after: self._verifier.verify(action, after)

    # ------------------------------------------------------------------ cœur (verrou tenu)
    def _run_locked(self, run: _Op, permit: ExecutionPermit, token: int) -> ActionResult:
        reservation = self._store.reserve(run.key, run.payload_hash, run.op_id, self._clock.now())
        if isinstance(reservation, Conflict):
            return self._close_refusal(run, _S.VALIDATING, _S.DENIED, ReasonCode.KEY_CONFLICT, GateCheck.KEY_CONFLICT)
        if isinstance(reservation, Existing):
            # Course perdue : l'opération est close et tracée ; on rejoue le résultat du gagnant s'il existe.
            refusal = self._close_refusal(
                run, _S.VALIDATING, _S.DENIED, ReasonCode.BUSY, GateCheck.DUPLICATE_IN_FLIGHT
            )
            stored = reservation.record
            return stored.result if stored.state is not KeyState.RESERVED and stored.result else refusal

        try:  # réservée, aucune mutation encore : tout échec libère la clé
            self._move(run, _S.VALIDATING, _S.READY)
            checked = self._recheck(run.action, permit, token)
            if isinstance(checked, Refusal):
                self._store.abandon(run.key, run.op_id)
                return self._close_refusal(run, _S.READY, checked.status, checked.reason_code, checked.detail)
            if self._store.stop_state(run.op_id) == "REQUESTED":
                # Point sûr B05 avant toute mutation : clé libérée, opération annulée.
                self._store.abandon(run.key, run.op_id)
                self._store.settle_stop(run.op_id, "HONORED", self._clock.now())
                self._move(run, _S.READY, _S.CANCELLED)
                return self._finalize(run, _Outcome(_S.CANCELLED, evidence_ids=("STOP-HONORED",)))
            self._move(run, _S.READY, _S.RUNNING)  # persisté AVANT la mutation (point de reprise)
        except BaseException:
            self._store.abandon(run.key, run.op_id)
            raise

        try:  # mutation possible : tout échec laisse une clé UNKNOWN, jamais RESERVED
            outcome = self._settle_pending_stop(run, self._run_playbook(run, checked, token))
            result = self._finalize(run, outcome)
            if outcome.status is _S.UNKNOWN:
                self._store.mark_unknown(run.key, run.op_id, result)
            else:
                self._store.complete(run.key, run.op_id, result)
            # Une issue sans effet n'est pas un échec de la famille (et libère un éventuel essai HALF_OPEN).
            self._circuit_record(run, _S.DENIED if outcome.no_effect else outcome.status)
            return result
        except BaseException:
            self._quarantine(run)
            self._circuit_record(run, _S.UNKNOWN)
            raise

    def _recheck(
        self, action: ApprovedAction, permit: ExecutionPermit, token: int, resume_step: int = 1
    ) -> TargetState | Refusal:
        """Dernière revérification avant RUNNING (cible, approbation, payload, Policy, jeton).

        Renvoie l'état live relu (utilisé tel quel par le playbook) ou un refus.
        """
        try:
            live = self._infra.read_target(action.target)
        except Exception:  # noqa: BLE001 - fail closed
            _log.warning("relecture de la cible impossible avant RUNNING, refus", exc_info=True)
            return Refusal(status=_S.DENIED, reason_code=ReasonCode.DENIED, detail=GateCheck.TARGET_NOT_FOUND)
        refusal = recheck(permit, action, live, self._clock, policy=self._policy, resume_step=resume_step)
        if refusal is not None:
            return refusal
        if not self._store.check_token(target_key(action.target), token, self._clock.now()):
            return Refusal(status=_S.DENIED, reason_code=ReasonCode.DENIED, detail=GateCheck.LOCK_LOST)
        return live

    def _context(self, run: _Op, token: int, resume_from: int = 1) -> playbooks.PlaybookContext:
        """Contexte du playbook : échéance = passage en RUNNING + ``max_duration_s`` ; verrou interrogeable."""
        key = target_key(run.action.target)
        # Échéance des paliers : budget moins le temps réservé à S05, et jamais au-delà de l'approbation (D-032).
        budget_end = self._clock.now() + timedelta(seconds=run.action.max_duration_s - _S05_BUDGET_S)
        deadline = min(budget_end, run.action.approval_expires_at)
        return playbooks.PlaybookContext(
            clock=self._clock,
            metrics=self._metrics,
            deadline=deadline,
            lock_alive=lambda: self._store.check_token(key, token, self._clock.now()),
            retrier=self._retrier(run.action, token, deadline),
            journal=saga.StoreStepJournal(self._store, run.op_id, self._clock),
            resume_from=resume_from,
            stop_requested=lambda: self._store.stop_state(run.op_id) == "REQUESTED",
            ci=self._ci,
            advisor=self._advisor,
        )

    def _retrier(self, action: ApprovedAction, token: int, deadline: datetime, label: str | None = None) -> Retrier:
        """Retrier S07 : avant toute nouvelle tentative, approbation non expirée et verrou toujours tenu (D-033)."""
        key = target_key(action.target)
        expires_at = action.approval_expires_at

        def guard() -> ReasonCode | None:
            if self._clock.now() >= expires_at:
                return ReasonCode.EXPIRED
            if not self._store.check_token(key, token, self._clock.now()):
                return ReasonCode.DENIED
            return None

        return Retrier(
            self._clock, self._rng, self._retry_policy, deadline=deadline, guard=guard,
            action_id=action.action_id, fencing_token=token, label=label,
        )

    def _run_playbook(self, run: _Op, live: TargetState, token: int, resume_from: int = 1) -> _Outcome:
        spec = playbooks.get(run.action.playbook_id)
        ctx = self._context(run, token, resume_from)
        try:
            pb = spec.run(run.action, live, self._infra, token, ctx=ctx)
        except RetryExhaustedError as exc:
            _log.warning("retries épuisés (transitoire persistant), escalade sans effet")
            self._escalate(run, _S.RUNNING)
            return _Outcome(
                _S.ESCALATED, ReasonCode.RETRY_EXHAUSTED, before_revision=live.revision,
                evidence_ids=(exc.report.report_id,),
            )
        except RetryAbortedError as exc:
            _log.warning("retry interrompu par la garde (%s), escalade", exc.reason)
            self._escalate(run, _S.RUNNING)
            return _Outcome(_S.ESCALATED, exc.reason, before_revision=live.revision, evidence_ids=(exc.report.report_id,))
        except AccessDeniedError:
            _log.warning("accès refusé par l'infrastructure, escalade sans retry")
            self._escalate(run, _S.RUNNING)
            return _Outcome(
                _S.ESCALATED, ReasonCode.DENIED, before_revision=live.revision, evidence_ids=("INFRA-ACCESS-DENIED",)
            )
        except ImageNotFoundError:
            _log.warning("digest d'image inconnu du registre, escalade sans effet")
            self._escalate(run, _S.RUNNING)
            return _Outcome(
                _S.ESCALATED, ReasonCode.NO_TARGET, before_revision=live.revision, evidence_ids=("IMAGE-NOT-FOUND",),
                no_effect=True,
            )
        except SnapshotIntegrityError as exc:
            # B04 : refus avant toute écriture ; aucun contenu de snapshot dans le journal ni la preuve.
            _log.warning("snapshot refusé (%s), escalade sans effet", exc.reason)
            self._escalate(run, _S.RUNNING)
            return _Outcome(
                _S.ESCALATED, ReasonCode.DENIED, before_revision=live.revision,
                evidence_ids=(exc.reason.replace("_", "-"),), no_effect=True,
            )
        except InfraPermanentError:
            # Certain : rien appliqué. Pas de compensation en Phase 2 → escalade.
            _log.warning("erreur d'infrastructure permanente, escalade", exc_info=True)
            self._escalate(run, _S.RUNNING)
            return _Outcome(_S.ESCALATED, ReasonCode.DENIED, before_revision=live.revision)
        except InfraUncertainError:
            self._move(run, _S.RUNNING, _S.UNKNOWN)
            return _Outcome(_S.UNKNOWN, ReasonCode.RECONCILE_FIRST, before_revision=live.revision)
        except Exception:  # noqa: BLE001 - erreur inattendue : effet possible → UNKNOWN (D-006)
            _log.exception("erreur inattendue pendant le playbook, état UNKNOWN")
            self._move(run, _S.RUNNING, _S.UNKNOWN)
            return _Outcome(_S.UNKNOWN, ReasonCode.RECONCILE_FIRST, before_revision=live.revision)
        retried = _retry_evidence(ctx.retrier)
        if retried:
            pb = pb.model_copy(update={"evidence_ids": (*pb.evidence_ids, *retried)})
        if pb.stopped:
            return self._honor_stop(run, pb)
        if pb.canary is not None and isinstance(run.action, CanaryRolloutAction):
            return self._after_canary(run, run.action, live, pb, pb.canary, token, ctx)
        if pb.saga is not None and pb.saga.failed_step is not None and isinstance(run.action, RestoreConfigAction):
            return self._after_saga_failure(run, run.action, live, pb, token, ctx)
        if not pb.applied:
            self._escalate(run, _S.RUNNING)
            return _Outcome(
                _S.ESCALATED, pb.reason_code, before_revision=pb.before_revision, evidence_ids=pb.evidence_ids,
                no_effect=True,
            )
        if isinstance(run.action, RerunCiJobAction):
            # B01 : le verdict vient du run CI, pas du vérificateur d'infrastructure.
            return self._verify(run, pb, token, lambda _after: _ci_verdict(pb))
        return self._verify(run, pb, token, self._judge(run.action))

    # ------------------------------------------------------------------ canary (S03, D-031)
    def _state_check(
        self, action: ApprovedAction, after: TargetState, expected_revision: str, expected_digest: str | None
    ) -> VerificationOutcome:
        """Juge un état attendu explicite ; un vérificateur sans ``verify_state`` ne prouve rien (INCONCLUSIVE)."""
        if not isinstance(self._verifier, StateVerifier):
            return VerificationOutcome(verdict=RecoveryVerdict.INCONCLUSIVE, evidence_ids=("VERIF-NO-STATE-CHECK",))
        return self._verifier.verify_state(
            action, after, expected_revision=expected_revision, expected_digest=expected_digest
        )

    def _after_canary(
        self,
        run: _Op,
        action: CanaryRolloutAction,
        live: TargetState,
        pb: playbooks.PlaybookOutcome,
        canary: CanaryOutcome,
        token: int,
        ctx: playbooks.PlaybookContext,
    ) -> _Outcome:
        """PROMOTED → S05 ; PAUSED → revue humaine ; ABORTED → compensation préautorisée ou escalade."""
        decision = canary.decision
        if decision is CanaryDecision.PROMOTED:
            return self._verify(
                run, pb, token, lambda after: self._state_check(action, after, action.target.revision, action.image_digest)
            )
        evidence = list(pb.evidence_ids)
        if decision is CanaryDecision.PAUSED:
            # Raison précise si le retrier a arrêté un palier (RETRY_EXHAUSTED, DENIED, EXPIRED), sinon PAUSED.
            self._move(run, _S.RUNNING, _S.VERIFYING)
            self._move(run, _S.VERIFYING, _S.HUMAN_REVIEW)
            return _Outcome(
                _S.HUMAN_REVIEW, pb.reason_code or ReasonCode.PAUSED, RecoveryVerdict.INCONCLUSIVE,
                before_revision=live.revision, after_revision=pb.after_revision, evidence_ids=tuple(evidence),
            )
        blocker = self._compensation_blocker(action, token)
        if blocker is not None:
            evidence.append(blocker)
            self._escalate(run, _S.RUNNING)
            return _Outcome(
                _S.ESCALATED, None, RecoveryVerdict.FAILED,
                before_revision=live.revision, after_revision=pb.after_revision, evidence_ids=tuple(evidence),
            )
        return self._compensate(run, action, live, token, evidence, ctx)

    def _compensation_blocker(self, action: ApprovedAction, token: int) -> str | None:
        """Pourquoi la compensation est interdite (D-009 : préautorisation explicite), sinon ``None``."""
        if not (action.compensation_pre_authorized and action.compensation_steps):
            return "COMP-NOT-AUTHORIZED"
        if self._clock.now() >= action.approval_expires_at:
            return "COMP-APPROVAL-EXPIRED"
        if not self._store.check_token(target_key(action.target), token, self._clock.now()):
            return "COMP-LOCK-LOST"
        return None

    def _compensate(
        self,
        run: _Op,
        action: CanaryRolloutAction,
        live: TargetState,
        token: int,
        evidence: list[str],
        ctx: playbooks.PlaybookContext,
    ) -> _Outcome:
        """Compensation puis vérification S05 du retour au stable.

        Retries bornés sur erreur **transitoire** seulement (S07), avec un budget propre : l'échéance des
        paliers est souvent consommée par le monitoring, la compensation garde jusqu'à l'expiration de
        l'approbation (garde : jeton + expiration). Jamais de retry sur effet incertain.
        """
        self._move(run, _S.RUNNING, _S.FAILED)
        self._move(run, _S.FAILED, _S.COMPENSATING)
        compensated, after_revision = False, None
        retrier = self._retrier(action, token, action.approval_expires_at, label="COMP")
        comp_ctx = replace(ctx, retrier=retrier)
        try:
            spec = playbooks.COMPENSATIONS[action.compensation_steps[0].playbook_id]
            current = self._infra.read_target(action.target)
            comp = spec.run(action, live, current, self._infra, token, ctx=comp_ctx)
            evidence.append(f"COMP-{token}" if comp.applied else "COMP-NOTHING-TO-UNDO")
            after = self._infra.read_target(action.target)
            after_revision = after.revision
            check = self._state_check(action, after, action.expected_current_revision, live.image_digest)
            evidence += check.evidence_ids
            evidence.append(f"COMP-VERIFY-{check.verdict.value}")
            compensated = (
                comp.applied
                and check.verdict is RecoveryVerdict.RECOVERED
                and live.image_digest is not None
                and after.canary_percent is None
            )
            if compensated and not self._store.check_token(target_key(action.target), token, self._clock.now()):
                # Verrou perdu pendant la vérification : le retour au stable n'est plus prouvé (D-029, D-032).
                compensated = False
                evidence.append("LOCK-LOST-DURING-VERIFY")
        except InfraUncertainError:
            _log.warning("compensation à effet incertain, revue humaine (aucun retry)", exc_info=True)
            evidence.append("COMP-UNCERTAIN")
            after_revision = self._safe_revision(action)
        except Exception:  # noqa: BLE001 - compensation refusée ou en panne : revue humaine, aucun retry
            _log.warning("compensation en échec, revue humaine", exc_info=True)
            evidence.append("COMP-FAILED")
            after_revision = self._safe_revision(action)
        evidence += _retry_evidence(retrier)
        status, reason = (_S.ESCALATED, ReasonCode.COMPENSATED) if compensated else (_S.HUMAN_REVIEW, ReasonCode.PARTIAL)
        self._move(run, _S.COMPENSATING, status)
        return _Outcome(
            status, reason, RecoveryVerdict.FAILED,
            before_revision=live.revision, after_revision=after_revision, evidence_ids=tuple(evidence),
        )

    # ------------------------------------------------------------------ saga (S09, D-036)
    def _after_saga_failure(
        self,
        run: _Op,
        action: RestoreConfigAction,
        live: TargetState,
        pb: playbooks.PlaybookOutcome,
        token: int,
        ctx: playbooks.PlaybookContext,
    ) -> _Outcome:
        """Étape en échec certain après une étape faite : ``FAILED → COMPENSATING`` (V4) puis compensation ou revue."""
        self._move(run, _S.RUNNING, _S.FAILED)
        self._move(run, _S.FAILED, _S.COMPENSATING)
        evidence = list(pb.evidence_ids)
        try:
            blocker = self._compensation_blocker(action, token)
            if blocker is not None:
                evidence.append(blocker)
                compensated = False
            else:
                compensated = self._compensate_saga(run, action, token, ctx, evidence)
        except Exception:  # noqa: BLE001 - jamais bloquée en COMPENSATING : revue humaine
            _log.exception("erreur pendant la compensation de saga, revue humaine")
            evidence.append("COMP-FAILED")
            compensated = False
        status, reason = (_S.ESCALATED, ReasonCode.COMPENSATED) if compensated else (_S.HUMAN_REVIEW, ReasonCode.PARTIAL)
        self._move(run, _S.COMPENSATING, status)
        return _Outcome(
            status, reason, RecoveryVerdict.FAILED,
            before_revision=live.revision, after_revision=pb.after_revision, evidence_ids=tuple(evidence),
        )

    def _compensate_saga(
        self,
        run: _Op,
        action: RestoreConfigAction,
        token: int,
        ctx: playbooks.PlaybookContext,
        evidence: list[str],
    ) -> bool:
        """Compense les étapes faites **lues dans le journal**, en ordre inverse ; invariant relu ensuite."""
        retrier = self._retrier(action, token, action.approval_expires_at, label="COMP")
        comp_ctx = replace(ctx, retrier=retrier)
        spec = playbooks.COMPENSATIONS[action.compensation_steps[0].playbook_id]
        done = [r for r in reversed(self._store.steps(run.op_id)) if r.status is SagaStepStatus.DONE]
        ok = bool(done)
        for record in done:
            if record.step_no != 1:  # redémarrage : irréversible, jamais compensé
                evidence.append(f"COMP-IRREVERSIBLE-{record.step_no}")
                ok = False
                break
            try:
                current = self._infra.read_target(action.target)
                comp = spec.run(action, current, current, self._infra, token, ctx=comp_ctx)
            except InfraUncertainError:
                _log.warning("compensation de saga à effet incertain, revue humaine (aucun retry)", exc_info=True)
                evidence.append("COMP-UNCERTAIN")  # étape laissée DONE : on ne sait pas
                ok = False
                break
            except InfraPermanentError:
                _log.warning("compensation de saga refusée, revue humaine", exc_info=True)
                self._store.step_finish(run.op_id, 1, SagaStepStatus.COMPENSATION_FAILED, now=self._clock.now())
                evidence.append("COMP-FAILED")
                ok = False
                break
            except Exception:  # noqa: BLE001 - effet inconnu : revue humaine, étape laissée DONE
                _log.warning("compensation de saga en panne, revue humaine", exc_info=True)
                evidence.append("COMP-FAILED")
                ok = False
                break
            if not comp.applied:
                evidence.append("COMP-NOTHING-TO-UNDO")
                ok = False
                break
            self._store.step_finish(run.op_id, record.step_no, SagaStepStatus.COMPENSATED, now=self._clock.now())
            evidence.append(f"COMP-{token}")
        evidence += _retry_evidence(retrier)
        if not ok:
            return False
        # « Compensated » n'implique pas l'identité : invariant relu (config d'origine, aucun redémarrage).
        j1 = done[-1]
        try:
            after = self._infra.read_target(action.target)
        except Exception:  # noqa: BLE001 - invariant non prouvé : jamais COMPENSATED par défaut
            _log.warning("relecture impossible après compensation de saga", exc_info=True)
            evidence.append("COMP-VERIFY-ERROR")
            return False
        restored = (
            after.config_digest == action.expected_config_digest
            and after.restart_generation == j1.generation_before
        )
        evidence.append("COMP-VERIFY-RECOVERED" if restored else "COMP-VERIFY-FAILED")
        if restored and not self._store.check_token(target_key(action.target), token, self._clock.now()):
            evidence.append("LOCK-LOST-DURING-VERIFY")
            return False
        return restored

    def _safe_revision(self, action: ApprovedAction) -> str | None:
        """Relecture « meilleur effort » de la révision servie (diagnostic), ``None`` si impossible."""
        try:
            return self._infra.read_target(action.target).revision
        except Exception:  # noqa: BLE001 - diagnostic seulement
            _log.warning("relecture de la cible impossible après compensation", exc_info=True)
            return None

    def _verify(
        self,
        run: _Op,
        pb: playbooks.PlaybookOutcome,
        token: int,
        judge: Callable[[TargetState], VerificationOutcome],
        *,
        src: OperationStatus = _S.RUNNING,
    ) -> _Outcome:
        self._move(run, src, _S.VERIFYING)
        evidence = list(pb.evidence_ids)
        try:
            after = self._infra.read_target(run.action.target)
            check = judge(after)
            verdict = check.verdict
            evidence += check.evidence_ids
        except Exception:  # noqa: BLE001 - vérification impossible : jamais RECOVERED par défaut (D-007)
            _log.warning("vérification impossible, verdict INCONCLUSIVE", exc_info=True)
            verdict = RecoveryVerdict.INCONCLUSIVE
            evidence.append("VERIF-ERROR")
        if verdict is RecoveryVerdict.RECOVERED and not self._store.check_token(
            target_key(run.action.target), token, self._clock.now()
        ):
            # Verrou perdu pendant l'observation : un autre worker a pu agir, RECOVERED n'est plus prouvé (D-029).
            verdict = RecoveryVerdict.INCONCLUSIVE
            evidence.append("LOCK-LOST-DURING-VERIFY")
        status = VERDICT_TO_STATUS[verdict]
        if status is _S.FAILED:
            self._escalate(run, _S.VERIFYING)
            status = _S.ESCALATED
        else:
            self._move(run, _S.VERIFYING, status)
        return _Outcome(
            status,
            verdict=verdict,
            before_revision=pb.before_revision,
            after_revision=pb.after_revision,
            evidence_ids=tuple(evidence),
        )

    def _quarantine(self, run: _Op) -> None:
        """Après une erreur post-RUNNING : clé → UNKNOWN (sans I/O d'audit), opération → UNKNOWN si possible."""
        result = self._build_result(
            run, _Outcome(_S.UNKNOWN, ReasonCode.RECONCILE_FIRST), AuditStatus.PENDING, None
        )
        try:
            self._store.mark_unknown(run.key, run.op_id, result)
        except Exception:  # noqa: BLE001 - meilleur effort ; l'erreur d'origine est relancée
            _log.exception("impossible de marquer la clé UNKNOWN après erreur")
        try:
            if self._store.get_status(run.op_id) is _S.RUNNING:
                self._move(run, _S.RUNNING, _S.UNKNOWN)
        except Exception:  # noqa: BLE001 - meilleur effort
            _log.exception("impossible de passer l'opération en UNKNOWN après erreur")

    # ------------------------------------------------------------------ refus et finalisation
    def _move(self, run: _Op, src: OperationStatus, dst: OperationStatus) -> None:
        self._store.transition(run.op_id, src, dst, self._clock.now())

    def _escalate(self, run: _Op, src: OperationStatus) -> None:
        self._move(run, src, _S.FAILED)
        self._move(run, _S.FAILED, _S.ESCALATED)

    def _refuse_new(
        self, action: ApprovedAction, ph: str, reason: ReasonCode, detail: GateCheck | None
    ) -> ActionResult:
        """Refus décidé avant toute opération (conflit de clé, clé en vol) : opération créée et close."""
        run = _Op(action, self._store.create_operation(action, ph, self._clock.now()), ph)
        self._move(run, _S.RECEIVED, _S.VALIDATING)
        return self._close_refusal(run, _S.VALIDATING, _S.DENIED, reason, detail)

    def _close_refusal(
        self,
        run: _Op,
        src: OperationStatus,
        status: OperationStatus,
        reason: ReasonCode,
        detail: GateCheck | None,
    ) -> ActionResult:
        """Clôt l'opération sur un refus (jamais stocké sous la clé) et émet le reçu tracé ``GATE-<détail>``."""
        self._move(run, src, status)
        return self._finalize(run, _Outcome(status, reason, evidence_ids=_gate_evidence(detail)))

    def _build_result(
        self, run: _Op, outcome: _Outcome, audit_status: AuditStatus, audit_ref: str | None
    ) -> ActionResult:
        return ActionResult(
            schema_version="1.0",
            incident_id=run.action.incident_id,
            action_id=run.action.action_id,
            idempotency_key=run.action.idempotency_key,
            status=outcome.status,
            reason_code=outcome.reason_code,
            verdict=outcome.verdict,
            before_revision=outcome.before_revision,
            after_revision=outcome.after_revision,
            evidence_ids=outcome.evidence_ids,
            audit_status=audit_status,
            audit_ref=audit_ref,
            timestamp=self._clock.now(),
        )

    def _finalize(self, run: _Op, outcome: _Outcome, *, rid: str | None = None) -> ActionResult:
        """Construit le résultat, écrit le reçu dans l'outbox puis le publie (S10).

        ``rid`` : identifiant de reçu distinct pour une réconciliation (``RCPT-<op>-R<n>``, B08).
        """
        provisional = self._build_result(run, outcome, AuditStatus.PENDING, None)
        try:
            receipt = build_receipt(run.action, provisional, run.op_id, run.payload_hash)
        except ValueError:
            _log.error("reçu impossible à construire : audit INCOMPLETE", exc_info=True)
            return self._build_result(run, outcome, AuditStatus.INCOMPLETE, None)
        audit_status, audit_ref = deliver(
            self._store, self._audit, receipt, rid or receipt_id(run.op_id), run.op_id, self._clock.now()
        )
        return self._build_result(run, outcome, audit_status, audit_ref)


def _ci_verdict(pb: playbooks.PlaybookOutcome) -> VerificationOutcome:
    """B01 : succès du run relancé → RECOVERED ; échec/annulation → FAILED ; non terminé → INCONCLUSIVE."""
    run = pb.ci_run
    if run is None or run.status is not CiRunStatus.COMPLETED:
        return VerificationOutcome(verdict=RecoveryVerdict.INCONCLUSIVE, evidence_ids=("CI-NOT-COMPLETED",))
    if run.conclusion == "success":
        return VerificationOutcome(verdict=RecoveryVerdict.RECOVERED, evidence_ids=("CI-SUCCESS",))
    return VerificationOutcome(verdict=RecoveryVerdict.FAILED, evidence_ids=(f"CI-{(run.conclusion or 'none').upper()}",))


_STOPPED = frozenset({RetryOutcome.RETRY_EXHAUSTED, RetryOutcome.GUARD_STOPPED})


def _retry_evidence(retrier: Retrier | None) -> tuple[str, ...]:
    """Preuves ``RTY-…`` : rapports avec ≥ 2 tentatives, ou arrêtés par la borne / la garde (D-033)."""
    if retrier is None:
        return ()
    return tuple(r.report_id for r in retrier.reports if len(r.attempts) > 1 or r.outcome in _STOPPED)
