"""S09 — saga ``RESTORE_CONFIG`` : journal des étapes et observation stricte pour la reprise B08 (D-036).

Deux étapes codées en dur (V2) : ``apply_config`` puis ``restart_rollout``. Chaque étape est
journalisée **avant** sa mutation (table ``steps``) ; la reprise ne se décide que si l'état live
correspond exactement à ce que le journal a enregistré (resourceVersion, génération, digest de
config). Tout le reste est ``DIVERGED`` : revue humaine, zéro mutation. Aucun LLM, aucun shell.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Protocol

from a5.clock import Clock
from a5.schemas import RestoreConfigAction, SagaStepRecord, SagaStepStatus, TargetState
from a5.store import SqliteStateStore

__all__ = ["SagaObservation", "StepJournal", "StoreStepJournal", "observe_restore_config"]

_S = SagaStepStatus
_PENDING = frozenset({_S.STARTED, _S.UNCERTAIN})


class StepJournal(Protocol):
    """Journal des étapes d'**une** opération (port fourni au playbook par l'exécuteur)."""

    def start(self, step_no: int, name: str, *, rv_before: str, generation_before: int | None) -> None: ...

    def finish(self, step_no: int, status: SagaStepStatus, *, rv_after: str | None = None) -> None: ...

    def records(self) -> tuple[SagaStepRecord, ...]: ...


class StoreStepJournal:
    """``StepJournal`` adossé au magasin SQLite (table ``steps``), horodaté par l'horloge injectée."""

    def __init__(self, store: SqliteStateStore, operation_id: str, clock: Clock) -> None:
        self._store = store
        self._op = operation_id
        self._clock = clock

    def start(self, step_no: int, name: str, *, rv_before: str, generation_before: int | None) -> None:
        self._store.step_start(
            self._op, step_no, name, rv_before=rv_before, generation_before=generation_before, now=self._clock.now()
        )

    def finish(self, step_no: int, status: SagaStepStatus, *, rv_after: str | None = None) -> None:
        self._store.step_finish(self._op, step_no, status, rv_after=rv_after, now=self._clock.now())

    def records(self) -> tuple[SagaStepRecord, ...]:
        return self._store.steps(self._op)


class SagaObservation(StrEnum):
    """Issue de l'observation B08 d'une saga ``RESTORE_CONFIG`` interrompue."""

    APPLIED = "APPLIED"
    NOT_APPLIED = "NOT_APPLIED"
    RESUME_STEP_2 = "RESUME_STEP_2"
    DIVERGED = "DIVERGED"


def observe_restore_config(
    action: RestoreConfigAction, live: TargetState, records: tuple[SagaStepRecord, ...]
) -> SagaObservation:
    """Observation stricte (spec 5d §7) : une reprise exige que le live corresponde **exactement** au journal."""
    steps = {r.step_no: r for r in records}
    j1, j2 = steps.get(1), steps.get(2)
    if j1 is not None and j1.status is _S.DONE and live.config_digest == action.config_digest:
        # Exactement un redémarrage depuis le checkpoint (génération inconnue = 0) : sinon un tiers a agi.
        restarted = (
            j2 is not None
            and j2.status in _PENDING | {_S.DONE}
            and (live.restart_generation or 0) == (j2.generation_before or 0) + 1
        )
        if restarted:
            return SagaObservation.APPLIED
        if j2 is None and live.resource_version == j1.rv_after:
            return SagaObservation.RESUME_STEP_2
        if (
            j2 is not None
            and j2.status in _PENDING
            and live.restart_generation == j2.generation_before
            and live.resource_version == j2.rv_before
        ):
            return SagaObservation.RESUME_STEP_2
        return SagaObservation.DIVERGED
    untouched = (
        j2 is None
        and (j1 is None or j1.status in _PENDING)
        and live.config_digest == action.expected_config_digest
        and live.resource_version == action.expected_resource_version
        and (j1 is None or live.restart_generation == j1.generation_before)
    )
    return SagaObservation.NOT_APPLIED if untouched else SagaObservation.DIVERGED
