"""Horloge injectable (D-013).

Aucune logique d'A5 ne lit l'heure système directement : elle reçoit un ``Clock``.
``FakeClock`` rend déterministes les tests d'expiration, de TTL et de backoff.
"""

from __future__ import annotations

import math
import time
from datetime import UTC, datetime, timedelta
from typing import Protocol, runtime_checkable

__all__ = ["Clock", "FakeClock", "SystemClock"]


@runtime_checkable
class Clock(Protocol):
    """Port d'horloge : instant courant UTC et attente."""

    def now(self) -> datetime: ...

    def sleep(self, seconds: float) -> None: ...


def _require_aware(dt: datetime) -> datetime:
    """Refuse un datetime naïf (sans fuseau) ; renvoie l'instant en UTC."""
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("datetime naïf refusé : un fuseau horaire est obligatoire")
    try:
        return dt.astimezone(UTC)
    except OverflowError as exc:
        raise ValueError("datetime hors plage représentable en UTC") from exc


def _shifted(now: datetime, seconds: float) -> datetime:
    """Calcule ``now + seconds`` en refusant toute durée invalide, sans muter d'état.

    Refuse booléen, négatif, infini, NaN et dépassement de la plage des datetimes.
    """
    if isinstance(seconds, bool) or not (math.isfinite(seconds) and seconds >= 0):
        raise ValueError("durée invalide : nombre fini et positif attendu")
    try:
        return now + timedelta(seconds=seconds)
    except OverflowError as exc:
        raise ValueError("durée invalide : dépasse la plage des datetimes") from exc


class SystemClock:
    """Horloge réelle (production / démos non déterministes)."""

    def now(self) -> datetime:
        return datetime.now(UTC)

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


class FakeClock:
    """Horloge de test : n'avance que sur ``sleep``/``advance``, ou par ``set`` explicite.

    ``sleeps`` enregistre chaque durée demandée (vérification du backoff S07).
    """

    def __init__(self, start: datetime) -> None:
        self._now = _require_aware(start)
        self.sleeps: list[float] = []

    def now(self) -> datetime:
        return self._now

    def sleep(self, seconds: float) -> None:
        self._now = _shifted(self._now, seconds)
        self.sleeps.append(seconds)

    def advance(self, delta: float | timedelta) -> None:
        """Avance l'horloge (jamais en arrière) sans enregistrer de sleep."""
        seconds = delta.total_seconds() if isinstance(delta, timedelta) else delta
        self._now = _shifted(self._now, seconds)

    def set(self, dt: datetime) -> None:
        """Place l'horloge à un instant donné, y compris en arrière (cas « horloge qui recule »)."""
        self._now = _require_aware(dt)
