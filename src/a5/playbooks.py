"""Playbooks en **allowlist** (D-004) : fonctions Python typées, aucun shell.

Registre fermé et en lecture seule. Un ``playbook_id`` hors registre, un type
d'action qui ne correspond pas ou un paramètre non prévu → refus par la porte.
Aucune commande n'est construite à partir d'un texte.
"""

from __future__ import annotations

import hashlib
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import MappingProxyType
from typing import TypeVar

from a5 import health
from a5.adapters.base import (
    AccessDeniedError,
    InfraAdapter,
    InfraPermanentError,
    SnapshotIntegrityError,
    TargetNotFoundError,
)
from a5.adapters.ci import CiAdapter
from a5.llm import CanaryAdvice, CanaryContext, LlmAdvisor
from a5.clock import Clock
from a5.retry import Retrier, RetryAbortedError, RetryExhaustedError
from a5.saga import StepJournal
from a5.schemas import (
    ActionType,
    CanaryDecision,
    CanaryOutcome,
    CanaryRolloutAction,
    CanaryStepResult,
    CiRun,
    CiRunStatus,
    DeployImageAction,
    DeploymentReceipt,
    HealthDeviation,
    MetricsSample,
    ContractModel,
    IdStr,
    ReasonCode,
    RerunCiJobAction,
    RestoreConfigAction,
    RollbackDeploymentAction,
    RollbackReceipt,
    SagaOutcome,
    SagaStepStatus,
    SloTargets,
    TargetState,
)

_log = logging.getLogger(__name__)
_T = TypeVar("_T")

__all__ = [
    "COMPENSATIONS",
    "REGISTRY",
    "CompensationSpec",
    "PlaybookContext",
    "canary_abort",
    "canary_rollout",
    "config_revert",
    "deploy_image",
    "PlaybookNotAllowedError",
    "PlaybookOutcome",
    "PlaybookSpec",
    "get",
    "is_allowed",
    "planned_changes",
    "rerun_ci_job",
    "restore_config",
    "rollback_deployment",
]


class PlaybookNotAllowedError(Exception):
    """Playbook absent de l'allowlist."""


class PlaybookOutcome(ContractModel):
    """Issue d'un playbook. ``applied=False`` : rien n'a été écrit."""

    applied: bool
    reason_code: ReasonCode | None
    before_revision: IdStr | None
    after_revision: IdStr | None
    evidence_ids: tuple[IdStr, ...] = ()
    rollback_receipt: RollbackReceipt | None = None
    canary: CanaryOutcome | None = None
    deployment_receipt: DeploymentReceipt | None = None
    saga: SagaOutcome | None = None
    stopped: bool = False
    ci_run: CiRun | None = None
    """B01 : dernier état lu du run CI relancé (le verdict en découle)."""
    """Arrêt coopératif honoré à un point sûr (B05) : aucune écriture suivante, aucun rollback automatique."""


def _never() -> bool:
    return False


LLM_TIMEOUT_S = 20.0
"""Délai maximal (temps réel) d'un conseil LLM : au-delà, décision déterministe (le canary n'est jamais gelé)."""


def _consult_advisor(advisor: LlmAdvisor, build: Callable[[], CanaryContext]) -> CanaryAdvice | None:
    """Conseil LLM borné ; contexte invalide, panne, délai dépassé, sortie invalide → ``None`` (déterministe)."""
    try:
        context = build()
    except Exception:  # noqa: BLE001 - contexte hors bornes : le LLM n'est pas consulté
        _log.warning("contexte du conseiller LLM invalide, décision déterministe appliquée", exc_info=True)
        return None
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="a5-llm")
    try:
        advice = pool.submit(advisor.advise_canary, context).result(timeout=LLM_TIMEOUT_S)
    except FutureTimeoutError:
        _log.warning("conseiller LLM trop lent (> %s s), décision déterministe appliquée", LLM_TIMEOUT_S)
        return None
    except Exception:  # noqa: BLE001 - LLM indisponible : jamais bloquant, jamais décisionnaire
        _log.warning("conseiller LLM indisponible, décision déterministe appliquée", exc_info=True)
        return None
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return advice if isinstance(advice, CanaryAdvice) else None


@dataclass(frozen=True)
class PlaybookContext:
    """Contexte fourni par l'exécuteur : horloge, télémétrie, échéance et état du verrou."""

    clock: Clock
    metrics: health.MetricsSource | None
    deadline: datetime
    lock_alive: Callable[[], bool]
    retrier: Retrier | None = None
    journal: StepJournal | None = None
    resume_from: int = 1
    """Étape de reprise d'une saga (B08) : 1 = depuis le début, 2 = redémarrage seul."""
    stop_requested: Callable[[], bool] = _never
    ci: CiAdapter | None = None
    advisor: LlmAdvisor | None = None
    """D-039 : LLM conseiller (canary seulement) ; il ne peut que mettre en pause un palier jugé sain."""
    """B01 : port CI (absent → la relance CI est refusée avant tout appel)."""
    """Arrêt d'urgence demandé (B05), consulté aux points sûrs seulement."""


def _write(ctx: PlaybookContext | None, operation: str, fn: Callable[[], _T]) -> _T:
    """Appel mutant : via le ``Retrier`` (S07) s'il est fourni, sinon une seule tentative."""
    if ctx is not None and ctx.retrier is not None:
        return ctx.retrier.call(operation, fn)
    return fn()


@dataclass(frozen=True)
class PlaybookSpec:
    """Entrée du registre : type d'action accepté, paramètres autorisés, fonction."""

    action_type: ActionType
    allowed_params: frozenset[str]
    run: Callable[..., PlaybookOutcome]


def rollback_deployment(
    action: RollbackDeploymentAction,
    live: TargetState,
    infra: InfraAdapter,
    fencing_token: int,
    *,
    ctx: PlaybookContext | None = None,
) -> PlaybookOutcome:
    """Rollback vers la révision **épinglée** (D-008) ; jamais « la précédente » (``ctx`` inutilisé).

    Révision absente du registre → ``NO_TARGET`` sans aucun appel d'écriture (EV-020).
    Les erreurs de l'adaptateur remontent telles quelles (classées par l'exécuteur).
    """
    if action.rollback_revision not in live.available_revisions:
        return PlaybookOutcome(
            applied=False, reason_code=ReasonCode.NO_TARGET, before_revision=live.revision, after_revision=None
        )
    pinned = action.rollback_digest
    if live.revision_digests.get(action.rollback_revision) != pinned:
        # Défense en profondeur (la porte refuse déjà) : contenu de la révision ≠ approuvé.
        return PlaybookOutcome(
            applied=False, reason_code=ReasonCode.STALE_TARGET, before_revision=live.revision, after_revision=None
        )
    after = _write(
        ctx,
        "restore_revision",
        lambda: infra.restore_revision(
            action.target,
            action.rollback_revision,
            fencing_token=fencing_token,
            expected_resource_version=action.expected_resource_version,
            expected_digest=pinned,
        ),
    )
    receipt = RollbackReceipt(
        receipt_id=f"RB-{action.action_id}-{fencing_token}",
        action_id=action.action_id,
        target=action.target,
        before_revision=live.revision,
        after_revision=after.revision,
        before_digest=live.image_digest,
        after_digest=after.image_digest,
        expected_digest=pinned,
        ready_replicas=after.ready_replicas,
        desired_replicas=after.desired_replicas,
        resource_version_after=after.resource_version,
        fencing_token=fencing_token,
    )
    return PlaybookOutcome(
        applied=True,
        reason_code=None,
        before_revision=live.revision,
        after_revision=after.revision,
        evidence_ids=(f"MUT-{fencing_token}", receipt.receipt_id),
        rollback_receipt=receipt,
    )


# ---------------------------------------------------------------------------
# S03 : canary progressif (D-031)
# ---------------------------------------------------------------------------


def _judge(sample: MetricsSample, slo: SloTargets) -> tuple[CanaryDecision | None, list[HealthDeviation]]:
    """Garde-fous d'abord (ABORTED), puis volume (PAUSED) ; ``None`` = palier sain (égalité au seuil = sain)."""
    guard = []
    if sample.error_rate > slo.max_error_rate:
        guard.append(HealthDeviation.ERROR_RATE)
    if sample.p95_ms > slo.max_p95_ms:
        guard.append(HealthDeviation.P95)
    if guard:
        return CanaryDecision.ABORTED, guard
    if sample.samples < health.MIN_SAMPLES or sample.requests < health.MIN_REQUESTS:
        return CanaryDecision.PAUSED, [HealthDeviation.LOW_SAMPLES]
    return None, []


def canary_rollout(
    action: CanaryRolloutAction,
    live: TargetState,
    infra: InfraAdapter,
    fencing_token: int,
    *,
    ctx: PlaybookContext | None = None,
) -> PlaybookOutcome:
    """Canary pré-approuvé, palier par palier : écrire, attendre, lire **une** fenêtre, juger.

    Le playbook ne compense jamais : sur ABORTED il rend la main à l'exécuteur (D-009).
    """
    if ctx is None or ctx.metrics is None:
        return PlaybookOutcome(
            applied=False, reason_code=ReasonCode.DENIED, before_revision=live.revision, after_revision=None,
            evidence_ids=("CANARY-NO-METRICS",),
        )
    slo = action.slo_targets
    if slo is None:
        return PlaybookOutcome(
            applied=False, reason_code=ReasonCode.DENIED, before_revision=live.revision, after_revision=None,
            evidence_ids=("CANARY-NO-SLO",),
        )
    evidence: list[str] = []
    last_applied = 0
    steps: list[CanaryStepResult] = []
    current = live
    applied = 0
    decision = CanaryDecision.PROMOTED
    stop_reason: ReasonCode | None = None
    stopped = False
    for index, step in enumerate(action.canary_plan.steps, start=1):
        pct, monitor = step.percent, step.monitor_sec
        if index > 1 and ctx.stop_requested():
            # Point sûr B05 : aucun palier suivant ; le trafic reste au palier courant (pas de canary_abort).
            stopped = True
            decision = CanaryDecision.PAUSED
            break
        blocked = None
        if index > 1 and not ctx.lock_alive():
            blocked = HealthDeviation.LOCK_LOST
        elif ctx.clock.now() + timedelta(seconds=monitor) > ctx.deadline:
            blocked = HealthDeviation.DEADLINE
        if blocked is not None:
            steps.append(CanaryStepResult(percent=pct, monitor_sec=monitor, sample=None, healthy=False, deviations=(blocked,)))
            decision = CanaryDecision.PAUSED
            break
        expected_rv = action.expected_resource_version if index == 1 else current.resource_version
        try:
            current = _write(
                ctx,
                "set_traffic",
                lambda pct=pct, rv=expected_rv: infra.set_traffic(
                    action.target, pct, image_digest=action.image_digest, fencing_token=fencing_token,
                    expected_resource_version=rv,
                ),
            )
        except (RetryExhaustedError, RetryAbortedError, AccessDeniedError) as exc:
            if index == 1:
                raise  # rien appliqué : l'exécuteur escalade avec la raison
            # Paliers déjà appliqués : arrêt sans nouvelle écriture, raison conservée (revue humaine).
            _log.warning("écriture du palier %d %% arrêtée (%s), canary en pause", pct, type(exc).__name__)
            if isinstance(exc, RetryAbortedError):
                stop_reason = exc.reason
            elif isinstance(exc, RetryExhaustedError):
                stop_reason = ReasonCode.RETRY_EXHAUSTED
            else:
                stop_reason = ReasonCode.DENIED
                evidence.append("INFRA-ACCESS-DENIED")
            evidence.append(f"CANARY-WRITE-STOPPED-{pct}")
            decision = CanaryDecision.PAUSED
            break
        except InfraPermanentError:
            if index == 1:
                raise  # rien appliqué : l'exécuteur escalade (comportement des erreurs permanentes)
            _log.warning("écriture du palier %d %% refusée, canary en pause", pct, exc_info=True)
            evidence.append(f"CANARY-WRITE-FAILED-{pct}")
            decision = CanaryDecision.PAUSED
            break
        applied += 1
        last_applied = pct
        evidence += [f"MUT-{fencing_token}-{pct}", f"CANARY-{pct}"]
        ctx.clock.sleep(monitor)
        try:
            raw = ctx.metrics.window(action.target, monitor)
            sample = MetricsSample.model_validate(raw.model_dump())
        except Exception:  # noqa: BLE001 - observation impossible : pause, jamais de promotion
            _log.warning("fenêtre du palier %d %% illisible, canary en pause", pct, exc_info=True)
            steps.append(CanaryStepResult(
                percent=pct, monitor_sec=monitor, sample=None, healthy=False, deviations=(HealthDeviation.METRICS_ERROR,)
            ))
            decision = CanaryDecision.PAUSED
            break
        verdict, deviations = _judge(sample, slo)
        steps.append(CanaryStepResult(
            percent=pct, monitor_sec=monitor, sample=sample, healthy=verdict is None, deviations=tuple(deviations)
        ))
        if verdict is not None:
            decision = verdict
            break
        if ctx.advisor is not None and index < len(action.canary_plan.steps):
            # D-039 : palier jugé sain par les garde-fous ; le LLM ne peut que rendre la décision plus prudente.
            advice = _consult_advisor(ctx.advisor, lambda pct=pct, monitor=monitor, sample=sample, index=index: (
                CanaryContext(
                    step_percent=pct, next_percent=action.canary_plan.steps[index].percent, monitor_sec=monitor,
                    samples=sample.samples, requests=sample.requests, error_rate=sample.error_rate,
                    p95_ms=sample.p95_ms, max_error_rate=slo.max_error_rate, max_p95_ms=float(slo.max_p95_ms),
                )
            ))
            if advice is None:
                evidence.append("LLM-UNAVAILABLE")
            elif advice.decision == "PAUSE":
                evidence.append("LLM-PAUSE")
                decision = CanaryDecision.PAUSED
                break
    evidence.append(f"CANARY-{decision.value}")
    outcome = CanaryOutcome(
        decision=decision,
        steps=tuple(steps),
        applied_steps=applied,
        last_percent=last_applied,
        evidence_ids=tuple(evidence),
    )
    return PlaybookOutcome(
        applied=applied > 0,
        reason_code=stop_reason,
        stopped=stopped,
        before_revision=live.revision,
        after_revision=current.revision,
        evidence_ids=tuple(evidence),
        canary=outcome,
    )


def deploy_image(
    action: DeployImageAction,
    live: TargetState,
    infra: InfraAdapter,
    fencing_token: int,
    *,
    ctx: PlaybookContext | None = None,
) -> PlaybookOutcome:
    """S08 : déploie l'image **épinglée par digest** (jamais de tag), avec UID et resourceVersion attendus."""
    after = _write(ctx, "deploy_image", lambda: infra.deploy_image(
        action.target, action.image_digest, fencing_token=fencing_token,
        expected_resource_version=action.expected_resource_version, expected_uid=action.expected_uid,
    ))
    reports = ctx.retrier.reports if ctx is not None and ctx.retrier is not None else ()
    last = reports[-1] if reports else None
    receipt = DeploymentReceipt(
        receipt_id=f"DP-{action.action_id}-{fencing_token}",
        action_id=action.action_id,
        target=action.target,
        before_revision=live.revision,
        after_revision=after.revision,
        before_digest=live.image_digest,
        after_digest=after.image_digest,
        expected_digest=action.image_digest,
        uid=after.uid,
        ready_replicas=after.ready_replicas,
        desired_replicas=after.desired_replicas,
        resource_version_after=after.resource_version,
        fencing_token=fencing_token,
        attempts=len(last.attempts) if last else 1,
        duration_s=last.elapsed_s if last else 0.0,
    )
    return PlaybookOutcome(
        applied=True,
        reason_code=None,
        before_revision=live.revision,
        after_revision=after.revision,
        evidence_ids=(f"MUT-{fencing_token}", receipt.receipt_id),
        deployment_receipt=receipt,
    )


_NOT_ID = re.compile(r"[^A-Za-z0-9._:-]")
CI_POLL_S = 30
"""B01 : intervalle de suivi d'un run CI relancé (``Clock.sleep``)."""


def planned_changes(action: object, live: TargetState) -> dict[str, str | int | None]:
    """B02 : changements que l'action demanderait (fonction pure) ; ``resource_version`` = précondition du dry-run."""
    changes: dict[str, str | int | None] = {}
    if isinstance(action, RollbackDeploymentAction):
        changes = {"revision": action.rollback_revision, "image_digest": action.rollback_digest}
    elif isinstance(action, DeployImageAction):
        changes = {"revision": action.target.revision, "image_digest": action.image_digest}
    elif isinstance(action, CanaryRolloutAction):
        changes = {"canary_percent": action.canary_plan.steps[0].percent, "canary_digest": action.image_digest}
    elif isinstance(action, RestoreConfigAction):
        changes = {"config_digest": action.config_digest, "restart_generation": (live.restart_generation or 0) + 1}
    expected_rv = getattr(action, "expected_resource_version", None)
    if expected_rv is not None:
        changes["resource_version"] = expected_rv
    return changes


def verify_snapshot(action: RestoreConfigAction, infra: InfraAdapter) -> None:
    """B04 : le SHA-256 du snapshot doit égaler ``config_digest`` ; le contenu n'est jamais journalisé ni renvoyé."""
    if action.snapshot_ref is None:
        return
    try:
        content = infra.read_snapshot(action.snapshot_ref)
    except TargetNotFoundError:
        raise SnapshotIntegrityError("SNAPSHOT_NOT_FOUND") from None
    except Exception as exc:  # noqa: BLE001 - lecture impossible : refus propre, message d'origine non propagé
        _log.warning("lecture du snapshot impossible (%s)", type(exc).__name__)
        raise SnapshotIntegrityError("SNAPSHOT_READ_ERROR") from None
    if "sha256:" + hashlib.sha256(content).hexdigest() != action.config_digest:
        raise SnapshotIntegrityError("SNAPSHOT_CORRUPT")


def rerun_ci_job(
    action: RerunCiJobAction,
    live: TargetState,
    infra: InfraAdapter,
    fencing_token: int,
    *,
    ctx: PlaybookContext | None = None,
) -> PlaybookOutcome:
    """B01 : relance **un** run CI identifié, après contrôle du SHA, du workflow, de la ref et de l'état ; puis suivi.

    Aucun shell, aucune commande construite : uniquement le port CI typé. L'infrastructure n'est pas touchée.
    """
    del infra
    if ctx is None or ctx.ci is None:
        raise ValueError("rerun_ci_job exige un adaptateur CI")
    ci = ctx.ci

    def refused(reason: ReasonCode, evidence: str) -> PlaybookOutcome:
        return PlaybookOutcome(
            applied=False, reason_code=reason, before_revision=live.revision, after_revision=live.revision,
            evidence_ids=(evidence,),
        )

    run = ci.read_run(action.repo, action.run_id)
    if run is None:
        return refused(ReasonCode.NO_TARGET, "CI-RUN-NOT-FOUND")
    if (run.sha, run.workflow, run.ref) != (action.approved_sha, action.workflow, action.ref):
        return refused(ReasonCode.DENIED, "CI-RUN-MISMATCH")
    if run.deploys_to_prod:
        # Source de vérité = le service CI : un déploiement prod n'est jamais relancé, quel que soit le drapeau approuvé.
        return refused(ReasonCode.DENIED, "CI-PROD-DEPLOY")
    if run.status is not CiRunStatus.COMPLETED:
        return refused(ReasonCode.ALREADY_RUNNING, "CI-ALREADY-RUNNING")
    started = _write(ctx, "ci_rerun", lambda: ci.rerun(action.repo, action.run_id, fencing_token=fencing_token))
    evidence = [f"CI-RERUN-{action.run_id}-{started.attempt}"]
    current: CiRun | None = None
    while True:
        current = ci.read_run(action.repo, action.run_id)
        if current is None:
            evidence.append("CI-RUN-LOST")
            break
        # Une lecture de la tentative précédente (périmée) ne termine jamais le suivi.
        if current.status is CiRunStatus.COMPLETED and current.attempt >= started.attempt:
            break
        if ctx.stop_requested():
            # Point sûr B05 : le run relancé continue côté CI ; A5 cesse de le suivre (état partiel signalé).
            return PlaybookOutcome(
                applied=True, reason_code=None, before_revision=live.revision, after_revision=live.revision,
                evidence_ids=tuple(evidence), ci_run=current, stopped=True,
            )
        if ctx.clock.now() + timedelta(seconds=CI_POLL_S) > ctx.deadline:
            evidence.append("CI-POLL-TIMEOUT")
            current = None  # aucune lecture (éventuellement périmée) ne fonde le verdict : INCONCLUSIVE
            break
        ctx.clock.sleep(CI_POLL_S)
    return PlaybookOutcome(
        applied=True, reason_code=None, before_revision=live.revision, after_revision=live.revision,
        evidence_ids=tuple(evidence), ci_run=current,
    )


def _failure_cause(exc: BaseException) -> str:
    """Cause d'échec d'une étape de saga, au format ``IdStr`` (jamais le message de l'erreur)."""
    if isinstance(exc, RetryExhaustedError):
        return "RETRY_EXHAUSTED"
    if isinstance(exc, RetryAbortedError):
        return exc.reason.value
    if isinstance(exc, AccessDeniedError):
        return "ACCESS_DENIED"
    return _NOT_ID.sub("", type(exc).__name__).lstrip("._:-")[:64] or "Exception"


def restore_config(
    action: RestoreConfigAction,
    live: TargetState,
    infra: InfraAdapter,
    fencing_token: int,
    *,
    ctx: PlaybookContext | None = None,
) -> PlaybookOutcome:
    """S09 : saga en 2 étapes (V2) — ``apply_config`` puis ``restart_rollout``, chacune journalisée avant sa mutation.

    Échec certain d'une étape alors qu'une étape est déjà faite → issue ``saga.failed_step`` (aucune mutation
    suivante ; l'exécuteur compense ou escalade) ; rien de fait → l'erreur remonte (escalade). Effet incertain →
    étape ``UNCERTAIN`` puis erreur relancée (``UNKNOWN``, jamais de retry aveugle).
    """
    if ctx is None or ctx.journal is None:
        raise ValueError("restore_config exige un journal d'étapes (checkpoints S09)")
    journal = ctx.journal
    if type(ctx.resume_from) is not int or ctx.resume_from not in (1, 2):
        raise ValueError("resume_from doit valoir 1 ou 2")
    if ctx.resume_from == 2 and not any(r.step_no == 1 and r.status is SagaStepStatus.DONE for r in journal.records()):
        raise ValueError("reprise à l'étape 2 sans étape 1 DONE au journal : refusée")
    if action.snapshot_ref is not None and ctx.resume_from == 1:
        verify_snapshot(action, infra)  # B04 : avant tout journal et toute écriture
    evidence: list[str] = []
    current = live
    step = ctx.resume_from
    try:
        if step == 1:
            journal.start(1, "apply_config", rv_before=current.resource_version, generation_before=current.restart_generation)
            current = _write(ctx, "apply_config", lambda: infra.apply_config(
                action.target, action.config_digest, fencing_token=fencing_token,
                expected_resource_version=action.expected_resource_version,
                expected_config_digest=action.expected_config_digest,
            ))
            journal.finish(1, SagaStepStatus.DONE, rv_after=current.resource_version)
            evidence.append(f"MUT-{fencing_token}-1")
            step = 2
        if evidence and ctx.stop_requested():
            # Point sûr B05 : étape 1 faite, étape 2 jamais commencée ; aucune compensation automatique.
            return PlaybookOutcome(
                applied=True,
                reason_code=None,
                before_revision=live.revision,
                after_revision=current.revision,
                evidence_ids=tuple(evidence),
                saga=SagaOutcome(steps=journal.records(), failed_step=None, failure_cause=None),
                stopped=True,
            )
        rv = current.resource_version
        journal.start(2, "restart_rollout", rv_before=rv, generation_before=current.restart_generation)
        current = _write(ctx, "restart_rollout", lambda: infra.restart_rollout(
            action.target, fencing_token=fencing_token, expected_resource_version=rv,
            expected_config_digest=action.config_digest,
        ))
        journal.finish(2, SagaStepStatus.DONE, rv_after=current.resource_version)
        evidence.append(f"MUT-{fencing_token}-2")
    except InfraPermanentError as exc:
        try:
            journal.finish(step, SagaStepStatus.FAILED)
        except Exception:  # noqa: BLE001 - meilleur effort : ne jamais masquer l'erreur d'origine
            _log.exception("impossible de marquer l'étape %d FAILED", step)
        if not any(r.status is SagaStepStatus.DONE for r in journal.records()):
            raise  # rien d'appliqué : chemin d'escalade existant (raison et preuves conservées)
        cause = _failure_cause(exc)
        _log.warning("étape %d de la saga en échec (%s), arrêt sans nouvelle mutation", step, cause)
        evidence += [f"SAGA-STEP-{step}-FAILED", f"SAGA-STEP-{step}-{cause}"]
        return PlaybookOutcome(
            applied=True,
            reason_code=None,
            before_revision=live.revision,
            after_revision=live.revision,
            evidence_ids=tuple(evidence),
            saga=SagaOutcome(steps=journal.records(), failed_step=step, failure_cause=cause),
        )
    except BaseException:
        try:
            journal.finish(step, SagaStepStatus.UNCERTAIN)
        except Exception:  # noqa: BLE001 - meilleur effort : l'erreur d'origine est relancée
            _log.exception("impossible de marquer l'étape %d UNCERTAIN", step)
        raise
    evidence.append("SAGA-DONE")
    return PlaybookOutcome(
        applied=True,
        reason_code=None,
        before_revision=live.revision,
        after_revision=current.revision,
        evidence_ids=tuple(evidence),
        saga=SagaOutcome(steps=journal.records(), failed_step=None, failure_cause=None),
    )


def config_revert(
    action: RestoreConfigAction,
    live: TargetState,
    current: TargetState,
    infra: InfraAdapter,
    fencing_token: int,
    *,
    ctx: PlaybookContext | None = None,
) -> PlaybookOutcome:
    """Compensation de l'étape 1 : remet la config attendue, à partir de la RV journalisée après l'étape 1."""
    del current  # la précondition vient du journal, pas d'une relecture (P1 architecte)
    if ctx is None or ctx.journal is None:
        raise ValueError("config_revert exige le journal d'étapes")
    j1 = next((r for r in ctx.journal.records() if r.step_no == 1 and r.status is SagaStepStatus.DONE), None)
    if j1 is None or j1.rv_after is None:
        return PlaybookOutcome(
            applied=False, reason_code=None, before_revision=live.revision, after_revision=live.revision,
            evidence_ids=("COMP-NOTHING-TO-UNDO",),
        )
    rv_after = j1.rv_after
    after = _write(ctx, "apply_config", lambda: infra.apply_config(
        action.target, action.expected_config_digest, fencing_token=fencing_token,
        expected_resource_version=rv_after, expected_config_digest=action.config_digest,
    ))
    return PlaybookOutcome(
        applied=True, reason_code=None, before_revision=live.revision, after_revision=after.revision,
        evidence_ids=(f"MUT-{fencing_token}-REVERT",),
    )


@dataclass(frozen=True)
class CompensationSpec:
    """Compensation préautorisable : jamais exécutable comme action principale (D-009, D-031)."""

    action_type: ActionType
    allowed_params: frozenset[str]
    run: Callable[..., PlaybookOutcome]


def canary_abort(
    action: CanaryRolloutAction,
    before: TargetState,
    current: TargetState,
    infra: InfraAdapter,
    fencing_token: int,
    *,
    ctx: PlaybookContext | None = None,
) -> PlaybookOutcome:
    """Défait un canary en **une** mutation : retrait du trafic, ou retour au stable épinglé s'il a été promu."""
    if current.canary_percent is not None:
        after = _write(ctx, "set_traffic", lambda: infra.set_traffic(
            action.target, 0, image_digest=action.image_digest, fencing_token=fencing_token,
            expected_resource_version=current.resource_version,
        ))
    elif current.revision == action.target.revision and before.image_digest is not None:
        after = _write(ctx, "restore_revision", lambda: infra.restore_revision(
            action.target, action.expected_current_revision, fencing_token=fencing_token,
            expected_resource_version=current.resource_version, expected_digest=before.image_digest,
        ))
    else:
        return PlaybookOutcome(
            applied=False, reason_code=None, before_revision=current.revision, after_revision=current.revision
        )
    return PlaybookOutcome(
        applied=True, reason_code=None, before_revision=current.revision, after_revision=after.revision
    )


REGISTRY: Mapping[str, PlaybookSpec] = MappingProxyType(
    {
        "rollback_deployment": PlaybookSpec(
            action_type=ActionType.ROLLBACK_DEPLOYMENT,
            allowed_params=frozenset(),
            run=rollback_deployment,
        ),
        "canary_rollout": PlaybookSpec(
            action_type=ActionType.CANARY_ROLLOUT,
            allowed_params=frozenset(),
            run=canary_rollout,
        ),
        "deploy_image": PlaybookSpec(
            action_type=ActionType.DEPLOY_IMAGE,
            allowed_params=frozenset(),
            run=deploy_image,
        ),
        "restore_config": PlaybookSpec(
            action_type=ActionType.RESTORE_CONFIG,
            allowed_params=frozenset(),
            run=restore_config,
        ),
        "rerun_ci_job": PlaybookSpec(
            action_type=ActionType.RERUN_CI_JOB,
            allowed_params=frozenset(),
            run=rerun_ci_job,
        ),
    }
)

COMPENSATIONS: Mapping[str, CompensationSpec] = MappingProxyType(
    {
        "canary_abort": CompensationSpec(
            action_type=ActionType.CANARY_ROLLOUT,
            allowed_params=frozenset(),
            run=canary_abort,
        ),
        "config_revert": CompensationSpec(
            action_type=ActionType.RESTORE_CONFIG,
            allowed_params=frozenset(),
            run=config_revert,
        ),
    }
)


def get(playbook_id: str) -> PlaybookSpec:
    """Renvoie la spécification d'un playbook de l'allowlist, sinon lève."""
    try:
        return REGISTRY[playbook_id]
    except KeyError:
        raise PlaybookNotAllowedError("playbook hors allowlist") from None


def is_allowed(playbook_id: str, action_type: str, params: Mapping[str, object] | None = None) -> bool:
    """Vrai si le playbook existe, correspond au type d'action et n'a que des paramètres prévus."""
    spec = REGISTRY.get(playbook_id)
    if spec is None or spec.action_type != action_type:
        return False
    return set(params or {}) <= spec.allowed_params
