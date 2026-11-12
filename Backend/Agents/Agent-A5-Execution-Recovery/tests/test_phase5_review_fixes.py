"""Correctifs issus des revues Phase 5a/5b (python, code, sécurité) — tests écrits avant le code (RED).

- HIGH (python + sécurité) : au palier ≥ 2 d'un canary, un arrêt du retrier (épuisement, garde,
  accès refusé) n'est plus avalé en simple PAUSED : la raison (RETRY_EXHAUSTED / DENIED) et le
  rapport ``RTY-…`` sont conservés ; aucune mutation supplémentaire, revue humaine.
- MEDIUM : preuves RTY de la compensation ; budget de retry propre à la compensation ;
  ``status_code``/``error_type`` assainis (jamais de ``ValidationError`` qui masque l'erreur) ;
  Retry-After revalidé à l'usage ; ``max_attempts`` ≤ 50 ; jitter invalide = arrêt sans sleep ;
  garde en panne = DENIED ; interruption (``KeyboardInterrupt``) jamais enregistrée comme tentative ;
  ``DeployImageAction.expected_resource_version`` obligatoire ; révision connue sans digest refusée.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from conftest import FixedJitter
from pydantic import ValidationError

from a5.adapters.base import AccessDeniedError, InfraTransientError, InfraUncertainError, PreconditionFailedError
from a5.adapters.mock import MockInfrastructureAdapter
from a5.clock import FakeClock
from a5.fixtures import load_fixture
from a5.gate import GateCheck, Refusal, authorize
from a5.policy_client import FakePolicyService
from a5.retry import Retrier, RetryAbortedError, RetryExhaustedError, RetryPolicy
from a5.schemas import MetricsSample, OperationStatus, ReasonCode, RecoveryVerdict, Target
from a5.store import target_key

OS = OperationStatus
RC = ReasonCode
RV = RecoveryVerdict
LIVE = load_fixture("AUTH_VALID").live_state
NEW_DIGEST = "sha256:" + "e" * 64
TARGET19 = Target(env="staging", namespace="mlops", deployment="prediction-api", revision="rev19")
COMP = {
    "compensation_pre_authorized": True,
    "compensation_steps": [{"playbook_id": "canary_abort", "params": {}}],
}


def transient(status=503, retry_after=None):
    return InfraTransientError("indisponible", status_code=status, retry_after_s=retry_after)


def sample(samples=60, requests=600, error_rate=0.004, p95_ms=320.0) -> MetricsSample:
    return MetricsSample(samples=samples, requests=requests, error_rate=error_rate, p95_ms=p95_ms)


OK = sample()
BAD_ERR = sample(error_rate=0.08, p95_ms=950.0)
S05_OK = sample(samples=120, requests=1200, error_rate=0.002, p95_ms=310.0)


def rty(result):
    return [e for e in result.evidence_ids if e.startswith("RTY-")]


# --------------------------------------------------------------------------
# Retrier : robustesse (unitaires)
# --------------------------------------------------------------------------
@pytest.fixture
def fclock() -> FakeClock:
    return FakeClock(datetime(2026, 10, 16, 12, 0, tzinfo=UTC))


def make_retrier(clock, *, rng=None, policy=None, guard=None) -> Retrier:
    return Retrier(
        clock, rng or FixedJitter(0.0), policy or RetryPolicy(),
        deadline=clock.now() + timedelta(hours=1), guard=guard or (lambda: None),
        action_id="ACT-1", fencing_token=1,
    )


def failing_then(errors, value="ok"):
    errors = list(errors)
    calls = []

    def fn():
        calls.append(1)
        if errors:
            raise errors.pop(0)
        return value

    fn.calls = calls
    return fn


@pytest.mark.parametrize("bad", ["secret-503", True, 42, 600, 503.0], ids=["str", "bool", "low", "high", "float"])
def test_a_malformed_status_code_is_dropped_and_the_transient_is_still_retried(fclock, bad):
    exc = transient()
    exc.status_code = bad
    retrier = make_retrier(fclock)
    assert retrier.call("op", failing_then([exc])) == "ok"
    first = retrier.reports[0].attempts[0]
    assert (first.status_code, first.error_type) == (None, "InfraTransientError")
    assert fclock.sleeps == [0.5]


def test_a_valid_status_code_is_kept(fclock):
    retrier = make_retrier(fclock)
    retrier.call("op", failing_then([transient(429)]))
    assert retrier.reports[0].attempts[0].status_code == 429


class _Hidden(InfraUncertainError):
    pass


def test_an_exception_name_outside_idstr_never_masks_the_original_error(fclock):
    retrier = make_retrier(fclock)
    with pytest.raises(_Hidden):
        retrier.call("op", failing_then([_Hidden("timeout")]))
    assert retrier.reports[0].attempts[0].error_type == "Hidden"


def test_an_overlong_exception_name_is_truncated(fclock):
    long_cls = type("E" * 300, (InfraUncertainError,), {})
    retrier = make_retrier(fclock)
    with pytest.raises(long_cls):
        retrier.call("op", failing_then([long_cls("timeout")]))
    assert len(retrier.reports[0].attempts[0].error_type) <= 64


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -1.0, "60", True], ids=["nan", "inf", "neg", "str", "bool"])
def test_a_retry_after_tampered_after_construction_stops_without_sleeping(fclock, bad):
    exc = transient()
    exc.retry_after_s = bad
    fn = failing_then([exc])
    retrier = make_retrier(fclock)
    with pytest.raises(RetryExhaustedError) as info:
        retrier.call("op", fn)
    assert info.value.report.stopped_by == "INVALID_RETRY_AFTER"
    assert (len(fn.calls), fclock.sleeps) == (1, [])


def test_max_attempts_is_capped_at_fifty():
    assert RetryPolicy(max_attempts=50).max_attempts == 50
    with pytest.raises(ValueError, match="max_attempts"):
        RetryPolicy(max_attempts=51)


@pytest.mark.parametrize("value", [1.5, -0.1, float("nan")])
def test_an_invalid_jitter_stops_the_retry_without_sleeping(fclock, value):
    fn = failing_then([transient()])
    retrier = make_retrier(fclock, rng=FixedJitter(value))
    with pytest.raises(RetryExhaustedError) as info:
        retrier.call("op", fn)
    assert info.value.report.stopped_by == "INVALID_JITTER"
    assert (len(fn.calls), fclock.sleeps) == (1, [])


def test_a_failing_guard_is_fail_closed_as_denied(fclock):
    def guard():
        raise RuntimeError("store indisponible")

    fn = failing_then([transient()])
    retrier = make_retrier(fclock, guard=guard)
    with pytest.raises(RetryAbortedError) as info:
        retrier.call("op", fn)
    assert info.value.reason is RC.DENIED
    assert info.value.report.stopped_by == "GUARD"
    assert len(fn.calls) == 1


def test_an_interrupt_propagates_and_is_not_recorded_as_an_attempt(fclock):
    retrier = make_retrier(fclock)
    with pytest.raises(KeyboardInterrupt):
        retrier.call("op", failing_then([KeyboardInterrupt()]))
    assert retrier.reports == ()


# --------------------------------------------------------------------------
# HIGH : arrêt du retrier au palier ≥ 2 d'un canary
# --------------------------------------------------------------------------
class HookedCanaryInfra(MockInfrastructureAdapter):
    """``set_traffic`` déclenche ``on_call[n]`` à son n-ième appel, avant l'écriture."""

    def __init__(self, initial, **kw):
        super().__init__(initial, **kw)
        self.on_call = {}
        self._n = 0

    def set_traffic(self, *args, **kw):
        self._n += 1
        hook = self.on_call.get(self._n)
        if hook is not None:
            hook()
        return super().set_traffic(*args, **kw)


def canary_env(make_canary_env, infra, metrics, **kw):
    return make_canary_env(infra=infra, metrics=metrics, rng=FixedJitter(0.0), **kw)


def test_a_persistent_503_at_step_two_keeps_retry_exhausted_and_the_report(make_canary_env, canary_live):
    infra = MockInfrastructureAdapter(canary_live, fail_on={2: transient(), 3: transient(), 4: transient()})
    env = canary_env(make_canary_env, infra, [OK] * 3)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.HUMAN_REVIEW, RC.RETRY_EXHAUSTED)
    assert result.verdict is RV.INCONCLUSIVE
    assert (infra.mutations, infra.calls.count("set_traffic")) == (1, 4)
    assert "MUT-1-5" in result.evidence_ids
    assert len(rty(result)) == 1


def test_a_lock_lost_during_step_two_backoff_is_denied_not_paused(make_canary_env, canary_live):
    infra = HookedCanaryInfra(canary_live, fail_on={2: transient()})
    env = canary_env(make_canary_env, infra, [OK] * 3)
    infra.on_call[2] = lambda: env.store.release_lock(target_key(env.action.target), "a5-worker-1", 1)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.HUMAN_REVIEW, RC.DENIED)
    assert (infra.mutations, infra.calls.count("set_traffic")) == (1, 2)
    assert env.clock.sleeps[:2] == [60, 0.5]
    assert len(rty(result)) == 1


def test_access_denied_at_step_two_is_denied_with_its_evidence(make_canary_env, canary_live):
    infra = MockInfrastructureAdapter(canary_live, fail_on={2: AccessDeniedError("refusé", status_code=403)})
    env = canary_env(make_canary_env, infra, [OK] * 3)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.HUMAN_REVIEW, RC.DENIED)
    assert (infra.mutations, infra.calls.count("set_traffic")) == (1, 2)
    assert "INFRA-ACCESS-DENIED" in result.evidence_ids


def test_a_plain_refused_step_write_still_pauses(make_canary_env, canary_live):
    infra = MockInfrastructureAdapter(canary_live, fail_on={2: PreconditionFailedError("rv")})
    env = canary_env(make_canary_env, infra, [OK] * 3)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.HUMAN_REVIEW, RC.PAUSED)
    assert "CANARY-WRITE-FAILED-20" in result.evidence_ids


# --------------------------------------------------------------------------
# MEDIUM : compensation (preuves RTY, budget propre)
# --------------------------------------------------------------------------
def test_a_retried_compensation_leaves_its_retry_report_in_the_evidence(make_canary_env, canary_live):
    infra = MockInfrastructureAdapter(canary_live, fail_on={3: transient()})
    env = canary_env(make_canary_env, infra, [OK, BAD_ERR] + [S05_OK] * 3, **COMP)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.COMPENSATED)
    assert len(rty(result)) == 1


def test_the_compensation_retry_has_its_own_budget_after_the_step_budget_is_spent(make_canary_env, canary_live):
    # max_duration_s=240 : échéance des paliers = RUNNING + 120 s, atteinte après les deux paliers (60 + 60).
    infra = MockInfrastructureAdapter(canary_live, fail_on={3: transient()})
    env = canary_env(make_canary_env, infra, [OK, BAD_ERR] + [S05_OK] * 3, max_duration_s=240, **COMP)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.COMPENSATED)
    assert env.clock.sleeps[:3] == [60, 60, 0.5]
    assert infra.state.canary_percent is None


# --------------------------------------------------------------------------
# MEDIUM : S08 deploy_image
# --------------------------------------------------------------------------
def test_a_deploy_action_requires_an_expected_resource_version(make_deploy_action):
    with pytest.raises(ValidationError):
        make_deploy_action(expected_resource_version=None)


LISTED_NO_DIGEST = LIVE.model_copy(update={"available_revisions": (*LIVE.available_revisions, "rev19")})


def test_mock_refuses_to_overwrite_a_listed_revision_with_no_known_digest():
    infra = MockInfrastructureAdapter(LISTED_NO_DIGEST)
    with pytest.raises(PreconditionFailedError):
        infra.deploy_image(
            TARGET19, NEW_DIGEST, fencing_token=1, expected_resource_version=LIVE.resource_version,
            expected_uid=LIVE.uid,
        )
    assert infra.mutations == 0


def test_gate_refuses_a_deploy_onto_a_listed_revision_with_no_known_digest(make_deploy_action, clock):
    out = authorize(make_deploy_action(), LISTED_NO_DIGEST, FakePolicyService(), clock)
    assert isinstance(out, Refusal)
    assert (out.status, out.detail) == (OS.STALE_TARGET, GateCheck.PINNED_DIGEST_MISMATCH)
