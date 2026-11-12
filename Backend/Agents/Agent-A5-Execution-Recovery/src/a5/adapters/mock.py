"""``MockInfrastructureAdapter`` : infrastructure simulée, sans aucun cloud (D-010).

Outil de preuve central : ``mutations`` compte les écritures **effectivement
appliquées**, ce qui permet d'asserter « zéro mutation » sur chaque refus.
Pannes injectables : ``fail_before`` (rien appliqué) et ``fail_after``
(appliqué puis exception : crash ou timeout incertain).
"""

from __future__ import annotations

import threading
from collections.abc import Collection, Mapping
from dataclasses import dataclass

from a5.adapters.base import (
    DryRunUnsupportedError,
    ImageNotFoundError,
    PreconditionFailedError,
    StaleFencingTokenError,
    TargetNotFoundError,
)
from a5.schemas import DiffEntry, DryRunResult, Target, TargetState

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
    percent: int | None = None


def _key(t: Target | TargetState) -> str:
    return f"{t.env}/{t.namespace}/{t.deployment}"


def _render(value: object) -> str | None:
    """Valeur de diff : chaîne, ``None`` conservé."""
    return None if value is None else str(value)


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
        image_registry: Collection[str] | None = None,
        fail_on: Mapping[int, Exception] | None = None,
        fail_after_on: Mapping[int, Exception] | None = None,
        dry_run_supported: bool = True,
        dry_run_extra_targets: tuple[str, ...] = (),
        snapshots: Mapping[str, bytes] | None = None,
    ) -> None:
        self._dry_run_supported = dry_run_supported
        self._dry_run_extra_targets = tuple(dry_run_extra_targets)
        self._snapshots = dict(snapshots or {})
        self._image_registry = None if image_registry is None else frozenset(image_registry)
        self._fail_on = dict(fail_on or {})
        self._fail_after_on = dict(fail_after_on or {})
        self._mutating_calls = 0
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
    def _enter_mutation(self, method: str) -> int:
        """Journalise l'appel, applique ``fail_before`` puis ``fail_on[k]`` (avant toute écriture)."""
        self._calls.append(method)
        if self._fail_before is not None:
            raise self._fail_before
        self._mutating_calls += 1
        k = self._mutating_calls
        if k in self._fail_on:
            raise self._fail_on[k]
        return k

    def _commit(self, state: TargetState, record: MutationRecord, k: int) -> TargetState:
        """Enregistre l'état et la mutation, puis applique ``fail_after`` / ``fail_after_on[k]``."""
        self._state = state
        self._log.append(record)
        if self._fail_after is not None:
            raise self._fail_after
        if k in self._fail_after_on:
            raise self._fail_after_on[k]
        return state

    def _with_override(self, state: TargetState) -> TargetState:
        if not self._rollout_override:
            return state
        return TargetState.model_validate({**state.model_dump(), **self._rollout_override})

    def _check_fencing(self, key: str, fencing_token: int) -> None:
        if fencing_token < self._highest_token.get(key, 0):
            raise StaleFencingTokenError("jeton de fencing périmé : écriture refusée")
        self._highest_token[key] = fencing_token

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
            k = self._enter_mutation("restore_revision")
            self._check_target(target)
            key = _key(target)
            self._check_fencing(key, fencing_token)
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
                    "canary_percent": None,
                    "canary_digest": None,
                    "canary_revision": None,
                }
            )
            # Injection « readiness trompeuse » (EV-021) : état réellement produit par le rollout.
            return self._commit(
                self._with_override(rolled), MutationRecord("restore_revision", key, revision, fencing_token), k
            )

    def deploy_image(
        self,
        target: Target,
        image_digest: str,
        *,
        fencing_token: int,
        expected_resource_version: str | None,
        expected_uid: str,
    ) -> TargetState:
        """Déploie l'image épinglée par digest sur ``target.revision`` (S08) ; une mutation."""
        with self._lock:
            k = self._enter_mutation("deploy_image")
            self._check_target(target)
            key = _key(target)
            self._check_fencing(key, fencing_token)
            current = self._state
            if current.uid != expected_uid:
                raise PreconditionFailedError("UID de la ressource changé : écriture refusée")
            if expected_resource_version is not None and expected_resource_version != current.resource_version:
                raise PreconditionFailedError("resourceVersion modifiée : écriture refusée")
            if self._image_registry is not None and image_digest not in self._image_registry:
                raise ImageNotFoundError("digest d'image inconnu du registre")
            rev = target.revision
            known = current.revision_digests.get(rev)
            if (known is not None and known != image_digest) or (known is None and rev in current.available_revisions):
                raise PreconditionFailedError("révision déjà associée à un autre contenu (ou contenu inconnu)")
            revisions = current.available_revisions
            if rev not in revisions:
                revisions = (*revisions, rev)
            new = self._with_override(
                current.model_copy(
                    update={
                        "revision": rev,
                        "image_digest": image_digest,
                        "revision_digests": {**current.revision_digests, rev: image_digest},
                        "available_revisions": revisions,
                        "resource_version": _bump(current.resource_version),
                        "ready_replicas": current.desired_replicas,
                        "canary_percent": None,
                        "canary_digest": None,
                        "canary_revision": None,
                    }
                )
            )
            return self._commit(new, MutationRecord("deploy_image", key, rev, fencing_token), k)

    def _check_config_preconditions(
        self, current: TargetState, expected_resource_version: str | None, expected_config_digest: str
    ) -> None:
        if expected_resource_version is not None and expected_resource_version != current.resource_version:
            raise PreconditionFailedError("resourceVersion modifiée : écriture refusée")
        if current.config_digest != expected_config_digest:
            raise PreconditionFailedError("configuration live inattendue : écriture refusée")

    def apply_config(
        self,
        target: Target,
        config_digest: str,
        *,
        fencing_token: int,
        expected_resource_version: str | None,
        expected_config_digest: str,
    ) -> TargetState:
        """S09 étape 1 (et compensation) : remplace la configuration ; une mutation."""
        with self._lock:
            k = self._enter_mutation("apply_config")
            self._check_target(target)
            key = _key(target)
            self._check_fencing(key, fencing_token)
            current = self._state
            self._check_config_preconditions(current, expected_resource_version, expected_config_digest)
            new = current.model_copy(
                update={"config_digest": config_digest, "resource_version": _bump(current.resource_version)}
            )
            return self._commit(new, MutationRecord("apply_config", key, target.revision, fencing_token), k)

    def restart_rollout(
        self,
        target: Target,
        *,
        fencing_token: int,
        expected_resource_version: str | None,
        expected_config_digest: str,
    ) -> TargetState:
        """S09 étape 2 : redémarre les pods (la config attendue doit être en place) ; une mutation."""
        with self._lock:
            k = self._enter_mutation("restart_rollout")
            self._check_target(target)
            key = _key(target)
            self._check_fencing(key, fencing_token)
            current = self._state
            self._check_config_preconditions(current, expected_resource_version, expected_config_digest)
            restarted = current.model_copy(
                update={
                    "restart_generation": (current.restart_generation or 0) + 1,
                    "resource_version": _bump(current.resource_version),
                    "ready_replicas": current.desired_replicas,
                }
            )
            return self._commit(
                self._with_override(restarted), MutationRecord("restart_rollout", key, target.revision, fencing_token), k
            )

    def server_dry_run(self, target: Target, changes: Mapping[str, str | int | None]) -> DryRunResult:
        """B02 : ce que l'écriture changerait, **sans rien muter** (aucun compteur de mutation, état intact)."""
        with self._lock:
            self._calls.append("server_dry_run")
            if not self._dry_run_supported:
                raise DryRunUnsupportedError("dry-run non supporté par l'API (simulé)")
            self._check_target(target)
            current = self._state
            expected_rv = changes.get("resource_version")
            if expected_rv is not None and expected_rv != current.resource_version:
                raise PreconditionFailedError("resourceVersion modifiée : dry-run refusé")
            diff = tuple(
                DiffEntry(field=field, before=_render(getattr(current, field, None)), after=_render(value))
                for field, value in changes.items()
                if field != "resource_version"
            )
            return DryRunResult(changed_targets=(_key(target), *self._dry_run_extra_targets), diff=diff)

    def read_snapshot(self, snapshot_ref: str) -> bytes:
        """B04 : lecture seule d'un snapshot ; référence inconnue → ``TargetNotFoundError``."""
        with self._lock:
            try:
                return self._snapshots[snapshot_ref]
            except KeyError:
                raise TargetNotFoundError("snapshot introuvable (simulé)") from None

    def set_traffic(
        self,
        target: Target,
        percent: int,
        *,
        image_digest: str,
        fencing_token: int,
        expected_resource_version: str | None = None,
    ) -> TargetState:
        """Palier canary : 1..99 → canary ; 100 → promotion (nouvelle version stable) ; 0 → retrait."""
        with self._lock:
            k = self._enter_mutation("set_traffic")
            self._check_target(target)
            key = _key(target)
            self._check_fencing(key, fencing_token)
            current = self._state
            if expected_resource_version is not None and expected_resource_version != current.resource_version:
                raise PreconditionFailedError("resourceVersion modifiée : écriture refusée")
            if self._image_registry is not None and image_digest not in self._image_registry:
                raise PreconditionFailedError("digest d'image inconnu du registre")
            if current.canary_digest is not None and current.canary_digest != image_digest:
                raise PreconditionFailedError("un autre canary est déjà en cours")
            if not 0 <= percent <= 100:
                raise PreconditionFailedError("pourcentage de trafic hors bornes")
            common = {"resource_version": _bump(current.resource_version), "ready_replicas": current.desired_replicas}
            no_canary = {"canary_percent": None, "canary_digest": None, "canary_revision": None}
            if percent == 0:
                if current.canary_percent is None:
                    raise PreconditionFailedError("aucun canary en cours à retirer")
                new = current.model_copy(update={**common, **no_canary})
            elif percent == 100:
                rev = target.revision
                revisions = current.available_revisions
                if rev not in revisions:
                    revisions = (*revisions, rev)
                new = self._with_override(
                    current.model_copy(
                        update={
                            **common,
                            **no_canary,
                            "revision": rev,
                            "image_digest": image_digest,
                            "revision_digests": {**current.revision_digests, rev: image_digest},
                            "available_revisions": revisions,
                        }
                    )
                )
            else:
                new = current.model_copy(
                    update={
                        **common,
                        "canary_percent": percent,
                        "canary_digest": image_digest,
                        "canary_revision": target.revision,
                    }
                )
            return self._commit(new, MutationRecord("set_traffic", key, target.revision, fencing_token, percent), k)
