"""Durcissement Phase 3 après revues (sécurité, Python, code) — tests écrits avant le code.

HIGH : paramètres NaN/bool du vérificateur. MEDIUM : trafic nul jugé sain, digest non
vérifié à l'écriture, verrou expirant pendant la vérification. LOW : identifiants dérivés
trop longs, échantillon NaN d'une source défectueuse, ``rollout_override`` non validé.
"""

from __future__ import annotations

import pydantic
import pytest

from a5.adapters.base import PreconditionFailedError
from a5.adapters.mock import MockInfrastructureAdapter
from a5.fixtures import load_fixture
from a5.health import FakePrometheus, HealthVerifier
from a5.playbooks import rollback_deployment
from a5.preflight import LOCK_GRACE_S
from a5.schemas import MetricsSample, OperationStatus, RecoveryVerdict

OS = OperationStatus
RV = RecoveryVerdict
LIVE = load_fixture("AUTH_VALID").live_state
TARGET = load_fixture("AUTH_VALID").approved_action.target
GOOD = MetricsSample(samples=120, requests=1200, error_rate=0.002, p95_ms=310.0)
WRONG = "sha256:" + "e" * 64


def after_state(**over):
    served = {"revision": "rev17", "image_digest": LIVE.revision_digests["rev17"], "ready_replicas": 3, "desired_replicas": 3}
    return LIVE.model_copy(update={**served, **over})


def moved_digest_table():
    return LIVE.model_copy(update={"revision_digests": {**LIVE.revision_digests, "rev17": WRONG}})


# --------------------------------------------------------------------------
# HIGH — paramètres du vérificateur : entiers stricts et finis
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad",
    [
        {"min_samples": float("nan")},
        {"window_s": float("nan")},
        {"stabilization_s": float("nan")},
        {"min_samples": True},
        {"required_windows": True},
        {"min_samples": 30.0},
        {"min_requests": 0},
        {"min_requests": float("nan")},
    ],
    ids=["nan-min", "nan-window", "nan-stab", "bool-min", "bool-windows", "float-min", "zero-requests", "nan-requests"],
)
def test_verifier_parameters_must_be_strict_integers(clock, bad):
    with pytest.raises(ValueError):
        HealthVerifier(FakePrometheus(None), clock, **bad)


# --------------------------------------------------------------------------
# MEDIUM — une fenêtre sans trafic n'est jamais saine
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "window",
    [
        MetricsSample(samples=30, requests=0, error_rate=0.0, p95_ms=0.0),
        MetricsSample(samples=999, requests=1, error_rate=0.0, p95_ms=10.0),
    ],
    ids=["no-traffic", "one-request"],
)
def test_window_without_enough_traffic_is_not_healthy(clock, make_action, window):
    outcome = HealthVerifier(FakePrometheus([window] * 3), clock).verify(make_action(), after_state())
    assert outcome.verdict is RV.INCONCLUSIVE
    assert "LOW_SAMPLES" in {d.value for d in outcome.report.deviations}


def test_min_requests_is_configurable(clock, make_action):
    few = MetricsSample(samples=40, requests=5, error_rate=0.0, p95_ms=10.0)
    verifier = HealthVerifier(FakePrometheus([few] * 3), clock, min_requests=5)
    assert verifier.verify(make_action(), after_state()).verdict is RV.RECOVERED


# --------------------------------------------------------------------------
# LOW — échantillon NaN d'une source défectueuse (contourne la validation)
# --------------------------------------------------------------------------
def test_nan_sample_from_a_broken_source_is_a_metrics_error(clock, make_action):
    broken = MetricsSample.model_construct(samples=120, requests=1200, error_rate=float("nan"), p95_ms=float("nan"))
    outcome = HealthVerifier(FakePrometheus([broken, GOOD, GOOD]), clock).verify(make_action(), after_state())
    assert outcome.verdict is RV.INCONCLUSIVE
    assert "METRICS_ERROR" in {d.value for d in outcome.report.deviations}


# --------------------------------------------------------------------------
# MEDIUM — le digest épinglé est revérifié par l'adaptateur au moment d'écrire
# --------------------------------------------------------------------------
def test_adapter_refuses_a_write_whose_digest_moved(digest_of):
    infra = MockInfrastructureAdapter(moved_digest_table())
    with pytest.raises(PreconditionFailedError):
        infra.restore_revision(
            TARGET, "rev17", fencing_token=1, expected_resource_version=None, expected_digest=digest_of("rev17")
        )
    assert infra.mutations == 0


def test_adapter_accepts_a_matching_expected_digest(digest_of):
    infra = MockInfrastructureAdapter(LIVE)
    after = infra.restore_revision(
        TARGET, "rev17", fencing_token=1, expected_resource_version=None, expected_digest=digest_of("rev17")
    )
    assert after.image_digest == digest_of("rev17")
    assert infra.mutations == 1


def test_pinned_playbook_passes_the_digest_to_the_adapter(make_action, digest_of):
    """Le playbook lit un ``live`` conforme, mais l'adaptateur a changé : l'écriture est refusée."""
    moved = MockInfrastructureAdapter(moved_digest_table())
    with pytest.raises(PreconditionFailedError):
        rollback_deployment(make_action(rollback_digest=digest_of("rev17")), LIVE, moved, 1)
    assert moved.mutations == 0


# --------------------------------------------------------------------------
# MEDIUM — le verrou couvre toute la vérification (marge) et est revérifié ensuite
# --------------------------------------------------------------------------
def test_lock_outlives_the_verification_budget(make_env):
    env = make_env(health=True)
    seen = {}
    original = env.store.check_token

    def spy(key, token, now):
        seen["ok"] = original(key, token, now)
        return seen["ok"]

    env.store.check_token = spy  # type: ignore[method-assign]
    result = env.execute()
    assert result.status is OS.RECOVERED
    assert seen["ok"] is True


def test_second_worker_cannot_take_the_lock_at_the_end_of_the_budget(store, make_action, clock):
    from a5.preflight import preflight

    action = make_action()
    preflight(action, LIVE, store, clock, "w1")
    clock.advance(action.max_duration_s)
    assert preflight(action, LIVE, store, clock, "w2").status.value == "BUSY"
    clock.advance(LOCK_GRACE_S + 1)
    assert preflight(action, LIVE, store, clock, "w2").status.value == "READY"


def test_lock_lost_during_verification_downgrades_recovered(make_env):
    """Si le verrou a été perdu pendant la vérification, RECOVERED n'est plus prouvé → INCONCLUSIVE."""

    class SlowRecoveredVerifier:
        def __init__(self, clock):
            self.clock = clock

        def verify(self, action, after):
            from a5.verifier import VerificationOutcome

            self.clock.advance(action.max_duration_s + LOCK_GRACE_S + 1)
            return VerificationOutcome(verdict=RV.RECOVERED, evidence_ids=("RR-ACT-008",))

    env = make_env()
    env.executor._verifier = SlowRecoveredVerifier(env.clock)  # noqa: SLF001 - injection ciblée
    result = env.execute()
    assert (result.status, result.verdict) == (OS.HUMAN_REVIEW, RV.INCONCLUSIVE)
    assert "LOCK-LOST-DURING-VERIFY" in result.evidence_ids
    assert env.infra.mutations == 1


# --------------------------------------------------------------------------
# LOW — identifiants dérivés (RR-, RB-) toujours valides
# --------------------------------------------------------------------------
def test_action_id_is_bounded_so_derived_ids_stay_valid(make_action):
    with pytest.raises(pydantic.ValidationError):
        make_action(action_id="A" * 101, idempotency_key="K-1")
    action = make_action(action_id="A" * 100, idempotency_key="K-1")
    out = rollback_deployment(action, LIVE, MockInfrastructureAdapter(LIVE), 99999)
    assert out.rollback_receipt.receipt_id == f"RB-{'A' * 100}-99999"


# --------------------------------------------------------------------------
# LOW — rollout_override restreint aux champs de rollout
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "override",
    [{"revision": "rev99"}, {"uid": "autre"}, {"ready_replicas": "x"}, {"unknown": 1}],
    ids=["revision", "uid", "bad-type", "unknown-field"],
)
def test_rollout_override_is_validated(override):
    with pytest.raises(ValueError):
        MockInfrastructureAdapter(LIVE, rollout_override=override)
