"""Préflight S06 : périmètre, précondition de version et verrou avec jeton de fencing.

Contrôlé **juste avant** l'écriture (D-014). Un résultat non ``READY`` ne prend
jamais le verrou ; un ``READY`` porte le jeton à transmettre à l'adaptateur.
"""

from __future__ import annotations

from a5.clock import Clock
from a5.schemas import ApprovedAction, PreflightResult, PreflightStatus, TargetState
from a5.store import SqliteStateStore, target_key

__all__ = ["LOCK_GRACE_S", "preflight"]

LOCK_GRACE_S = 30
"""Marge du verrou au-delà de ``max_duration_s`` : la vérification S05 peut consommer tout le budget (D-029)."""


def preflight(
    action: ApprovedAction, live: TargetState, store: SqliteStateStore, clock: Clock, owner: str
) -> PreflightResult:
    """Renvoie ``READY`` + jeton, ou ``DENIED`` / ``STALE`` / ``BUSY`` sans verrou pris."""
    # max_targets : le MVP n'agit que sur une cible et le schéma garantit scope.max_targets ≥ 1.
    expected_rv = action.expected_resource_version
    if expected_rv is not None and expected_rv != live.resource_version:
        return PreflightResult(
            status=PreflightStatus.STALE, target=action.target, checks=("max_targets", "resource_version")
        )
    token = store.acquire_lock(target_key(action.target), owner, action.max_duration_s + LOCK_GRACE_S, clock.now())
    if token is None:
        return PreflightResult(
            status=PreflightStatus.BUSY, target=action.target, checks=("max_targets", "resource_version")
        )
    return PreflightResult(
        status=PreflightStatus.READY,
        target=action.target,
        checks=("max_targets", "resource_version", "lock"),
        fencing_token=token,
    )
