"""Porte d'autorisation S01 : ``ApprovedAction`` → ``ExecutionPermit`` ou ``Refusal``.

A5 n'approuve rien (D-003) : il vérifie. Ordre figé, le premier échec gagne :
playbook (allowlist) → expiration → Policy (toute exception = refus, D-002) →
scope → cible live → révision / UID (TOCTOU). La porte n'a aucun accès en
écriture : elle ne peut pas muter. Le contrôle en cause (``GateCheck``) est
porté par le résultat et le reçu (``evidence_ids`` = ``GATE-<contrôle>``).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Self

from pydantic import model_validator

from a5 import playbooks
from a5.clock import Clock
from a5.policy_client import PolicyDecision, PolicyService
from a5.schemas import (
    ApprovedAction,
    ContractModel,
    ExecutionPermit,
    OperationStatus,
    CanaryRolloutAction,
    DeployImageAction,
    ReasonCode,
    RerunCiJobAction,
    RestoreConfigAction,
    RollbackDeploymentAction,
    TargetState,
    payload_hash,
)

__all__ = ["GateCheck", "Refusal", "authorize", "recheck"]


class GateCheck(StrEnum):
    """Contrôle à l'origine d'un refus (détail technique, journalisé)."""

    PLAYBOOK_NOT_ALLOWED = "PLAYBOOK_NOT_ALLOWED"
    APPROVAL_EXPIRED = "APPROVAL_EXPIRED"
    POLICY_UNREACHABLE = "POLICY_UNREACHABLE"
    POLICY_REVOKED = "POLICY_REVOKED"
    POLICY_UNKNOWN_REF = "POLICY_UNKNOWN_REF"
    ENV_OUT_OF_SCOPE = "ENV_OUT_OF_SCOPE"
    NAMESPACE_OUT_OF_SCOPE = "NAMESPACE_OUT_OF_SCOPE"
    TARGET_MISMATCH = "TARGET_MISMATCH"
    REVISION_CHANGED = "REVISION_CHANGED"
    UID_CHANGED = "UID_CHANGED"
    PAYLOAD_CHANGED = "PAYLOAD_CHANGED"
    RESOURCE_VERSION_CHANGED = "RESOURCE_VERSION_CHANGED"
    LOCK_LOST = "LOCK_LOST"
    TARGET_NOT_FOUND = "TARGET_NOT_FOUND"
    DUPLICATE_IN_FLIGHT = "DUPLICATE_IN_FLIGHT"
    KEY_CONFLICT = "KEY_CONFLICT"
    MAX_TARGETS = "MAX_TARGETS"
    PINNED_DIGEST_MISMATCH = "PINNED_DIGEST_MISMATCH"
    CANARY_NO_SLO = "CANARY_NO_SLO"
    COMPENSATION_NOT_ALLOWED = "COMPENSATION_NOT_ALLOWED"
    CONFIG_CHANGED = "CONFIG_CHANGED"
    CIRCUIT_OPEN = "CIRCUIT_OPEN"
    PROD_DEPLOY_RERUN = "PROD_DEPLOY_RERUN"
    CI_UNAVAILABLE = "CI_UNAVAILABLE"


_REFUSAL_STATUSES = frozenset({OperationStatus.DENIED, OperationStatus.EXPIRED, OperationStatus.STALE_TARGET})


class Refusal(ContractModel):
    """Refus explicite : statut, motif et contrôle en cause. Jamais de permis."""

    status: OperationStatus
    reason_code: ReasonCode
    detail: GateCheck

    @model_validator(mode="after")
    def _check_status(self) -> Self:
        if self.status not in _REFUSAL_STATUSES:
            raise ValueError("un refus a le statut DENIED, EXPIRED ou STALE_TARGET")
        return self


def _denied(detail: GateCheck, reason: ReasonCode = ReasonCode.DENIED) -> Refusal:
    return Refusal(status=OperationStatus.DENIED, reason_code=reason, detail=detail)


def _expired() -> Refusal:
    return Refusal(status=OperationStatus.EXPIRED, reason_code=ReasonCode.EXPIRED, detail=GateCheck.APPROVAL_EXPIRED)


def _stale(detail: GateCheck) -> Refusal:
    return Refusal(status=OperationStatus.STALE_TARGET, reason_code=ReasonCode.STALE_TARGET, detail=detail)


def _check_resume_step(resume_step: int) -> None:
    """Seules les étapes de reprise 1 et 2 existent (saga S09) : toute autre valeur est une erreur d'appel."""
    if type(resume_step) is not int or resume_step not in (1, 2):
        raise ValueError("resume_step doit valoir 1 ou 2")


def _check_revision(action: ApprovedAction, live: TargetState, resume_step: int = 1) -> Refusal | None:
    if live.revision != action.expected_current_revision:
        return _stale(GateCheck.REVISION_CHANGED)
    if action.expected_uid is not None and live.uid != action.expected_uid:
        return _stale(GateCheck.UID_CHANGED)
    if isinstance(action, RestoreConfigAction):
        # Reprise à l'étape 2 (B08) : la config de l'étape 1 est déjà en place (D-036).
        expected = action.config_digest if resume_step == 2 else action.expected_config_digest
        if live.config_digest != expected:
            return _stale(GateCheck.CONFIG_CHANGED)
    if isinstance(action, CanaryRolloutAction | DeployImageAction):
        known = live.revision_digests.get(action.target.revision)
        if known is not None and known != action.image_digest:
            return _stale(GateCheck.PINNED_DIGEST_MISMATCH)  # révision déjà associée à un autre contenu
        if (
            isinstance(action, DeployImageAction)
            and known is None
            and action.target.revision in live.available_revisions
        ):
            return _stale(GateCheck.PINNED_DIGEST_MISMATCH)  # révision existante au contenu inconnu : fail closed
    if isinstance(action, RollbackDeploymentAction):
        revision = action.rollback_revision
        # Révision cible absente : laissée au playbook (NO_TARGET, EV-020) ; sinon le digest
        # live de la révision doit être celui approuvé (D-008, D-028).
        if revision in live.available_revisions and live.revision_digests.get(revision) != action.rollback_digest:
            return _stale(GateCheck.PINNED_DIGEST_MISMATCH)
    return None


def _check_canary(action: CanaryRolloutAction) -> Refusal | None:
    """Canary : SLO obligatoires (garde-fous) ; compensation = exactement 1 étape allowlistée (D-009, D-031)."""
    if action.slo_targets is None:
        return _denied(GateCheck.CANARY_NO_SLO)
    return _check_compensation(action)


def _check_compensation(action: ApprovedAction) -> Refusal | None:
    """Compensation = exactement 1 étape allowlistée pour ce type d'action, params autorisés (D-009, D-036)."""
    steps = action.compensation_steps
    if steps:
        spec = playbooks.COMPENSATIONS.get(steps[0].playbook_id) if len(steps) == 1 else None
        if spec is None or spec.action_type != action.action_type or not set(steps[0].params) <= spec.allowed_params:
            return _denied(GateCheck.COMPENSATION_NOT_ALLOWED)
    return None


def _check_policy(action: ApprovedAction, policy: PolicyService) -> Refusal | None:
    try:
        decision = policy.verify(action)
    except Exception:  # noqa: BLE001 - fail closed : toute panne de Policy est un refus (D-002)
        return _denied(GateCheck.POLICY_UNREACHABLE)
    if decision is PolicyDecision.VALID:
        return None
    if decision is PolicyDecision.REVOKED:
        return _denied(GateCheck.POLICY_REVOKED)
    return _denied(GateCheck.POLICY_UNKNOWN_REF)


def authorize(
    action: ApprovedAction, live: TargetState, policy: PolicyService, clock: Clock, *, resume_step: int = 1
) -> ExecutionPermit | Refusal:
    """Contrôle complet S01 ; renvoie un permis lié à **cette** action (hash du payload)."""
    _check_resume_step(resume_step)
    if not playbooks.is_allowed(action.playbook_id, action.action_type, action.params):
        return _denied(GateCheck.PLAYBOOK_NOT_ALLOWED)
    if isinstance(action, RerunCiJobAction) and action.is_prod_deploy:
        return _denied(GateCheck.PROD_DEPLOY_RERUN)  # B01 : jamais de relance auto d'un déploiement prod
    if isinstance(action, CanaryRolloutAction) and (refusal := _check_canary(action)) is not None:
        return refusal
    if isinstance(action, RestoreConfigAction) and (refusal := _check_compensation(action)) is not None:
        return refusal
    if clock.now() >= action.approval_expires_at:
        return _expired()
    if (refusal := _check_policy(action, policy)) is not None:
        return refusal
    if action.target.env not in action.scope.envs:
        return _denied(GateCheck.ENV_OUT_OF_SCOPE)
    if action.target.namespace not in action.scope.namespaces:
        return _denied(GateCheck.NAMESPACE_OUT_OF_SCOPE)
    t = action.target
    if (live.env, live.namespace, live.deployment) != (t.env, t.namespace, t.deployment):
        return _denied(GateCheck.TARGET_MISMATCH)
    if (refusal := _check_revision(action, live, resume_step)) is not None:
        return refusal
    return ExecutionPermit(
        action_id=action.action_id,
        incident_id=action.incident_id,
        idempotency_key=action.idempotency_key,
        target=action.target,
        approval_ref=action.approval_ref,
        approval_expires_at=action.approval_expires_at,
        payload_hash=payload_hash(action),
        checks_passed=("playbook", "expiry", "policy", "scope", "target", "revision"),
        issued_at=clock.now(),
    )


def recheck(
    permit: ExecutionPermit,
    action: ApprovedAction,
    live: TargetState,
    clock: Clock,
    policy: PolicyService | None = None,
    *,
    resume_step: int = 1,
) -> Refusal | None:
    """Revérification juste avant RUNNING (I3, B08) : expiration, payload, Policy, révision, UID.

    Avec ``policy``, l'autorisation est redemandée : une révocation survenue après
    la porte est vue avant toute mutation (fail closed).
    """
    _check_resume_step(resume_step)
    if clock.now() >= permit.approval_expires_at:
        return _expired()
    if payload_hash(action) != permit.payload_hash:
        return _denied(GateCheck.PAYLOAD_CHANGED)
    if policy is not None and (refusal := _check_policy(action, policy)) is not None:
        return refusal
    return _check_revision(action, live, resume_step)
