"""Playbooks en **allowlist** (D-004) : fonctions Python typées, aucun shell.

Registre fermé et en lecture seule. Un ``playbook_id`` hors registre, un type
d'action qui ne correspond pas ou un paramètre non prévu → refus par la porte.
Aucune commande n'est construite à partir d'un texte.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import MappingProxyType

from a5 import health
from a5.adapters.base import AccessDeniedError, InfraAdapter, InfraPermanentError
from a5.clock import Clock
from a5.retry import Retrier, RetryAbortedError, RetryExhaustedError
from a5.schemas import (
    ActionType,
    CanaryDecision,
    CanaryOutcome,
    CanaryRolloutAction,
    CanaryStepResult,
    DeployImageAction,
    DeploymentReceipt,
    HealthDeviation,
    MetricsSample,
    ContractModel,
    IdStr,
    ReasonCode,
    RollbackDeploymentAction,
    RollbackReceipt,
    SloTargets,
    TargetState,
)

_log = logging.getLogger(__name__)

__all__ = [
    "COMPENSATIONS",
    "REGISTRY",
    "CompensationSpec",
    "PlaybookContext",
    "canary_abort",
    "canary_rollout",
    "deploy_image",
    "PlaybookNotAllowedError",
    "PlaybookOutcome",
    "PlaybookSpec",
    "get",
    "is_allowed",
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


@dataclass(frozen=True)
class PlaybookContext:
    """Contexte fourni par l'exécuteur : horloge, télémétrie, échéance et état du verrou."""

    clock: Clock
    metrics: health.MetricsSource | None
    deadline: datetime
    lock_alive: Callable[[], bool]
    retrier: Retrier | None = None


def _write(ctx: PlaybookContext | None, operation: str, fn: Callable[[], TargetState]) -> TargetState:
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
    for index, step in enumerate(action.canary_plan.steps, start=1):
        pct, monitor = step.percent, step.monitor_sec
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
    }
)

COMPENSATIONS: Mapping[str, CompensationSpec] = MappingProxyType(
    {
        "canary_abort": CompensationSpec(
            action_type=ActionType.CANARY_ROLLOUT,
            allowed_params=frozenset(),
            run=canary_abort,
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
