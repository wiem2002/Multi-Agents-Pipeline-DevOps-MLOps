"""Playbooks en **allowlist** (D-004) : fonctions Python typées, aucun shell.

Registre fermé et en lecture seule. Un ``playbook_id`` hors registre, un type
d'action qui ne correspond pas ou un paramètre non prévu → refus par la porte.
Aucune commande n'est construite à partir d'un texte.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from a5.adapters.base import InfraAdapter
from a5.schemas import (
    ActionType,
    ContractModel,
    IdStr,
    ReasonCode,
    RollbackDeploymentAction,
    TargetState,
)

__all__ = [
    "REGISTRY",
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
) -> PlaybookOutcome:
    """Rollback vers la révision **épinglée** (D-008) ; jamais « la précédente ».

    Révision absente du registre → ``NO_TARGET`` sans aucun appel d'écriture (EV-020).
    Les erreurs de l'adaptateur remontent telles quelles (classées par l'exécuteur).
    """
    if action.rollback_revision not in live.available_revisions:
        return PlaybookOutcome(
            applied=False, reason_code=ReasonCode.NO_TARGET, before_revision=live.revision, after_revision=None
        )
    after = infra.restore_revision(
        action.target,
        action.rollback_revision,
        fencing_token=fencing_token,
        expected_resource_version=action.expected_resource_version,
    )
    return PlaybookOutcome(
        applied=True,
        reason_code=None,
        before_revision=live.revision,
        after_revision=after.revision,
        evidence_ids=(f"MUT-{fencing_token}",),
    )


REGISTRY: Mapping[str, PlaybookSpec] = MappingProxyType(
    {
        "rollback_deployment": PlaybookSpec(
            action_type=ActionType.ROLLBACK_DEPLOYMENT,
            allowed_params=frozenset(),
            run=rollback_deployment,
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
