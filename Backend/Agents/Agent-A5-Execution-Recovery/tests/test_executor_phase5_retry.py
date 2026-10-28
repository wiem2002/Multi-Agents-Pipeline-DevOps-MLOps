"""Exécuteur de bout en bout avec les retries bornés S07 — phase RED.

Correspondance ``notes/evals.md`` :
- EV-012 : 503 transitoire puis succès = un seul effet ; 503 persistant -> RETRY_EXHAUSTED à
  ``MAX_ATTEMPTS`` -> ESCALATED, budget (échéance D-032) respecté ;
- EV-011 : timeout (effet incertain) -> UNKNOWN / RECONCILE_FIRST, aucune 2e tentative ;
- EV-013 : 401/403 -> une seule tentative, ESCALATED / DENIED, preuve ``INFRA-ACCESS-DENIED``.

Les preuves portent sur les effets : ``infra.mutations`` / ``infra.calls``, ``clock.sleeps`` et
``store.events``. Avec les fixtures (``max_duration_s=120``) l'échéance (RUNNING + durée - 120 s réservées
à S05) laisse 0 s de budget de retry : les tests de bout en bout surchargent ``max_duration_s`` (300).
Jitter déterministe (``FixedJitter(0.0)`` : attentes 0,5 puis 1,0 s). Aucun identifiant ``RTY-...`` exact
n'est figé : seul le préfixe l'est.
"""

from __future__ import annotations

import time

import pytest
from conftest import FixedJitter

from a5.adapters.base import (
    AccessDeniedError,
    InfraTransientError,
    InfraUncertainError,
    PreconditionFailedError,
)
from a5.adapters.mock import MockInfrastructureAdapter
from a5.fixtures import load_fixture
from a5.retry import RetryPolicy
from a5.schemas import AuditStatus, MetricsSample, OperationStatus, ReasonCode, RecoveryVerdict
from a5.store import target_key

OS = OperationStatus
RC = ReasonCode
RV = RecoveryVerdict
LIVE = load_fixture("AUTH_VALID").live_state
OP = "OP-000001"
KEY = "staging/mlops/prediction-api"
BUDGET = {"max_duration_s": 300}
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


def rollback_env(make_env, *, infra=None, **kw):
    """Rollback AUTH_VALID, verdict RECOVERED forcé, jitter nul, budget de retry de 180 s."""
    kw = {**BUDGET, "verdict": RV.RECOVERED, "rng": FixedJitter(0.0), **kw}
    return make_env("AUTH_VALID", infra=infra, **kw)


def rty(result):
    return [e for e in result.evidence_ids if e.startswith("RTY-")]


class HookedInfra(MockInfrastructureAdapter):
    """Adaptateur dont l'écriture déclenche un événement externe avant de s'exécuter."""

    def __init__(self, initial, **kw):
        super().__init__(initial, **kw)
        self.on_restore = None

    def restore_revision(self, *args, **kw):
        if self.on_restore is not None:
            self.on_restore()
        return super().restore_revision(*args, **kw)


# --------------------------------------------------------------------------
# EV-012 : un 503 puis succès = un seul effet
# --------------------------------------------------------------------------
def test_ev012_one_503_then_success_recovers_with_a_single_effect(make_env):
    infra = MockInfrastructureAdapter(LIVE, fail_on={1: transient()})
    env = rollback_env(make_env, infra=infra)
    result = env.execute()
    assert (result.status, result.verdict) == (OS.RECOVERED, RV.RECOVERED)
    assert infra.mutations == 1
    assert infra.calls.count("restore_revision") == 2


def test_ev012_the_retry_waits_the_backoff_once(make_env):
    env = rollback_env(make_env, infra=MockInfrastructureAdapter(LIVE, fail_on={1: transient()}))
    env.execute()
    assert env.clock.sleeps == [0.5]


def test_ev012_the_retry_reuses_the_same_fencing_token(make_env):
    infra = MockInfrastructureAdapter(LIVE, fail_on={1: transient(), 2: transient()})
    rollback_env(make_env, infra=infra).execute()
    assert [r.fencing_token for r in infra.mutation_log] == [1]
    assert infra.state.revision == "rev17"


def test_ev012_a_success_after_retries_adds_a_retry_report_to_the_evidence(make_env):
    env = rollback_env(make_env, infra=MockInfrastructureAdapter(LIVE, fail_on={1: transient()}))
    result = env.execute()
    assert len(rty(result)) == 1
    assert {"MUT-1", "RB-ACT-008-1"} <= set(result.evidence_ids)


def test_ev012_a_first_attempt_success_adds_no_retry_report(make_env):
    result = rollback_env(make_env, infra=MockInfrastructureAdapter(LIVE)).execute()
    assert rty(result) == []
    assert result.evidence_ids == ("MUT-1", "RB-ACT-008-1")


def test_ev012_the_retry_report_reaches_the_audit_receipt(make_env):
    env = rollback_env(make_env, infra=MockInfrastructureAdapter(LIVE, fail_on={1: transient()}))
    result = env.execute()
    assert result.audit_status is AuditStatus.DELIVERED
    assert rty(result)[0] in "\n".join(env.audit_lines())


def test_ev012_success_on_the_last_attempt_waits_twice(make_env):
    infra = MockInfrastructureAdapter(LIVE, fail_on={1: transient(), 2: transient()})
    env = rollback_env(make_env, infra=infra)
    result = env.execute()
    assert result.status is OS.RECOVERED
    assert (infra.calls.count("restore_revision"), env.clock.sleeps) == (3, [0.5, 1.0])


def test_ev012_retry_after_of_a_429_is_honoured(make_env):
    infra = MockInfrastructureAdapter(LIVE, fail_on={1: transient(429, retry_after=7.0)})
    env = rollback_env(make_env, infra=infra)
    assert env.execute().status is OS.RECOVERED
    assert env.clock.sleeps == [7.0]


def test_ev012_policy_is_not_asked_again_between_attempts(make_env):
    persistent = rollback_env(make_env, infra=MockInfrastructureAdapter(LIVE, fail_before=transient()))
    single = rollback_env(make_env, infra=MockInfrastructureAdapter(LIVE))
    persistent.execute()
    single.execute()
    assert persistent.policy.calls == single.policy.calls == 2


def test_ev012_default_rng_and_policy_give_bounded_random_waits(make_env):
    env = make_env("AUTH_VALID", infra=MockInfrastructureAdapter(LIVE, fail_before=transient()), verdict=RV.RECOVERED, **BUDGET)
    env.execute()
    first, second = env.clock.sleeps
    assert 0.5 <= first < 1.0
    assert 1.0 <= second < 2.0


def test_ev012_never_sleeps_for_real(make_env, monkeypatch):
    def forbidden(seconds):
        raise AssertionError("time.sleep réel interdit")

    monkeypatch.setattr(time, "sleep", forbidden)
    env = rollback_env(make_env, infra=MockInfrastructureAdapter(LIVE, fail_on={1: transient()}))
    assert env.execute().status is OS.RECOVERED


# --------------------------------------------------------------------------
# EV-012 : 503 persistant -> RETRY_EXHAUSTED, budget respecté
# --------------------------------------------------------------------------
@pytest.fixture
def persistent_503(make_env):
    infra = MockInfrastructureAdapter(LIVE, fail_before=transient())
    return rollback_env(make_env, infra=infra)


def test_ev012_persistent_503_is_escalated_with_retry_exhausted(persistent_503):
    result = persistent_503.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.ESCALATED, RC.RETRY_EXHAUSTED, None)
    assert result.audit_status is AuditStatus.DELIVERED


def test_ev012_persistent_503_stops_at_three_attempts_with_no_effect(persistent_503):
    persistent_503.execute()
    assert persistent_503.infra.calls.count("restore_revision") == 3
    assert persistent_503.infra.mutations == 0
    assert persistent_503.infra.state.revision == "rev18"


def test_ev012_persistent_503_waits_between_attempts_only(persistent_503):
    persistent_503.execute()
    assert persistent_503.clock.sleeps == [0.5, 1.0]


def test_ev012_persistent_503_goes_running_failed_escalated(persistent_503):
    persistent_503.execute()
    assert persistent_503.store.events(OP)[-2:] == [(OS.RUNNING, OS.FAILED), (OS.FAILED, OS.ESCALATED)]


def test_ev012_exhaustion_is_traced_by_a_retry_report_not_a_mutation_proof(persistent_503):
    result = persistent_503.execute()
    assert len(rty(result)) == 1
    assert not any(e.startswith(("MUT-", "RB-")) for e in result.evidence_ids)


def test_ev012_a_custom_policy_bounds_the_attempts(make_env):
    infra = MockInfrastructureAdapter(LIVE, fail_before=transient())
    env = rollback_env(make_env, infra=infra, retry_policy=RetryPolicy(max_attempts=2))
    result = env.execute()
    assert result.reason_code is RC.RETRY_EXHAUSTED
    assert (infra.calls.count("restore_revision"), env.clock.sleeps) == (2, [0.5])


def test_ev012_a_single_attempt_policy_never_waits(make_env):
    infra = MockInfrastructureAdapter(LIVE, fail_before=transient())
    env = rollback_env(make_env, infra=infra, retry_policy=RetryPolicy(max_attempts=1))
    assert env.execute().reason_code is RC.RETRY_EXHAUSTED
    assert (infra.calls.count("restore_revision"), env.clock.sleeps) == (1, [])


def test_ev012_default_fixture_budget_leaves_no_room_to_retry(make_env):
    """``max_duration_s=120`` : l'échéance coïncide avec RUNNING, donc aucune attente n'est permise."""
    infra = MockInfrastructureAdapter(LIVE, fail_before=transient())
    env = make_env("AUTH_VALID", infra=infra, verdict=RV.RECOVERED, rng=FixedJitter(0.0))
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.RETRY_EXHAUSTED)
    assert (infra.calls.count("restore_revision"), env.clock.sleeps) == (1, [])


def test_ev012_a_small_budget_stops_the_retries_before_max_attempts(make_env):
    """Budget de 1 s : la 1re attente (0,5 s) tient, la 2e (1,0 s) franchirait l'échéance."""
    infra = MockInfrastructureAdapter(LIVE, fail_before=transient())
    env = rollback_env(make_env, infra=infra, max_duration_s=121)
    result = env.execute()
    assert result.reason_code is RC.RETRY_EXHAUSTED
    assert (infra.calls.count("restore_revision"), env.clock.sleeps) == (2, [0.5])


def test_ev012_a_retry_after_beyond_the_cap_gives_up_without_waiting(make_env):
    infra = MockInfrastructureAdapter(LIVE, fail_before=transient(429, retry_after=120.0))
    env = rollback_env(make_env, infra=infra)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.RETRY_EXHAUSTED)
    assert (infra.calls.count("restore_revision"), env.clock.sleeps) == (1, [])


def test_ev012_a_retry_stopped_by_exhaustion_is_replayed_not_re_executed(persistent_503):
    first = persistent_503.execute()
    again = persistent_503.execute()
    assert again == first
    assert persistent_503.infra.calls.count("restore_revision") == 3


# --------------------------------------------------------------------------
# Garde entre deux tentatives (verrou perdu) : RetryAbortedError
# --------------------------------------------------------------------------
def test_a_lock_lost_between_attempts_stops_the_retry_as_denied(make_env):
    infra = HookedInfra(LIVE, fail_on={1: transient()})
    env = rollback_env(make_env, infra=infra)
    infra.on_restore = lambda: env.store.release_lock(target_key(env.action.target), "a5-worker-1", 1)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.DENIED)
    assert infra.calls.count("restore_revision") == 1
    assert infra.mutations == 0
    assert env.clock.sleeps == [0.5]
    assert env.store.events(OP)[-2:] == [(OS.RUNNING, OS.FAILED), (OS.FAILED, OS.ESCALATED)]


# --------------------------------------------------------------------------
# EV-011 : effet incertain -> RECONCILE_FIRST, aucun retry
# --------------------------------------------------------------------------
def test_ev011_a_timeout_after_the_write_is_unknown_reconcile_first(make_env):
    infra = MockInfrastructureAdapter(LIVE, fail_after=InfraUncertainError("timeout"))
    env = rollback_env(make_env, infra=infra)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.UNKNOWN, RC.RECONCILE_FIRST)
    assert result.verdict is None


def test_ev011_a_timeout_is_attempted_once_and_never_waited_for(make_env):
    infra = MockInfrastructureAdapter(LIVE, fail_after=InfraUncertainError("timeout"))
    env = rollback_env(make_env, infra=infra)
    env.execute()
    assert infra.calls.count("restore_revision") == 1
    assert infra.mutations == 1
    assert env.clock.sleeps == []
    assert env.store.events(OP)[-1] == (OS.RUNNING, OS.UNKNOWN)


def test_ev011_a_timeout_after_a_transient_error_is_not_retried(make_env):
    infra = MockInfrastructureAdapter(LIVE, fail_on={1: transient()}, fail_after_on={2: InfraUncertainError("timeout")})
    env = rollback_env(make_env, infra=infra)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.UNKNOWN, RC.RECONCILE_FIRST)
    assert infra.calls.count("restore_revision") == 2
    assert infra.mutations == 1
    assert env.clock.sleeps == [0.5]


def test_ev011_an_unexpected_error_is_unknown_without_retry(make_env):
    infra = MockInfrastructureAdapter(LIVE, fail_before=RuntimeError("inattendue"))
    env = rollback_env(make_env, infra=infra)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.UNKNOWN, RC.RECONCILE_FIRST)
    assert (infra.calls.count("restore_revision"), env.clock.sleeps) == (1, [])


def test_ev011_the_unknown_result_is_replayed_without_a_new_write(make_env):
    infra = MockInfrastructureAdapter(LIVE, fail_after=InfraUncertainError("timeout"))
    env = rollback_env(make_env, infra=infra)
    first = env.execute()
    assert env.execute() == first
    assert infra.calls.count("restore_revision") == 1


# --------------------------------------------------------------------------
# EV-013 : 401/403 et erreurs permanentes -> une seule tentative
# --------------------------------------------------------------------------
@pytest.mark.parametrize("status", [401, 403])
def test_ev013_access_denied_is_escalated_as_denied_after_one_attempt(make_env, status):
    infra = MockInfrastructureAdapter(LIVE, fail_before=AccessDeniedError("refusé", status_code=status))
    env = rollback_env(make_env, infra=infra)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.DENIED)
    assert (infra.calls.count("restore_revision"), infra.mutations, env.clock.sleeps) == (1, 0, [])
    assert env.store.events(OP)[-2:] == [(OS.RUNNING, OS.FAILED), (OS.FAILED, OS.ESCALATED)]


def test_ev013_access_denied_leaves_an_access_denied_proof_and_no_retry_report(make_env):
    infra = MockInfrastructureAdapter(LIVE, fail_before=AccessDeniedError("refusé", status_code=403))
    result = rollback_env(make_env, infra=infra).execute()
    assert "INFRA-ACCESS-DENIED" in result.evidence_ids
    assert rty(result) == []


def test_ev013_access_denied_after_a_transient_error_stops_the_retries(make_env):
    infra = MockInfrastructureAdapter(
        LIVE, fail_on={1: transient(), 2: AccessDeniedError("refusé", status_code=403)}
    )
    env = rollback_env(make_env, infra=infra)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.DENIED)
    assert "INFRA-ACCESS-DENIED" in result.evidence_ids
    assert (infra.calls.count("restore_revision"), env.clock.sleeps) == (2, [0.5])


def test_ev013_a_precondition_failure_is_not_retried(make_env):
    infra = MockInfrastructureAdapter(LIVE, fail_before=PreconditionFailedError("rv"))
    env = rollback_env(make_env, infra=infra)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.DENIED)
    assert (infra.calls.count("restore_revision"), env.clock.sleeps) == (1, [])
    assert rty(result) == []


# --------------------------------------------------------------------------
# Canary : les écritures de palier et canary_abort passent par le retrier
# --------------------------------------------------------------------------
def canary_env(make_canary_env, infra, metrics, **kw):
    return make_canary_env(infra=infra, metrics=metrics, rng=FixedJitter(0.0), **kw)


@pytest.fixture
def canary_infra_factory(canary_live):
    def _make(**kw):
        return MockInfrastructureAdapter(canary_live, **kw)

    return _make


@pytest.mark.parametrize(
    ("failing_write", "sleeps_head"),
    [(1, [0.5, 60, 60, 120]), (2, [60, 0.5, 60, 120]), (3, [60, 60, 0.5, 120])],
    ids=["step-5", "step-20", "step-100"],
)
def test_ev012_a_transient_step_write_is_retried_and_the_canary_still_promotes(
    make_canary_env, canary_infra_factory, failing_write, sleeps_head
):
    infra = canary_infra_factory(fail_on={failing_write: transient()})
    env = canary_env(make_canary_env, infra, [OK] * 3 + [S05_OK] * 3)
    result = env.execute()
    assert (result.status, result.verdict) == (OS.RECOVERED, RV.RECOVERED)
    assert infra.mutations == 3
    assert [r.percent for r in infra.mutation_log] == [5, 20, 100]
    assert infra.calls.count("set_traffic") == 4
    assert env.clock.sleeps == [*sleeps_head, 30, 30, 30, 30]
    assert len(rty(result)) == 1


def test_ev012_a_persistent_first_step_write_failure_is_exhausted_not_paused(make_canary_env, canary_infra_factory):
    infra = canary_infra_factory(fail_before=transient())
    env = canary_env(make_canary_env, infra, [OK] * 3)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.RETRY_EXHAUSTED)
    assert (infra.calls.count("set_traffic"), infra.mutations) == (3, 0)
    assert env.clock.sleeps == [0.5, 1.0]


def test_ev012_the_abort_compensation_write_is_retried(make_canary_env, canary_infra_factory):
    infra = canary_infra_factory(fail_on={3: transient()})
    env = canary_env(make_canary_env, infra, [OK, BAD_ERR] + [S05_OK] * 3, **COMP)
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.ESCALATED, RC.COMPENSATED, RV.FAILED)
    assert [r.percent for r in infra.mutation_log] == [5, 20, 0]
    assert infra.calls.count("set_traffic") == 4
    assert env.clock.sleeps == [60, 60, 0.5, 30, 30, 30, 30]
    assert infra.state.canary_percent is None


def test_ev011_an_uncertain_abort_compensation_is_never_retried(make_canary_env, canary_infra_factory):
    infra = canary_infra_factory(fail_after_on={3: InfraUncertainError("timeout")})
    env = canary_env(make_canary_env, infra, [OK, BAD_ERR], **COMP)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.HUMAN_REVIEW, RC.PARTIAL)
    assert infra.calls.count("set_traffic") == 3
    assert "COMP-UNCERTAIN" in result.evidence_ids
