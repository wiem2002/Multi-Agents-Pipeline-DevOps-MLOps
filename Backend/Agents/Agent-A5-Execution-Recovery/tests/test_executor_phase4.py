"""Exécuteur de bout en bout avec le canary progressif (S03) — phase RED.

Correspondance ``notes/evals.md`` :
- EV-024 : canary sain 5 -> 20 -> 100 promu, paliers dans l'ordre, une attente par palier, puis S05 ;
- EV-025 : volume insuffisant -> PAUSED (HUMAN_REVIEW, INCONCLUSIVE), pas de promotion, S05 non appelé ;
- EV-022 : canary dégradé sans compensation préautorisée -> arrêt + escalade, **pas de rollback** ;
- EV-023 : canary dégradé avec compensation préautorisée -> ``canary_abort`` exécuté puis vérifié par S05.

Ordre de consommation des fenêtres sur la source partagée (``make_env(health=True)`` : même
``FakePrometheus`` pour le canary et pour S05, D-031 §1) : le canary lit **une** fenêtre par
palier franchi (60, 60, 120 s) ; S05 lit ensuite trois fenêtres de 30 s, après 30 s de
stabilisation ; une vérification de compensation en lit trois de plus. Les listes ``metrics`` des
tests sont donc ``[fenêtres canary..., fenêtres S05...]``. Les tests qui n'ont pas besoin de S05 réel
utilisent ``canary_metrics=`` (source dédiée) et un ``StaticVerifier``.

Les preuves portent sur les effets : ``infra.mutations`` / ``mutation_log`` (``percent``),
``prometheus.calls``, ``clock.sleeps`` et les transitions ``store.events``.
Les scénarios dérivent de ``CANARY_BAD`` + ``canary_live`` (digest et replicas de rev18), sans nouvelle fixture.
"""

from __future__ import annotations

import itertools
import time

import pytest
from conftest import StaticVerifier

from a5.adapters.base import InfraPermanentError, InfraUncertainError
from a5.adapters.mock import MockInfrastructureAdapter
from a5.fixtures import load_fixture
from a5.schemas import AuditStatus, MetricsSample, OperationStatus, ReasonCode, RecoveryVerdict

OS = OperationStatus
RC = ReasonCode
RV = RecoveryVerdict
KEY = "staging/mlops/prediction-api"
OP = "OP-000001"
COMP = {
    "compensation_pre_authorized": True,
    "compensation_steps": [{"playbook_id": "canary_abort", "params": {}}],
}


def sample(samples=60, requests=600, error_rate=0.004, p95_ms=320.0) -> MetricsSample:
    return MetricsSample(samples=samples, requests=requests, error_rate=error_rate, p95_ms=p95_ms)


OK = sample()
BAD_ERR = sample(error_rate=0.08, p95_ms=950.0)
LOW = sample(samples=5, requests=50)
S05_OK = sample(samples=120, requests=1200, error_rate=0.002, p95_ms=310.0)
S05_ERR = sample(samples=120, requests=1200, error_rate=0.08, p95_ms=310.0)
S05_P95 = sample(samples=120, requests=1200, error_rate=0.002, p95_ms=900.0)


def percents(env):
    return [r.percent for r in env.infra.mutation_log]


def set_traffic_calls(env):
    return env.infra.calls.count("set_traffic")


def on_window(env, fn):
    """Appelle ``fn(n)`` (n = 1, 2, ...) avant chaque lecture de fenêtre du canary (simule un événement externe)."""
    prom = env.extras.get("canary_prometheus") or env.extras["prometheus"]
    real = prom.window
    counter = itertools.count(1)

    def wrapped(target, duration_s):
        fn(next(counter))
        return real(target, duration_s)

    prom.window = wrapped


def states(env):
    return env.store.events(OP)


# --------------------------------------------------------------------------
# EV-024 : canary sain
# --------------------------------------------------------------------------
@pytest.fixture
def healthy(make_canary_env):
    return make_canary_env(metrics=[OK] * 3 + [S05_OK] * 3)


def test_ev024_healthy_canary_is_promoted_and_recovered(healthy):
    result = healthy.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.RECOVERED, None, RV.RECOVERED)
    assert result.audit_status is AuditStatus.DELIVERED


def test_ev024_steps_are_applied_in_order_as_three_mutations(healthy):
    healthy.execute()
    assert healthy.infra.mutations == 3
    assert percents(healthy) == [5, 20, 100]
    assert {r.fencing_token for r in healthy.infra.mutation_log} == {1}


def test_ev024_each_step_waits_then_s05_stabilizes_and_observes(healthy):
    healthy.execute()
    assert healthy.clock.sleeps == [60, 60, 120, 30, 30, 30, 30]


def test_ev024_canary_reads_one_window_per_step_then_s05_reads_three(healthy):
    healthy.execute()
    assert healthy.extras["prometheus"].calls == ((KEY, 60), (KEY, 60), (KEY, 120)) + ((KEY, 30),) * 3


def test_ev024_new_version_is_serving_and_the_canary_is_gone(healthy):
    healthy.execute()
    s = healthy.infra.state
    assert (s.revision, s.image_digest, s.canary_percent) == ("rev19", healthy.action.image_digest, None)
    assert s.ready_replicas == s.desired_replicas == 3


def test_ev024_result_carries_before_and_after_revisions(healthy):
    result = healthy.execute()
    assert (result.before_revision, result.after_revision) == ("rev18", "rev19")


def test_ev024_evidence_chains_the_canary_then_the_s05_report(healthy):
    result = healthy.execute()
    assert result.evidence_ids == (
        "MUT-1-5", "CANARY-5", "MUT-1-20", "CANARY-20", "MUT-1-100", "CANARY-100", "CANARY-PROMOTED",
        "RR-ACT-009", "READY-OK", "DIGEST-OK", "METRIC-ACT-009-W1", "METRIC-ACT-009-W2", "METRIC-ACT-009-W3",
    )


def test_ev024_audit_receipt_carries_the_canary_decision(healthy):
    healthy.execute()
    assert "CANARY-PROMOTED" in "\n".join(healthy.audit_lines())


def test_ev024_state_path_goes_through_verifying_to_recovered(healthy):
    healthy.execute()
    assert states(healthy)[-2:] == [(OS.RUNNING, OS.VERIFYING), (OS.VERIFYING, OS.RECOVERED)]
    assert healthy.store.get_status(OP) is OS.RECOVERED


def test_ev024_never_sleeps_for_real(make_canary_env, monkeypatch):
    def forbidden(seconds):
        raise AssertionError("time.sleep réel interdit")

    monkeypatch.setattr(time, "sleep", forbidden)
    assert make_canary_env(metrics=[OK] * 3 + [S05_OK] * 3).execute().status is OS.RECOVERED


def test_ev024_duplicate_call_replays_the_stored_result_without_any_effect(healthy):
    first = healthy.execute()
    sleeps, calls = list(healthy.clock.sleeps), healthy.extras["prometheus"].calls
    assert healthy.execute() == first
    assert healthy.infra.mutations == 3
    assert (healthy.clock.sleeps, healthy.extras["prometheus"].calls) == (sleeps, calls)


def test_ev024_s05_is_asked_to_check_the_new_revision_and_pinned_digest(make_canary_env):
    verifier = StaticVerifier(RV.RECOVERED)
    env = make_canary_env(verifier=verifier, canary_metrics=[OK] * 3)
    assert env.execute().status is OS.RECOVERED
    ((action, after, revision, digest),) = verifier.state_seen
    assert (revision, digest) == ("rev19", action.image_digest)
    assert (after.revision, after.canary_percent) == ("rev19", None)
    assert verifier.seen == []


def test_ev024_promoted_but_s05_failing_escalates_without_compensation(make_canary_env):
    """D-031 §4 : S05 en échec après promotion -> ESCALATED, aucune compensation en Phase 4 (même préautorisée)."""
    env = make_canary_env(metrics=[OK] * 3 + [S05_ERR], **COMP)
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.ESCALATED, None, RV.FAILED)
    assert env.infra.mutations == 3
    assert percents(env) == [5, 20, 100]
    assert "restore_revision" not in env.infra.calls
    assert OS.COMPENSATING not in {dst for _, dst in states(env)}


def test_ev024_promoted_with_partial_s05_goes_to_human_review(make_canary_env):
    env = make_canary_env(metrics=[OK] * 3 + [S05_P95] * 3)
    result = env.execute()
    assert (result.status, result.verdict) == (OS.HUMAN_REVIEW, RV.PARTIAL)
    assert env.infra.mutations == 3


def test_ev024_promoted_without_s05_windows_is_never_recovered(make_canary_env):
    env = make_canary_env(metrics=[OK] * 3)
    result = env.execute()
    assert (result.status, result.verdict) == (OS.HUMAN_REVIEW, RV.INCONCLUSIVE)


def test_ev024_promoted_with_a_verifier_that_cannot_check_state_is_inconclusive(make_canary_env):
    class VerifyOnly:
        def verify(self, action, after):  # pragma: no cover - ne doit jamais être appelé
            raise AssertionError("verify() ne prouve pas l'état attendu d'un canary")

    env = make_canary_env(verifier=VerifyOnly(), canary_metrics=[OK] * 3)
    result = env.execute()
    assert (result.status, result.verdict) == (OS.HUMAN_REVIEW, RV.INCONCLUSIVE)
    assert "VERIF-NO-STATE-CHECK" in result.evidence_ids
    assert env.infra.mutations == 3


def test_ev024_state_verifier_error_is_inconclusive(make_canary_env):
    class Broken(StaticVerifier):
        def verify_state(self, *args, **kwargs):
            raise RuntimeError("panne S05")

    env = make_canary_env(verifier=Broken(RV.RECOVERED), canary_metrics=[OK] * 3)
    result = env.execute()
    assert (result.status, result.verdict) == (OS.HUMAN_REVIEW, RV.INCONCLUSIVE)
    assert "VERIF-ERROR" in result.evidence_ids


def test_ev024_lock_lost_during_verification_downgrades_recovered(make_canary_env, clock):
    class LockKiller(StaticVerifier):
        def verify_state(self, *args, **kwargs):
            clock.advance(1000)  # dépasse le TTL du verrou (max_duration_s + marge)
            return super().verify_state(*args, **kwargs)

    env = make_canary_env(verifier=LockKiller(RV.RECOVERED), canary_metrics=[OK] * 3)
    result = env.execute()
    assert (result.status, result.verdict) == (OS.HUMAN_REVIEW, RV.INCONCLUSIVE)
    assert "LOCK-LOST-DURING-VERIFY" in result.evidence_ids


# --------------------------------------------------------------------------
# EV-022 : canary dégradé sans compensation -> arrêt + escalade, pas de rollback
# --------------------------------------------------------------------------
@pytest.fixture
def degraded(make_canary_env):
    """``CANARY_BAD`` tel quel : fenêtre 1 saine, fenêtre 2 à 0,08 -> ABORTED, fenêtre 3 non lue."""
    return make_canary_env()


def test_ev022_degraded_canary_escalates_with_a_failed_verdict(degraded):
    result = degraded.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.ESCALATED, None, RV.FAILED)
    assert result.audit_status is AuditStatus.DELIVERED


def test_ev022_outcome_matches_the_fixture_expectation(degraded):
    result = degraded.execute()
    exp = degraded.fixture.expected
    assert (result.status, result.reason_code, result.verdict, degraded.infra.mutations, result.audit_status) == (
        exp.status, exp.reason_code, exp.verdict, exp.mutations, exp.audit_status,
    )
    assert exp.mutations == 2


def test_ev022_rollout_stops_at_the_failing_step(degraded):
    degraded.execute()
    assert percents(degraded) == [5, 20]
    assert degraded.extras["prometheus"].calls == ((KEY, 60), (KEY, 60))
    assert degraded.clock.sleeps == [60, 60]


def test_ev022_no_rollback_is_performed(degraded):
    degraded.execute()
    assert "restore_revision" not in degraded.infra.calls
    assert set_traffic_calls(degraded) == 2
    s = degraded.infra.state
    assert (s.revision, s.canary_percent) == ("rev18", 20)  # canary laissé en place pour l'humain


def test_ev022_state_path_goes_failed_then_escalated_without_compensating(degraded):
    degraded.execute()
    assert states(degraded)[-2:] == [(OS.RUNNING, OS.FAILED), (OS.FAILED, OS.ESCALATED)]
    assert OS.COMPENSATING not in {dst for _, dst in states(degraded)}


def test_ev022_evidence_states_why_nothing_was_compensated(degraded):
    result = degraded.execute()
    assert result.evidence_ids == (
        "MUT-1-5", "CANARY-5", "MUT-1-20", "CANARY-20", "CANARY-ABORTED", "COMP-NOT-AUTHORIZED",
    )


def test_ev022_result_carries_the_stable_revision_before_and_after(degraded):
    result = degraded.execute()
    assert (result.before_revision, result.after_revision) == ("rev18", "rev18")


def test_ev022_flag_without_step_is_still_not_authorized(make_canary_env):
    env = make_canary_env(compensation_pre_authorized=True)
    result = env.execute()
    assert (result.status, result.verdict) == (OS.ESCALATED, RV.FAILED)
    assert "COMP-NOT-AUTHORIZED" in result.evidence_ids
    assert env.infra.mutations == 2


def test_ev022_expired_approval_blocks_the_compensation(make_canary_env):
    """L'approbation expire juste à la fin du palier 20 % (D-032 : aucun palier n'est écrit s'il finit après) :
    fail closed, pas de compensation."""
    env = make_canary_env(approval_expires_at="2026-10-16T17:32:00Z", **COMP)
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.ESCALATED, None, RV.FAILED)
    assert "COMP-APPROVAL-EXPIRED" in result.evidence_ids
    assert env.infra.mutations == 2
    assert OS.COMPENSATING not in {dst for _, dst in states(env)}


def test_ev022_lost_lock_blocks_the_compensation(make_canary_env):
    env = make_canary_env(**COMP)
    on_window(env, lambda n: env.clock.advance(700) if n == 2 else None)  # dépasse le TTL (630 s)
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.ESCALATED, None, RV.FAILED)
    assert "COMP-LOCK-LOST" in result.evidence_ids
    assert env.infra.mutations == 2
    assert OS.COMPENSATING not in {dst for _, dst in states(env)}


# --------------------------------------------------------------------------
# EV-023 : canary dégradé avec compensation préautorisée
# --------------------------------------------------------------------------
@pytest.fixture
def compensated(make_canary_env):
    """Fenêtres : [saine, 0,08] pour le canary puis 3 saines pour la vérification de la compensation."""
    return make_canary_env(metrics=[OK, BAD_ERR] + [S05_OK] * 3, **COMP)


def test_ev023_compensation_is_executed_and_verified(compensated):
    result = compensated.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.ESCALATED, RC.COMPENSATED, RV.FAILED)
    assert result.audit_status is AuditStatus.DELIVERED


def test_ev023_compensation_is_a_third_mutation_that_removes_the_canary(compensated):
    compensated.execute()
    assert compensated.infra.mutations == 3
    assert percents(compensated) == [5, 20, 0]
    assert {r.fencing_token for r in compensated.infra.mutation_log} == {1}
    assert set_traffic_calls(compensated) == 3


def test_ev023_stable_version_is_back_and_no_canary_remains(compensated, canary_live):
    compensated.execute()
    s = compensated.infra.state
    assert (s.revision, s.image_digest, s.canary_percent) == ("rev18", canary_live.image_digest, None)


def test_ev023_compensation_is_verified_by_three_fresh_windows(compensated):
    compensated.execute()
    assert compensated.extras["prometheus"].calls == ((KEY, 60), (KEY, 60)) + ((KEY, 30),) * 3
    assert compensated.clock.sleeps == [60, 60, 30, 30, 30, 30]


def test_ev023_state_path_goes_through_compensating(compensated):
    compensated.execute()
    assert states(compensated)[-3:] == [
        (OS.RUNNING, OS.FAILED), (OS.FAILED, OS.COMPENSATING), (OS.COMPENSATING, OS.ESCALATED),
    ]


def test_ev023_evidence_orders_decision_compensation_and_verification(compensated):
    result = compensated.execute()
    ev = list(result.evidence_ids)
    assert ev.index("CANARY-ABORTED") < ev.index("COMP-1") < ev.index("COMP-VERIFY-RECOVERED")
    assert "COMP-NOT-AUTHORIZED" not in ev


def test_ev023_result_carries_the_stable_revision_before_and_after(compensated):
    result = compensated.execute()
    assert (result.before_revision, result.after_revision) == ("rev18", "rev18")


@pytest.mark.parametrize(
    ("windows", "tag"),
    [([S05_ERR], "FAILED"), ([S05_P95] * 3, "PARTIAL")],
    ids=["failed", "partial"],
)
def test_ev023_unverified_compensation_goes_to_human_review_as_partial(make_canary_env, windows, tag):
    env = make_canary_env(metrics=[OK, BAD_ERR, *windows], **COMP)
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.HUMAN_REVIEW, RC.PARTIAL, RV.FAILED)
    assert f"COMP-VERIFY-{tag}" in result.evidence_ids
    assert env.infra.mutations == 3
    assert states(env)[-1] == (OS.COMPENSATING, OS.HUMAN_REVIEW)


def test_ev023_compensation_without_verification_windows_is_never_compensated(make_canary_env):
    env = make_canary_env(metrics=[OK, BAD_ERR], **COMP)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.HUMAN_REVIEW, RC.PARTIAL)
    assert "COMP-VERIFY-INCONCLUSIVE" in result.evidence_ids


def test_ev023_failing_compensation_write_is_partial_and_never_retried(make_canary_env, canary_live):
    infra = MockInfrastructureAdapter(canary_live, fail_on={3: InfraPermanentError("refus")})
    env = make_canary_env(infra=infra, metrics=[OK, BAD_ERR], **COMP)
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.HUMAN_REVIEW, RC.PARTIAL, RV.FAILED)
    assert infra.mutations == 2
    assert set_traffic_calls(env) == 3
    assert (infra.state.canary_percent, infra.state.revision) == (20, "rev18")


def test_ev023_uncertain_compensation_write_is_partial_and_never_retried(make_canary_env, canary_live):
    infra = MockInfrastructureAdapter(canary_live, fail_after_on={3: InfraUncertainError("coupure")})
    env = make_canary_env(infra=infra, metrics=[OK, BAD_ERR], **COMP)
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.HUMAN_REVIEW, RC.PARTIAL, RV.FAILED)
    assert set_traffic_calls(env) == 3
    assert states(env)[-1] == (OS.COMPENSATING, OS.HUMAN_REVIEW)


def test_ev023_unknown_stable_digest_is_never_reported_compensated(make_canary_env):
    """COMPENSATED exige le digest stable connu : la fixture brute n'en porte pas."""
    bare = load_fixture("CANARY_BAD").live_state
    env = make_canary_env(live=bare, metrics=[OK, BAD_ERR] + [S05_OK] * 3, **COMP)
    result = env.execute()
    assert result.reason_code is not RC.COMPENSATED
    assert (result.status, result.reason_code, result.verdict) == (OS.HUMAN_REVIEW, RC.PARTIAL, RV.FAILED)


def test_ev023_compensation_verification_expects_the_stable_revision_and_digest(make_canary_env, canary_live):
    verifier = StaticVerifier(RV.RECOVERED)
    env = make_canary_env(verifier=verifier, canary_metrics=[OK, BAD_ERR], **COMP)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.COMPENSATED)
    ((_, after, revision, digest),) = verifier.state_seen
    assert (revision, digest) == ("rev18", canary_live.image_digest)
    assert after.canary_percent is None


# --------------------------------------------------------------------------
# EV-025 : volume insuffisant ou observation impossible -> PAUSED
# --------------------------------------------------------------------------
@pytest.mark.parametrize("thin", [LOW, sample(requests=5)], ids=["samples", "requests"])
def test_ev025_low_volume_pauses_for_human_review(make_canary_env, thin):
    env = make_canary_env(metrics=[thin] + [S05_OK] * 3)
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.HUMAN_REVIEW, RC.PAUSED, RV.INCONCLUSIVE)
    assert result.audit_status is AuditStatus.DELIVERED


def test_ev025_no_promotion_and_a_single_step_is_applied(make_canary_env):
    env = make_canary_env(metrics=[LOW] + [S05_OK] * 3)
    env.execute()
    assert env.infra.mutations == 1
    assert percents(env) == [5]
    s = env.infra.state
    assert (s.revision, s.canary_percent) == ("rev18", 5)


def test_ev025_only_one_window_is_read_and_s05_is_not_called(make_canary_env):
    env = make_canary_env(metrics=[LOW] + [S05_OK] * 3)
    env.execute()
    assert env.extras["prometheus"].calls == ((KEY, 60),)
    assert env.clock.sleeps == [60]


def test_ev025_s05_verifier_is_not_asked_to_judge_a_paused_canary(make_canary_env):
    verifier = StaticVerifier(RV.RECOVERED)
    env = make_canary_env(verifier=verifier, canary_metrics=[LOW])
    result = env.execute()
    assert (result.status, result.verdict) == (OS.HUMAN_REVIEW, RV.INCONCLUSIVE)
    assert (verifier.seen, verifier.state_seen) == ([], [])


def test_ev025_state_path_goes_through_verifying_to_human_review(make_canary_env):
    env = make_canary_env(metrics=[LOW])
    env.execute()
    assert states(env)[-2:] == [(OS.RUNNING, OS.VERIFYING), (OS.VERIFYING, OS.HUMAN_REVIEW)]


def test_ev025_evidence_ends_with_the_pause_decision(make_canary_env):
    result = make_canary_env(metrics=[LOW]).execute()
    assert result.evidence_ids == ("MUT-1-5", "CANARY-5", "CANARY-PAUSED")


def test_ev025_pause_is_never_compensated_even_when_preauthorized(make_canary_env):
    env = make_canary_env(metrics=[LOW], **COMP)
    env.execute()
    assert env.infra.mutations == 1
    assert OS.COMPENSATING not in {dst for _, dst in states(env)}


def test_ev025_pause_at_a_later_step_keeps_the_steps_already_applied(make_canary_env):
    env = make_canary_env(metrics=[OK, LOW])
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.HUMAN_REVIEW, RC.PAUSED)
    assert percents(env) == [5, 20]


def test_ev025_deadline_overrun_pauses_before_the_next_step(make_canary_env):
    """Échéance = passage en RUNNING + max_duration_s (600) : 500 s perdues pendant le palier 1 bloquent le palier 2."""
    env = make_canary_env(metrics=[OK] * 3)
    on_window(env, lambda n: env.clock.advance(500) if n == 1 else None)
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.HUMAN_REVIEW, RC.PAUSED, RV.INCONCLUSIVE)
    assert percents(env) == [5]


def test_ev025_lost_lock_pauses_before_the_next_step(make_canary_env):
    env = make_canary_env(metrics=[OK] * 3)
    on_window(env, lambda n: env.clock.advance(700) if n == 1 else None)  # le verrou (630 s) expire
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.HUMAN_REVIEW, RC.PAUSED, RV.INCONCLUSIVE)
    assert percents(env) == [5]


def test_ev025_metrics_outage_pauses(make_canary_env):
    env = make_canary_env(metrics=[OK] * 3)

    def outage(n):
        raise RuntimeError("prometheus indisponible")

    on_window(env, outage)
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.HUMAN_REVIEW, RC.PAUSED, RV.INCONCLUSIVE)
    assert percents(env) == [5]


def test_ev025_write_failure_on_a_later_step_pauses(make_canary_env, canary_live):
    infra = MockInfrastructureAdapter(canary_live, fail_on={2: InfraPermanentError("refus")})
    env = make_canary_env(infra=infra, metrics=[OK] * 3)
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.HUMAN_REVIEW, RC.PAUSED, RV.INCONCLUSIVE)
    assert "CANARY-WRITE-FAILED-20" in result.evidence_ids
    assert infra.mutations == 1


# --------------------------------------------------------------------------
# Erreurs d'écriture et préconditions
# --------------------------------------------------------------------------
def test_permanent_write_error_on_the_first_step_escalates_without_effect(make_canary_env, canary_live):
    infra = MockInfrastructureAdapter(canary_live, fail_on={1: InfraPermanentError("refus")})
    env = make_canary_env(infra=infra, metrics=[OK] * 3)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.DENIED)
    assert infra.mutations == 0
    assert env.extras["prometheus"].calls == ()


def test_uncertain_write_error_is_unknown_and_never_retried(make_canary_env, canary_live):
    infra = MockInfrastructureAdapter(canary_live, fail_after_on={2: InfraUncertainError("coupure")})
    env = make_canary_env(infra=infra, metrics=[OK] * 3)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.UNKNOWN, RC.RECONCILE_FIRST)
    assert set_traffic_calls(env) == 2
    assert infra.mutations == 2
    assert states(env)[-1] == (OS.RUNNING, OS.UNKNOWN)


def test_executor_without_metrics_source_refuses_the_canary_without_mutation(make_canary_env):
    env = make_canary_env(health=False)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.DENIED)
    assert env.infra.mutations == 0
    assert set_traffic_calls(env) == 0


def test_gate_denies_a_canary_without_slo_before_any_effect(make_canary_env):
    env = make_canary_env(drop=("slo_targets",))
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.DENIED, RC.DENIED, None)
    assert result.evidence_ids == ("GATE-CANARY_NO_SLO",)
    assert env.infra.mutations == 0
    assert env.extras["prometheus"].calls == ()


def test_gate_denies_a_compensation_outside_the_allowlist_before_any_effect(make_canary_env):
    env = make_canary_env(
        compensation_pre_authorized=True,
        compensation_steps=[{"playbook_id": "rollback_deployment", "params": {}}],
    )
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.DENIED, RC.DENIED)
    assert result.evidence_ids == ("GATE-COMPENSATION_NOT_ALLOWED",)
    assert env.infra.mutations == 0
    assert env.clock.sleeps == []


def test_denied_canary_does_not_store_a_result_under_the_key(make_canary_env):
    env = make_canary_env(drop=("slo_targets",))
    env.execute()
    assert env.store.lookup(env.action.idempotency_key) is None
