"""Playbooks ``canary_rollout`` (S03) et ``canary_abort`` (compensation) — phase RED.

Correspondance ``notes/evals.md`` :
- EV-024 : canary sain 5 -> 20 -> 100 promu, paliers dans l'ordre, une attente et une fenêtre par palier ;
- EV-025 : volume insuffisant -> PAUSED, jamais de promotion ;
- EV-022 : garde-fou violé -> ABORTED (le playbook ne compense pas ; la décision revient à l'exécuteur) ;
- EV-023 : ``canary_abort`` défait ce qui doit l'être, en une seule mutation.

Convention de lecture (D-031 §1) : une seule fenêtre ``ctx.metrics.window(target, monitor_sec)`` par palier.
Ici la source ``FakePrometheus`` est dédiée au canary : la fenêtre ``i`` juge le palier ``i``.
Le plan de ``CANARY_BAD`` est 5 % / 60 s, 20 % / 60 s, 100 % / 120 s (total 240 s <= 600 s).
Aucune attente réelle : ``FakeClock`` enregistre les ``sleep``.
"""

from __future__ import annotations

import dataclasses
from datetime import timedelta
from types import MappingProxyType

import pytest

from a5 import health
from a5.adapters.base import InfraPermanentError, InfraUncertainError, PreconditionFailedError
from a5.adapters.mock import MockInfrastructureAdapter
from a5.fixtures import load_fixture
from a5.playbooks import (
    COMPENSATIONS,
    REGISTRY,
    CompensationSpec,
    PlaybookContext,
    PlaybookNotAllowedError,
    PlaybookOutcome,
    PlaybookSpec,
    canary_abort,
    canary_rollout,
    get,
    is_allowed,
    rollback_deployment,
)
from a5.schemas import ActionType, CanaryDecision, HealthDeviation, MetricsSample, ReasonCode

CD = CanaryDecision
HD = HealthDeviation
KEY = "staging/mlops/prediction-api"
TOKEN = 7


def sample(samples=60, requests=600, error_rate=0.004, p95_ms=320.0) -> MetricsSample:
    return MetricsSample(samples=samples, requests=requests, error_rate=error_rate, p95_ms=p95_ms)


GOOD = sample()
BAD_ERR = sample(error_rate=0.08)
BAD_P95 = sample(p95_ms=950.0)


class Rig:
    """Banc : adaptateur simulé, horloge, source de métriques dédiée et contexte du playbook."""

    def __init__(self, clock, live, make_action, windows, *, deadline=None, lock_alive=None, infra=None, **overrides):
        self.action = make_action("CANARY_BAD", **overrides)
        self.live = live
        self.clock = clock
        self.infra = infra or MockInfrastructureAdapter(live)
        self.prom = health.FakePrometheus(windows)
        self.lock_calls = 0
        self._lock_alive = lock_alive

        def alive() -> bool:
            self.lock_calls += 1
            return True if self._lock_alive is None else self._lock_alive()

        self.ctx = PlaybookContext(
            clock=clock,
            metrics=self.prom,
            deadline=deadline if deadline is not None else clock.now() + timedelta(seconds=600),
            lock_alive=alive,
        )

    def run(self, token=TOKEN):
        return canary_rollout(self.action, self.live, self.infra, token, ctx=self.ctx)


@pytest.fixture
def rig(clock, canary_live, make_action):
    def _rig(windows, **kw):
        return Rig(clock, canary_live, make_action, windows, **kw)

    return _rig


def percents(infra):
    return [r.percent for r in infra.mutation_log]


# --------------------------------------------------------------------------
# Registre, contexte, allowlist
# --------------------------------------------------------------------------
def test_registry_exposes_canary_rollout():
    spec = REGISTRY["canary_rollout"]
    assert isinstance(spec, PlaybookSpec)
    assert spec.action_type == ActionType.CANARY_ROLLOUT
    assert spec.allowed_params == frozenset()
    assert spec.run is canary_rollout


def test_canary_rollout_is_allowed_only_for_its_action_type():
    assert is_allowed("canary_rollout", ActionType.CANARY_ROLLOUT) is True
    assert is_allowed("canary_rollout", ActionType.ROLLBACK_DEPLOYMENT) is False
    assert is_allowed("canary_rollout", ActionType.CANARY_ROLLOUT, {"force": True}) is False


def test_canary_abort_is_not_a_main_playbook():
    """D-031 §2 : la compensation n'est pas exécutable comme action principale."""
    assert "canary_abort" not in REGISTRY
    assert is_allowed("canary_abort", ActionType.CANARY_ROLLOUT) is False
    with pytest.raises(PlaybookNotAllowedError):
        get("canary_abort")


def test_compensations_registry_is_read_only_and_closed():
    assert isinstance(COMPENSATIONS, MappingProxyType)
    assert set(COMPENSATIONS) == {"canary_abort", "config_revert"}  # config_revert : saga S09 (D-036)
    with pytest.raises(TypeError):
        COMPENSATIONS["evil"] = COMPENSATIONS["canary_abort"]  # type: ignore[index]


def test_canary_abort_spec_contents():
    spec = COMPENSATIONS["canary_abort"]
    assert isinstance(spec, CompensationSpec)
    assert spec.action_type == ActionType.CANARY_ROLLOUT
    assert spec.allowed_params == frozenset()
    assert spec.run is canary_abort


def test_compensation_spec_is_frozen():
    with pytest.raises(dataclasses.FrozenInstanceError):
        COMPENSATIONS["canary_abort"].allowed_params = frozenset({"x"})  # type: ignore[misc]


def test_playbook_context_is_a_frozen_dataclass(clock):
    ctx = PlaybookContext(clock=clock, metrics=None, deadline=clock.now(), lock_alive=lambda: True)
    assert dataclasses.is_dataclass(ctx)
    with pytest.raises(dataclasses.FrozenInstanceError):
        ctx.metrics = health.FakePrometheus([])  # type: ignore[misc]


def test_playbook_outcome_has_no_canary_by_default():
    out = PlaybookOutcome(applied=False, reason_code=None, before_revision=None, after_revision=None)
    assert out.canary is None


def test_rollback_deployment_ignores_the_context(make_action, clock):
    live = load_fixture("AUTH_VALID").live_state
    ctx = PlaybookContext(clock=clock, metrics=None, deadline=clock.now(), lock_alive=lambda: False)
    infra = MockInfrastructureAdapter(live)
    out = rollback_deployment(make_action(), live, infra, 7, ctx=ctx)
    assert (out.applied, out.canary, out.evidence_ids) == (True, None, ("MUT-7", "RB-ACT-008-7"))
    assert infra.mutations == 1


# --------------------------------------------------------------------------
# EV-024 : canary sain 5 -> 20 -> 100
# --------------------------------------------------------------------------
def test_ev024_healthy_canary_is_promoted(rig):
    r = rig([GOOD] * 3)
    out = r.run()
    assert out.applied is True
    assert out.canary.decision is CD.PROMOTED
    assert (out.canary.applied_steps, out.canary.last_percent) == (3, 100)
    assert out.reason_code is None


def test_ev024_steps_are_applied_in_order_with_the_token(rig):
    r = rig([GOOD] * 3)
    r.run()
    assert percents(r.infra) == [5, 20, 100]
    assert {rec.fencing_token for rec in r.infra.mutation_log} == {TOKEN}
    assert r.infra.mutations == 3


def test_ev024_each_step_waits_its_monitoring_time(rig):
    r = rig([GOOD] * 3)
    r.run()
    assert r.clock.sleeps == [60, 60, 120]


def test_ev024_each_step_reads_one_window_of_its_duration(rig):
    r = rig([GOOD] * 3)
    r.run()
    assert r.prom.calls == ((KEY, 60), (KEY, 60), (KEY, 120))


def test_ev024_step_results_describe_the_plan(rig):
    out = rig([GOOD] * 3).run()
    steps = out.canary.steps
    assert [(s.percent, s.monitor_sec, s.healthy) for s in steps] == [(5, 60, True), (20, 60, True), (100, 120, True)]
    assert all(s.sample == GOOD and s.deviations == () for s in steps)


def test_ev024_promotion_changes_the_stable_version(rig):
    r = rig([GOOD] * 3)
    r.run()
    assert (r.infra.state.revision, r.infra.state.image_digest) == ("rev19", r.action.image_digest)
    assert r.infra.state.canary_percent is None


def test_ev024_returns_before_and_after_revisions(rig):
    out = rig([GOOD] * 3).run()
    assert (out.before_revision, out.after_revision) == ("rev18", "rev19")


def test_ev024_evidence_chains_mutation_and_step_proofs(rig):
    out = rig([GOOD] * 3).run()
    assert out.evidence_ids == (
        "MUT-7-5", "CANARY-5", "MUT-7-20", "CANARY-20", "MUT-7-100", "CANARY-100", "CANARY-PROMOTED",
    )


def test_ev024_outcome_evidence_is_also_carried_by_the_canary_object(rig):
    out = rig([GOOD] * 3).run()
    assert out.canary.evidence_ids[-1] == "CANARY-PROMOTED"


def test_ev024_first_step_uses_the_expected_resource_version_of_the_action(rig, canary_live):
    r = rig([GOOD] * 3, infra=MockInfrastructureAdapter(canary_live.model_copy(update={"resource_version": "9999"})))
    with pytest.raises(PreconditionFailedError):
        r.run()
    assert r.infra.mutations == 0


def test_ev024_later_steps_chain_the_current_resource_version(rig):
    r = rig([GOOD] * 3)
    r.run()
    assert r.infra.state.resource_version == "4714"


def test_ev024_external_change_between_steps_pauses_with_a_write_failure_proof(rig):
    r = rig([GOOD] * 3)
    real = r.prom.window

    def tamper(target, duration_s):
        if len(r.prom.calls) == 0:  # lecture du palier 1, juste après son écriture : un tiers modifie la ressource
            r.infra.set_live(r.infra.state.model_copy(update={"resource_version": "9999"}))
        return real(target, duration_s)

    r.prom.window = tamper  # type: ignore[method-assign]
    out = r.run()
    assert out.canary.decision is CD.PAUSED
    assert "CANARY-WRITE-FAILED-20" in out.evidence_ids
    assert r.infra.mutations == 1


def test_ev024_boundary_values_equal_to_the_slo_are_healthy(rig):
    edge = sample(error_rate=0.01, p95_ms=500.0)
    out = rig([edge] * 3).run()
    assert out.canary.decision is CD.PROMOTED


def test_ev024_exact_minimum_volume_is_enough(rig):
    edge = sample(samples=health.MIN_SAMPLES, requests=health.MIN_REQUESTS)
    assert rig([edge] * 3).run().canary.decision is CD.PROMOTED


# --------------------------------------------------------------------------
# EV-022 : garde-fou violé -> ABORTED
# --------------------------------------------------------------------------
def test_ev022_error_rate_above_slo_aborts_at_the_first_unhealthy_window(rig):
    r = rig([GOOD, BAD_ERR, GOOD])
    out = r.run()
    assert out.canary.decision is CD.ABORTED
    assert [(s.percent, s.healthy) for s in out.canary.steps] == [(5, True), (20, False)]
    assert out.canary.steps[-1].deviations == (HD.ERROR_RATE,)
    assert (out.canary.applied_steps, out.canary.last_percent) == (2, 20)


def test_ev022_abort_stops_the_rollout_and_never_reads_a_third_window(rig):
    r = rig([GOOD, BAD_ERR, GOOD])
    r.run()
    assert percents(r.infra) == [5, 20]
    assert len(r.prom.calls) == 2
    assert r.clock.sleeps == [60, 60]


def test_ev022_abort_leaves_the_canary_in_place_and_the_stable_version_unchanged(rig):
    r = rig([GOOD, BAD_ERR])
    r.run()
    assert (r.infra.state.revision, r.infra.state.canary_percent) == ("rev18", 20)


def test_ev022_aborted_outcome_is_applied_and_has_the_decision_proof(rig):
    out = rig([GOOD, BAD_ERR]).run()
    assert out.applied is True
    assert out.evidence_ids[-3:] == ("MUT-7-20", "CANARY-20", "CANARY-ABORTED")
    assert (out.before_revision, out.after_revision) == ("rev18", "rev18")


def test_ev022_p95_above_slo_aborts(rig):
    out = rig([BAD_P95]).run()
    assert out.canary.decision is CD.ABORTED
    assert out.canary.steps[0].deviations == (HD.P95,)


def test_ev022_error_rate_and_p95_are_both_reported(rig):
    out = rig([sample(error_rate=0.08, p95_ms=950.0)]).run()
    assert out.canary.decision is CD.ABORTED
    assert set(out.canary.steps[0].deviations) == {HD.ERROR_RATE, HD.P95}


def test_ev022_abort_at_the_first_step_is_one_mutation(rig):
    r = rig([BAD_ERR])
    out = r.run()
    assert (out.canary.applied_steps, out.canary.last_percent, r.infra.mutations) == (1, 5, 1)


def test_ev022_guardrail_violation_wins_over_low_volume(rig):
    """D-031 §1 : ABORTED prioritaire sur PAUSED, même si la fenêtre est trop maigre."""
    thin_and_bad = sample(samples=1, requests=1, error_rate=0.5)
    out = rig([thin_and_bad]).run()
    assert out.canary.decision is CD.ABORTED


def test_ev022_playbook_itself_never_compensates(rig):
    r = rig([GOOD, BAD_ERR])
    r.run()
    assert "restore_revision" not in r.infra.calls
    assert percents(r.infra) == [5, 20]


# --------------------------------------------------------------------------
# EV-025 : volume insuffisant -> PAUSED
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "thin",
    [sample(samples=health.MIN_SAMPLES - 1), sample(requests=health.MIN_REQUESTS - 1), sample(samples=0, requests=0)],
    ids=["samples", "requests", "empty"],
)
def test_ev025_low_volume_pauses(rig, thin):
    out = rig([thin]).run()
    assert out.canary.decision is CD.PAUSED
    assert HD.LOW_SAMPLES in out.canary.steps[-1].deviations
    assert out.canary.steps[-1].healthy is False


def test_ev025_pause_never_advances_to_the_next_step(rig):
    r = rig([GOOD, sample(samples=5), GOOD])
    out = r.run()
    assert percents(r.infra) == [5, 20]
    assert len(r.prom.calls) == 2
    assert out.canary.last_percent == 20


def test_ev025_pause_does_not_promote(rig):
    r = rig([sample(samples=5)])
    out = r.run()
    assert (r.infra.state.revision, r.infra.state.canary_percent) == ("rev18", 5)
    assert out.canary.decision is not CD.PROMOTED
    assert out.after_revision == "rev18"


def test_ev025_paused_outcome_is_applied_with_the_decision_proof(rig):
    out = rig([sample(samples=5)]).run()
    assert out.applied is True
    assert out.evidence_ids[-1] == "CANARY-PAUSED"


# --------------------------------------------------------------------------
# PAUSED : source de métriques défaillante
# --------------------------------------------------------------------------
def test_metrics_exception_pauses_with_metrics_error(rig, clock, canary_live, make_action):
    r = Rig(clock, canary_live, make_action, [])
    r.ctx = dataclasses.replace(r.ctx, metrics=health.FakePrometheus([], fail_with=RuntimeError("prometheus down")))
    out = r.run()
    assert out.canary.decision is CD.PAUSED
    last = out.canary.steps[-1]
    assert (last.sample, last.healthy, last.deviations) == (None, False, (HD.METRICS_ERROR,))
    assert r.infra.mutations == 1


def test_invalid_sample_pauses_with_metrics_error(rig):
    broken = MetricsSample.model_construct(samples=60, requests=600, error_rate=0.0, p95_ms=float("nan"))
    out = rig([broken]).run()
    assert out.canary.decision is CD.PAUSED
    assert out.canary.steps[-1].deviations == (HD.METRICS_ERROR,)
    assert out.canary.steps[-1].sample is None


# --------------------------------------------------------------------------
# PAUSED : échéance et verrou
# --------------------------------------------------------------------------
def test_deadline_too_short_for_the_first_step_pauses_before_any_mutation(rig, clock):
    r = rig([GOOD] * 3, deadline=clock.now() + timedelta(seconds=59))
    out = r.run()
    assert out.canary.decision is CD.PAUSED
    assert out.applied is False
    assert (out.canary.applied_steps, r.infra.mutations) == (0, 0)
    assert (r.clock.sleeps, r.prom.calls, r.infra.calls) == ([], (), ())
    assert out.canary.steps[-1].deviations == (HD.DEADLINE,)


def test_deadline_equal_to_the_end_of_the_step_is_allowed(rig, clock):
    """``now + monitor_sec > deadline`` est strict : l'égalité passe, le palier suivant est bloqué."""
    r = rig([GOOD] * 3, deadline=clock.now() + timedelta(seconds=60))
    out = r.run()
    assert (r.infra.mutations, out.canary.applied_steps) == (1, 1)
    assert out.canary.decision is CD.PAUSED
    assert out.canary.steps[-1].percent == 20
    assert out.canary.steps[-1].deviations == (HD.DEADLINE,)


def test_deadline_is_checked_before_the_write_of_the_blocked_step(rig, clock):
    r = rig([GOOD] * 3, deadline=clock.now() + timedelta(seconds=100))
    r.run()
    assert percents(r.infra) == [5]
    assert r.clock.sleeps == [60]


def test_lost_lock_pauses_from_the_second_step(rig):
    r = rig([GOOD] * 3, lock_alive=lambda: False)
    out = r.run()
    assert out.canary.decision is CD.PAUSED
    assert percents(r.infra) == [5]
    assert out.canary.steps[-1].percent == 20
    assert out.canary.steps[-1].deviations == (HD.LOCK_LOST,)


def test_lock_is_not_polled_before_the_first_step(rig):
    r = rig([GOOD] * 3, lock_alive=lambda: False)
    r.run()
    assert r.lock_calls == 1  # uniquement au palier 2


def test_lock_is_polled_once_per_later_step(rig):
    r = rig([GOOD] * 3)
    r.run()
    assert r.lock_calls == 2


def test_lock_loss_wins_over_the_deadline(rig, clock):
    r = rig([GOOD] * 3, lock_alive=lambda: False, deadline=clock.now() + timedelta(seconds=60))
    out = r.run()
    assert out.canary.steps[-1].deviations == (HD.LOCK_LOST,)


# --------------------------------------------------------------------------
# Préconditions : refus avant toute mutation
# --------------------------------------------------------------------------
def test_missing_context_is_denied_without_any_effect(canary_live, make_action):
    infra = MockInfrastructureAdapter(canary_live)
    out = canary_rollout(make_action("CANARY_BAD"), canary_live, infra, TOKEN)
    assert (out.applied, out.reason_code, out.canary) == (False, ReasonCode.DENIED, None)
    assert out.evidence_ids == ("CANARY-NO-METRICS",)
    assert (infra.calls, infra.mutations) == ((), 0)


def test_missing_metrics_source_is_denied_without_any_effect(clock, canary_live, make_action):
    infra = MockInfrastructureAdapter(canary_live)
    ctx = PlaybookContext(clock=clock, metrics=None, deadline=clock.now() + timedelta(seconds=600), lock_alive=lambda: True)
    out = canary_rollout(make_action("CANARY_BAD"), canary_live, infra, TOKEN, ctx=ctx)
    assert (out.applied, out.reason_code) == (False, ReasonCode.DENIED)
    assert out.evidence_ids == ("CANARY-NO-METRICS",)
    assert (infra.calls, infra.mutations, clock.sleeps) == ((), 0, [])


def test_missing_slo_is_denied_without_any_effect(clock, canary_live, make_action):
    r = Rig(clock, canary_live, make_action, [GOOD] * 3)
    r.action = make_action("CANARY_BAD", drop=("slo_targets",))
    out = r.run()
    assert (out.applied, out.reason_code, out.canary) == (False, ReasonCode.DENIED, None)
    assert out.evidence_ids == ("CANARY-NO-SLO",)
    assert (r.infra.calls, r.infra.mutations, r.prom.calls, clock.sleeps) == ((), 0, (), [])


# --------------------------------------------------------------------------
# Erreurs d'écriture
# --------------------------------------------------------------------------
def test_permanent_error_on_the_first_step_propagates(canary_live, rig):
    r = rig([GOOD] * 3, infra=MockInfrastructureAdapter(canary_live, fail_on={1: InfraPermanentError("refus")}))
    with pytest.raises(InfraPermanentError):
        r.run()
    assert r.infra.mutations == 0
    assert r.prom.calls == ()


def test_permanent_error_on_a_later_step_pauses_with_a_proof(canary_live, rig):
    r = rig([GOOD] * 3, infra=MockInfrastructureAdapter(canary_live, fail_on={2: InfraPermanentError("refus")}))
    out = r.run()
    assert out.canary.decision is CD.PAUSED
    assert out.applied is True
    assert out.evidence_ids[-2:] == ("CANARY-WRITE-FAILED-20", "CANARY-PAUSED")
    assert (r.infra.mutations, out.canary.applied_steps) == (1, 1)


def test_permanent_error_on_a_later_step_does_not_retry(canary_live, rig):
    r = rig([GOOD] * 3, infra=MockInfrastructureAdapter(canary_live, fail_on={2: InfraPermanentError("refus")}))
    r.run()
    assert r.infra.calls.count("set_traffic") == 2


@pytest.mark.parametrize("k", [1, 2], ids=["first-step", "later-step"])
def test_uncertain_error_propagates_whatever_the_step(canary_live, rig, k):
    r = rig([GOOD] * 3, infra=MockInfrastructureAdapter(canary_live, fail_after_on={k: InfraUncertainError("coupure")}))
    with pytest.raises(InfraUncertainError):
        r.run()
    assert r.infra.mutations == k


# --------------------------------------------------------------------------
# canary_abort : compensation en une seule mutation
# --------------------------------------------------------------------------
def _in_progress(canary_live, make_action, percent=20):
    action = make_action("CANARY_BAD")
    infra = MockInfrastructureAdapter(canary_live)
    infra.set_traffic(
        action.target, percent, image_digest=action.image_digest, fencing_token=1, expected_resource_version="4711"
    )
    return action, infra


def _promoted(canary_live, make_action):
    action = make_action("CANARY_BAD")
    infra = MockInfrastructureAdapter(canary_live)
    for pct in (5, 100):
        infra.set_traffic(
            action.target, pct, image_digest=action.image_digest, fencing_token=1,
            expected_resource_version=infra.state.resource_version,
        )
    return action, infra


def test_ev023_abort_removes_a_canary_in_progress_with_one_mutation(canary_live, make_action):
    action, infra = _in_progress(canary_live, make_action)
    before_mutations = infra.mutations
    out = canary_abort(action, canary_live, infra.state, infra, 2)
    assert out.applied is True
    assert infra.mutations == before_mutations + 1
    assert infra.mutation_log[-1].percent == 0
    assert (infra.state.canary_percent, infra.state.revision) == (None, "rev18")


def test_ev023_abort_restores_the_stable_digest_untouched(canary_live, make_action):
    action, infra = _in_progress(canary_live, make_action)
    canary_abort(action, canary_live, infra.state, infra, 2)
    assert infra.state.image_digest == canary_live.image_digest


def test_ev023_abort_reports_the_stable_revision(canary_live, make_action):
    action, infra = _in_progress(canary_live, make_action)
    out = canary_abort(action, canary_live, infra.state, infra, 2)
    assert (out.before_revision, out.after_revision) == ("rev18", "rev18")


def test_ev023_abort_uses_the_current_resource_version(canary_live, make_action):
    """Si la ressource a changé depuis la lecture ``current``, la précondition échoue sans mutation."""
    action, infra = _in_progress(canary_live, make_action)
    stale = infra.state.model_copy(update={"resource_version": "1"})
    before_mutations = infra.mutations
    with pytest.raises(PreconditionFailedError):
        canary_abort(action, canary_live, stale, infra, 2)
    assert infra.mutations == before_mutations


def test_ev023_abort_of_a_promoted_canary_restores_the_previous_revision(canary_live, make_action):
    action, infra = _promoted(canary_live, make_action)
    before_mutations = infra.mutations
    out = canary_abort(action, canary_live, infra.state, infra, 2)
    assert out.applied is True
    assert infra.mutations == before_mutations + 1
    assert infra.mutation_log[-1].method == "restore_revision"
    assert (infra.state.revision, infra.state.image_digest) == ("rev18", canary_live.image_digest)
    assert out.after_revision == "rev18"


def test_ev023_abort_of_a_promoted_canary_without_known_stable_digest_does_nothing(canary_live, make_action):
    action, infra = _promoted(canary_live, make_action)
    before = canary_live.model_copy(update={"image_digest": None})
    before_mutations = infra.mutations
    out = canary_abort(action, before, infra.state, infra, 2)
    assert out.applied is False
    assert infra.mutations == before_mutations


def test_abort_with_nothing_to_undo_does_nothing(canary_live, make_action):
    action = make_action("CANARY_BAD")
    infra = MockInfrastructureAdapter(canary_live)
    out = canary_abort(action, canary_live, infra.state, infra, 2)
    assert out.applied is False
    assert (infra.calls, infra.mutations) == ((), 0)
