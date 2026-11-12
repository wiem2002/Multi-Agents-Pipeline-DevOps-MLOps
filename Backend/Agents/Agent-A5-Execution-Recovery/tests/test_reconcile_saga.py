"""Reprise B08 de la saga ``RESTORE_CONFIG`` (lot 5d) : ``Executor.reconcile`` + ``observe_restore_config`` — phase RED.

Observation stricte (spec §7), à partir du journal ``steps`` (``j1``, ``j2``) et de l'état live ``L`` :
- APPLIED : ``j2`` existe, ``L.config == config_digest`` et ``L.restart_generation > j2.generation_before`` ;
- NOT_APPLIED (reprise étape 1) : ``j2`` absent, ``L.config == expected_config_digest``, ``L.resource_version`` = RV approuvée
  et génération inchangée ;
- RESUME_STEP_2 : ``L.config == config_digest`` et (``j1`` DONE, ``j2`` absent, RV live = ``j1.rv_after``) ou (``j2`` STARTED /
  UNCERTAIN, génération et RV live = celles journalisées avant l'étape 2) ;
- DIVERGED : tout le reste, dont ``j1`` UNCERTAIN avec config appliquée (RV après l'étape 1 inconnue : revue humaine).

L'état ``UNKNOWN`` est construit de façon réaliste par ``execute()`` avec un mock qui lève ``InfraUncertainError`` avant ou
après la mutation de l'étape 1 ou 2 (``fail_on`` / ``fail_after_on``) ; la panne est ensuite retirée (``clear_faults``).
Les preuves portent sur les effets : ``infra.mutation_log`` / ``infra.calls``, ``policy.calls``, ``store.steps`` / ``events``.
"""

from __future__ import annotations

import sqlite3

import pytest
from conftest import (
    CONFIG_EXPECTED,
    CONFIG_OTHER,
    CONFIG_TARGET,
    FixedJitter,
    hooked_config_infra,
    restore_live,
)

import a5.schemas as schemas
from a5.adapters.base import InfraUncertainError
from a5.executor import MAX_RESUMES
from a5.schemas import OperationStatus, ReasonCode, RecoveryVerdict
from a5.store import KeyState

OS = OperationStatus
RC = ReasonCode
RV = RecoveryVerdict
B, C, E = CONFIG_EXPECTED, CONFIG_TARGET, CONFIG_OTHER
OP = "OP-000001"
KEY = "ACT-008"
RV0, RV1, RV2 = "4711", "4712", "4713"
BUDGET = {"max_duration_s": 300}


def uncertain() -> InfraUncertainError:
    return InfraUncertainError("timeout")


class Crash(BaseException):
    """Simule l'arrêt brutal du processus (ni ``Exception`` ni erreur d'infrastructure)."""


def clear_faults(infra) -> None:
    """Retire toute panne injectée (attributs privés du mock) sans toucher à son état ni à ses compteurs."""
    infra._fail_before = None
    infra._fail_after = None
    infra._fail_on.clear()
    infra._fail_after_on.clear()


def st(name: str):
    return schemas.SagaStepStatus[name]


def rec(no: int, name: str, status: str, rv_before: str, rv_after: str | None = None, gen: int | None = 3):
    return schemas.SagaStepRecord(
        step_no=no, name=name, status=st(status), rv_before=rv_before, rv_after=rv_after, generation_before=gen
    )


def apply_rec(status: str, rv_after: str | None = None):
    return rec(1, "apply_config", status, RV0, rv_after)


def restart_rec(status: str, rv_after: str | None = None):
    return rec(2, "restart_rollout", status, RV1, rv_after)


def methods(env) -> list[str]:
    return [r.method for r in env.infra.mutation_log]


def tail(env, n: int):
    return env.store.events(OP)[-n:]


def statuses(env) -> list[tuple[int, str]]:
    return [(r.step_no, r.status.name) for r in env.store.steps(OP)]


def outbox_ids(env) -> list[str]:
    conn = sqlite3.connect(env.db_path)
    try:
        return [r[0] for r in conn.execute("SELECT receipt_id FROM audit_outbox ORDER BY rowid")]
    finally:
        conn.close()


def faults(scenario: str) -> dict:
    return {
        "before1": {"fail_on": {1: uncertain()}},
        "after1": {"fail_after_on": {1: uncertain()}},
        "before2": {"fail_on": {2: uncertain()}},
        "after2": {"fail_after_on": {2: uncertain()}},
    }[scenario]


MUTATIONS_AT_CRASH = {"before1": 0, "after1": 1, "before2": 1, "after2": 2}


def crashed(make_restore_env, scenario: str, **kw):
    """Env portant une opération ``UNKNOWN`` : crash à l'étape 1 ou 2, avant ou après la mutation (panne retirée)."""
    infra = hooked_config_infra(**faults(scenario))
    env = make_restore_env(comp=True, infra=infra, **{**BUDGET, "rng": FixedJitter(0.0), **kw})
    first = env.execute()
    assert (first.status, first.reason_code) == (OS.UNKNOWN, RC.RECONCILE_FIRST)
    assert env.store.lookup(KEY).state is KeyState.UNKNOWN
    assert env.infra.mutations == MUTATIONS_AT_CRASH[scenario]
    clear_faults(infra)
    return env


def reconcile(env):
    return env.executor.reconcile(env.action)


def assert_human_review(result, *evidence, reason=RC.RECONCILE_FIRST):
    assert (result.status, result.reason_code) == (OS.HUMAN_REVIEW, reason)
    for item in evidence:
        assert item in result.evidence_ids


# ==========================================================================
# RESUME_STEP_2 : incertain AVANT l'application de l'étape 2
# ==========================================================================
def test_a_crash_before_step_2_is_resumed_from_step_2_with_a_single_restart(make_restore_env):
    env = crashed(make_restore_env, "before2")
    result = reconcile(env)
    assert (result.status, result.verdict) == (OS.RECOVERED, RV.RECOVERED)
    assert result.evidence_ids[0] == "RECON-RESUMED-FROM-2"
    assert "MUT-2-2" in result.evidence_ids
    assert "MUT-2-1" not in result.evidence_ids  # l'étape 1 n'est pas rejouée
    assert methods(env) == ["apply_config", "restart_rollout"]  # total : 1 apply + 1 restart
    assert env.infra.calls.count("apply_config") == 1
    assert [r.fencing_token for r in env.infra.mutation_log] == [1, 2]


def test_resume_from_step_2_ends_in_the_target_state_with_a_complete_journal(make_restore_env):
    env = crashed(make_restore_env, "before2")
    reconcile(env)
    state = env.infra.state
    assert (state.config_digest, state.restart_generation, state.resource_version) == (C, 4, RV2)
    assert env.store.steps(OP) == (apply_rec("DONE", RV1), restart_rec("DONE", RV2))


def test_resume_from_step_2_asks_policy_again_for_the_gate_and_the_recheck(make_restore_env):
    env = crashed(make_restore_env, "before2")
    before = env.policy.calls
    reconcile(env)
    assert env.policy.calls == before + 2  # porte (resume_step=2) + revérification (resume_step=2)


def test_resume_from_step_2_events_are_the_full_reconcile_path(make_restore_env):
    env = crashed(make_restore_env, "before2")
    reconcile(env)
    assert tail(env, 5) == [
        (OS.RUNNING, OS.UNKNOWN),
        (OS.UNKNOWN, OS.RECONCILING),
        (OS.RECONCILING, OS.RUNNING),
        (OS.RUNNING, OS.VERIFYING),
        (OS.VERIFYING, OS.RECOVERED),
    ]
    assert env.store.resume_count(OP) == 1


def test_resume_from_step_2_journals_the_step_as_started_before_the_mutation(make_restore_env):
    env = crashed(make_restore_env, "before2")
    seen: list[tuple] = []
    env.infra.before[("restart_rollout", 2)] = lambda: seen.append(env.store.steps(OP))
    reconcile(env)
    assert seen == [(apply_rec("DONE", RV1), restart_rec("STARTED"))]


def test_resume_from_step_2_verifies_the_target_config_and_uses_a_distinct_receipt(make_restore_env):
    env = crashed(make_restore_env, "before2")
    result = reconcile(env)
    verifier = env.extras["verifier"]
    assert [after.config_digest for _, after in verifier.seen] == [C]
    assert outbox_ids(env) == ["RCPT-OP-000001", "RCPT-OP-000001-R1"]
    assert result.audit_status is schemas.AuditStatus.DELIVERED
    assert env.clock.sleeps == []


def test_a_process_crash_after_the_started_record_is_resumed_from_step_2(make_restore_env):
    infra = hooked_config_infra()
    env = make_restore_env(comp=True, infra=infra, **BUDGET, rng=FixedJitter(0.0), verdict=RV.RECOVERED)

    def crash():
        raise Crash

    infra.before[("restart_rollout", 1)] = crash
    with pytest.raises(Crash):
        env.execute()
    infra.before.clear()
    assert env.store.lookup(KEY).state is KeyState.UNKNOWN
    assert statuses(env)[0] == (1, "DONE")
    assert statuses(env)[1][1] in {"STARTED", "UNCERTAIN"}
    assert env.infra.mutations == 1
    result = reconcile(env)
    assert (result.status, result.evidence_ids[0]) == (OS.RECOVERED, "RECON-RESUMED-FROM-2")
    assert methods(env) == ["apply_config", "restart_rollout"]
    assert statuses(env) == [(1, "DONE"), (2, "DONE")]


def test_a_process_crash_before_the_first_mutation_is_resumed_from_step_1(make_restore_env):
    infra = hooked_config_infra()
    env = make_restore_env(comp=True, infra=infra, **BUDGET, rng=FixedJitter(0.0), verdict=RV.RECOVERED)

    def crash():
        raise Crash

    infra.before[("apply_config", 1)] = crash
    with pytest.raises(Crash):
        env.execute()
    infra.before.clear()
    assert env.infra.mutations == 0
    assert statuses(env)[0][1] in {"STARTED", "UNCERTAIN"}
    result = reconcile(env)
    assert (result.status, result.evidence_ids[0]) == (OS.RECOVERED, "RECON-RESUMED-FROM-1")
    assert methods(env) == ["apply_config", "restart_rollout"]


# ==========================================================================
# APPLIED : incertain APRÈS l'application de l'étape 2
# ==========================================================================
def test_a_crash_after_step_2_is_verified_without_any_mutation(make_restore_env):
    env = crashed(make_restore_env, "after2")
    calls, policy_calls = env.infra.calls, env.policy.calls
    result = reconcile(env)
    assert (result.status, result.verdict) == (OS.RECOVERED, RV.RECOVERED)
    assert result.evidence_ids[0] == "RECON-APPLIED"
    assert env.infra.mutations == 2
    assert [c for c in env.infra.calls[len(calls):] if c != "read_target"] == []  # aucune écriture tentée
    assert env.policy.calls == policy_calls  # Policy n'est pas redemandée : rien n'est appliqué


def test_applied_step_2_is_marked_done_in_the_journal(make_restore_env):
    env = crashed(make_restore_env, "after2")
    assert statuses(env) == [(1, "DONE"), (2, "UNCERTAIN")]
    reconcile(env)
    assert statuses(env) == [(1, "DONE"), (2, "DONE")]


def test_applied_events_go_reconciling_verifying_recovered(make_restore_env):
    env = crashed(make_restore_env, "after2")
    reconcile(env)
    assert tail(env, 3) == [
        (OS.UNKNOWN, OS.RECONCILING), (OS.RECONCILING, OS.VERIFYING), (OS.VERIFYING, OS.RECOVERED),
    ]
    assert env.store.resume_count(OP) == 0
    assert env.store.lookup(KEY).state is KeyState.COMPLETED


def test_applied_verification_uses_the_normal_verifier_on_the_live_state(make_restore_env):
    env = crashed(make_restore_env, "after2")
    reconcile(env)
    verifier = env.extras["verifier"]
    assert len(verifier.seen) == 1
    assert (verifier.seen[0][1].config_digest, verifier.seen[0][1].restart_generation) == (C, 4)


def test_applied_with_a_failed_verification_escalates_without_compensation(make_restore_env):
    env = crashed(make_restore_env, "after2")
    env.extras["verifier"].verdict = RV.FAILED
    result = reconcile(env)
    assert result.status is OS.ESCALATED
    assert result.evidence_ids[0] == "RECON-APPLIED"
    assert env.infra.mutations == 2
    assert tail(env, 3) == [(OS.RECONCILING, OS.VERIFYING), (OS.VERIFYING, OS.FAILED), (OS.FAILED, OS.ESCALATED)]


def test_the_resume_limit_does_not_block_an_applied_step_2(make_restore_env):
    env = crashed(make_restore_env, "before2")
    env.infra._fail_after = uncertain()  # la reprise applique le redémarrage puis reste incertaine
    first = reconcile(env)
    assert first.status is OS.UNKNOWN
    assert env.infra.mutations == 2
    clear_faults(env.infra)
    second = reconcile(env)
    assert (second.status, second.verdict) == (OS.RECOVERED, RV.RECOVERED)
    assert second.evidence_ids[0] == "RECON-APPLIED"
    assert env.infra.mutations == 2


# ==========================================================================
# NOT_APPLIED : incertain AVANT l'application de l'étape 1 -> reprise complète
# ==========================================================================
def test_a_crash_before_step_1_is_resumed_in_full_with_both_mutations(make_restore_env):
    env = crashed(make_restore_env, "before1")
    result = reconcile(env)
    assert (result.status, result.verdict) == (OS.RECOVERED, RV.RECOVERED)
    assert result.evidence_ids[0] == "RECON-RESUMED-FROM-1"
    assert {"MUT-2-1", "MUT-2-2", "SAGA-DONE"} <= set(result.evidence_ids)
    assert methods(env) == ["apply_config", "restart_rollout"]
    assert [r.fencing_token for r in env.infra.mutation_log] == [2, 2]


def test_resume_from_step_1_asks_policy_again_and_counts_one_resume(make_restore_env):
    env = crashed(make_restore_env, "before1")
    before = env.policy.calls
    reconcile(env)
    assert env.policy.calls == before + 2
    assert env.store.resume_count(OP) == 1
    assert tail(env, 5) == [
        (OS.RUNNING, OS.UNKNOWN),
        (OS.UNKNOWN, OS.RECONCILING),
        (OS.RECONCILING, OS.RUNNING),
        (OS.RUNNING, OS.VERIFYING),
        (OS.VERIFYING, OS.RECOVERED),
    ]


def test_resume_from_step_1_restarts_the_uncertain_step_and_completes_the_journal(make_restore_env):
    env = crashed(make_restore_env, "before1")
    assert env.store.steps(OP) == (apply_rec("UNCERTAIN"),)
    seen: list[tuple] = []
    env.infra.before[("apply_config", 2)] = lambda: seen.append(env.store.steps(OP))
    reconcile(env)
    assert seen == [(apply_rec("STARTED"),)]
    assert env.store.steps(OP) == (apply_rec("DONE", RV1), restart_rec("DONE", RV2))


def test_resume_from_step_1_ends_in_the_target_state(make_restore_env):
    env = crashed(make_restore_env, "before1")
    reconcile(env)
    state = env.infra.state
    assert (state.config_digest, state.restart_generation, state.resource_version) == (C, 4, RV2)


# ==========================================================================
# DIVERGED : incertain APRÈS l'étape 1, ou cible modifiée par un tiers
# ==========================================================================
def test_a_crash_after_step_1_is_diverged_because_the_rv_after_step_1_is_unknown(make_restore_env):
    env = crashed(make_restore_env, "after1")
    assert env.store.steps(OP) == (apply_rec("UNCERTAIN"),)
    calls, policy_calls, steps = env.infra.calls, env.policy.calls, env.store.steps(OP)
    result = reconcile(env)
    assert_human_review(result, "RECON-DIVERGED")
    assert env.infra.mutations == 1
    assert env.infra.calls[:len(calls)] == calls
    assert "restart_rollout" not in env.infra.calls
    assert env.policy.calls == policy_calls
    assert env.store.steps(OP) == steps
    assert tail(env, 2) == [(OS.UNKNOWN, OS.RECONCILING), (OS.RECONCILING, OS.HUMAN_REVIEW)]
    assert env.store.resume_count(OP) == 0
    assert env.store.lookup(KEY).state is KeyState.COMPLETED


def _third_party(**update):
    return lambda env: env.infra.set_live(env.infra.state.model_copy(update=update))


@pytest.mark.parametrize(
    ("scenario", "tamper"),
    [
        ("before1", {"config_digest": E}),
        ("before1", {"resource_version": "9999"}),
        ("before1", {"restart_generation": 9}),
        ("before1", {"config_digest": None}),
        ("before2", {"config_digest": E}),
        ("before2", {"config_digest": B}),
        ("before2", {"resource_version": "9999"}),
        ("after2", {"config_digest": E}),
        ("after2", {"config_digest": B}),
    ],
    ids=[
        "step1-config", "step1-rv", "step1-generation", "step1-config-unknown",
        "step2-config", "step2-config-reverted", "step2-rv", "applied-config", "applied-config-reverted",
    ],
)
def test_a_target_changed_by_a_third_party_is_diverged_with_zero_mutation(make_restore_env, scenario, tamper):
    env = crashed(make_restore_env, scenario)
    _third_party(**tamper)(env)
    mutations, writes, policy_calls, steps = (
        env.infra.mutations, len(env.infra.calls), env.policy.calls, env.store.steps(OP),
    )
    result = reconcile(env)
    assert_human_review(result, "RECON-DIVERGED")
    assert env.infra.mutations == mutations
    assert [c for c in env.infra.calls[writes:] if c != "read_target"] == []
    assert env.policy.calls == policy_calls
    assert env.store.steps(OP) == steps
    assert tail(env, 2) == [(OS.UNKNOWN, OS.RECONCILING), (OS.RECONCILING, OS.HUMAN_REVIEW)]


def test_an_unreadable_target_goes_to_human_review_without_mutation(make_restore_env):
    env = crashed(make_restore_env, "before2")

    def unreadable(target):
        raise ConnectionError("lecture impossible")

    env.infra.read_target = unreadable  # type: ignore[method-assign]
    result = reconcile(env)
    assert_human_review(result, "RECON-READ-FAILED")
    assert env.infra.mutations == 1


# ==========================================================================
# Revalidation refusée avant la reprise : HUMAN_REVIEW, zéro mutation
# ==========================================================================
@pytest.mark.parametrize("scenario", ["before1", "before2"])
@pytest.mark.parametrize(
    ("setup", "reason"),
    [("revoked", RC.DENIED), ("unreachable", RC.DENIED), ("expired", RC.EXPIRED)],
)
def test_a_refused_revalidation_goes_to_human_review_without_mutation(make_restore_env, scenario, setup, reason):
    env = crashed(make_restore_env, scenario)
    if setup == "expired":
        env.clock.set(env.action.approval_expires_at)
    else:
        env.policy.mode = setup
    mutations, steps = env.infra.mutations, env.store.steps(OP)
    result = reconcile(env)
    assert result.status is OS.HUMAN_REVIEW
    if setup != "unreachable":
        assert result.reason_code is reason
    assert any(e.startswith("GATE-") for e in result.evidence_ids)
    assert env.infra.mutations == mutations
    assert env.store.steps(OP) == steps
    assert env.store.resume_count(OP) == 0
    assert tail(env, 2) == [(OS.UNKNOWN, OS.RECONCILING), (OS.RECONCILING, OS.HUMAN_REVIEW)]
    record = env.store.lookup(KEY)
    assert (record.state, record.result) == (KeyState.COMPLETED, result)


def test_a_policy_revoked_for_a_resume_never_reaches_the_adapter_write(make_restore_env):
    env = crashed(make_restore_env, "before2")
    env.policy.mode = "revoked"
    writes = env.infra.calls.count("restart_rollout")
    reconcile(env)
    assert env.infra.calls.count("restart_rollout") == writes


# ==========================================================================
# Limite de reprises (MAX_RESUMES partagé entre les deux points de reprise)
# ==========================================================================
@pytest.mark.parametrize("scenario", ["before1", "before2"])
def test_the_second_reconcile_hits_the_resume_limit_without_mutation(make_restore_env, scenario):
    env = crashed(make_restore_env, scenario)
    env.infra._fail_before = uncertain()  # la panne persiste pendant la reprise
    first = reconcile(env)
    assert (first.status, first.reason_code) == (OS.UNKNOWN, RC.RECONCILE_FIRST)
    assert env.store.resume_count(OP) == MAX_RESUMES
    assert env.store.lookup(KEY).state is KeyState.UNKNOWN
    clear_faults(env.infra)
    mutations, policy_calls, steps = env.infra.mutations, env.policy.calls, env.store.steps(OP)
    writes = len(env.infra.calls)
    second = reconcile(env)
    assert_human_review(second, "RECON-RESUME-LIMIT")
    assert env.infra.mutations == mutations == MUTATIONS_AT_CRASH[scenario]
    assert [c for c in env.infra.calls[writes:] if c != "read_target"] == []
    assert env.policy.calls == policy_calls
    assert env.store.steps(OP) == steps
    assert env.store.resume_count(OP) == MAX_RESUMES
    assert outbox_ids(env) == ["RCPT-OP-000001", "RCPT-OP-000001-R1", "RCPT-OP-000001-R2"]


def test_a_resume_from_step_2_that_is_uncertain_again_keeps_the_journal_uncertain(make_restore_env):
    env = crashed(make_restore_env, "before2")
    env.infra._fail_before = uncertain()
    reconcile(env)
    assert statuses(env) == [(1, "DONE"), (2, "UNCERTAIN")]
    assert tail(env, 2) == [(OS.RECONCILING, OS.RUNNING), (OS.RUNNING, OS.UNKNOWN)]


# ==========================================================================
# Idempotence après réconciliation
# ==========================================================================
def test_reconcile_twice_is_idempotent_after_a_resume(make_restore_env):
    env = crashed(make_restore_env, "before2")
    first = reconcile(env)
    calls, policy_calls, steps = env.infra.calls, env.policy.calls, env.store.steps(OP)
    assert reconcile(env) == first
    assert (env.infra.calls, env.policy.calls, env.store.steps(OP)) == (calls, policy_calls, steps)


def test_execute_after_reconcile_returns_the_reconciled_result_without_effect(make_restore_env):
    env = crashed(make_restore_env, "after2")
    reconciled = reconcile(env)
    calls, policy_calls = env.infra.calls, env.policy.calls
    assert env.execute() == reconciled
    assert (env.infra.calls, env.policy.calls) == (calls, policy_calls)


def test_the_lock_is_released_after_a_saga_reconcile(make_restore_env):
    from a5.store import target_key

    env = crashed(make_restore_env, "before2")
    reconcile(env)
    assert env.store.acquire_lock(target_key(env.action.target), "autre", 60, env.clock.now()) is not None


# ==========================================================================
# observe_restore_config : table d'observation stricte
# ==========================================================================
def observe(action, live, *records):
    import a5.saga as saga

    return saga.observe_restore_config(action, live, tuple(records)).name


def j(no, status, rv_before, rv_after=None, gen=3):
    """Enregistrement de journal **différé** (thunk) : les contrats 5d n'existent pas encore au moment de la collecte."""
    name = "apply_config" if no == 1 else "restart_rollout"
    return lambda: rec(no, name, status, rv_before, rv_after, gen)


def live(config=B, rv=RV0, gen=3):
    """État live **différé** (thunk), pour la même raison."""
    return lambda: restore_live(config_digest=config, resource_version=rv, restart_generation=gen)


OBSERVATIONS = [
    pytest.param((), live(), "NOT_APPLIED", id="no-journal-intact"),
    pytest.param((j(1, "STARTED", RV0),), live(), "NOT_APPLIED", id="j1-started-intact"),
    pytest.param((j(1, "UNCERTAIN", RV0),), live(), "NOT_APPLIED", id="j1-uncertain-intact"),
    pytest.param((j(1, "UNCERTAIN", RV0),), live(C, RV1), "DIVERGED", id="j1-uncertain-config-applied"),
    pytest.param((j(1, "STARTED", RV0),), live(C, RV1), "DIVERGED", id="j1-started-config-applied"),
    pytest.param((j(1, "STARTED", RV0),), live(B, RV0, 9), "DIVERGED", id="j1-generation-changed"),
    pytest.param((), live(B, "9999"), "DIVERGED", id="no-journal-rv-changed"),
    pytest.param((), live(None), "DIVERGED", id="config-unknown"),
    pytest.param((), live(E), "DIVERGED", id="no-journal-third-party-config"),
    pytest.param((j(1, "DONE", RV0, RV1),), live(C, RV1), "RESUME_STEP_2", id="j1-done-rv-matches"),
    pytest.param((j(1, "DONE", RV0, RV1),), live(C, RV2), "DIVERGED", id="j1-done-rv-moved"),
    pytest.param((j(1, "DONE", RV0, RV1),), live(E, RV1), "DIVERGED", id="j1-done-third-party-config"),
    pytest.param((j(1, "DONE", RV0, RV1),), live(B, RV1), "DIVERGED", id="j1-done-config-reverted"),
    pytest.param(
        (j(1, "DONE", RV0, RV1), j(2, "STARTED", RV1)), live(C, RV1), "RESUME_STEP_2", id="j2-started-intact"
    ),
    pytest.param(
        (j(1, "DONE", RV0, RV1), j(2, "UNCERTAIN", RV1)), live(C, RV1), "RESUME_STEP_2", id="j2-uncertain-intact"
    ),
    pytest.param(
        (j(1, "DONE", RV0, RV1), j(2, "UNCERTAIN", RV1)), live(C, RV2, 4), "APPLIED", id="j2-uncertain-restarted"
    ),
    pytest.param(
        (j(1, "DONE", RV0, RV1), j(2, "STARTED", RV1)), live(C, RV2, 4), "APPLIED", id="j2-started-restarted"
    ),
    pytest.param(
        (j(1, "DONE", RV0, RV1), j(2, "UNCERTAIN", RV1)), live(E, RV2, 4), "DIVERGED", id="j2-restarted-third-party-config"
    ),
    pytest.param(
        (j(1, "DONE", RV0, RV1), j(2, "UNCERTAIN", RV1)), live(C, "4800", 3), "DIVERGED", id="j2-uncertain-rv-moved"
    ),
    pytest.param(
        (j(1, "DONE", RV0, RV1), j(2, "FAILED", RV1)), live(C, RV1), "DIVERGED", id="j2-failed-is-not-resumable"
    ),
]


@pytest.mark.parametrize(("records", "state", "expected"), OBSERVATIONS)
def test_observe_restore_config_table(make_restore_action, records, state, expected):
    assert observe(make_restore_action(), state(), *(r() for r in records)) == expected
