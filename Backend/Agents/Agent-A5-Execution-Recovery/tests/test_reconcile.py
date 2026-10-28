"""Reprise après effet incertain, lot 5c (B08) : ``Executor.reconcile`` — phase RED.

Correspondance ``notes/evals.md`` : EV-010 (crash après application -> aucune double mutation) et B08.

Méthode : l'état ``UNKNOWN`` est construit de façon réaliste par ``execute()`` avec un mock qui lève
``InfraUncertainError`` **après** application (``fail_after=``, effet appliqué) ou **avant**
(``fail_before=``, rien appliqué). Pour « retirer la panne » entre ``execute`` et ``reconcile`` on remet à
``None`` / vide les attributs privés d'injection du mock (``clear_faults``) : c'est la méthode la plus
simple, l'état du mock (révision, compteur de mutations, journal d'appels) est ainsi conservé tel quel.

Les preuves portent sur les effets : ``infra.mutations`` / ``infra.calls``, ``policy.calls``,
``store.events(op)``, ``store.lookup(key).state`` et l'outbox. Aucun sleep réel (``FakeClock``).
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta

import pytest

from a5.adapters.base import InfraUncertainError
from a5.adapters.mock import MockInfrastructureAdapter
from a5.executor import MAX_RESUMES, InvalidActionError, NothingToReconcileError
from a5.fixtures import load_fixture
from a5.schemas import (
    ActionResult,
    AuditStatus,
    MetricsSample,
    OperationStatus,
    ReasonCode,
    RecoveryVerdict,
    payload_hash,
)
from a5.store import KeyState, KeyStateError, target_key

OS = OperationStatus
RC = ReasonCode
RV = RecoveryVerdict
LIVE = load_fixture("AUTH_VALID").live_state
OP = "OP-000001"
KEY = "ACT-008"
UNCERTAIN = InfraUncertainError("timeout")
OK = MetricsSample(samples=60, requests=600, error_rate=0.004, p95_ms=320.0)

RECONCILE_TAIL = [(OS.UNKNOWN, OS.RECONCILING)]


def clear_faults(infra: MockInfrastructureAdapter) -> None:
    """Retire toute panne injectée (attributs privés du mock) sans toucher à son état ni à ses compteurs."""
    infra._fail_before = None
    infra._fail_after = None
    infra._fail_on.clear()
    infra._fail_after_on.clear()


class FlakyReadInfra(MockInfrastructureAdapter):
    """Mock dont la lecture de la cible peut être rendue impossible (``fail_reads``)."""

    def __init__(self, initial, **kw):
        super().__init__(initial, **kw)
        self.fail_reads = False

    def read_target(self, target):
        if self.fail_reads:
            self._calls.append("read_target")
            raise ConnectionError("lecture impossible")
        return super().read_target(target)


def unknown_env(make_env, *, applied: bool, infra=None, **kw):
    """Env portant une opération ``UNKNOWN`` ; ``applied`` : l'écriture a eu lieu (1 mutation) ou non (0)."""
    fault = {"fail_after": UNCERTAIN} if applied else {"fail_before": UNCERTAIN}
    infra = infra if infra is not None else MockInfrastructureAdapter(LIVE, **fault)
    if infra.mutations == 0 and infra._fail_before is None and infra._fail_after is None:
        infra._fail_after = UNCERTAIN if applied else None  # mock fourni sans panne : on l'arme ici
        infra._fail_before = None if applied else UNCERTAIN
    env = make_env("AUTH_VALID", infra=infra, verdict=RV.RECOVERED, **kw)
    first = env.execute()
    assert (first.status, first.reason_code) == (OS.UNKNOWN, RC.RECONCILE_FIRST)
    assert env.store.lookup(KEY).state is KeyState.UNKNOWN
    assert env.infra.mutations == (1 if applied else 0)
    clear_faults(env.infra)
    return env


def reconcile(env):
    return env.executor.reconcile(env.action)


def outbox_ids(env) -> list[str]:
    conn = sqlite3.connect(env.db_path)
    try:
        return [r[0] for r in conn.execute("SELECT receipt_id FROM audit_outbox ORDER BY rowid")]
    finally:
        conn.close()


def assert_human_review(result, reason, *evidence):
    assert (result.status, result.reason_code) == (OS.HUMAN_REVIEW, reason)
    for item in evidence:
        assert item in result.evidence_ids


# --------------------------------------------------------------------------
# Constante
# --------------------------------------------------------------------------
def test_max_resumes_is_one():
    assert MAX_RESUMES == 1


# --------------------------------------------------------------------------
# EV-010 : crash après application -> APPLIED -> vérifié, jamais de 2e mutation
# --------------------------------------------------------------------------
def test_ev010_applied_effect_is_verified_without_a_second_mutation(make_env):
    env = unknown_env(make_env, applied=True)
    result = reconcile(env)
    assert (result.status, result.verdict) == (OS.RECOVERED, RV.RECOVERED)
    assert result.evidence_ids[0] == "RECON-APPLIED"
    assert env.infra.mutations == 1
    assert env.infra.calls.count("restore_revision") == 1


def test_ev010_policy_is_not_asked_again_when_nothing_is_applied(make_env):
    env = unknown_env(make_env, applied=True)
    before = env.policy.calls
    reconcile(env)
    assert env.policy.calls == before


def test_ev010_events_go_unknown_reconciling_verifying_recovered(make_env):
    env = unknown_env(make_env, applied=True)
    reconcile(env)
    assert env.store.events(OP)[-3:] == [
        (OS.UNKNOWN, OS.RECONCILING),
        (OS.RECONCILING, OS.VERIFYING),
        (OS.VERIFYING, OS.RECOVERED),
    ]


def test_ev010_verification_uses_the_normal_verifier_on_the_live_state(make_env):
    env = unknown_env(make_env, applied=True)
    reconcile(env)
    verifier = env.extras["verifier"]
    assert len(verifier.seen) == 1
    assert verifier.seen[0][1].revision == "rev17"


def test_ev010_a_failed_verification_escalates(make_env):
    env = unknown_env(make_env, applied=True)
    env.extras["verifier"].verdict = RV.FAILED
    result = reconcile(env)
    assert result.status is OS.ESCALATED
    assert result.evidence_ids[0] == "RECON-APPLIED"
    assert env.store.events(OP)[-3:] == [
        (OS.RECONCILING, OS.VERIFYING),
        (OS.VERIFYING, OS.FAILED),
        (OS.FAILED, OS.ESCALATED),
    ]
    assert env.infra.mutations == 1


def test_ev010_the_key_becomes_completed_with_the_reconciled_result(make_env):
    env = unknown_env(make_env, applied=True)
    result = reconcile(env)
    record = env.store.lookup(KEY)
    assert record.state is KeyState.COMPLETED
    assert record.result == result
    assert record.operation_id == OP


def test_the_lock_is_released_after_reconcile(make_env):
    env = unknown_env(make_env, applied=True)
    reconcile(env)
    assert env.store.acquire_lock(target_key(env.action.target), "autre", 60, env.clock.now()) is not None


# --------------------------------------------------------------------------
# Rien appliqué -> revalidation complète (Policy) puis reprise
# --------------------------------------------------------------------------
def test_nothing_applied_is_revalidated_then_resumed_with_a_single_mutation(make_env):
    env = unknown_env(make_env, applied=False)
    result = reconcile(env)
    assert (result.status, result.verdict) == (OS.RECOVERED, RV.RECOVERED)
    assert result.evidence_ids[0] == "RECON-RESUMED"
    assert env.infra.mutations == 1
    assert env.infra.state.revision == "rev17"


def test_resume_asks_policy_again_for_the_authorization_and_the_recheck(make_env):
    env = unknown_env(make_env, applied=False)
    before = env.policy.calls
    reconcile(env)
    assert env.policy.calls == before + 2


def test_resume_events_are_the_full_reconcile_path(make_env):
    env = unknown_env(make_env, applied=False)
    reconcile(env)
    assert env.store.events(OP)[-5:] == [
        (OS.RUNNING, OS.UNKNOWN),
        (OS.UNKNOWN, OS.RECONCILING),
        (OS.RECONCILING, OS.RUNNING),
        (OS.RUNNING, OS.VERIFYING),
        (OS.VERIFYING, OS.RECOVERED),
    ]


def test_resume_uses_a_new_fencing_token(make_env):
    env = unknown_env(make_env, applied=False)
    reconcile(env)
    assert [r.fencing_token for r in env.infra.mutation_log] == [2]


def test_resume_counts_one_resume_in_the_store(make_env):
    env = unknown_env(make_env, applied=False)
    assert env.store.resume_count(OP) == 0
    reconcile(env)
    assert env.store.resume_count(OP) == 1


def test_resume_does_not_sleep_for_real_nor_on_the_fake_clock(make_env):
    env = unknown_env(make_env, applied=False)
    reconcile(env)
    assert env.clock.sleeps == []


# --------------------------------------------------------------------------
# Rien appliqué + revalidation refusée -> HUMAN_REVIEW, 0 mutation
# --------------------------------------------------------------------------
def test_nothing_applied_and_approval_expired_meanwhile_goes_to_human_review(make_env):
    env = unknown_env(make_env, applied=False)
    env.clock.set(env.action.approval_expires_at + timedelta(seconds=1))
    result = reconcile(env)
    assert_human_review(result, RC.EXPIRED, "RECON-NOT-APPLIED")
    assert any(e.startswith("GATE-") for e in result.evidence_ids)
    assert env.infra.mutations == 0
    assert env.infra.calls.count("restore_revision") == 1
    assert env.store.events(OP)[-2:] == [(OS.UNKNOWN, OS.RECONCILING), (OS.RECONCILING, OS.HUMAN_REVIEW)]


def test_nothing_applied_and_policy_revoked_meanwhile_goes_to_human_review(make_env):
    env = unknown_env(make_env, applied=False)
    env.policy.mode = "revoked"
    result = reconcile(env)
    assert_human_review(result, RC.DENIED, "RECON-NOT-APPLIED")
    assert any(e.startswith("GATE-") for e in result.evidence_ids)
    assert env.infra.mutations == 0
    assert env.infra.calls.count("restore_revision") == 1


def test_nothing_applied_and_policy_unreachable_fails_closed(make_env):
    env = unknown_env(make_env, applied=False)
    env.policy.mode = "unreachable"
    result = reconcile(env)
    assert result.status is OS.HUMAN_REVIEW
    assert env.infra.mutations == 0
    assert env.infra.calls.count("restore_revision") == 1


def test_a_refused_revalidation_settles_the_key_as_completed_human_review(make_env):
    env = unknown_env(make_env, applied=False)
    env.policy.mode = "revoked"
    result = reconcile(env)
    record = env.store.lookup(KEY)
    assert (record.state, record.result) == (KeyState.COMPLETED, result)
    assert env.store.get_status(OP) is OS.HUMAN_REVIEW


# --------------------------------------------------------------------------
# Cible modifiée par un tiers, lecture impossible
# --------------------------------------------------------------------------
@pytest.mark.parametrize("applied", [False, True], ids=["nothing-applied", "applied"])
def test_a_target_changed_by_a_third_party_is_diverged(make_env, applied):
    env = unknown_env(make_env, applied=applied)
    env.infra.set_live(env.infra.state.model_copy(update={"revision": "rev16", "resource_version": "9999"}))
    before = (env.infra.mutations, env.policy.calls)
    result = reconcile(env)
    assert_human_review(result, RC.RECONCILE_FIRST, "RECON-DIVERGED")
    assert (env.infra.mutations, env.policy.calls) == before
    assert env.store.events(OP)[-2:] == [(OS.UNKNOWN, OS.RECONCILING), (OS.RECONCILING, OS.HUMAN_REVIEW)]


def test_an_expected_revision_with_a_changed_resource_version_is_diverged(make_env):
    env = unknown_env(make_env, applied=False)
    env.infra.set_live(env.infra.state.model_copy(update={"resource_version": "9999"}))
    result = reconcile(env)
    assert_human_review(result, RC.RECONCILE_FIRST, "RECON-DIVERGED")
    assert env.infra.mutations == 0


def test_an_unreadable_target_goes_to_human_review(make_env):
    infra = FlakyReadInfra(LIVE)
    env = unknown_env(make_env, applied=False, infra=infra)
    infra.fail_reads = True
    result = reconcile(env)
    assert_human_review(result, RC.RECONCILE_FIRST, "RECON-READ-FAILED")
    assert infra.mutations == 0
    assert env.store.events(OP)[-2:] == [(OS.UNKNOWN, OS.RECONCILING), (OS.RECONCILING, OS.HUMAN_REVIEW)]


# --------------------------------------------------------------------------
# Verrou tenu par un autre owner
# --------------------------------------------------------------------------
def test_a_lock_held_by_another_owner_refuses_busy_and_leaves_everything_unknown(make_env):
    env = unknown_env(make_env, applied=True)
    events_before = env.store.events(OP)
    assert env.store.acquire_lock(target_key(env.action.target), "autre-worker", 600, env.clock.now()) is not None
    calls_before = env.infra.calls
    result = reconcile(env)
    assert (result.status, result.reason_code) == (OS.DENIED, RC.BUSY)
    assert env.infra.mutations == 1
    assert env.infra.calls == calls_before
    assert env.store.get_status(OP) is OS.UNKNOWN
    assert env.store.events(OP) == events_before
    assert env.store.lookup(KEY).state is KeyState.UNKNOWN
    assert env.store.get_status("OP-000002") is OS.DENIED


# --------------------------------------------------------------------------
# Reprise à nouveau incertaine, puis limite MAX_RESUMES
# --------------------------------------------------------------------------
def test_a_resume_that_is_uncertain_again_stays_unknown(make_env):
    env = unknown_env(make_env, applied=False)
    env.infra._fail_before = UNCERTAIN  # la panne persiste pendant la reprise
    result = reconcile(env)
    assert (result.status, result.reason_code) == (OS.UNKNOWN, RC.RECONCILE_FIRST)
    assert env.store.lookup(KEY).state is KeyState.UNKNOWN
    assert env.store.get_status(OP) is OS.UNKNOWN
    assert env.store.events(OP)[-3:] == [
        (OS.UNKNOWN, OS.RECONCILING),
        (OS.RECONCILING, OS.RUNNING),
        (OS.RUNNING, OS.UNKNOWN),
    ]
    assert env.store.resume_count(OP) == 1


def test_the_second_reconcile_hits_the_resume_limit_without_mutation(make_env):
    env = unknown_env(make_env, applied=False)
    env.infra._fail_before = UNCERTAIN
    reconcile(env)
    clear_faults(env.infra)
    mutations, writes = env.infra.mutations, env.infra.calls.count("restore_revision")
    policy_calls = env.policy.calls
    result = reconcile(env)
    assert_human_review(result, RC.RECONCILE_FIRST, "RECON-RESUME-LIMIT")
    assert env.infra.mutations == mutations == 0
    assert env.infra.calls.count("restore_revision") == writes
    assert env.policy.calls == policy_calls
    assert env.store.resume_count(OP) == MAX_RESUMES


def test_the_resume_limit_does_not_block_an_applied_effect(make_env):
    env = unknown_env(make_env, applied=False)
    env.infra._fail_after = UNCERTAIN  # la reprise applique puis reste incertaine
    first = reconcile(env)
    assert first.status is OS.UNKNOWN
    assert env.infra.mutations == 1
    clear_faults(env.infra)
    second = reconcile(env)
    assert (second.status, second.verdict) == (OS.RECOVERED, RV.RECOVERED)
    assert second.evidence_ids[0] == "RECON-APPLIED"
    assert env.infra.mutations == 1


# --------------------------------------------------------------------------
# Entrées invalides, clé absente / terminée / en conflit / en vol
# --------------------------------------------------------------------------
@pytest.mark.parametrize("bad", [None, {"action_id": "ACT-008"}, "ACT-008", 42])
def test_a_non_approved_action_is_rejected_without_any_adapter_call(make_env, bad):
    env = make_env("AUTH_VALID", verdict=RV.RECOVERED)
    with pytest.raises(InvalidActionError):
        env.executor.reconcile(bad)
    assert env.infra.calls == ()
    assert env.policy.calls == 0


def test_an_unknown_key_raises_nothing_to_reconcile_and_creates_no_operation(make_env):
    env = make_env("AUTH_VALID", verdict=RV.RECOVERED)
    with pytest.raises(NothingToReconcileError):
        reconcile(env)
    assert env.infra.calls == ()
    with pytest.raises(KeyError):
        env.store.get_status(OP)


def test_nothing_to_reconcile_is_a_lookup_error():
    assert issubclass(NothingToReconcileError, LookupError)


def test_a_completed_key_returns_the_stored_result_without_adapter_call(make_env):
    env = make_env("AUTH_VALID", verdict=RV.RECOVERED)
    first = env.execute()
    assert first.status is OS.RECOVERED
    calls, policy_calls, ops = env.infra.calls, env.policy.calls, env.store.events(OP)
    assert reconcile(env) == first
    assert env.infra.calls == calls
    assert env.policy.calls == policy_calls
    assert env.store.events(OP) == ops
    with pytest.raises(KeyError):
        env.store.get_status("OP-000002")


def test_a_different_payload_under_the_same_key_is_a_key_conflict(make_env, make_action):
    env = unknown_env(make_env, applied=True)
    other = make_action("AUTH_VALID", max_duration_s=121)
    assert payload_hash(other) != payload_hash(env.action)
    calls = env.infra.calls
    result = env.executor.reconcile(other)
    assert (result.status, result.reason_code) == (OS.DENIED, RC.KEY_CONFLICT)
    assert "GATE-KEY_CONFLICT" in result.evidence_ids
    assert env.infra.calls == calls
    assert env.store.lookup(KEY).state is KeyState.UNKNOWN
    assert env.store.get_status(OP) is OS.UNKNOWN


def _stranded_result(env) -> ActionResult:
    return ActionResult(
        schema_version="1.0", incident_id=env.action.incident_id, action_id=env.action.action_id,
        idempotency_key=KEY, status=OS.UNKNOWN, reason_code=RC.RECONCILE_FIRST,
        audit_status=AuditStatus.PENDING, timestamp=env.clock.now(),
    )


def test_a_reserved_key_is_refused_busy_without_adapter_call(make_env):
    env = make_env("AUTH_VALID", verdict=RV.RECOVERED)
    ph = payload_hash(env.action)
    op = env.store.create_operation(env.action, ph, env.clock.now())
    env.store.reserve(KEY, ph, op, env.clock.now())
    result = reconcile(env)
    assert (result.status, result.reason_code) == (OS.DENIED, RC.BUSY)
    assert "GATE-DUPLICATE_IN_FLIGHT" in result.evidence_ids
    assert env.infra.calls == ()
    assert env.store.lookup(KEY).state is KeyState.RESERVED


def test_an_unknown_key_whose_operation_is_not_reconcilable_is_refused_busy(make_env):
    env = make_env("AUTH_VALID", verdict=RV.RECOVERED)
    ph = payload_hash(env.action)
    op = env.store.create_operation(env.action, ph, env.clock.now())  # reste RECEIVED
    env.store.reserve(KEY, ph, op, env.clock.now())
    env.store.mark_unknown(KEY, op, _stranded_result(env))
    result = reconcile(env)
    assert (result.status, result.reason_code) == (OS.DENIED, RC.BUSY)
    assert "GATE-DUPLICATE_IN_FLIGHT" in result.evidence_ids
    assert env.infra.calls == ()
    assert env.store.get_status(op) is OS.RECEIVED
    assert env.store.lookup(KEY).state is KeyState.UNKNOWN


# --------------------------------------------------------------------------
# Canary : jamais repris automatiquement
# --------------------------------------------------------------------------
def test_a_canary_in_unknown_goes_to_human_review_unsupported(make_canary_env, canary_live):
    infra = MockInfrastructureAdapter(canary_live, fail_after_on={1: UNCERTAIN})
    env = make_canary_env(infra=infra, metrics=[OK])
    first = env.execute()
    assert first.status is OS.UNKNOWN
    clear_faults(infra)
    mutations, writes, policy_calls = infra.mutations, infra.calls.count("set_traffic"), env.policy.calls
    result = reconcile(env)
    assert_human_review(result, RC.RECONCILE_FIRST, "RECON-UNSUPPORTED")
    assert infra.mutations == mutations
    assert infra.calls.count("set_traffic") == writes
    assert env.policy.calls == policy_calls
    assert env.store.lookup(env.action.idempotency_key).state is KeyState.COMPLETED


# --------------------------------------------------------------------------
# Déploiement (S08)
# --------------------------------------------------------------------------
def deploy_unknown_env(make_deploy_env, *, applied: bool):
    fault = {"fail_after": UNCERTAIN} if applied else {"fail_before": UNCERTAIN}
    env = make_deploy_env(verdict=RV.RECOVERED, **fault)
    assert env.execute().status is OS.UNKNOWN
    assert env.infra.mutations == (1 if applied else 0)
    clear_faults(env.infra)
    return env


def test_deploy_timeout_after_application_is_verified_by_the_state_digest(make_deploy_env):
    env = deploy_unknown_env(make_deploy_env, applied=True)
    policy_calls = env.policy.calls
    result = reconcile(env)
    assert (result.status, result.verdict) == (OS.RECOVERED, RV.RECOVERED)
    assert result.evidence_ids[0] == "RECON-APPLIED"
    assert env.infra.mutations == 1
    assert env.policy.calls == policy_calls
    verifier = env.extras["verifier"]
    assert [(rev, digest) for _, _, rev, digest in verifier.state_seen] == [
        (env.action.target.revision, env.action.image_digest)
    ]
    assert verifier.seen == []


def test_deploy_with_nothing_applied_is_revalidated_and_resumed(make_deploy_env):
    env = deploy_unknown_env(make_deploy_env, applied=False)
    result = reconcile(env)
    assert result.status is OS.RECOVERED
    assert result.evidence_ids[0] == "RECON-RESUMED"
    assert env.infra.mutations == 1
    assert env.infra.calls.count("deploy_image") == 2


def test_deploy_with_a_changed_uid_is_diverged(make_deploy_env):
    env = deploy_unknown_env(make_deploy_env, applied=False)
    env.infra.set_live(env.infra.state.model_copy(update={"uid": "uid-autre"}))
    result = reconcile(env)
    assert_human_review(result, RC.RECONCILE_FIRST, "RECON-DIVERGED")
    assert env.infra.mutations == 0


# --------------------------------------------------------------------------
# Reçu de réconciliation distinct, idempotence après réconciliation
# --------------------------------------------------------------------------
def test_the_reconcile_receipt_is_distinct_and_the_original_is_kept(make_env):
    env = unknown_env(make_env, applied=True)
    assert outbox_ids(env) == ["RCPT-OP-000001"]
    result = reconcile(env)
    assert outbox_ids(env) == ["RCPT-OP-000001", "RCPT-OP-000001-R1"]
    assert result.audit_status is AuditStatus.DELIVERED
    assert len(env.audit_lines()) == 2


def test_a_second_resume_attempt_gets_receipt_r2(make_env):
    env = unknown_env(make_env, applied=False)
    env.infra._fail_before = UNCERTAIN
    reconcile(env)
    reconcile(env)
    assert outbox_ids(env) == ["RCPT-OP-000001", "RCPT-OP-000001-R1", "RCPT-OP-000001-R2"]


def test_execute_after_reconcile_returns_the_reconciled_result_without_effect(make_env):
    env = unknown_env(make_env, applied=True)
    reconciled = reconcile(env)
    calls, policy_calls = env.infra.calls, env.policy.calls
    assert env.execute() == reconciled
    assert env.infra.calls == calls
    assert env.policy.calls == policy_calls


def test_reconcile_twice_is_idempotent(make_env):
    env = unknown_env(make_env, applied=True)
    first = reconcile(env)
    calls = env.infra.calls
    assert reconcile(env) == first
    assert env.infra.calls == calls
    assert outbox_ids(env) == ["RCPT-OP-000001", "RCPT-OP-000001-R1"]


def test_an_exception_after_running_leaves_the_operation_and_key_unknown(make_env):
    env = unknown_env(make_env, applied=False)
    env.infra._fail_before = RuntimeError("panne inattendue")
    result = reconcile(env)  # une erreur du playbook est classée UNKNOWN par le chemin normal
    assert result.status is OS.UNKNOWN
    assert env.store.get_status(OP) is OS.UNKNOWN
    assert env.store.lookup(KEY).state is KeyState.UNKNOWN


# --------------------------------------------------------------------------
# Store : settle_unknown, resume_count
# --------------------------------------------------------------------------
@pytest.fixture
def stranded(store, make_action, clock):
    """Clé ``UNKNOWN`` posée directement dans le store (opération ``OP-000001``)."""
    action = make_action("AUTH_VALID")
    ph = payload_hash(action)
    op = store.create_operation(action, ph, clock.now())
    store.reserve(action.idempotency_key, ph, op, clock.now())
    result = ActionResult(
        schema_version="1.0", incident_id=action.incident_id, action_id=action.action_id,
        idempotency_key=action.idempotency_key, status=OS.UNKNOWN, reason_code=RC.RECONCILE_FIRST,
        audit_status=AuditStatus.PENDING, timestamp=clock.now(),
    )
    store.mark_unknown(action.idempotency_key, op, result)
    final = result.model_copy(update={"status": OS.RECOVERED, "reason_code": None, "verdict": RV.RECOVERED})
    return store, action.idempotency_key, op, result, final


def test_settle_unknown_moves_the_key_to_completed_with_the_new_result(stranded):
    store, key, op, _, final = stranded
    store.settle_unknown(key, op, final, KeyState.COMPLETED)
    record = store.lookup(key)
    assert (record.state, record.result, record.operation_id) == (KeyState.COMPLETED, final, op)


def test_settle_unknown_can_keep_the_key_unknown_with_a_replaced_result(stranded):
    store, key, op, original, _ = stranded
    newer = original.model_copy(update={"evidence_ids": ("RECON-RESUMED",)})
    store.settle_unknown(key, op, newer, KeyState.UNKNOWN)
    record = store.lookup(key)
    assert (record.state, record.result) == (KeyState.UNKNOWN, newer)


def test_settle_unknown_refuses_a_completed_key(stranded):
    store, key, op, _, final = stranded
    store.settle_unknown(key, op, final, KeyState.COMPLETED)
    with pytest.raises(KeyStateError):
        store.settle_unknown(key, op, final, KeyState.COMPLETED)


def test_settle_unknown_refuses_another_operation(stranded):
    store, key, _, _, final = stranded
    with pytest.raises(KeyStateError):
        store.settle_unknown(key, "OP-000099", final, KeyState.COMPLETED)
    assert store.lookup(key).state is KeyState.UNKNOWN


def test_settle_unknown_refuses_an_absent_key(stranded):
    store, _, op, _, final = stranded
    with pytest.raises(KeyStateError):
        store.settle_unknown("ABSENTE", op, final, KeyState.COMPLETED)


def test_settle_unknown_refuses_a_reserved_key(store, make_action, clock):
    action = make_action("AUTH_VALID")
    ph = payload_hash(action)
    op = store.create_operation(action, ph, clock.now())
    store.reserve(action.idempotency_key, ph, op, clock.now())
    result = ActionResult(
        schema_version="1.0", incident_id=action.incident_id, action_id=action.action_id,
        idempotency_key=action.idempotency_key, status=OS.UNKNOWN, reason_code=RC.RECONCILE_FIRST,
        audit_status=AuditStatus.PENDING, timestamp=clock.now(),
    )
    with pytest.raises(KeyStateError):
        store.settle_unknown(action.idempotency_key, op, result, KeyState.COMPLETED)
    assert store.lookup(action.idempotency_key).state is KeyState.RESERVED


def test_settle_unknown_forbids_the_reserved_target_state(stranded):
    store, key, op, original, _ = stranded
    with pytest.raises(ValueError):
        store.settle_unknown(key, op, original, KeyState.RESERVED)
    assert store.lookup(key).state is KeyState.UNKNOWN


def test_resume_count_counts_only_reconciling_to_running_events(stranded, clock):
    store, _, op, _, _ = stranded
    assert store.resume_count(op) == 0
    for src, dst in [
        (OS.RECEIVED, OS.VALIDATING), (OS.VALIDATING, OS.READY), (OS.READY, OS.RUNNING),
        (OS.RUNNING, OS.UNKNOWN), (OS.UNKNOWN, OS.RECONCILING),
    ]:
        store.transition(op, src, dst, clock.now())
    assert store.resume_count(op) == 0
    store.transition(op, OS.RECONCILING, OS.RUNNING, clock.now())
    assert store.resume_count(op) == 1
    store.transition(op, OS.RUNNING, OS.UNKNOWN, clock.now())
    store.transition(op, OS.UNKNOWN, OS.RECONCILING, clock.now())
    store.transition(op, OS.RECONCILING, OS.RUNNING, clock.now())
    assert store.resume_count(op) == 2


def test_resume_count_of_an_unknown_operation_is_zero(store):
    assert store.resume_count("OP-000042") == 0
