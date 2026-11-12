"""S07 — retries bornés et backoff (D-006, D-033).

Seule une erreur **transitoire** (429/503 : certainement non appliquée) est retentée.
Une erreur à effet incertain (timeout, réponse perdue, exception inattendue) est
relancée immédiatement : jamais de retry aveugle, la réconciliation passe d'abord
(RECONCILE_FIRST). Bornes : nombre de tentatives, échéance, plafond de Retry-After.
Attentes via ``Clock.sleep`` ; jitter déterministe (source injectée).
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Protocol, Self, TypeVar

from pydantic import Field, StrictInt, model_validator

from a5.adapters.base import InfraPermanentError, InfraTransientError
from a5.clock import Clock
from a5.schemas import ContractModel, IdStr, ReasonCode, UtcDatetime

__all__ = [
    "BASE_DELAY_S",
    "MAX_ATTEMPTS",
    "MAX_DELAY_S",
    "MAX_RETRY_AFTER_S",
    "ErrorClass",
    "JitterSource",
    "Retrier",
    "RetryAbortedError",
    "RetryAttempt",
    "RetryExhaustedError",
    "RetryOutcome",
    "RetryPolicy",
    "RetryReport",
    "backoff_delay",
    "classify",
]

T = TypeVar("T")
_log = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
BASE_DELAY_S = 1.0
MAX_DELAY_S = 8.0
MAX_RETRY_AFTER_S = 60.0
MAX_ATTEMPTS_CAP = 50  # = borne de ``RetryReport.attempts``
_NOT_ID = re.compile(r"[^A-Za-z0-9._:-]")


class ErrorClass(StrEnum):
    """Classe d'erreur : seule TRANSIENT autorise une nouvelle tentative."""

    TRANSIENT = "TRANSIENT"
    PERMANENT = "PERMANENT"
    UNKNOWN = "UNKNOWN"


def classify(exc: BaseException) -> ErrorClass:
    """Transitoire (non appliqué, retentable) / permanente / inconnue (effet possible)."""
    if isinstance(exc, InfraTransientError):
        return ErrorClass.TRANSIENT
    if isinstance(exc, InfraPermanentError):
        return ErrorClass.PERMANENT
    return ErrorClass.UNKNOWN


class JitterSource(Protocol):
    """Source de hasard injectable (``random.Random(seed)`` convient)."""

    def random(self) -> float: ...


def _positive_finite(name: str, value: object) -> None:
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} doit être un nombre fini > 0")


@dataclass(frozen=True)
class RetryPolicy:
    """Bornes des retries (D-033)."""

    max_attempts: int = MAX_ATTEMPTS
    base_delay_s: float = BASE_DELAY_S
    max_delay_s: float = MAX_DELAY_S
    max_retry_after_s: float = MAX_RETRY_AFTER_S

    def __post_init__(self) -> None:
        if type(self.max_attempts) is not int or not 1 <= self.max_attempts <= MAX_ATTEMPTS_CAP:
            raise ValueError(f"max_attempts doit être un entier entre 1 et {MAX_ATTEMPTS_CAP}")
        for name in ("base_delay_s", "max_delay_s", "max_retry_after_s"):
            _positive_finite(name, getattr(self, name))


def backoff_delay(attempt: int, policy: RetryPolicy, rng: JitterSource, retry_after_s: float | None) -> float:
    """Backoff exponentiel plafonné, « demi-jitter », et jamais moins que le Retry-After demandé."""
    jitter = rng.random()
    if not (isinstance(jitter, int | float) and math.isfinite(jitter) and 0.0 <= jitter < 1.0):
        raise ValueError("la source de jitter doit renvoyer une valeur dans [0, 1)")
    cap = min(policy.max_delay_s, policy.base_delay_s * 2 ** (attempt - 1))
    delay = cap / 2 + jitter * cap / 2
    return max(delay, retry_after_s or 0.0)


def _status_code(exc: BaseException) -> int | None:
    """Code HTTP plausible (entier 100-599) ou ``None`` : jamais une valeur arbitraire dans le rapport."""
    code = getattr(exc, "status_code", None)
    return code if type(code) is int and 100 <= code <= 599 else None


def _error_type(exc: BaseException) -> str:
    """Nom de classe ramené au format ``IdStr`` (≤ 64) : la construction du rapport ne masque jamais l'erreur."""
    name = _NOT_ID.sub("", type(exc).__name__).lstrip("._:-")[:64]
    return name or "Exception"


def _valid_retry_after(value: object) -> bool:
    """Retry-After revalidé à l'usage (l'attribut de l'exception reste modifiable)."""
    return value is None or (type(value) in (int, float) and math.isfinite(value) and value >= 0)  # type: ignore[arg-type]


class RetryOutcome(StrEnum):
    SUCCEEDED = "SUCCEEDED"
    PERMANENT_FAILURE = "PERMANENT_FAILURE"
    RECONCILE_FIRST = "RECONCILE_FIRST"
    RETRY_EXHAUSTED = "RETRY_EXHAUSTED"
    GUARD_STOPPED = "GUARD_STOPPED"


class RetryAttempt(ContractModel):
    """Une tentative : classe et type d'erreur (jamais le message, qui peut contenir des secrets)."""

    attempt_no: StrictInt = Field(ge=1)
    error_class: ErrorClass | None = None
    error_type: IdStr | None = None
    status_code: StrictInt | None = None
    delay_after_s: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)
    at: UtcDatetime


class RetryReport(ContractModel):
    """Rapport S07 (§4.3) : tentatives, issue, durée, borne."""

    report_id: IdStr
    action_id: IdStr
    operation: IdStr
    attempts: tuple[RetryAttempt, ...] = Field(min_length=1, max_length=50)
    outcome: RetryOutcome
    reason_code: ReasonCode | None = None
    elapsed_s: float = Field(ge=0.0, allow_inf_nan=False)
    max_attempts: StrictInt = Field(ge=1)
    stopped_by: IdStr | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if len(self.attempts) > self.max_attempts:
            raise ValueError("plus de tentatives que la borne")
        if any(a.error_class is ErrorClass.UNKNOWN for a in self.attempts[:-1]):
            raise ValueError("un effet incertain n'est jamais suivi d'une autre tentative")
        last_ok = self.attempts[-1].error_class is None
        if (self.outcome is RetryOutcome.SUCCEEDED) != last_ok:
            raise ValueError("SUCCEEDED ⇔ dernière tentative sans erreur")
        if self.outcome is RetryOutcome.RETRY_EXHAUSTED and any(
            a.error_class is not ErrorClass.TRANSIENT for a in self.attempts
        ):
            raise ValueError("RETRY_EXHAUSTED exige des tentatives toutes transitoires")
        return self


class RetryExhaustedError(InfraPermanentError):
    """Toutes les tentatives ont échoué en transitoire : rien n'a été appliqué."""

    def __init__(self, report: RetryReport) -> None:
        super().__init__("retries épuisés")
        self.report = report


class RetryAbortedError(InfraPermanentError):
    """La garde (jeton, approbation) a interdit une nouvelle tentative : rien n'a été appliqué."""

    def __init__(self, report: RetryReport, reason: ReasonCode) -> None:
        super().__init__("retry interrompu par la garde")
        self.report = report
        self.reason = reason


class Retrier:
    """Exécute un appel mutant avec retries bornés ; enregistre un ``RetryReport`` par appel."""

    def __init__(
        self,
        clock: Clock,
        rng: JitterSource,
        policy: RetryPolicy,
        *,
        deadline: datetime,
        guard: Callable[[], ReasonCode | None],
        action_id: str,
        fencing_token: int,
        label: str | None = None,
    ) -> None:
        self._prefix = f"RTY-{label}-{fencing_token}" if label else f"RTY-{fencing_token}"
        self._clock = clock
        self._rng = rng
        self._policy = policy
        self._deadline = deadline
        self._guard = guard
        self._action_id = action_id
        self._token = fencing_token
        self._reports: list[RetryReport] = []

    @property
    def reports(self) -> tuple[RetryReport, ...]:
        return tuple(self._reports)

    def _record(
        self,
        operation: str,
        attempts: list[RetryAttempt],
        outcome: RetryOutcome,
        started: datetime,
        reason: ReasonCode | None = None,
        stopped_by: str | None = None,
    ) -> RetryReport:
        report = RetryReport(
            report_id=f"{self._prefix}-{len(self._reports) + 1}",
            action_id=self._action_id,
            operation=operation,
            attempts=tuple(attempts),
            outcome=outcome,
            reason_code=reason,
            elapsed_s=max(0.0, (self._clock.now() - started).total_seconds()),
            max_attempts=self._policy.max_attempts,
            stopped_by=stopped_by,
        )
        self._reports.append(report)
        return report

    def _exhausted(
        self, operation: str, attempts: list[RetryAttempt], started: datetime, stopped_by: str
    ) -> RetryExhaustedError:
        report = self._record(
            operation, attempts, RetryOutcome.RETRY_EXHAUSTED, started, ReasonCode.RETRY_EXHAUSTED, stopped_by
        )
        return RetryExhaustedError(report)

    def _guard_reason(self) -> ReasonCode | None:
        try:
            return self._guard()
        except Exception:  # noqa: BLE001 - garde illisible : fail closed
            _log.warning("garde de retry en échec, arrêt (fail closed)", exc_info=True)
            return ReasonCode.DENIED

    def call(self, operation: str, fn: Callable[[], T]) -> T:
        """Appelle ``fn`` ; une interruption (``KeyboardInterrupt``…) se propage sans être enregistrée."""
        started = self._clock.now()
        attempts: list[RetryAttempt] = []
        for attempt_no in range(1, self._policy.max_attempts + 1):
            try:
                value = fn()
            except Exception as exc:
                kind = classify(exc)
                attempt = RetryAttempt(
                    attempt_no=attempt_no,
                    error_class=kind,
                    error_type=_error_type(exc),
                    status_code=_status_code(exc),
                    at=self._clock.now(),
                )
                if kind is ErrorClass.UNKNOWN:
                    attempts.append(attempt)
                    self._record(operation, attempts, RetryOutcome.RECONCILE_FIRST, started, ReasonCode.RECONCILE_FIRST)
                    raise
                if kind is ErrorClass.PERMANENT:
                    attempts.append(attempt)
                    self._record(operation, attempts, RetryOutcome.PERMANENT_FAILURE, started)
                    raise
                if attempt_no == self._policy.max_attempts:
                    attempts.append(attempt)
                    raise self._exhausted(operation, attempts, started, "MAX_ATTEMPTS") from exc
                retry_after = getattr(exc, "retry_after_s", None)
                if not _valid_retry_after(retry_after):
                    attempts.append(attempt)
                    raise self._exhausted(operation, attempts, started, "INVALID_RETRY_AFTER") from exc
                try:
                    delay = backoff_delay(attempt_no, self._policy, self._rng, retry_after)
                except ValueError:
                    attempts.append(attempt)
                    raise self._exhausted(operation, attempts, started, "INVALID_JITTER") from exc
                too_long = retry_after is not None and retry_after > self._policy.max_retry_after_s
                if too_long or self._clock.now() + timedelta(seconds=delay) >= self._deadline:
                    attempts.append(attempt)
                    raise self._exhausted(operation, attempts, started, "BUDGET") from exc
                attempts.append(attempt.model_copy(update={"delay_after_s": delay}))
                self._clock.sleep(delay)
                reason = self._guard_reason()
                if reason is not None:
                    report = self._record(operation, attempts, RetryOutcome.GUARD_STOPPED, started, reason, "GUARD")
                    raise RetryAbortedError(report, reason) from exc
                continue
            attempts.append(RetryAttempt(attempt_no=attempt_no, at=self._clock.now()))
            self._record(operation, attempts, RetryOutcome.SUCCEEDED, started)
            return value
        raise AssertionError("inatteignable")  # pragma: no cover
