"""Durcissement Phase 4 après revues (sécurité, code, Python) — tests écrits avant le code.

HIGH : un canary ne doit jamais écrire un palier dont l'observation finit après l'expiration
de l'approbation. MEDIUM : budget réservé à S05, ``last_percent`` exact, verrou revérifié après
la vérification de compensation, compensation incertaine signalée, cible du canary cohérente.
"""

from __future__ import annotations

from datetime import timedelta

import pydantic
import pytest
from conftest import StaticVerifier

from a5 import health
from a5.adapters.base import InfraUncertainError
from a5.adapters.mock import MockInfrastructureAdapter
from a5.fixtures import load_fixture
from a5.gate import GateCheck, Refusal, authorize
from a5.playbooks import PlaybookContext, canary_rollout
from a5.policy_client import FakePolicyService
from a5.schemas import MetricsSample, OperationStatus, ReasonCode, RecoveryVerdict

OS = OperationStatus
RC = ReasonCode
RV = RecoveryVerdict
OK = MetricsSample(samples=60, requests=600, error_rate=0.004, p95_ms=320.0)
BAD = MetricsSample(samples=60, requests=600, error_rate=0.08, p95_ms=950.0)
S05_OK = MetricsSample(samples=120, requests=1200, error_rate=0.002, p95_ms=310.0)
COMP = {"compensation_pre_authorized": True, "compensation_steps": [{"playbook_id": "canary_abort", "params": {}}]}


# --------------------------------------------------------------------------
# HIGH — l'expiration de l'approbation borne chaque palier
# --------------------------------------------------------------------------
def test_canary_never_promotes_after_the_approval_expires(make_canary_env):
    env = make_canary_env(approval_expires_at="2026-10-16T17:31:30Z", metrics=[OK] * 3 + [S05_OK] * 3)
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.HUMAN_REVIEW, RC.PAUSED, RV.INCONCLUSIVE)
    assert [r.percent for r in env.infra.mutation_log] == [5]
    assert env.infra.state.revision == "rev18"


def test_canary_leaves_the_s05_budget_free(make_canary_env):
    """max_duration_s=300 : 120 s sont réservés à S05, le palier 100 (fin à 240 s) n'est pas tenté."""
    env = make_canary_env(max_duration_s=300, metrics=[OK] * 3 + [S05_OK] * 3)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.HUMAN_REVIEW, RC.PAUSED)
    assert [r.percent for r in env.infra.mutation_log] == [5, 20]


# --------------------------------------------------------------------------
# MEDIUM — last_percent = dernier palier réellement appliqué
# --------------------------------------------------------------------------
def test_last_percent_is_the_last_applied_step(clock, canary_live, make_action):
    infra = MockInfrastructureAdapter(canary_live)
    ctx = PlaybookContext(
        clock=clock, metrics=health.FakePrometheus([OK] * 3), deadline=clock.now() + timedelta(seconds=60),
        lock_alive=lambda: True,
    )
    out = canary_rollout(make_action("CANARY_BAD"), canary_live, infra, 1, ctx=ctx)
    assert out.canary.steps[-1].percent == 20  # palier bloqué consigné
    assert out.canary.last_percent == 5  # mais le trafic réel est à 5 %


# --------------------------------------------------------------------------
# MEDIUM — compensation : verrou revérifié, incertitude signalée
# --------------------------------------------------------------------------
def test_compensation_lock_lost_during_its_verification_is_not_compensated(make_canary_env, clock):
    class SlowRecovered(StaticVerifier):
        def verify_state(self, *args, **kwargs):
            clock.advance(10_000)
            return super().verify_state(*args, **kwargs)

    env = make_canary_env(verifier=SlowRecovered(RV.RECOVERED), canary_metrics=[OK, BAD], **COMP)
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.HUMAN_REVIEW, RC.PARTIAL, RV.FAILED)
    assert "LOCK-LOST-DURING-VERIFY" in result.evidence_ids


def test_uncertain_compensation_is_flagged(make_canary_env, canary_live):
    infra = MockInfrastructureAdapter(canary_live, fail_after_on={3: InfraUncertainError("coupure")})
    env = make_canary_env(infra=infra, metrics=[OK, BAD], **COMP)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.HUMAN_REVIEW, RC.PARTIAL)
    assert "COMP-UNCERTAIN" in result.evidence_ids


# --------------------------------------------------------------------------
# MEDIUM — cible du canary cohérente
# --------------------------------------------------------------------------
def test_canary_to_the_revision_already_serving_is_invalid(make_action):
    target = {"env": "staging", "namespace": "mlops", "deployment": "prediction-api", "revision": "rev18"}
    with pytest.raises(pydantic.ValidationError):
        make_action("CANARY_BAD", target=target)


def test_canary_reusing_a_known_revision_with_another_digest_is_stale(make_action, canary_live, clock):
    target = {"env": "staging", "namespace": "mlops", "deployment": "prediction-api", "revision": "rev17"}
    out = authorize(make_action("CANARY_BAD", target=target), canary_live, FakePolicyService(), clock)
    assert isinstance(out, Refusal)
    assert (out.status, out.detail) == (OS.STALE_TARGET, GateCheck.PINNED_DIGEST_MISMATCH)


def test_canary_to_a_new_revision_still_gets_a_permit(make_action, canary_live, clock):
    out = authorize(make_action("CANARY_BAD"), canary_live, FakePolicyService(), clock)
    assert not isinstance(out, Refusal)


def test_fixture_live_without_digests_still_gates_the_canary(make_action, clock):
    assert not isinstance(
        authorize(make_action("CANARY_BAD"), load_fixture("CANARY_BAD").live_state, FakePolicyService(), clock), Refusal
    )
