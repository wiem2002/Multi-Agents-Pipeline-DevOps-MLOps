"""B03 — coupe-circuit par famille d'actions (D-037).

Une famille = ``action_type`` + cible. Après ``threshold`` échecs dans une fenêtre glissante de
``window_s`` secondes, la famille est suspendue (``OPEN``) : toute nouvelle tentative est refusée
**avant** le préflight et le verrou. Après ``cooldown_s``, **une seule** tentative d'essai est admise
(``HALF_OPEN``) : succès → ``CLOSED`` (fenêtre remise à zéro), échec → ``OPEN`` à nouveau.
Le coupe-circuit ne remplace pas la porte : Policy est consultée avant lui. Horloge injectable.
"""

from __future__ import annotations

from datetime import timedelta

from a5.clock import Clock
from a5.schemas import ApprovedAction, CircuitState, CircuitStatus, OperationStatus
from a5.store import SqliteStateStore, target_key

__all__ = ["CircuitBreaker", "MAX_TRIAL_S"]

MAX_TRIAL_S = 900 + 30
"""Durée maximale d'une exécution (``max_duration_s`` ≤ 900) + grâce du verrou : borne basse du bail d'un essai."""

_FAILURES = frozenset(
    {OperationStatus.FAILED, OperationStatus.ESCALATED, OperationStatus.HUMAN_REVIEW, OperationStatus.UNKNOWN}
)


class CircuitBreaker:
    """Coupe-circuit persistant (tables ``circuits`` / ``circuit_events`` du magasin SQLite)."""

    def __init__(
        self,
        store: SqliteStateStore,
        clock: Clock,
        *,
        threshold: int = 3,
        window_s: int = 600,
        cooldown_s: int = 600,
    ) -> None:
        for name, value in (("threshold", threshold), ("window_s", window_s), ("cooldown_s", cooldown_s)):
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} doit être un entier ≥ 1")
        self._store = store
        self._clock = clock
        self._threshold = threshold
        self._window = timedelta(seconds=window_s)
        self._cooldown = timedelta(seconds=cooldown_s)
        # Bail de l'essai HALF_OPEN : jamais plus court qu'une exécution, sinon deux essais pourraient coexister.
        self._trial_lease = timedelta(seconds=max(cooldown_s, MAX_TRIAL_S))

    @staticmethod
    def family_key(action: ApprovedAction) -> str:
        return f"{action.action_type}:{target_key(action.target)}"

    def state(self, family: str) -> CircuitState:
        """État courant (lecture seule)."""
        now = self._clock.now()
        row = self._store.circuit_row(family)
        status, opened_at, reset_at = (
            (CircuitStatus(row[0]), row[1], row[2]) if row is not None else (CircuitStatus.CLOSED, None, None)
        )
        failures = self._store.circuit_failures(family, now - self._window, reset_at)
        return CircuitState(
            family_key=family,
            state=status,
            failures=failures,
            opened_at=opened_at if status is not CircuitStatus.CLOSED else None,
            next_check_at=opened_at + self._cooldown if status is CircuitStatus.OPEN and opened_at else None,
        )

    def admit(self, family: str, operation_id: str) -> CircuitState | None:
        """``None`` = admis ; sinon l'état qui refuse (OPEN en refroidissement, ou essai HALF_OPEN déjà en cours)."""
        refused = self._store.circuit_admit(
            family, operation_id, self._clock.now(), self._cooldown, self._trial_lease
        )
        return self.state(family) if refused else None

    def record(self, family: str, operation_id: str, status: OperationStatus) -> None:
        """Compte l'issue d'une opération ayant atteint RUNNING ; les refus ne sont jamais comptés."""
        if status in _FAILURES:
            outcome = "FAILURE"
        elif status is OperationStatus.RECOVERED:
            outcome = "SUCCESS"
        else:
            # Issue non comptée (ex. essai arrêté, CANCELLED) : un essai HALF_OPEN ne reste jamais bloqué.
            self._store.circuit_release(family, operation_id)
            return
        now = self._clock.now()
        self._store.circuit_record(family, operation_id, outcome, now, self._threshold, now - self._window)

    def release(self, family: str, operation_id: str) -> None:
        """Essai HALF_OPEN refusé avant RUNNING : retour à OPEN (``opened_at`` inchangé, réessai immédiat)."""
        self._store.circuit_release(family, operation_id)
