"""Retries bornés S07 (unitaires) — phase RED.

Correspondance ``notes/evals.md`` : EV-011 (effet incertain -> RECONCILE_FIRST, aucune 2e tentative),
EV-012 (503 persistant -> RETRY_EXHAUSTED à ``MAX_ATTEMPTS``, budget respecté), EV-013 (401/403 -> une
seule tentative). Les preuves portent sur les effets : appels de ``fn``, ``clock.sleeps`` et
``retrier.reports``. Jitter déterministe (``FixedJitter`` ou ``random.Random(seed)``), jamais de
sleep réel (``FakeClock``). Le numéro d'essai passé à ``backoff_delay`` est celui de l'essai qui vient
d'échouer (1 pour le premier échec) ; avec ``FixedJitter(0.0)`` les attentes sont 0,5 puis 1,0 s.
"""

from __future__ import annotations

import dataclasses
import math
import random
import re
import time
from datetime import timedelta

import pytest
from conftest import FixedJitter
from pydantic import ValidationError

from a5.adapters.base import (
    AccessDeniedError,
    ImageNotFoundError,
    InfraPermanentError,
    InfraTransientError,
    InfraUncertainError,
    PreconditionFailedError,
    StaleFencingTokenError,
    TargetNotFoundError,
)
from a5.retry import (
    BASE_DELAY_S,
    MAX_ATTEMPTS,
    MAX_DELAY_S,
    MAX_RETRY_AFTER_S,
    ErrorClass,
    RetryAbortedError,
    RetryAttempt,
    RetryExhaustedError,
    RetryOutcome,
    RetryPolicy,
    RetryReport,
    Retrier,
    backoff_delay,
    classify,
)
from a5.schemas import ReasonCode

EC = ErrorClass
RO = RetryOutcome
RC = ReasonCode


# --------------------------------------------------------------------------
# Aides
# --------------------------------------------------------------------------
class Script:
    """``fn`` scénarisée : chaque appel lève ou renvoie l'élément suivant (le dernier se répète)."""

    def __init__(self, *steps):
        self.steps = list(steps)
        self.calls = 0

    def __call__(self):
        step = self.steps[min(self.calls, len(self.steps) - 1)]
        self.calls += 1
        if isinstance(step, BaseException):
            raise step
        return step


def transient(status=503, retry_after=None):
    return InfraTransientError("indisponible", status_code=status, retry_after_s=retry_after)


def make_retrier(clock, *, policy=None, rng=None, budget_s=300.0, guard=None, action_id="ACT-008", token=1):
    return Retrier(
        clock,
        rng if rng is not None else FixedJitter(0.0),
        policy if policy is not None else RetryPolicy(),
        deadline=clock.now() + timedelta(seconds=budget_s),
        guard=guard if guard is not None else (lambda: None),
        action_id=action_id,
        fencing_token=token,
    )


def attempt(no, error_class=None, *, delay=0.0, at, status_code=None):
    return RetryAttempt(
        attempt_no=no,
        error_class=error_class,
        error_type=None if error_class is None else "InfraTransientError",
        status_code=status_code,
        delay_after_s=delay,
        at=at,
    )


def report(attempts, outcome, *, max_attempts=3, reason_code=None, stopped_by=None, **kw):
    return RetryReport(
        report_id=kw.pop("report_id", "RTY-1-1"),
        action_id="ACT-008",
        operation="restore_revision",
        attempts=tuple(attempts),
        outcome=outcome,
        reason_code=reason_code,
        elapsed_s=0.0,
        max_attempts=max_attempts,
        stopped_by=stopped_by,
        **kw,
    )


# --------------------------------------------------------------------------
# Erreurs d'infrastructure et classification
# --------------------------------------------------------------------------
def test_transient_error_is_a_certain_non_applied_failure():
    err = InfraTransientError("x", status_code=503, retry_after_s=2.5)
    assert isinstance(err, InfraPermanentError)
    assert not isinstance(err, InfraUncertainError)
    assert (err.status_code, err.retry_after_s) == (503, 2.5)


def test_transient_error_attributes_default_to_none():
    err = InfraTransientError("x")
    assert (err.status_code, err.retry_after_s) == (None, None)


@pytest.mark.parametrize("value", [0, 0.0, 1, 59.9], ids=["zero-int", "zero", "int", "float"])
def test_transient_error_accepts_a_valid_retry_after(value):
    assert InfraTransientError("x", retry_after_s=value).retry_after_s == value


@pytest.mark.parametrize(
    "value", [True, False, math.nan, math.inf, -math.inf, -0.1, -1], ids=["true", "false", "nan", "inf", "-inf", "neg-f", "neg-i"]
)
def test_transient_error_rejects_an_invalid_retry_after(value):
    with pytest.raises(ValueError):
        InfraTransientError("x", retry_after_s=value)


def test_access_denied_is_permanent_and_carries_its_status_code():
    err = AccessDeniedError("refusé", status_code=403)
    assert isinstance(err, InfraPermanentError)
    assert not isinstance(err, InfraTransientError)
    assert err.status_code == 403


def test_access_denied_requires_a_status_code():
    with pytest.raises(TypeError):
        AccessDeniedError("refusé")  # type: ignore[call-arg]


def test_image_not_found_is_a_precondition_failure():
    assert issubclass(ImageNotFoundError, PreconditionFailedError)


@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (InfraTransientError("x"), EC.TRANSIENT),
        (InfraTransientError("x", status_code=429, retry_after_s=3), EC.TRANSIENT),
        (AccessDeniedError("x", status_code=401), EC.PERMANENT),
        (PreconditionFailedError("x"), EC.PERMANENT),
        (ImageNotFoundError("x"), EC.PERMANENT),
        (StaleFencingTokenError("x"), EC.PERMANENT),
        (TargetNotFoundError("x"), EC.PERMANENT),
        (InfraPermanentError("x"), EC.PERMANENT),
        (InfraUncertainError("timeout"), EC.UNKNOWN),
        (TimeoutError("x"), EC.UNKNOWN),
        (ValueError("x"), EC.UNKNOWN),
        (RuntimeError("x"), EC.UNKNOWN),
    ],
    ids=[
        "transient", "429", "401", "precondition", "image-404", "fencing", "target-404",
        "permanent", "uncertain", "timeout", "value-error", "runtime-error",
    ],
)
def test_classify(exc, expected):
    assert classify(exc) is expected


def test_default_limits_follow_the_d033_arbitration():
    assert (MAX_ATTEMPTS, BASE_DELAY_S, MAX_DELAY_S, MAX_RETRY_AFTER_S) == (3, 1.0, 8.0, 60.0)


# --------------------------------------------------------------------------
# RetryPolicy
# --------------------------------------------------------------------------
def test_policy_defaults():
    p = RetryPolicy()
    assert (p.max_attempts, p.base_delay_s, p.max_delay_s, p.max_retry_after_s) == (3, 1.0, 8.0, 60.0)


def test_policy_is_frozen():
    with pytest.raises(dataclasses.FrozenInstanceError):
        RetryPolicy().max_attempts = 9  # type: ignore[misc]


def test_policy_accepts_a_single_attempt():
    assert RetryPolicy(max_attempts=1).max_attempts == 1


@pytest.mark.parametrize("value", [0, -1, True, 2.0, "3", None], ids=["zero", "neg", "bool", "float", "str", "none"])
def test_policy_rejects_an_invalid_max_attempts(value):
    with pytest.raises(ValueError):
        RetryPolicy(max_attempts=value)


@pytest.mark.parametrize("field", ["base_delay_s", "max_delay_s", "max_retry_after_s"])
@pytest.mark.parametrize("value", [0, 0.0, -1.0, math.nan, math.inf], ids=["zero-int", "zero", "neg", "nan", "inf"])
def test_policy_rejects_an_invalid_delay(field, value):
    with pytest.raises(ValueError):
        RetryPolicy(**{field: value})


# --------------------------------------------------------------------------
# backoff_delay : exponentiel plafonné, jitter « équitable », Retry-After
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("attempt_no", "jitter", "expected"),
    [
        (1, 0.0, 0.5),
        (1, 0.5, 0.75),
        (2, 0.0, 1.0),
        (2, 0.5, 1.5),
        (3, 0.0, 2.0),
        (4, 0.0, 4.0),
        (5, 0.0, 4.0),
        (12, 0.0, 4.0),
        (12, 0.5, 6.0),
    ],
    ids=["a1-lo", "a1-mid", "a2-lo", "a2-mid", "a3-lo", "a4-lo", "a5-capped", "a12-capped", "a12-mid"],
)
def test_backoff_delay_is_half_the_cap_plus_jitter_of_the_other_half(attempt_no, jitter, expected):
    assert backoff_delay(attempt_no, RetryPolicy(), FixedJitter(jitter), None) == pytest.approx(expected)


def test_backoff_delay_honours_a_custom_policy():
    policy = RetryPolicy(base_delay_s=2.0, max_delay_s=3.0)
    assert backoff_delay(1, policy, FixedJitter(0.0), None) == pytest.approx(1.0)
    assert backoff_delay(3, policy, FixedJitter(0.0), None) == pytest.approx(1.5)


@pytest.mark.parametrize("attempt_no", [1, 2, 3, 4, 5, 6])
def test_backoff_delay_stays_within_half_cap_and_cap_with_a_seeded_rng(attempt_no):
    cap = min(MAX_DELAY_S, BASE_DELAY_S * 2 ** (attempt_no - 1))
    rng = random.Random(1234)
    draws = [backoff_delay(attempt_no, RetryPolicy(), rng, None) for _ in range(200)]
    assert all(cap / 2 <= d < cap for d in draws)
    assert len(set(draws)) > 1


def test_backoff_delay_is_reproducible_for_the_same_seed():
    one = [backoff_delay(n, RetryPolicy(), random.Random(7), None) for n in (1, 2, 3)]
    two = [backoff_delay(n, RetryPolicy(), random.Random(7), None) for n in (1, 2, 3)]
    assert one == two


def test_backoff_delay_takes_the_larger_of_computed_and_retry_after():
    assert backoff_delay(1, RetryPolicy(), FixedJitter(0.0), 5.0) == 5.0
    assert backoff_delay(3, RetryPolicy(), FixedJitter(0.0), 0.2) == pytest.approx(2.0)


def test_backoff_delay_ignores_an_absent_retry_after():
    assert backoff_delay(2, RetryPolicy(), FixedJitter(0.0), None) == pytest.approx(1.0)
    assert backoff_delay(2, RetryPolicy(), FixedJitter(0.0), 0.0) == pytest.approx(1.0)


@pytest.mark.parametrize("bad", [1.0, 1.5, -0.1, math.nan, math.inf], ids=["one", "above", "neg", "nan", "inf"])
def test_backoff_delay_rejects_a_jitter_outside_0_1(bad):
    with pytest.raises(ValueError):
        backoff_delay(1, RetryPolicy(), FixedJitter(bad), None)


# --------------------------------------------------------------------------
# Retrier.call : succès
# --------------------------------------------------------------------------
def test_first_attempt_success_returns_the_value_without_sleeping(clock):
    retrier = make_retrier(clock)
    fn = Script("ok")
    assert retrier.call("restore_revision", fn) == "ok"
    assert (fn.calls, clock.sleeps) == (1, [])


def test_first_attempt_success_is_reported_as_succeeded_with_one_attempt(clock):
    retrier = make_retrier(clock)
    retrier.call("restore_revision", Script("ok"))
    (rep,) = retrier.reports
    assert rep.outcome is RO.SUCCEEDED
    assert len(rep.attempts) == 1
    assert (rep.attempts[0].attempt_no, rep.attempts[0].error_class, rep.attempts[0].error_type) == (1, None, None)
    assert rep.attempts[0].delay_after_s == 0
    assert (rep.stopped_by, rep.reason_code) == (None, None)


def test_a_transient_failure_then_success_applies_the_effect_once_after_one_wait(clock):
    retrier = make_retrier(clock)
    fn = Script(transient(), "ok")
    assert retrier.call("restore_revision", fn) == "ok"
    assert (fn.calls, clock.sleeps) == (2, [0.5])


def test_a_transient_failure_then_success_is_reported_with_both_attempts(clock):
    retrier = make_retrier(clock)
    retrier.call("restore_revision", Script(transient(503), "ok"))
    (rep,) = retrier.reports
    first, second = rep.attempts
    assert rep.outcome is RO.SUCCEEDED
    assert (first.attempt_no, first.error_class, first.error_type, first.status_code) == (
        1, EC.TRANSIENT, "InfraTransientError", 503,
    )
    assert first.delay_after_s == pytest.approx(0.5)
    assert (second.attempt_no, second.error_class, second.delay_after_s) == (2, None, 0)


def test_report_identifies_the_action_and_the_operation(clock):
    retrier = make_retrier(clock, action_id="ACT-042", token=7)
    retrier.call("set_traffic", Script(transient(), "ok"))
    rep = retrier.reports[0]
    assert (rep.action_id, rep.operation, rep.max_attempts) == ("ACT-042", "set_traffic", 3)
    assert rep.elapsed_s == pytest.approx(0.5)


def test_report_ids_are_rty_prefixed_and_numbered_per_retrier(clock):
    retrier = make_retrier(clock)
    retrier.call("a", Script("ok"))
    retrier.call("b", Script("ok"))
    first, second = (r.report_id for r in retrier.reports)
    assert re.fullmatch(r"RTY-.+-1", first)
    assert re.fullmatch(r"RTY-.+-2", second)


def test_reports_are_an_immutable_tuple_in_call_order(clock):
    retrier = make_retrier(clock)
    retrier.call("a", Script("ok"))
    retrier.call("b", Script("ok"))
    assert isinstance(retrier.reports, tuple)
    assert [r.operation for r in retrier.reports] == ["a", "b"]


def test_a_new_retrier_has_no_report(clock):
    assert make_retrier(clock).reports == ()


# --------------------------------------------------------------------------
# EV-012 : transitoire persistant -> épuisement, budget respecté
# --------------------------------------------------------------------------
def test_ev012_persistent_503_stops_at_max_attempts_with_retry_exhausted(clock):
    retrier = make_retrier(clock)
    fn = Script(transient())
    with pytest.raises(RetryExhaustedError):
        retrier.call("restore_revision", fn)
    assert fn.calls == MAX_ATTEMPTS


def test_ev012_waits_only_between_attempts_never_after_the_last(clock):
    retrier = make_retrier(clock)
    with pytest.raises(RetryExhaustedError):
        retrier.call("restore_revision", Script(transient()))
    assert clock.sleeps == [0.5, 1.0]


def test_ev012_exhaustion_report_lists_every_transient_attempt(clock):
    retrier = make_retrier(clock)
    with pytest.raises(RetryExhaustedError) as caught:
        retrier.call("restore_revision", Script(transient()))
    rep = caught.value.report
    assert rep is retrier.reports[-1]
    assert (rep.outcome, rep.reason_code, rep.stopped_by) == (RO.RETRY_EXHAUSTED, RC.RETRY_EXHAUSTED, "MAX_ATTEMPTS")
    assert [a.error_class for a in rep.attempts] == [EC.TRANSIENT] * 3
    assert [a.attempt_no for a in rep.attempts] == [1, 2, 3]
    assert rep.attempts[-1].delay_after_s == 0


def test_ev012_exhausted_error_is_a_certain_non_applied_failure(clock):
    retrier = make_retrier(clock)
    with pytest.raises(InfraPermanentError):
        retrier.call("restore_revision", Script(transient()))


@pytest.mark.parametrize("attempts", [1, 2, 3, 5])
def test_ev012_the_policy_bounds_the_number_of_attempts(clock, attempts):
    retrier = make_retrier(clock, policy=RetryPolicy(max_attempts=attempts))
    fn = Script(transient())
    with pytest.raises(RetryExhaustedError):
        retrier.call("restore_revision", fn)
    assert (fn.calls, len(clock.sleeps)) == (attempts, attempts - 1)


def test_ev012_success_on_the_last_allowed_attempt_is_returned(clock):
    retrier = make_retrier(clock)
    fn = Script(transient(), transient(), "ok")
    assert retrier.call("restore_revision", fn) == "ok"
    assert (fn.calls, clock.sleeps) == (3, [0.5, 1.0])


def test_ev012_retry_after_is_honoured_when_larger_than_the_backoff(clock):
    retrier = make_retrier(clock)
    retrier.call("set_traffic", Script(transient(429, retry_after=7.0), "ok"))
    assert clock.sleeps == [7.0]


def test_ev012_retry_after_equal_to_the_cap_is_still_honoured(clock):
    retrier = make_retrier(clock)
    retrier.call("set_traffic", Script(transient(429, retry_after=MAX_RETRY_AFTER_S), "ok"))
    assert clock.sleeps == [MAX_RETRY_AFTER_S]


def test_ev012_retry_after_above_the_cap_gives_up_at_once_without_sleeping(clock):
    retrier = make_retrier(clock)
    fn = Script(transient(429, retry_after=MAX_RETRY_AFTER_S + 0.1))
    with pytest.raises(RetryExhaustedError) as caught:
        retrier.call("set_traffic", fn)
    assert (fn.calls, clock.sleeps) == (1, [])
    assert caught.value.report.stopped_by == "BUDGET"


def test_ev012_a_wait_that_would_cross_the_deadline_is_not_taken(clock):
    retrier = make_retrier(clock, budget_s=0.4)
    fn = Script(transient())
    with pytest.raises(RetryExhaustedError) as caught:
        retrier.call("restore_revision", fn)
    assert (fn.calls, clock.sleeps) == (1, [])
    rep = caught.value.report
    assert (rep.outcome, rep.stopped_by, len(rep.attempts)) == (RO.RETRY_EXHAUSTED, "BUDGET", 1)


def test_ev012_a_wait_ending_exactly_on_the_deadline_is_refused(clock):
    retrier = make_retrier(clock, budget_s=0.5)
    with pytest.raises(RetryExhaustedError):
        retrier.call("restore_revision", Script(transient()))
    assert clock.sleeps == []


def test_ev012_a_wait_ending_just_before_the_deadline_is_taken(clock):
    retrier = make_retrier(clock, budget_s=0.51)
    assert retrier.call("restore_revision", Script(transient(), "ok")) == "ok"
    assert clock.sleeps == [0.5]


def test_ev012_the_budget_is_consumed_across_attempts(clock):
    retrier = make_retrier(clock, budget_s=1.2)
    fn = Script(transient())
    with pytest.raises(RetryExhaustedError) as caught:
        retrier.call("restore_revision", fn)
    assert (fn.calls, clock.sleeps) == (2, [0.5])
    assert (caught.value.report.stopped_by, len(caught.value.report.attempts)) == ("BUDGET", 2)


def test_ev012_an_expired_deadline_allows_a_single_attempt(clock):
    retrier = make_retrier(clock, budget_s=0.0)
    fn = Script(transient())
    with pytest.raises(RetryExhaustedError):
        retrier.call("restore_revision", fn)
    assert (fn.calls, clock.sleeps) == (1, [])


def test_ev012_seeded_jitter_gives_reproducible_bounded_waits(clock):
    retrier = make_retrier(clock, rng=random.Random(2024))
    with pytest.raises(RetryExhaustedError):
        retrier.call("restore_revision", Script(transient()))
    first, second = clock.sleeps
    assert 0.5 <= first < 1.0
    assert 1.0 <= second < 2.0
    again = type(clock)(clock.now())
    retrier2 = make_retrier(again, rng=random.Random(2024))
    with pytest.raises(RetryExhaustedError):
        retrier2.call("restore_revision", Script(transient()))
    assert again.sleeps == clock.sleeps


def test_ev012_no_real_sleep_is_ever_taken(clock, monkeypatch):
    def forbidden(seconds):
        raise AssertionError("time.sleep réel interdit")

    monkeypatch.setattr(time, "sleep", forbidden)
    with pytest.raises(RetryExhaustedError):
        make_retrier(clock).call("restore_revision", Script(transient()))


# --------------------------------------------------------------------------
# EV-011 : effet incertain -> jamais de retry
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "exc", [InfraUncertainError("timeout"), TimeoutError("x"), ValueError("inattendue")], ids=["uncertain", "timeout", "unexpected"]
)
def test_ev011_an_unknown_error_is_re_raised_at_once_unchanged(clock, exc):
    retrier = make_retrier(clock)
    fn = Script(exc)
    with pytest.raises(type(exc)) as caught:
        retrier.call("restore_revision", fn)
    assert caught.value is exc
    assert (fn.calls, clock.sleeps) == (1, [])


def test_ev011_an_unknown_error_is_reported_as_reconcile_first(clock):
    retrier = make_retrier(clock)
    with pytest.raises(InfraUncertainError):
        retrier.call("restore_revision", Script(InfraUncertainError("timeout")))
    (rep,) = retrier.reports
    assert (rep.outcome, rep.reason_code) == (RO.RECONCILE_FIRST, RC.RECONCILE_FIRST)
    assert [(a.error_class, a.error_type) for a in rep.attempts] == [(EC.UNKNOWN, "InfraUncertainError")]


def test_ev011_an_unknown_error_after_a_transient_one_is_not_retried(clock):
    retrier = make_retrier(clock)
    fn = Script(transient(), InfraUncertainError("timeout"), "ok")
    with pytest.raises(InfraUncertainError):
        retrier.call("restore_revision", fn)
    assert (fn.calls, clock.sleeps) == (2, [0.5])
    (rep,) = retrier.reports
    assert rep.outcome is RO.RECONCILE_FIRST
    assert [a.error_class for a in rep.attempts] == [EC.TRANSIENT, EC.UNKNOWN]


def test_ev011_the_guard_is_not_consulted_for_an_unknown_error(clock):
    seen = []
    retrier = make_retrier(clock, guard=lambda: seen.append(1))
    with pytest.raises(InfraUncertainError):
        retrier.call("restore_revision", Script(InfraUncertainError("timeout")))
    assert seen == []


# --------------------------------------------------------------------------
# EV-013 : permanent (401/403, précondition) -> une seule tentative
# --------------------------------------------------------------------------
@pytest.mark.parametrize("status", [401, 403])
def test_ev013_access_denied_is_re_raised_after_a_single_attempt(clock, status):
    retrier = make_retrier(clock)
    exc = AccessDeniedError("refusé", status_code=status)
    fn = Script(exc)
    with pytest.raises(AccessDeniedError) as caught:
        retrier.call("restore_revision", fn)
    assert caught.value is exc
    assert (fn.calls, clock.sleeps) == (1, [])
    (rep,) = retrier.reports
    assert rep.outcome is RO.PERMANENT_FAILURE
    assert [(a.error_class, a.status_code) for a in rep.attempts] == [(EC.PERMANENT, status)]


@pytest.mark.parametrize(
    "exc",
    [PreconditionFailedError("rv"), ImageNotFoundError("digest"), StaleFencingTokenError("jeton"), TargetNotFoundError("cible")],
    ids=["precondition", "image-404", "fencing", "target-404"],
)
def test_ev013_other_permanent_errors_are_never_retried(clock, exc):
    retrier = make_retrier(clock)
    fn = Script(exc)
    with pytest.raises(type(exc)) as caught:
        retrier.call("restore_revision", fn)
    assert caught.value is exc
    assert (fn.calls, clock.sleeps) == (1, [])
    assert retrier.reports[0].outcome is RO.PERMANENT_FAILURE


def test_ev013_a_permanent_error_after_a_transient_one_stops_the_retries(clock):
    retrier = make_retrier(clock)
    fn = Script(transient(), PreconditionFailedError("rv"), "ok")
    with pytest.raises(PreconditionFailedError):
        retrier.call("restore_revision", fn)
    assert (fn.calls, clock.sleeps) == (2, [0.5])
    assert retrier.reports[0].outcome is RO.PERMANENT_FAILURE


# --------------------------------------------------------------------------
# Garde (jeton + expiration) consultée avant chaque nouvelle tentative
# --------------------------------------------------------------------------
def test_the_guard_is_not_consulted_when_the_first_attempt_succeeds(clock):
    seen = []
    retrier = make_retrier(clock, guard=lambda: seen.append(1))
    retrier.call("restore_revision", Script("ok"))
    assert seen == []


def test_the_guard_is_consulted_after_the_wait_and_before_each_retry(clock):
    order = []
    retrier = make_retrier(clock, guard=lambda: order.append(("guard", len(clock.sleeps))))
    fn = Script(transient(), transient(), "ok")
    retrier.call("restore_revision", fn)
    assert order == [("guard", 1), ("guard", 2)]


@pytest.mark.parametrize("reason", [RC.EXPIRED, RC.DENIED])
def test_a_failing_guard_aborts_without_a_new_attempt(clock, reason):
    retrier = make_retrier(clock, guard=lambda: reason)
    fn = Script(transient(), "ok")
    with pytest.raises(RetryAbortedError) as caught:
        retrier.call("restore_revision", fn)
    assert fn.calls == 1
    assert clock.sleeps == [0.5]
    assert caught.value.reason is reason
    assert isinstance(caught.value, InfraPermanentError)


def test_a_guard_abort_is_reported_as_guard_stopped(clock):
    retrier = make_retrier(clock, guard=lambda: RC.DENIED)
    with pytest.raises(RetryAbortedError) as caught:
        retrier.call("restore_revision", Script(transient(), "ok"))
    rep = caught.value.report
    assert rep is retrier.reports[-1]
    assert (rep.outcome, rep.reason_code) == (RO.GUARD_STOPPED, RC.DENIED)
    assert [a.error_class for a in rep.attempts] == [EC.TRANSIENT]


def test_the_guard_can_trip_on_a_later_retry(clock):
    answers = iter([None, RC.EXPIRED])
    retrier = make_retrier(clock, guard=lambda: next(answers))
    fn = Script(transient())
    with pytest.raises(RetryAbortedError) as caught:
        retrier.call("restore_revision", fn)
    assert (fn.calls, clock.sleeps) == (2, [0.5, 1.0])
    assert caught.value.reason is RC.EXPIRED


# --------------------------------------------------------------------------
# Confidentialité des rapports
# --------------------------------------------------------------------------
def test_reports_keep_the_error_class_name_never_the_message(clock):
    secret = "Bearer SECRET-TOKEN-123"
    retrier = make_retrier(clock)
    with pytest.raises(RetryExhaustedError):
        retrier.call("restore_revision", Script(InfraTransientError(secret, status_code=503)))
    dumped = retrier.reports[0].model_dump_json()
    assert secret not in dumped
    assert "SECRET" not in dumped
    assert retrier.reports[0].attempts[0].error_type == "InfraTransientError"


# --------------------------------------------------------------------------
# Invariants des modèles RetryAttempt / RetryReport
# --------------------------------------------------------------------------
def test_a_valid_report_is_accepted_and_frozen(clock):
    at = clock.now()
    rep = report([attempt(1, EC.TRANSIENT, delay=0.5, at=at), attempt(2, at=at)], RO.SUCCEEDED)
    assert rep.outcome is RO.SUCCEEDED
    with pytest.raises(ValidationError):
        rep.elapsed_s = 9.0  # type: ignore[misc]


@pytest.mark.parametrize("no", [0, -1, True, 1.5], ids=["zero", "neg", "bool", "float"])
def test_attempt_number_is_a_strict_int_from_one(clock, no):
    with pytest.raises(ValidationError):
        RetryAttempt(
            attempt_no=no, error_class=None, error_type=None, status_code=None, delay_after_s=0.0, at=clock.now()
        )


@pytest.mark.parametrize("delay", [-0.1, math.nan, math.inf], ids=["neg", "nan", "inf"])
def test_attempt_delay_is_finite_and_non_negative(clock, delay):
    with pytest.raises(ValidationError):
        attempt(1, EC.TRANSIENT, delay=delay, at=clock.now())


def test_attempt_rejects_a_naive_timestamp():
    from datetime import datetime

    with pytest.raises(ValidationError):
        RetryAttempt(
            attempt_no=1, error_class=None, error_type=None, status_code=None, delay_after_s=0.0, at=datetime(2026, 10, 16)
        )


def test_report_needs_at_least_one_attempt():
    with pytest.raises(ValidationError):
        report([], RO.SUCCEEDED)


def test_report_cannot_hold_more_attempts_than_max_attempts(clock):
    at = clock.now()
    attempts = [attempt(i, EC.TRANSIENT, at=at) for i in (1, 2, 3)]
    with pytest.raises(ValidationError):
        report(attempts, RO.RETRY_EXHAUSTED, max_attempts=2)


def test_report_rejects_an_unknown_error_before_the_last_attempt(clock):
    at = clock.now()
    attempts = [attempt(1, EC.UNKNOWN, at=at), attempt(2, at=at)]
    with pytest.raises(ValidationError):
        report(attempts, RO.SUCCEEDED)


def test_report_succeeded_requires_a_last_attempt_without_error(clock):
    with pytest.raises(ValidationError):
        report([attempt(1, EC.TRANSIENT, at=clock.now())], RO.SUCCEEDED)


def test_report_without_success_rejects_a_last_attempt_without_error(clock):
    with pytest.raises(ValidationError):
        report([attempt(1, at=clock.now())], RO.PERMANENT_FAILURE)


@pytest.mark.parametrize("other", [EC.PERMANENT, EC.UNKNOWN], ids=["permanent", "unknown"])
def test_report_retry_exhausted_requires_only_transient_attempts(clock, other):
    at = clock.now()
    with pytest.raises(ValidationError):
        report([attempt(1, EC.TRANSIENT, at=at), attempt(2, other, at=at)], RO.RETRY_EXHAUSTED)


def test_report_rejects_unknown_fields(clock):
    with pytest.raises(ValidationError):
        report([attempt(1, at=clock.now())], RO.SUCCEEDED, extra_field=1)


def test_report_elapsed_is_non_negative(clock):
    with pytest.raises(ValidationError):
        RetryReport(
            report_id="RTY-1-1", action_id="ACT-008", operation="x", attempts=(attempt(1, at=clock.now()),),
            outcome=RO.SUCCEEDED, reason_code=None, elapsed_s=-1.0, max_attempts=3, stopped_by=None,
        )
