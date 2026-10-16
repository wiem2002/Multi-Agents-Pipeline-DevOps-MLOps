"""Port CI (B01) et son faux pour le MVP : relance d'un job, suivi du run (D-038).

Aucun réseau, aucun token : le faux service CI garde ses runs en mémoire. Une relance refusée
(droits insuffisants) lève ``AccessDeniedError`` (403), jamais retentée par le retrier S07.
"""

from __future__ import annotations

import threading
from collections.abc import Iterable, Mapping
from typing import Protocol, runtime_checkable

from a5.adapters.base import AccessDeniedError, TargetNotFoundError
from a5.schemas import CiRun, CiRunStatus

__all__ = ["CiAdapter", "MockCiAdapter"]


@runtime_checkable
class CiAdapter(Protocol):
    """Port CI : lecture d'un run et relance (une mutation, avec le jeton de fencing de l'opération)."""

    def read_run(self, repo: str, run_id: int) -> CiRun | None: ...

    def rerun(self, repo: str, run_id: int, *, fencing_token: int) -> CiRun: ...


class MockCiAdapter:
    """Faux service CI déterministe : ``reruns`` compte les relances, ``calls`` journalise les appels."""

    def __init__(
        self,
        runs: Mapping[tuple[str, int], CiRun],
        *,
        permission: bool = True,
        outcomes: Iterable[str] = ("success",),
        polls_to_complete: int = 1,
    ) -> None:
        if type(polls_to_complete) is not int or polls_to_complete < 1:
            raise ValueError("polls_to_complete doit être un entier ≥ 1")
        self._runs = dict(runs)
        self._permission = permission
        self._outcomes = tuple(outcomes) or ("success",)
        self._next_outcome = 0
        self._polls = polls_to_complete
        self._pending: dict[tuple[str, int], int] = {}
        self._calls: list[str] = []
        self._lock = threading.Lock()
        self.reruns = 0

    @property
    def calls(self) -> tuple[str, ...]:
        return tuple(self._calls)

    def _outcome(self) -> str:
        outcome = self._outcomes[min(self._next_outcome, len(self._outcomes) - 1)]
        self._next_outcome += 1
        return outcome

    def read_run(self, repo: str, run_id: int) -> CiRun | None:
        with self._lock:
            self._calls.append("read_run")
            key = (repo, run_id)
            run = self._runs.get(key)
            if run is None or key not in self._pending:
                return run
            reads = self._pending[key] + 1
            if reads >= self._polls:
                del self._pending[key]
                run = run.model_copy(update={"status": CiRunStatus.COMPLETED, "conclusion": self._outcome()})
            else:
                self._pending[key] = reads
                run = run.model_copy(update={"status": CiRunStatus.IN_PROGRESS})
            self._runs[key] = run
            return run

    def rerun(self, repo: str, run_id: int, *, fencing_token: int) -> CiRun:
        with self._lock:
            self._calls.append("rerun")
            if not self._permission:
                raise AccessDeniedError("relance refusée par le service CI (simulé)", status_code=403)
            key = (repo, run_id)
            run = self._runs.get(key)
            if run is None:
                raise TargetNotFoundError("run CI introuvable (simulé)")
            run = run.model_copy(update={"status": CiRunStatus.QUEUED, "conclusion": None, "attempt": run.attempt + 1})
            self._runs[key] = run
            self._pending[key] = 0
            self.reruns += 1
            return run
