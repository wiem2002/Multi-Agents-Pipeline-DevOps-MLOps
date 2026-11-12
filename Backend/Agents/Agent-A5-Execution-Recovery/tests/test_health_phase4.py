"""S05 pour le canary : ``HealthVerifier.verify_state`` et port ``StateVerifier`` (Phase 4) — phase RED.

Soutien d'EV-023/EV-024 : « canary promu » et « compensation effective » sont prouvés par
l'état observé (révision, digest, replicas) **et** par trois fenêtres saines, jamais par
le seul succès de l'écriture. ``verify()`` délègue à ``verify_state`` sans changer de
comportement. Digests lus dans les fixtures (``canary_live`` / ``AUTH_VALID``), jamais codés en dur.
"""

from __future__ import annotations

import pytest

from a5 import health
from a5.clock import FakeClock
from a5.fixtures import FIXTURE_NOW, load_fixture
from a5.schemas import HealthDeviation, MetricsSample, RecoveryVerdict
from a5.verifier import NoTelemetryVerifier, StateVerifier, Verifier

RV = RecoveryVerdict
HD = HealthDeviation
GOOD = MetricsSample(samples=120, requests=1200, error_rate=0.002, p95_ms=310.0)
BAD_ERR = MetricsSample(samples=120, requests=1200, error_rate=0.08, p95_ms=310.0)


@pytest.fixture
def promoted(canary_live, make_action):
    """Action canary et état observé après promotion (rev19 servie avec son digest, 3/3 prêts)."""
    action = make_action("CANARY_BAD")
    after = canary_live.model_copy(
        update={"revision": "rev19", "image_digest": action.image_digest, "ready_replicas": 3, "desired_replicas": 3}
    )
    return action, after


@pytest.fixture
def verifier(clock):
    def _make(windows):
        prom = health.FakePrometheus(windows)
        return health.HealthVerifier(prom, clock), prom

    return _make


# --------------------------------------------------------------------------
# verify_state : canary promu
# --------------------------------------------------------------------------
def test_promoted_canary_with_healthy_windows_is_recovered(verifier, promoted):
    action, after = promoted
    v, prom = verifier([GOOD] * 3)
    out = v.verify_state(action, after, expected_revision="rev19", expected_digest=action.image_digest)
    assert out.verdict is RV.RECOVERED
    assert out.evidence_ids == (
        "RR-ACT-009", "READY-OK", "DIGEST-OK", "METRIC-ACT-009-W1", "METRIC-ACT-009-W2", "METRIC-ACT-009-W3",
    )
    assert len(prom.calls) == 3


def test_verify_state_waits_for_the_stabilization_then_each_window(verifier, promoted, clock):
    action, after = promoted
    v, _ = verifier([GOOD] * 3)
    v.verify_state(action, after, expected_revision="rev19", expected_digest=action.image_digest)
    assert clock.sleeps == [30, 30, 30, 30]


def test_verify_state_report_records_the_expected_digest(verifier, promoted):
    action, after = promoted
    v, _ = verifier([GOOD] * 3)
    out = v.verify_state(action, after, expected_revision="rev19", expected_digest=action.image_digest)
    assert out.report.expected_digest == action.image_digest
    assert out.report.observed_revision == "rev19"


def test_wrong_revision_fails_without_reading_a_metric(verifier, promoted, clock):
    action, after = promoted
    v, prom = verifier([GOOD] * 3)
    out = v.verify_state(action, after.model_copy(update={"revision": "rev18"}), expected_revision="rev19",
                         expected_digest=action.image_digest)
    assert out.verdict is RV.FAILED
    assert out.report.deviations == (HD.REVISION_MISMATCH,)
    assert (prom.calls, clock.sleeps) == ((), [])


def test_wrong_digest_fails_without_reading_a_metric(verifier, promoted, digest_of):
    action, after = promoted
    v, prom = verifier([GOOD] * 3)
    out = v.verify_state(action, after.model_copy(update={"image_digest": digest_of("rev17")}),
                         expected_revision="rev19", expected_digest=action.image_digest)
    assert out.verdict is RV.FAILED
    assert "DIGEST-MISMATCH" in out.evidence_ids
    assert out.report.deviations == (HD.DIGEST_MISMATCH,)
    assert prom.calls == ()


def test_replicas_not_ready_fail(verifier, promoted):
    action, after = promoted
    v, prom = verifier([GOOD] * 3)
    out = v.verify_state(action, after.model_copy(update={"ready_replicas": 1}), expected_revision="rev19",
                         expected_digest=action.image_digest)
    assert out.verdict is RV.FAILED
    assert out.report.deviations == (HD.NOT_READY,)
    assert prom.calls == ()


def test_unknown_readiness_is_inconclusive(verifier, promoted):
    action, after = promoted
    v, _ = verifier([GOOD] * 3)
    out = v.verify_state(action, after.model_copy(update={"ready_replicas": None, "desired_replicas": None}),
                         expected_revision="rev19", expected_digest=action.image_digest)
    assert out.verdict is RV.INCONCLUSIVE
    assert out.report.deviations == (HD.READINESS_UNKNOWN,)


def test_unpinned_digest_is_not_checked_and_says_so(verifier, promoted):
    action, after = promoted
    v, _ = verifier([GOOD] * 3)
    out = v.verify_state(action, after, expected_revision="rev19", expected_digest=None)
    assert out.verdict is RV.RECOVERED
    assert "DIGEST-UNPINNED" in out.evidence_ids
    assert "DIGEST-OK" not in out.evidence_ids


def test_error_rate_above_slo_fails_at_the_first_window(verifier, promoted):
    action, after = promoted
    v, prom = verifier([BAD_ERR, GOOD, GOOD])
    out = v.verify_state(action, after, expected_revision="rev19", expected_digest=action.image_digest)
    assert out.verdict is RV.FAILED
    assert len(prom.calls) == 1


def test_missing_slo_is_inconclusive(verifier, promoted, make_action):
    _, after = promoted
    v, prom = verifier([GOOD] * 3)
    action = make_action("CANARY_BAD", drop=("slo_targets",))
    out = v.verify_state(action, after, expected_revision="rev19", expected_digest=action.image_digest)
    assert (out.verdict, out.report.deviations) == (RV.INCONCLUSIVE, (HD.NO_SLO,))
    assert prom.calls == ()


# --------------------------------------------------------------------------
# verify_state : retour à la version stable après compensation (EV-023)
# --------------------------------------------------------------------------
def test_ev023_stable_version_back_in_service_is_recovered(verifier, canary_live, make_action):
    action = make_action("CANARY_BAD")
    v, prom = verifier([GOOD] * 3)
    out = v.verify_state(action, canary_live, expected_revision="rev18", expected_digest=canary_live.image_digest)
    assert out.verdict is RV.RECOVERED
    assert "DIGEST-OK" in out.evidence_ids
    assert len(prom.calls) == 3


def test_ev023_stable_version_with_degraded_telemetry_is_not_recovered(verifier, canary_live, make_action):
    action = make_action("CANARY_BAD")
    v, _ = verifier([BAD_ERR])
    out = v.verify_state(action, canary_live, expected_revision="rev18", expected_digest=canary_live.image_digest)
    assert out.verdict is RV.FAILED


# --------------------------------------------------------------------------
# verify() délègue à verify_state sans changer de comportement
# --------------------------------------------------------------------------
def _twin(windows):
    clock = FakeClock(FIXTURE_NOW)
    return health.HealthVerifier(health.FakePrometheus(windows), clock)


def test_verify_on_a_rollback_equals_verify_state_with_the_pinned_values(make_action):
    action = make_action()
    after = load_fixture("AUTH_VALID").live_state.model_copy(
        update={
            "revision": "rev17",
            "image_digest": action.rollback_digest,
            "ready_replicas": 3,
            "desired_replicas": 3,
        }
    )
    a = _twin([GOOD] * 3).verify(action, after)
    b = _twin([GOOD] * 3).verify_state(
        action, after, expected_revision=action.rollback_revision, expected_digest=action.rollback_digest
    )
    assert a.verdict is RV.RECOVERED
    assert (a.verdict, a.evidence_ids) == (b.verdict, b.evidence_ids)


def test_verify_on_a_canary_equals_verify_state_with_an_unpinned_digest(promoted):
    action, after = promoted
    a = _twin([GOOD] * 3).verify(action, after)
    b = _twin([GOOD] * 3).verify_state(action, after, expected_revision=action.target.revision, expected_digest=None)
    assert (a.verdict, a.evidence_ids) == (b.verdict, b.evidence_ids)
    assert "DIGEST-UNPINNED" in a.evidence_ids


# --------------------------------------------------------------------------
# Port StateVerifier
# --------------------------------------------------------------------------
def test_state_verifier_is_a_verifier_protocol():
    assert Verifier in StateVerifier.__mro__


def test_health_verifier_is_a_state_verifier(clock):
    assert isinstance(health.HealthVerifier(health.FakePrometheus([]), clock), StateVerifier)


def test_no_telemetry_verifier_is_a_state_verifier():
    assert isinstance(NoTelemetryVerifier(), StateVerifier)


def test_a_verify_only_verifier_is_not_a_state_verifier():
    class OnlyVerify:
        def verify(self, action, after):  # pragma: no cover - jamais appelé
            raise AssertionError

    assert not isinstance(OnlyVerify(), StateVerifier)


def test_no_telemetry_verify_state_is_always_inconclusive(promoted):
    action, after = promoted
    out = NoTelemetryVerifier().verify_state(action, after, expected_revision="rev19", expected_digest=action.image_digest)
    assert out.verdict is RV.INCONCLUSIVE
    assert out.verdict is not RV.RECOVERED
