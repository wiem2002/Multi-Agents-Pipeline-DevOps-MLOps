"""Exécuteur de bout en bout avec S04 (rollback épinglé) et S05 (``HealthVerifier``) — phase RED.

Correspondance ``notes/evals.md`` : EV-001 (RECOVERED), EV-016 (PARTIAL), EV-017
(INCONCLUSIVE), EV-018 (WATCH), EV-019 (5xx -> FAILED -> ESCALATED), EV-020 (NO_TARGET sans
lecture de métrique), EV-021 (mauvais digest / replicas non prêts -> FAILED -> ESCALATED,
une seule mutation). Les preuves portent sur les effets : ``infra.mutations``,
``prometheus.calls`` et ``clock.sleeps``, pas seulement sur le statut.

Les digests viennent de ``load_fixture("AUTH_VALID").live_state.revision_digests`` (fixture ``digest_of``).
"""

from __future__ import annotations

import time

import pytest

from a5.adapters.mock import MockInfrastructureAdapter
from a5.fixtures import load_fixture
from a5.schemas import AuditStatus, MetricsSample, OperationStatus, ReasonCode, RecoveryVerdict

OS = OperationStatus
RC = ReasonCode
RV = RecoveryVerdict
LIVE = load_fixture("AUTH_VALID").live_state
WRONG = "sha256:" + "d" * 64
SLEEPS_FULL = [30, 30, 30, 30]


def sample(samples=120, error_rate=0.002, p95_ms=310.0) -> MetricsSample:
    return MetricsSample(samples=samples, requests=10 * samples, error_rate=error_rate, p95_ms=p95_ms)


GOOD = sample()


class HookedInfra(MockInfrastructureAdapter):
    """Adaptateur simulé dont une lecture peut déclencher un changement externe (TOCTOU)."""

    def __init__(self, initial):
        super().__init__(initial)
        self.reads = 0
        self.on_read = None

    def read_target(self, target):
        self.reads += 1
        if self.on_read is not None:
            self.on_read(self.reads)
        return super().read_target(target)


def assert_no_metric_read(env):
    assert env.extras["prometheus"].calls == ()
    assert env.clock.sleeps == []


# --------------------------------------------------------------------------
# EV-001 : rétablissement prouvé par la télémétrie
# --------------------------------------------------------------------------
def test_ev001_healthy_telemetry_recovers(make_env):
    env = make_env(health=True)
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.RECOVERED, None, RV.RECOVERED)
    assert env.infra.mutations == 1
    assert (result.before_revision, result.after_revision) == ("rev18", "rev17")


def test_ev001_recovery_reads_three_windows_after_a_stabilization(make_env):
    env = make_env(health=True)
    env.execute()
    assert env.extras["prometheus"].calls == (("staging/mlops/prediction-api", 30),) * 3
    assert env.clock.sleeps == SLEEPS_FULL


def test_ev001_never_sleeps_for_real(make_env, monkeypatch):
    def forbidden(seconds):
        raise AssertionError("time.sleep réel interdit")

    monkeypatch.setattr(time, "sleep", forbidden)
    assert make_env(health=True).execute().status is OS.RECOVERED


def test_ev001_result_evidence_chains_mutation_receipt_and_report(make_env):
    result = make_env(health=True).execute()
    assert result.evidence_ids == (
        "MUT-1",
        "RB-ACT-008-1",
        "RR-ACT-008",
        "READY-OK",
        "DIGEST-OK",
        "METRIC-ACT-008-W1",
        "METRIC-ACT-008-W2",
        "METRIC-ACT-008-W3",
    )


def test_ev001_audit_receipt_carries_the_rollback_and_report_identifiers(make_env):
    env = make_env(health=True)
    env.execute()
    text = "\n".join(env.audit_lines())
    assert "RB-ACT-008-1" in text
    assert "RR-ACT-008" in text


def test_ev001_state_path_ends_in_recovered_and_the_key_is_completed(make_env):
    env = make_env(health=True)
    env.execute()
    assert env.store.events("OP-000001")[-2:] == [(OS.RUNNING, OS.VERIFYING), (OS.VERIFYING, OS.RECOVERED)]
    assert env.store.get_status("OP-000001") is OS.RECOVERED


def test_ev001_pinned_digest_matching_the_revision_recovers(make_env, digest_of):
    env = make_env(health=True, rollback_digest=digest_of("rev17"))
    result = env.execute()
    assert (result.status, result.verdict) == (OS.RECOVERED, RV.RECOVERED)
    assert "DIGEST-OK" in result.evidence_ids
    assert env.infra.mutations == 1
    assert env.infra.state.image_digest == digest_of("rev17")


def test_ev001_replicas_are_ready_after_the_rollback(make_env):
    env = make_env(health=True)
    env.execute()
    assert env.infra.state.ready_replicas == env.infra.state.desired_replicas == 3


# --------------------------------------------------------------------------
# Verdicts dégradés : une mutation, jamais RECOVERED
# --------------------------------------------------------------------------
def test_ev016_p95_above_slo_is_partial_and_goes_to_human_review(make_env):
    env = make_env(health=True, metrics=[sample(p95_ms=900.0)] * 3)
    result = env.execute()
    assert (result.status, result.verdict) == (OS.HUMAN_REVIEW, RV.PARTIAL)
    assert env.infra.mutations == 1
    assert len(env.extras["prometheus"].calls) == 3


def test_ev017_missing_telemetry_fixture_is_inconclusive(make_env):
    env = make_env("METRICS_MISSING", health=True)
    result = env.execute()
    assert (result.status, result.verdict) == (OS.HUMAN_REVIEW, RV.INCONCLUSIVE)
    assert env.infra.mutations == 1
    assert len(env.extras["prometheus"].calls) == 3


def test_ev017_source_without_any_window_is_inconclusive(make_env):
    env = make_env(health=True, metrics=None)
    result = env.execute()
    assert (result.status, result.verdict) == (OS.HUMAN_REVIEW, RV.INCONCLUSIVE)
    assert result.status is not OS.RECOVERED


def test_ev018_intermittent_degradation_is_watch(make_env):
    env = make_env(health=True, metrics=[GOOD, sample(p95_ms=900.0), GOOD])
    result = env.execute()
    assert (result.status, result.verdict) == (OS.HUMAN_REVIEW, RV.WATCH)
    assert env.infra.mutations == 1
    assert env.clock.sleeps == SLEEPS_FULL


def test_ev019_5xx_burst_is_failed_then_escalated(make_env):
    env = make_env(health=True, metrics=[GOOD, sample(error_rate=0.08), GOOD])
    result = env.execute()
    assert (result.status, result.verdict) == (OS.ESCALATED, RV.FAILED)
    assert env.infra.mutations == 1
    assert env.store.events("OP-000001")[-2:] == [(OS.VERIFYING, OS.FAILED), (OS.FAILED, OS.ESCALATED)]


def test_ev019_5xx_burst_stops_reading_metrics(make_env):
    env = make_env(health=True, metrics=[GOOD, sample(error_rate=0.08), GOOD])
    env.execute()
    assert len(env.extras["prometheus"].calls) == 2
    assert env.clock.sleeps == [30, 30, 30]


def test_metrics_source_outage_is_inconclusive_not_recovered(make_env, clock):
    from a5.health import FakePrometheus, HealthVerifier

    prom = FakePrometheus([GOOD] * 3, fail_with=ConnectionError("injoignable"))
    env = make_env(verifier=HealthVerifier(prom, clock))
    result = env.execute()
    assert (result.status, result.verdict) == (OS.HUMAN_REVIEW, RV.INCONCLUSIVE)
    assert env.infra.mutations == 1
    assert len(prom.calls) == 1


# --------------------------------------------------------------------------
# EV-020 : cible absente, aucune lecture de métrique
# --------------------------------------------------------------------------
def test_ev020_missing_revision_reads_no_metric(make_env):
    env = make_env("ROLLBACK_FAILED", health=True)
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.ESCALATED, RC.NO_TARGET, None)
    assert env.infra.mutations == 0
    assert_no_metric_read(env)


def test_ev020_pinned_digest_does_not_hide_the_missing_revision(make_env):
    env = make_env("ROLLBACK_FAILED", health=True, rollback_digest=WRONG)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.NO_TARGET)
    assert env.infra.mutations == 0
    assert "restore_revision" not in env.infra.calls


# --------------------------------------------------------------------------
# EV-021 : rollback appliqué mais état non conforme -> FAILED, aucune métrique lue
# --------------------------------------------------------------------------
BAD_ROLLOUTS = [
    pytest.param({"image_digest": WRONG}, {"pin": True}, id="wrong-digest"),
    pytest.param({"ready_replicas": 1}, {"pin": False}, id="replicas-not-ready"),
    pytest.param({"image_digest": WRONG, "ready_replicas": 0}, {"pin": True}, id="both"),
]


@pytest.mark.parametrize(("override", "opts"), BAD_ROLLOUTS)
def test_ev021_bad_rollout_is_failed_then_escalated_with_one_mutation(make_env, digest_of, override, opts):
    infra = MockInfrastructureAdapter(LIVE, rollout_override=override)
    extra = {"rollback_digest": digest_of("rev17")} if opts["pin"] else {}
    env = make_env(health=True, infra=infra, **extra)
    result = env.execute()
    assert (result.status, result.verdict) == (OS.ESCALATED, RV.FAILED)
    assert infra.mutations == 1
    assert env.store.events("OP-000001")[-2:] == [(OS.VERIFYING, OS.FAILED), (OS.FAILED, OS.ESCALATED)]


@pytest.mark.parametrize(("override", "opts"), BAD_ROLLOUTS)
def test_ev021_bad_rollout_reads_no_metric_and_never_sleeps(make_env, digest_of, override, opts):
    infra = MockInfrastructureAdapter(LIVE, rollout_override=override)
    extra = {"rollback_digest": digest_of("rev17")} if opts["pin"] else {}
    env = make_env(health=True, infra=infra, **extra)
    env.execute()
    assert_no_metric_read(env)


def test_ev021_wrong_digest_is_recorded_as_evidence(make_env, digest_of):
    infra = MockInfrastructureAdapter(LIVE, rollout_override={"image_digest": WRONG})
    result = make_env(health=True, infra=infra, rollback_digest=digest_of("rev17")).execute()
    assert "DIGEST-MISMATCH" in result.evidence_ids
    assert {"MUT-1", "RB-ACT-008-1"} <= set(result.evidence_ids)


def test_ev021_not_ready_replicas_are_recorded_as_evidence(make_env):
    infra = MockInfrastructureAdapter(LIVE, rollout_override={"ready_replicas": 1})
    result = make_env(health=True, infra=infra).execute()
    assert "READY-FAIL" in result.evidence_ids


def test_ev021_wrong_served_digest_fails_even_without_an_explicit_pin_in_the_test(make_env, digest_of):
    """L'épinglage est toujours présent (D-029) : un digest servi erroné n'est jamais ignoré."""
    infra = MockInfrastructureAdapter(LIVE, rollout_override={"image_digest": WRONG})
    env = make_env(health=True, infra=infra)
    assert env.action.rollback_digest == digest_of("rev17")
    result = env.execute()
    assert (result.status, result.verdict) == (OS.ESCALATED, RV.FAILED)
    assert "DIGEST-MISMATCH" in result.evidence_ids
    assert "DIGEST-UNPINNED" not in result.evidence_ids
    assert infra.mutations == 1


def test_rollback_with_an_empty_live_digest_table_is_refused_by_the_gate(make_env):
    env = make_env(health=True, live=LIVE.model_copy(update={"revision_digests": {}}))
    assert_stale_pinned_digest(env, env.execute())


# --------------------------------------------------------------------------
# Digest épinglé != digest de la révision : refus par la porte, zéro mutation
# --------------------------------------------------------------------------
def assert_stale_pinned_digest(env, result):
    assert (result.status, result.reason_code, result.verdict) == (OS.STALE_TARGET, RC.STALE_TARGET, None)
    assert "GATE-PINNED_DIGEST_MISMATCH" in result.evidence_ids
    assert env.infra.mutations == 0
    assert "restore_revision" not in env.infra.calls
    assert env.store.lookup(env.action.idempotency_key) is None
    assert_no_metric_read(env)


def test_pinned_digest_different_from_the_revision_is_refused(make_env):
    env = make_env(health=True, rollback_digest=WRONG)
    assert_stale_pinned_digest(env, env.execute())


def test_pinned_digest_for_a_revision_without_known_digest_is_refused(make_env, digest_of):
    env = make_env(health=True, rollback_digest=digest_of("rev17"), live=LIVE.model_copy(update={"revision_digests": {}}))
    assert_stale_pinned_digest(env, env.execute())


def test_pinned_digest_refusal_is_closed_audited_and_leaves_no_lock(make_env):
    env = make_env(health=True, rollback_digest=WRONG)
    result = env.execute()
    assert env.store.get_status("OP-000001") is OS.STALE_TARGET
    assert result.audit_status is AuditStatus.DELIVERED
    assert len(env.audit_lines()) == 1
    assert env.store.acquire_lock("staging/mlops/prediction-api", "probe", 60, env.clock.now()) == 1


def test_pinned_digest_refusal_is_not_stored_under_the_key(make_env, digest_of):
    """Un refus ne verrouille pas la clé : la même action avec le bon digest s'exécute ensuite."""
    env = make_env(health=True, rollback_digest=WRONG)
    env.execute()
    good = env.executor.execute(env.action.model_copy(update={"rollback_digest": digest_of("rev17")}))
    assert good.status is OS.RECOVERED
    assert env.infra.mutations == 1


def test_digest_changed_between_gate_and_running_is_refused_by_the_recheck(make_env, digest_of):
    infra = HookedInfra(LIVE)
    env = make_env(health=True, infra=infra, rollback_digest=digest_of("rev17"))
    moved = LIVE.model_copy(update={"revision_digests": {**LIVE.revision_digests, "rev17": WRONG}})
    infra.on_read = lambda n: infra.set_live(moved) if n == 2 else None
    result = env.execute()
    assert_stale_pinned_digest(env, result)
    assert env.store.events("OP-000001")[-1] == (OS.READY, OS.STALE_TARGET)


# --------------------------------------------------------------------------
# Refus de la porte : aucune métrique lue
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("fixture", "kwargs", "status"),
    [
        ("AUTH_EXPIRED", {}, OS.EXPIRED),
        ("AUTH_WRONG", {}, OS.DENIED),
        ("STALE_TARGET", {}, OS.STALE_TARGET),
        ("AUTH_VALID", {"policy_mode": "revoked"}, OS.DENIED),
        ("AUTH_VALID", {"policy_mode": "unreachable"}, OS.DENIED),
    ],
    ids=["expired", "out-of-scope", "stale-revision", "policy-revoked", "policy-down"],
)
def test_gate_refusal_reads_no_metric(make_env, fixture, kwargs, status):
    env = make_env(fixture, health=True, **kwargs)
    result = env.execute()
    assert result.status is status
    assert env.infra.mutations == 0
    assert_no_metric_read(env)


# --------------------------------------------------------------------------
# Idempotence : un doublon ne revérifie pas
# --------------------------------------------------------------------------
def test_duplicate_call_verifies_once(make_env):
    env = make_env("DUPLICATE", health=True)
    results = [env.execute() for _ in range(env.fixture.calls)]
    assert results[1] == results[0]
    assert results[0].status is OS.RECOVERED
    assert env.infra.mutations == 1
    assert len(env.extras["prometheus"].calls) == 3
    assert env.clock.sleeps == SLEEPS_FULL


# --------------------------------------------------------------------------
# Fixtures de démonstration : fixture.expected atteint avec S05
# --------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["AUTH_VALID", "DUPLICATE", "AUDIT_DOWN", "METRICS_MISSING"])
def test_fixture_expectations_with_telemetry(make_env, name):
    env = make_env(name, health=True)
    result = env.execute()
    expected = env.fixture.expected
    assert (result.status, result.reason_code, result.verdict) == (expected.status, expected.reason_code, expected.verdict)
    assert (env.infra.mutations, result.audit_status) == (expected.mutations, expected.audit_status)
