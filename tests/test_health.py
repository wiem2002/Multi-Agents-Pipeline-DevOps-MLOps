"""Tests de S05 : ``a5.health`` (``FakePrometheus``, ``HealthVerifier``).

Correspondance ``notes/evals.md`` : EV-001 (RECOVERED), EV-016 (PARTIAL, p95 900/500),
EV-017 (samples 0 -> INCONCLUSIVE), EV-018 (WATCH, intermittent), EV-019 (5xx -> FAILED),
EV-021 (mauvais digest / replicas non prêts -> FAILED sans lire de métrique).

Aucune attente réelle : ``FakeClock`` enregistre les ``sleep`` (``clock.sleeps``) et un test
remplace ``time.sleep`` par une fonction qui lève. Les digests sont lus dans la fixture
``AUTH_VALID`` (fixture ``digest_of``), jamais codés en dur.
"""

from __future__ import annotations

import time
from typing import Any

import pytest

from a5 import schemas
from a5.schemas import MetricsSample, RecoveryVerdict, Target

from a5 import health

RV = RecoveryVerdict
KEY = "staging/mlops/prediction-api"
WRONG = "sha256:" + "d" * 64
TARGET = Target(env="staging", namespace="mlops", deployment="prediction-api", revision="rev17")


def sample(samples: int = 120, error_rate: float = 0.002, p95_ms: float = 310.0, requests: int = 1200) -> MetricsSample:
    return MetricsSample(samples=samples, requests=requests, error_rate=error_rate, p95_ms=p95_ms)


GOOD = sample()
THREE_GOOD = (GOOD, GOOD, GOOD)
EVIDENCE_OK = (
    "RR-ACT-008", "READY-OK", "DIGEST-OK",
    "METRIC-ACT-008-W1", "METRIC-ACT-008-W2", "METRIC-ACT-008-W3",
)


def after_state(**over: Any):
    """État après rollback : rev17 servie (son digest), 3/3 prêts (champs de rollout posés explicitement)."""
    from a5.fixtures import load_fixture

    live = load_fixture("AUTH_VALID").live_state
    base = {"revision": "rev17", "image_digest": live.revision_digests["rev17"], "ready_replicas": 3, "desired_replicas": 3}
    return live.model_copy(update={**base, **over})


class FlakySource:
    """Source de métriques : sert ``windows`` puis lève ``error`` (compte les appels)."""

    def __init__(self, windows, error: Exception) -> None:
        self._windows = list(windows)
        self._error = error
        self.calls: list[tuple[str, int]] = []

    def window(self, target, duration_s):
        self.calls.append((f"{target.env}/{target.namespace}/{target.deployment}", duration_s))
        if self._windows:
            return self._windows.pop(0)
        raise self._error


@pytest.fixture
def run(clock, make_action):
    """``run(windows, **kw)`` -> ``(outcome, prometheus)``.

    ``action`` : overrides de l'ApprovedAction ; ``drop`` : champs retirés ; ``after`` : overrides de l'état ;
    les autres arguments nommés vont au constructeur de ``HealthVerifier``.
    """

    def _run(windows, *, action=None, drop=(), after=None, **verifier_kwargs):
        prom = health.FakePrometheus(windows)
        verifier = health.HealthVerifier(prom, clock, **verifier_kwargs)
        approved = make_action(drop=drop, **(action or {}))
        return verifier.verify(approved, after_state(**(after or {}))), prom

    return _run


def deviations(outcome) -> set[str]:
    return {d.value for d in outcome.report.deviations}


# --------------------------------------------------------------------------
# Constantes et FakePrometheus
# --------------------------------------------------------------------------
def test_default_constants():
    assert (health.MIN_SAMPLES, health.REQUIRED_WINDOWS, health.WINDOW_S, health.STABILIZATION_S) == (30, 3, 30, 30)


def test_fake_prometheus_serves_windows_in_order():
    a, b = sample(40), sample(50)
    prom = health.FakePrometheus([a, b])
    assert (prom.window(TARGET, 30), prom.window(TARGET, 30)) == (a, b)


def test_fake_prometheus_records_key_and_duration_of_each_call():
    prom = health.FakePrometheus([GOOD, GOOD])
    prom.window(TARGET, 30)
    prom.window(TARGET, 15)
    assert prom.calls == ((KEY, 30), (KEY, 15))


def test_fake_prometheus_exhausted_returns_an_empty_window():
    prom = health.FakePrometheus([GOOD])
    prom.window(TARGET, 30)
    assert prom.window(TARGET, 30) == MetricsSample(samples=0, requests=0, error_rate=0.0, p95_ms=0.0)


@pytest.mark.parametrize("windows", [None, []], ids=["none", "empty"])
def test_fake_prometheus_without_windows_returns_empty_windows(windows):
    assert health.FakePrometheus(windows).window(TARGET, 30).samples == 0


def test_fake_prometheus_fail_with_raises_on_every_call_but_records_them():
    boom = ConnectionError("prometheus injoignable")
    prom = health.FakePrometheus([GOOD], fail_with=boom)
    for _ in range(2):
        with pytest.raises(ConnectionError) as info:
            prom.window(TARGET, 30)
        assert info.value is boom
    assert prom.calls == ((KEY, 30), (KEY, 30))


def test_fake_prometheus_calls_are_a_snapshot():
    prom = health.FakePrometheus([GOOD])
    before = prom.calls
    prom.window(TARGET, 30)
    assert before == ()
    assert isinstance(prom.calls, tuple)


# --------------------------------------------------------------------------
# Construction du vérificateur
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "bad",
    [{"min_samples": 0}, {"required_windows": 0}, {"window_s": 0}, {"stabilization_s": -1}, {"window_s": -30}],
    ids=["min-samples", "windows", "window-s", "stabilization-negative", "window-negative"],
)
def test_invalid_parameters_are_rejected(clock, bad):
    with pytest.raises(ValueError):
        health.HealthVerifier(health.FakePrometheus(None), clock, **bad)


def test_zero_stabilization_is_accepted(run, clock):
    outcome, _ = run(THREE_GOOD, stabilization_s=0)
    assert outcome.verdict is RV.RECOVERED
    assert clock.sleeps == [30, 30, 30]


# --------------------------------------------------------------------------
# Chemin nominal (EV-001)
# --------------------------------------------------------------------------
def test_three_healthy_windows_recover(run):
    outcome, _ = run(THREE_GOOD)
    assert outcome.verdict is RV.RECOVERED


def test_recovery_waits_stabilization_then_one_window_each(run, clock):
    run(THREE_GOOD)
    assert clock.sleeps == [30, 30, 30, 30]


def test_recovery_reads_three_windows_of_window_s(run):
    _, prom = run(THREE_GOOD)
    assert prom.calls == ((KEY, 30),) * 3


def test_recovery_evidence_ids_in_order(run):
    outcome, _ = run(THREE_GOOD)
    assert outcome.evidence_ids == EVIDENCE_OK


def test_recovery_never_calls_the_real_sleep(run, monkeypatch):
    def forbidden(seconds):
        raise AssertionError("time.sleep réel interdit")

    monkeypatch.setattr(time, "sleep", forbidden)
    outcome, _ = run(THREE_GOOD)
    assert outcome.verdict is RV.RECOVERED


def test_outcome_carries_a_recovery_report(run):
    outcome, _ = run(THREE_GOOD)
    assert outcome.report is not None
    assert outcome.report.verdict is RV.RECOVERED
    assert outcome.report.report_id == "RR-ACT-008"
    assert outcome.report.action_id == "ACT-008"
    assert outcome.report.target == TARGET


def test_report_describes_the_observed_state(run, make_action):
    outcome, _ = run(THREE_GOOD)
    r = outcome.report
    assert r.criteria == make_action().slo_targets
    assert (r.observed_revision, r.ready_replicas, r.desired_replicas) == ("rev17", 3, 3)
    assert r.stabilization_s == 30
    assert r.deviations == ()


def test_report_lists_every_window_as_healthy(run):
    r = run(THREE_GOOD)[0].report
    assert [(w.index, w.healthy, w.deviations) for w in r.windows] == [(1, True, ()), (2, True, ()), (3, True, ())]
    assert all(w.sample == GOOD for w in r.windows)


def test_report_evidence_matches_the_outcome_evidence(run):
    outcome, _ = run(THREE_GOOD)
    assert outcome.report.evidence_ids == outcome.evidence_ids


def test_report_is_dated_by_the_injected_clock(run, clock):
    outcome, _ = run(THREE_GOOD)
    assert outcome.report.observed_at == clock.now()


# --------------------------------------------------------------------------
# Digest épinglé
# --------------------------------------------------------------------------
def test_pinned_digest_matching_is_reported_ok(run, digest_of):
    outcome, _ = run(THREE_GOOD, action={"rollback_digest": digest_of("rev17")}, after={"image_digest": digest_of("rev17")})
    assert outcome.verdict is RV.RECOVERED
    assert outcome.evidence_ids[:3] == ("RR-ACT-008", "READY-OK", "DIGEST-OK")
    assert outcome.report.expected_digest == outcome.report.observed_digest == digest_of("rev17")


def test_rollback_is_always_pinned_so_a_foreign_served_digest_fails(run, digest_of):
    """D-029 : le digest épinglé est toujours présent, un digest servi différent n'est jamais ignoré."""
    outcome, _ = run(THREE_GOOD, after={"image_digest": WRONG})
    assert outcome.verdict is RV.FAILED
    assert deviations(outcome) == {"DIGEST_MISMATCH"}
    assert "DIGEST-MISMATCH" in outcome.evidence_ids
    assert "DIGEST-UNPINNED" not in outcome.evidence_ids
    assert outcome.report.expected_digest == digest_of("rev17")


def test_rollback_evidence_is_never_unpinned(run, digest_of):
    outcome, _ = run(THREE_GOOD, after={"image_digest": digest_of("rev17")})
    assert outcome.verdict is RV.RECOVERED
    assert "DIGEST-OK" in outcome.evidence_ids
    assert "DIGEST-UNPINNED" not in outcome.evidence_ids


def test_non_rollback_action_stays_unpinned(clock, make_action):
    """Seul un type sans ``rollback_digest`` (ici CANARY_BAD) peut encore produire DIGEST-UNPINNED."""
    action = make_action("CANARY_BAD")
    after = after_state(revision=action.target.revision, image_digest=WRONG)
    outcome = health.HealthVerifier(health.FakePrometheus(THREE_GOOD), clock).verify(action, after)
    assert "DIGEST-UNPINNED" in outcome.evidence_ids
    assert outcome.report.expected_digest is None


@pytest.mark.parametrize("observed", [WRONG, None], ids=["other-digest", "unknown-digest"])
def test_pinned_digest_not_observed_fails_without_reading_metrics(run, clock, digest_of, observed):
    """EV-021 : un digest absent ou différent est un échec, pas un doute."""
    outcome, prom = run(THREE_GOOD, action={"rollback_digest": digest_of("rev17")}, after={"image_digest": observed})
    assert outcome.verdict is RV.FAILED
    assert deviations(outcome) == {"DIGEST_MISMATCH"}
    assert "DIGEST-MISMATCH" in outcome.evidence_ids
    assert (prom.calls, clock.sleeps) == ((), [])


# --------------------------------------------------------------------------
# Sorties anticipées : aucune métrique lue, aucun sleep (étapes 1 à 6)
# --------------------------------------------------------------------------
EARLY = [
    pytest.param({"drop": ("slo_targets",)}, RV.INCONCLUSIVE, "NO_SLO", id="no-slo"),
    pytest.param({"action": {"max_duration_s": 119}}, RV.INCONCLUSIVE, "BUDGET_EXCEEDED", id="budget-119s"),
    pytest.param({"required_windows": 4}, RV.INCONCLUSIVE, "BUDGET_EXCEEDED", id="budget-4-windows"),
    pytest.param({"window_s": 40}, RV.INCONCLUSIVE, "BUDGET_EXCEEDED", id="budget-40s-windows"),
    pytest.param({"stabilization_s": 31}, RV.INCONCLUSIVE, "BUDGET_EXCEEDED", id="budget-stabilization"),
    pytest.param({"after": {"revision": "rev18"}}, RV.FAILED, "REVISION_MISMATCH", id="revision-mismatch"),
    pytest.param(
        {"after": {"ready_replicas": None, "desired_replicas": None}}, RV.INCONCLUSIVE, "READINESS_UNKNOWN", id="replicas-unknown"
    ),
    pytest.param({"after": {"ready_replicas": 1}}, RV.FAILED, "NOT_READY", id="not-ready-1-of-3"),
    pytest.param({"after": {"ready_replicas": 0}}, RV.FAILED, "NOT_READY", id="not-ready-0-of-3"),
]


@pytest.mark.parametrize(("kwargs", "verdict", "deviation"), EARLY)
def test_early_exit_verdict_and_deviation(run, kwargs, verdict, deviation):
    outcome, _ = run(THREE_GOOD, **kwargs)
    assert outcome.verdict is verdict
    assert deviations(outcome) == {deviation}
    assert outcome.report.verdict is verdict


@pytest.mark.parametrize(("kwargs", "verdict", "deviation"), EARLY)
def test_early_exit_reads_no_metric_and_never_sleeps(run, clock, kwargs, verdict, deviation):
    _, prom = run(THREE_GOOD, **kwargs)
    assert prom.calls == ()
    assert clock.sleeps == []


@pytest.mark.parametrize(
    "kwargs",
    [{"drop": ("slo_targets",)}, {"action": {"max_duration_s": 119}}, {"after": {"revision": "rev18"}}],
    ids=["no-slo", "budget", "revision"],
)
def test_checks_before_readiness_leave_only_the_report_evidence(run, kwargs):
    assert run(THREE_GOOD, **kwargs)[0].evidence_ids == ("RR-ACT-008",)


def test_not_ready_records_the_failed_readiness_evidence(run):
    outcome, _ = run(THREE_GOOD, after={"ready_replicas": 1})
    assert outcome.evidence_ids[0] == "RR-ACT-008"
    assert "READY-FAIL" in outcome.evidence_ids
    assert "READY-OK" not in outcome.evidence_ids
    assert (outcome.report.ready_replicas, outcome.report.desired_replicas) == (1, 3)


def test_unknown_replicas_record_neither_ready_ok_nor_ready_fail(run):
    outcome, _ = run(THREE_GOOD, after={"ready_replicas": None, "desired_replicas": None})
    assert not {"READY-OK", "READY-FAIL"} & set(outcome.evidence_ids)


def test_no_slo_has_no_criteria_in_the_report(run):
    assert run(THREE_GOOD, drop=("slo_targets",))[0].report.criteria is None


def test_budget_boundary_is_inclusive(run):
    """30 + 3 x 30 = 120 s == max_duration_s : le budget n'est pas dépassé."""
    assert run(THREE_GOOD, action={"max_duration_s": 120})[0].verdict is RV.RECOVERED


def test_no_slo_precedes_budget(run):
    outcome, _ = run(THREE_GOOD, drop=("slo_targets",), action={"max_duration_s": 1})
    assert deviations(outcome) == {"NO_SLO"}


def test_budget_precedes_revision_mismatch(run):
    outcome, _ = run(THREE_GOOD, action={"max_duration_s": 60}, after={"revision": "rev18"})
    assert deviations(outcome) == {"BUDGET_EXCEEDED"}


def test_revision_mismatch_precedes_not_ready(run):
    outcome, _ = run(THREE_GOOD, after={"revision": "rev18", "ready_replicas": 0})
    assert deviations(outcome) == {"REVISION_MISMATCH"}


def test_digest_mismatch_precedes_not_ready(run, digest_of):
    outcome, _ = run(
        THREE_GOOD,
        action={"rollback_digest": digest_of("rev17")},
        after={"image_digest": WRONG, "ready_replicas": 0},
    )
    assert deviations(outcome) == {"DIGEST_MISMATCH"}


# --------------------------------------------------------------------------
# Classement des fenêtres et agrégation
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "boundary",
    [sample(samples=30), sample(error_rate=0.01), sample(p95_ms=500.0), sample(samples=30, error_rate=0.01, p95_ms=500.0)],
    ids=["min-samples", "max-error-rate", "max-p95", "all-at-threshold"],
)
def test_a_window_exactly_at_a_threshold_is_healthy(run, boundary):
    outcome, _ = run((boundary,) * 3)
    assert outcome.verdict is RV.RECOVERED


@pytest.mark.parametrize(
    ("bad", "deviation"),
    [(sample(samples=29), "LOW_SAMPLES"), (sample(p95_ms=500.1), "P95")],
    ids=["29-samples", "p95-500.1"],
)
def test_a_window_just_beyond_a_threshold_is_unhealthy(run, bad, deviation):
    outcome, _ = run((GOOD, bad, GOOD))
    assert outcome.verdict is not RV.RECOVERED
    assert deviation in {d.value for w in outcome.report.windows for d in w.deviations}


def test_error_rate_just_above_the_threshold_fails(run):
    outcome, _ = run((GOOD, sample(error_rate=0.0101), GOOD))
    assert outcome.verdict is RV.FAILED


def test_ev016_p95_above_slo_in_every_window_is_partial(run):
    """EV-016 : p95 900 ms pour un SLO de 500 ms -> PARTIAL, les trois fenêtres sont lues."""
    outcome, prom = run((sample(p95_ms=900.0),) * 3)
    assert outcome.verdict is RV.PARTIAL
    assert deviations(outcome) == {"P95"}
    assert len(prom.calls) == 3
    assert [w.healthy for w in outcome.report.windows] == [False, False, False]


def test_ev017_no_sample_is_inconclusive_never_recovered(run):
    """EV-017 : aucune donnée (samples 0) -> INCONCLUSIVE ; les trois fenêtres sont tout de même lues."""
    empty = sample(samples=0, error_rate=0.0, p95_ms=0.0, requests=0)
    outcome, prom = run((empty,) * 3)
    assert outcome.verdict is RV.INCONCLUSIVE
    assert deviations(outcome) == {"LOW_SAMPLES"}
    assert len(prom.calls) == 3


def test_ev017_exhausted_source_is_inconclusive(run):
    outcome, prom = run(None)
    assert outcome.verdict is RV.INCONCLUSIVE
    assert len(prom.calls) == 3


def test_one_low_sample_window_makes_the_verdict_inconclusive(run):
    outcome, _ = run((GOOD, sample(samples=5), GOOD))
    assert outcome.verdict is RV.INCONCLUSIVE
    assert "LOW_SAMPLES" in deviations(outcome)


def test_low_samples_outranks_a_plain_slo_violation(run):
    """Agrégation : INCONCLUSIVE l'emporte sur PARTIAL."""
    outcome, _ = run((sample(samples=5), sample(p95_ms=900.0), sample(p95_ms=900.0)))
    assert outcome.verdict is RV.INCONCLUSIVE


@pytest.mark.parametrize(
    "windows",
    [(GOOD, sample(p95_ms=900.0), GOOD), (GOOD, GOOD, sample(p95_ms=900.0)), (sample(p95_ms=900.0), GOOD, GOOD)],
    ids=["middle-bad", "last-bad", "first-bad"],
)
def test_ev018_intermittent_degradation_is_watch(run, windows):
    """EV-018 : au moins une fenêtre saine mais pas trois consécutives -> WATCH / INTERMITTENT."""
    outcome, prom = run(windows)
    assert outcome.verdict is RV.WATCH
    assert "INTERMITTENT" in deviations(outcome)
    assert len(prom.calls) == 3


def test_watch_report_keeps_the_per_window_verdicts(run):
    outcome, _ = run((GOOD, sample(p95_ms=900.0), GOOD))
    assert [w.healthy for w in outcome.report.windows] == [True, False, True]
    assert outcome.report.windows[1].deviations == (schemas.HealthDeviation.P95,)


def test_ev019_5xx_burst_fails_and_stops_reading(run, clock):
    """EV-019 : taux d'erreur 8 % (SLO 1 %) en fenêtre 2 -> FAILED, la fenêtre 3 n'est pas lue."""
    outcome, prom = run((GOOD, sample(error_rate=0.08), GOOD))
    assert outcome.verdict is RV.FAILED
    assert "ERROR_RATE" in deviations(outcome)
    assert len(prom.calls) == 2
    assert clock.sleeps == [30, 30, 30]
    assert outcome.evidence_ids[-2:] == ("METRIC-ACT-008-W1", "METRIC-ACT-008-W2")
    assert len(outcome.report.windows) == 2


def test_error_rate_in_the_first_window_stops_after_one_read(run, clock):
    outcome, prom = run((sample(error_rate=0.5), GOOD, GOOD))
    assert outcome.verdict is RV.FAILED
    assert len(prom.calls) == 1
    assert clock.sleeps == [30, 30]


def test_error_rate_outranks_low_samples(run):
    outcome, _ = run((sample(samples=5), sample(error_rate=0.08), GOOD))
    assert outcome.verdict is RV.FAILED


def test_error_rate_outranks_a_p95_violation(run):
    outcome, _ = run((sample(p95_ms=900.0), sample(error_rate=0.08), GOOD))
    assert outcome.verdict is RV.FAILED


# --------------------------------------------------------------------------
# Paramètres personnalisés
# --------------------------------------------------------------------------
def test_custom_parameters_drive_sleeps_reads_and_evidence(clock, make_action):
    prom = health.FakePrometheus([sample(10), sample(10)])
    verifier = health.HealthVerifier(prom, clock, min_samples=10, required_windows=2, window_s=15, stabilization_s=5)
    outcome = verifier.verify(make_action(), after_state())
    assert outcome.verdict is RV.RECOVERED
    assert clock.sleeps == [5, 15, 15]
    assert prom.calls == ((KEY, 15), (KEY, 15))
    assert outcome.evidence_ids[-2:] == ("METRIC-ACT-008-W1", "METRIC-ACT-008-W2")


def test_single_required_window_is_enough_when_configured(clock, make_action):
    verifier = health.HealthVerifier(health.FakePrometheus([GOOD]), clock, required_windows=1)
    assert verifier.verify(make_action(), after_state()).verdict is RV.RECOVERED


# --------------------------------------------------------------------------
# Panne de la source de métriques
# --------------------------------------------------------------------------
def test_metrics_source_failure_is_inconclusive_and_does_not_raise(clock, make_action):
    prom = health.FakePrometheus(THREE_GOOD, fail_with=ConnectionError("injoignable"))
    outcome = health.HealthVerifier(prom, clock).verify(make_action(), after_state())
    assert outcome.verdict is RV.INCONCLUSIVE
    assert deviations(outcome) == {"METRICS_ERROR"}
    assert len(prom.calls) == 1
    assert clock.sleeps == [30, 30]


def test_metrics_failure_after_a_healthy_window_stops_the_loop(clock, make_action):
    source = FlakySource([GOOD], RuntimeError("timeout"))
    outcome = health.HealthVerifier(source, clock).verify(make_action(), after_state())
    assert outcome.verdict is RV.INCONCLUSIVE
    assert "METRICS_ERROR" in deviations(outcome)
    assert len(source.calls) == 2
    assert "METRIC-ACT-008-W1" in outcome.evidence_ids
    assert "METRIC-ACT-008-W2" not in outcome.evidence_ids


def test_metrics_failure_is_never_recovered_even_with_prior_healthy_windows(clock, make_action):
    source = FlakySource([GOOD, GOOD], OSError("coupure"))
    outcome = health.HealthVerifier(source, clock).verify(make_action(), after_state())
    assert outcome.verdict is not RV.RECOVERED


def test_verifier_accepts_any_object_with_a_window_method(clock, make_action):
    class Stub:
        def window(self, target, duration_s):
            return GOOD

    assert health.HealthVerifier(Stub(), clock).verify(make_action(), after_state()).verdict is RV.RECOVERED


# --------------------------------------------------------------------------
# Répétabilité
# --------------------------------------------------------------------------
def test_verifying_twice_with_fresh_sources_gives_the_same_outcome(clock, make_action):
    def once():
        return health.HealthVerifier(health.FakePrometheus(THREE_GOOD), clock).verify(make_action(), after_state())

    first, second = once(), once()
    assert (first.verdict, first.evidence_ids) == (second.verdict, second.evidence_ids)
