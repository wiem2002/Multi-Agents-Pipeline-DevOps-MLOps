"""``MockInfrastructureAdapter`` : infrastructure simulée, sans aucun cloud (D-010).

Outil de preuve central : ``mutations`` compte les écritures **effectivement
appliquées**, ce qui permet d'asserter « zéro mutation » sur chaque refus.
Pannes injectables : ``fail_before`` (rien appliqué) et ``fail_after``
(appliqué puis exception : crash ou timeout incertain).
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from dataclasses import dataclass

from a5.adapters.base import (
    PreconditionFailedError,
    StaleFencingTokenError,
    TargetNotFoundError,
)
from a5.schemas import Target, TargetState

_OVERRIDABLE = frozenset({"image_digest", "ready_replicas", "desired_replicas"})
"""Champs que ``rollout_override`` peut altérer (simulation de readiness trompeuse)."""

__all__ = ["MockInfrastructureAdapter", "MutationRecord"]


@dataclass(frozen=True)
class MutationRecord:
    """Trace d'une mutation appliquée."""

    method: str
    target_key: str
    revision: str
    fencing_token: int


def _key(t: Target | TargetState) -> str:
    return f"{t.env}/{t.namespace}/{t.deployment}"


def _bump(resource_version: str) -> str:
    """Incrémente une ``resourceVersion`` numérique, sinon ajoute un suffixe."""
    return str(int(resource_version) + 1) if resource_version.isdigit() else f"{resource_version}-1"


class MockInfrastructureAdapter:
    """Adaptateur en mémoire, thread-safe, avec compteur de mutations et fencing."""

    def __init__(
        self,
        initial: TargetState,
        *,
        fail_before: Exception | None = None,
        fail_after: Exception | None = None,
        rollout_override: Mapping[str, object] | None = None,
    ) -> None:
        self._state = initial
        self._fail_before = fail_before
        self._fail_after = fail_after
        override = dict(rollout_override or {})
        if not set(override) <= _OVERRIDABLE:
            raise ValueError(f"rollout_override : champs autorisés {sorted(_OVERRIDABLE)}")
        TargetState.model_validate({**initial.model_dump(), **override})  # types et invariants vérifiés
        self._rollout_override = override
        self._lock = threading.Lock()
        self._calls: list[str] = []
        self._log: list[MutationRecord] = []
        self._highest_token: dict[str, int] = {}

    # --- observation (preuves) ---
    @property
    def state(self) -> TargetState:
        return self._state

    @property
    def calls(self) -> tuple[str, ...]:
        return tuple(self._calls)

    @property
    def mutation_log(self) -> tuple[MutationRecord, ...]:
        return tuple(self._log)

    @property
    def mutations(self) -> int:
        return len(self._log)

    def set_live(self, state: TargetState) -> None:
        """Simule un changement externe de la cible (non compté comme mutation d'A5)."""
        with self._lock:
            self._state = state

    # --- port InfraAdapter ---
    def _check_target(self, target: Target) -> None:
        if _key(target) != _key(self._state):
            raise TargetNotFoundError("cible inconnue de l'adaptateur simulé")

    def read_target(self, target: Target) -> TargetState:
        with self._lock:
            self._calls.append("read_target")
            self._check_target(target)
            return self._state

    def restore_revision(
        self,
        target: Target,
        revision: str,
        *,
        fencing_token: int,
        expected_resource_version: str | None,
        expected_digest: str | None = None,
    ) -> TargetState:
        with self._lock:
            self._calls.append("restore_revision")
            if self._fail_before is not None:
                raise self._fail_before
            self._check_target(target)
            key = _key(target)
            if fencing_token < self._highest_token.get(key, 0):
                raise StaleFencingTokenError("jeton de fencing périmé : écriture refusée")
            self._highest_token[key] = fencing_token
            if expected_resource_version is not None and expected_resource_version != self._state.resource_version:
                raise PreconditionFailedError("resourceVersion modifiée : écriture refusée")
            if expected_digest is not None and self._state.revision_digests.get(revision) != expected_digest:
                raise PreconditionFailedError("digest de la révision modifié : écriture refusée")
            current = self._state
            rolled = current.model_copy(
                update={
                    "revision": revision,
                    "resource_version": _bump(current.resource_version),
                    "image_digest": current.revision_digests.get(revision),
                    "ready_replicas": current.desired_replicas,
                }
            )
            # Injection « readiness trompeuse » (EV-021) : état réellement produit par le rollout.
            self._state = (
                TargetState.model_validate({**rolled.model_dump(), **self._rollout_override})
                if self._rollout_override
                else rolled
            )
            self._log.append(MutationRecord("restore_revision", key, revision, fencing_token))
            if self._fail_after is not None:
                raise self._fail_after
            return self._state
