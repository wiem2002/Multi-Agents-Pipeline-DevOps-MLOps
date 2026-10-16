"""Tests de l'exécuteur (pipeline S01-S04, S06, S10) — phase RED.

Invariant central : **chaque refus laisse ``infra.mutations == 0``**, porte le
statut et le ``reason_code`` attendus et n'est **pas** stocké sous la clé
d'idempotence (``store.lookup(key)`` reste ``None``).

Correspondance avec ``notes/evals.md`` : EV-002..006 (refus), EV-007..010
(idempotence, concurrence, incertitude), EV-014/015 (verrou, fencing),
EV-020 (échec de rollback), EV-028/029 (reçu, outbox), EV-031/032 (frontières).
Phase 2 : sans S05, le cas valide se termine en HUMAN_REVIEW / INCONCLUSIVE.
"""

from __future__ import annotations

import json
import threading
from datetime import timedelta

import pytest

from a5.adapters.base import (
    InfraPermanentError,
    InfraUncertainError,
    PreconditionFailedError,
    StaleFencingTokenError,
    TargetNotFoundError,
)
from a5.adapters.mock import MockInfrastructureAdapter
from a5.audit import flush_outbox
from a5.executor import InvalidActionError
from a5.fixtures import FIXTURE_NOW, load_fixture
from a5.policy_client import PolicyDecision
from a5.schemas import (
    ActionResult,
    AuditStatus,
    OperationStatus,
    ReasonCode,
    RecoveryVerdict,
    payload_hash,
)
from a5.store import KeyState, target_key

OS = OperationStatus
RC = ReasonCode
RV = RecoveryVerdict
LIVE = load_fixture("AUTH_VALID").live_state
TKEY = "staging/mlops/prediction-api"
VALID_PATH = [(OS.RECEIVED, OS.VALIDATING), (OS.VALIDATING, OS.READY), (OS.READY, OS.RUNNING), (OS.RUNNING, OS.VERIFYING)]


class SpyInfra(MockInfrastructureAdapter):
    """Adaptateur simulé avec crochets : permet d'agir entre deux appels de l'exécuteur."""

    def __init__(self, initial):
        super().__init__(initial)
        self.read_count = 0
        self.on_read = None
        self.on_restore = None

    def read_target(self, target):
        self.read_count += 1
        if self.on_read is not None:
            self.on_read(self.read_count)
        return super().read_target(target)

    def restore_revision(self, *args, **kwargs):
        if self.on_restore is not None:
            self.on_restore()
        return super().restore_revision(*args, **kwargs)


class BarrierPolicy:
    """Policy valide dont le premier ``verify`` attend la barrière (force le chevauchement)."""

    def __init__(self, barrier):
        self._barrier = barrier
        self._lock = threading.Lock()
        self._waited = False
        self.calls = 0

    def verify(self, action):
        with self._lock:
            self.calls += 1
            first = not self._waited
            self._waited = True
        if first:
            self._barrier.wait(timeout=10)
        return PolicyDecision.VALID


def assert_refused(env, result, status, reason):
    """Invariant central d'un refus : zéro mutation, bons codes, rien sous la clé."""
    assert isinstance(result, ActionResult)
    assert result.status is status
    assert result.reason_code is reason
    assert result.verdict is None
    assert env.infra.mutations == 0
    assert "restore_revision" not in env.infra.calls
    assert env.store.lookup(env.action.idempotency_key) is None


def lock_is_free(env):
    """Vrai si le verrou de la cible est libre (et le prend, jeton ≥ 1)."""
    token = env.store.acquire_lock(target_key(env.action.target), "probe", 60, env.clock.now())
    return token is not None


# --------------------------------------------------------------------------
# Cas valide (Phase 2 : HUMAN_REVIEW / INCONCLUSIVE)
# --------------------------------------------------------------------------
def test_valid_rollback_ends_in_human_review_with_one_mutation(make_env):
    """Cas nominal Phase 2 (arbitrage D-026 §1) : pas de S05, donc jamais RECOVERED par défaut."""
    env = make_env()
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.HUMAN_REVIEW, None, RV.INCONCLUSIVE)
    assert env.infra.mutations == 1
    assert (result.before_revision, result.after_revision) == ("rev18", "rev17")
    assert env.infra.state.revision == "rev17"


def test_valid_result_echoes_identifiers_and_clock(make_env):
    env = make_env()
    result = env.execute()
    assert result.idempotency_key == env.action.idempotency_key
    assert result.action_id == env.action.action_id
    assert result.incident_id == env.action.incident_id
    assert result.timestamp == env.clock.now()


def test_valid_result_keeps_playbook_and_verifier_evidence(make_env):
    result = make_env().execute()
    assert {"MUT-1", "VERIF-PENDING-S05"} <= set(result.evidence_ids)


def test_valid_run_persists_the_full_state_path(make_env):
    env = make_env()
    env.execute()
    assert env.store.get_status("OP-000001") is OS.HUMAN_REVIEW
    assert env.store.events("OP-000001") == [*VALID_PATH, (OS.VERIFYING, OS.HUMAN_REVIEW)]


def test_valid_run_stores_the_result_under_the_key(make_env):
    env = make_env()
    result = env.execute()
    record = env.store.lookup(env.action.idempotency_key)
    assert record.state is KeyState.COMPLETED
    assert record.payload_hash == payload_hash(env.action)
    assert record.result == result


def test_valid_run_releases_the_lock(make_env):
    env = make_env()
    env.execute()
    assert env.store.acquire_lock(TKEY, "probe", 60, env.clock.now()) == 2


def test_valid_run_delivers_the_audit(make_env):
    env = make_env()
    result = env.execute()
    assert (result.audit_status, result.audit_ref) == (AuditStatus.DELIVERED, "AUD-0001")
    assert len(env.audit_lines()) == 1
    assert env.store.outbox_pending() == []


@pytest.mark.parametrize(
    ("verdict", "status"),
    [
        (RV.RECOVERED, OS.RECOVERED),
        (RV.INCONCLUSIVE, OS.HUMAN_REVIEW),
        (RV.PARTIAL, OS.HUMAN_REVIEW),
        (RV.WATCH, OS.HUMAN_REVIEW),
        (RV.FAILED, OS.ESCALATED),
    ],
)
def test_verifier_verdict_drives_the_final_status(make_env, verdict, status):
    env = make_env(verdict=verdict)
    result = env.execute()
    assert (result.status, result.verdict) == (status, verdict)
    assert env.infra.mutations == 1
    assert env.store.get_status("OP-000001") is status


def test_failed_verdict_goes_through_failed_then_escalated(make_env):
    env = make_env(verdict=RV.FAILED)
    env.execute()
    assert env.store.events("OP-000001")[-2:] == [(OS.VERIFYING, OS.FAILED), (OS.FAILED, OS.ESCALATED)]


def test_verifier_receives_the_state_after_the_mutation(make_env):
    env = make_env(verdict=RV.RECOVERED)
    env.execute()
    (seen_action, after), = env.extras["verifier"].seen
    assert seen_action == env.action
    assert after.revision == "rev17"


def test_recovered_requires_a_recovered_verdict(make_env):
    """Garde-fou D-007 : sans télémétrie, l'exécuteur ne déclare jamais RECOVERED."""
    env = make_env()
    assert env.execute().status is not OS.RECOVERED


@pytest.mark.xfail(strict=True, reason="S05 Phase 3 : RECOVERED exige la télémétrie")
def test_auth_valid_matches_fixture_expected(make_env):
    """La cible Phase 3 : ``fixture.expected`` (RECOVERED) n'est atteignable qu'avec S05."""
    env = make_env("AUTH_VALID")
    result = env.execute()
    expected = env.fixture.expected
    assert (result.status, result.reason_code, result.verdict) == (
        expected.status,
        expected.reason_code,
        expected.verdict,
    )
    assert (env.infra.mutations, result.audit_status) == (expected.mutations, expected.audit_status)


# --------------------------------------------------------------------------
# Refus de la porte et du préflight (EV-002..006, EV-031)
# --------------------------------------------------------------------------
REFUSALS = [
    pytest.param("AUTH_EXPIRED", {}, OS.EXPIRED, RC.EXPIRED, id="EV-002-expired"),
    pytest.param("AUTH_WRONG", {}, OS.DENIED, RC.DENIED, id="EV-003-out-of-scope"),
    pytest.param("STALE_TARGET", {}, OS.STALE_TARGET, RC.STALE_TARGET, id="EV-004-stale-revision"),
    pytest.param("AUTH_VALID", {"policy_mode": "unreachable"}, OS.DENIED, RC.DENIED, id="EV-005-policy-down"),
    pytest.param("AUTH_VALID", {"policy_mode": "revoked"}, OS.DENIED, RC.DENIED, id="policy-revoked"),
    pytest.param("AUTH_VALID", {"approval_ref": "AUTH-999"}, OS.DENIED, RC.DENIED, id="EV-006-unknown-ref"),
    pytest.param("AUTH_VALID", {"playbook_id": "drop_database"}, OS.DENIED, RC.DENIED, id="EV-031-playbook"),
    pytest.param("AUTH_VALID", {"params": {"force": True}}, OS.DENIED, RC.DENIED, id="EV-031-params"),
    pytest.param(
        "AUTH_VALID",
        {"live": LIVE.model_copy(update={"uid": "uid-recree"})},
        OS.STALE_TARGET,
        RC.STALE_TARGET,
        id="stale-uid",
    ),
    pytest.param(
        "AUTH_VALID",
        {"live": LIVE.model_copy(update={"resource_version": "4790"})},
        OS.STALE_TARGET,
        RC.STALE_TARGET,
        id="stale-resource-version",
    ),
    pytest.param(
        "AUTH_VALID",
        {"live": LIVE.model_copy(update={"deployment": "other-api"})},
        OS.DENIED,
        RC.DENIED,
        id="target-not-found",
    ),
]


@pytest.mark.parametrize(("fixture", "kwargs", "status", "reason"), REFUSALS)
def test_refusal_is_fail_closed(make_env, fixture, kwargs, status, reason):
    """EV-002..006 et EV-031 : zéro mutation, statut/motif attendus, rien stocké sous la clé."""
    env = make_env(fixture, **kwargs)
    result = env.execute()
    assert_refused(env, result, status, reason)


@pytest.mark.parametrize(("fixture", "kwargs", "status", "reason"), REFUSALS)
def test_refusal_is_closed_audited_and_leaves_no_lock(make_env, fixture, kwargs, status, reason):
    env = make_env(fixture, **kwargs)
    result = env.execute()
    assert env.store.get_status("OP-000001") is status
    assert env.store.events("OP-000001")[0] == (OS.RECEIVED, OS.VALIDATING)
    assert result.audit_status is AuditStatus.DELIVERED
    assert result.audit_ref is not None
    assert len(env.audit_lines()) == 1
    assert env.store.acquire_lock(TKEY, "probe", 60, env.clock.now()) == 1


@pytest.mark.parametrize("name", ["AUTH_EXPIRED", "AUTH_WRONG", "STALE_TARGET", "ROLLBACK_FAILED"])
def test_fixture_expectations_for_refusals(make_env, name):
    """Les 4 fixtures de refus/échec donnent exactement ``fixture.expected`` (déjà valable en Phase 2)."""
    env = make_env(name)
    result = env.execute()
    expected = env.fixture.expected
    assert (result.status, result.reason_code, result.verdict) == (
        expected.status,
        expected.reason_code,
        expected.verdict,
    )
    assert env.infra.mutations == expected.mutations
    assert result.audit_status is expected.audit_status


def test_gate_refusal_does_not_call_restore_for_unlisted_playbook(make_env):
    """EV-031 : aucune écriture ; la lecture de la cible précède la porte (spec §7 étape 2)."""
    env = make_env(playbook_id="drop_database")
    env.execute()
    assert "restore_revision" not in env.infra.calls
    assert env.infra.mutations == 0


def test_refusal_is_not_stored_so_a_later_valid_retry_executes(make_env):
    """Un refus ne verrouille pas la clé : la même action, devenue valide, s'exécute."""
    env = make_env("AUTH_EXPIRED")
    assert env.execute().status is OS.EXPIRED
    env.clock.set(FIXTURE_NOW - timedelta(minutes=40))
    retry = env.execute()
    assert retry.status is OS.HUMAN_REVIEW
    assert env.infra.mutations == 1
    assert env.store.get_status("OP-000002") is OS.HUMAN_REVIEW


# --------------------------------------------------------------------------
# Frontières d'entrée (EV-032)
# --------------------------------------------------------------------------
def test_invalid_action_error_is_a_value_error():
    assert issubclass(InvalidActionError, ValueError)


@pytest.mark.parametrize(
    "bad",
    [None, "ACT-008", 42, object(), {"action_id": "ACT-008"}, load_fixture("AUTH_VALID")],
    ids=["none", "str", "int", "object", "dict", "fixture"],
)
def test_non_approved_action_is_rejected_without_adapter_call(make_env, bad):
    """EV-032 : action sans ``ApprovedAction`` -> refus, aucun appel d'adaptateur."""
    env = make_env()
    with pytest.raises(InvalidActionError):
        env.executor.execute(bad)
    assert env.infra.calls == ()
    assert env.infra.mutations == 0
    assert env.policy.calls == 0
    assert env.store.lookup(env.action.idempotency_key) is None


def test_full_dict_is_not_accepted_by_execute(make_env):
    env = make_env()
    with pytest.raises(InvalidActionError):
        env.executor.execute(env.action.model_dump(mode="json"))
    assert env.infra.calls == ()


def _drop(raw, key):
    return {k: v for k, v in raw.items() if k != key}


@pytest.mark.parametrize(
    "build",
    [
        lambda raw: "pas du json",
        lambda raw: b"\xff\xfe",
        lambda raw: "{}",
        lambda raw: "[]",
        lambda raw: '{"a": 1, "a": 2}',
        lambda raw: _drop(raw, "approval_ref"),
        lambda raw: {**raw, "unknown_field": 1},
        lambda raw: {**raw, "action_type": "FORMAT_DISK"},
        lambda raw: None,
        lambda raw: 42,
    ],
    ids=["text", "bytes", "empty-object", "list", "dup-key", "missing-field", "extra-field", "bad-type", "none", "int"],
)
def test_execute_payload_rejects_malformed_input(make_env, build):
    """EV-032 : payload non valide -> InvalidActionError, adaptateur et Policy jamais appelés."""
    env = make_env()
    raw = env.action.model_dump(mode="json")
    with pytest.raises(InvalidActionError):
        env.executor.execute_payload(build(raw))
    assert env.infra.calls == ()
    assert env.policy.calls == 0


@pytest.mark.parametrize(
    "encode",
    [
        lambda raw: raw,
        lambda raw: json.dumps(raw),
        lambda raw: json.dumps(raw).encode("utf-8"),
    ],
    ids=["dict", "str", "bytes"],
)
def test_execute_payload_accepts_valid_input(make_env, encode):
    env = make_env()
    result = env.executor.execute_payload(encode(env.action.model_dump(mode="json")))
    assert result.status is OS.HUMAN_REVIEW
    assert env.infra.mutations == 1


# --------------------------------------------------------------------------
# Idempotence séquentielle et conflit de clé (EV-007, EV-009)
# --------------------------------------------------------------------------
def test_duplicate_call_returns_the_stored_result(make_env):
    """EV-007 : 2ᵉ appel = résultat stocké, une seule mutation."""
    env = make_env("DUPLICATE")
    results = [env.execute() for _ in range(env.fixture.calls)]
    assert results[1] == results[0]
    assert env.infra.mutations == env.fixture.expected.mutations == 1


def test_duplicate_call_has_no_side_effect(make_env):
    env = make_env("DUPLICATE")
    env.execute()
    calls, policy_calls, lines = env.infra.calls, env.policy.calls, env.audit_lines()
    env.execute()
    assert env.infra.calls == calls
    assert env.policy.calls == policy_calls
    assert env.audit_lines() == lines


def test_duplicate_call_does_not_create_a_new_operation(make_env):
    env = make_env("DUPLICATE")
    env.execute()
    env.execute()
    env.store.create_operation(env.action, payload_hash(env.action), env.clock.now())
    assert env.store.get_status("OP-000002") is OS.RECEIVED


def test_same_key_other_payload_is_a_key_conflict(make_env, make_action):
    """EV-009 : même clé, payload différent -> DENIED/KEY_CONFLICT, rien de nouveau sous la clé."""
    env = make_env()
    first = env.execute()
    before = env.store.lookup(env.action.idempotency_key)
    other = make_action(max_duration_s=60)
    result = env.executor.execute(other)
    assert (result.status, result.reason_code, result.verdict) == (OS.DENIED, RC.KEY_CONFLICT, None)
    assert env.infra.mutations == 1
    assert env.store.lookup(env.action.idempotency_key) == before
    assert before.result == first
    assert result.audit_status is AuditStatus.DELIVERED


def test_key_conflict_creates_a_denied_operation_and_a_receipt(make_env, make_action):
    env = make_env()
    env.execute()
    env.executor.execute(make_action(max_duration_s=60))
    assert env.store.get_status("OP-000002") is OS.DENIED
    assert len(env.audit_lines()) == 2


def test_key_conflict_does_not_touch_the_adapter(make_env, make_action):
    env = make_env()
    env.execute()
    calls = env.infra.calls
    env.executor.execute(make_action(max_duration_s=60))
    assert env.infra.calls == calls


def test_reserved_key_in_flight_is_busy(make_env):
    """Clé déjà RESERVED (autre exécution en cours) : DENIED/BUSY, réservation intacte."""
    env = make_env()
    ph = payload_hash(env.action)
    op = env.store.create_operation(env.action, ph, env.clock.now())
    env.store.reserve(env.action.idempotency_key, ph, op, env.clock.now())
    before = env.store.lookup(env.action.idempotency_key)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.DENIED, RC.BUSY)
    assert env.infra.mutations == 0
    assert env.store.lookup(env.action.idempotency_key) == before


# --------------------------------------------------------------------------
# Concurrence (EV-008)
# --------------------------------------------------------------------------
@pytest.mark.parametrize("attempt", range(10))
def test_concurrent_executions_apply_a_single_mutation(make_env, run_concurrently, attempt):
    """EV-008 : 2 exécuteurs, 2 stores sur le même fichier, même infra -> mutations == 1."""
    barrier = threading.Barrier(2, timeout=10)
    env1 = make_env(policy=BarrierPolicy(barrier))
    env2 = make_env(policy=BarrierPolicy(barrier), infra=env1.infra, db_path=env1.db_path, owner="a5-worker-2")
    results = run_concurrently([env1.execute, env2.execute])
    assert env1.infra.mutations == 1
    winners = [r for r in results if r.status is OS.HUMAN_REVIEW]
    losers = [r for r in results if r.status is not OS.HUMAN_REVIEW]
    assert winners
    assert all((r.status, r.reason_code) == (OS.DENIED, RC.BUSY) for r in losers)
    assert all(w == winners[0] for w in winners)
    record = env1.store.lookup(env1.action.idempotency_key)
    assert record.state is KeyState.COMPLETED
    assert record.result == winners[0]
    assert lock_is_free(env1)


# --------------------------------------------------------------------------
# Incertitude et reprise (EV-010)
# --------------------------------------------------------------------------
UNCERTAIN_CASES = [
    pytest.param("fail_after", InfraUncertainError, 1, id="uncertain-after-effect"),
    pytest.param("fail_before", InfraUncertainError, 0, id="uncertain-before-effect"),
    pytest.param("fail_before", RuntimeError, 0, id="unexpected-exception"),
    pytest.param("fail_after", RuntimeError, 1, id="unexpected-after-effect"),
]


@pytest.mark.parametrize(("where", "exc", "mutations"), UNCERTAIN_CASES)
def test_uncertain_failure_is_unknown_reconcile_first(make_env, where, exc, mutations):
    """EV-010 : effet incertain -> UNKNOWN / RECONCILE_FIRST, clé UNKNOWN, résultat conservé."""
    env = make_env(**{where: exc("coupure")})
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.UNKNOWN, RC.RECONCILE_FIRST, None)
    assert env.infra.mutations == mutations
    record = env.store.lookup(env.action.idempotency_key)
    assert record.state is KeyState.UNKNOWN
    assert record.result == result
    assert env.store.get_status("OP-000001") is OS.UNKNOWN
    assert env.store.events("OP-000001")[-1] == (OS.RUNNING, OS.UNKNOWN)


@pytest.mark.parametrize(("where", "exc", "mutations"), UNCERTAIN_CASES)
def test_recall_after_unknown_returns_stored_result_without_new_mutation(make_env, where, exc, mutations):
    """EV-010 : rappel après UNKNOWN -> même résultat, pas de double mutation, aucun appel infra."""
    env = make_env(**{where: exc("coupure")})
    first = env.execute()
    calls = env.infra.calls
    again = env.execute()
    assert again == first
    assert env.infra.mutations == mutations
    assert env.infra.calls == calls


def test_running_is_persisted_before_the_playbook_runs(make_env):
    """EV-010 : la clé est RESERVED et l'opération RUNNING avant la mutation (survit à un crash)."""
    spy = SpyInfra(LIVE)
    env = make_env(infra=spy)
    seen = {}

    def snapshot():
        seen["status"] = env.store.get_status("OP-000001")
        seen["key_state"] = env.store.lookup(env.action.idempotency_key).state

    spy.on_restore = snapshot
    env.execute()
    assert seen == {"status": OS.RUNNING, "key_state": KeyState.RESERVED}


# --------------------------------------------------------------------------
# Verrou, fencing, revérification avant RUNNING (EV-014, EV-015)
# --------------------------------------------------------------------------
def test_target_locked_by_another_worker_is_busy(make_env):
    """EV-014 : verrou tenu par un autre worker -> DENIED/BUSY, aucune mutation, verrou intact."""
    env = make_env()
    env.store.acquire_lock(TKEY, "autre-worker", 120, env.clock.now())
    result = env.execute()
    assert_refused(env, result, OS.DENIED, RC.BUSY)
    assert env.store.acquire_lock(TKEY, "probe", 120, env.clock.now()) is None


@pytest.mark.parametrize(
    "setup",
    [
        pytest.param({}, id="success"),
        pytest.param({"fail_before": InfraUncertainError("x")}, id="uncertain"),
        pytest.param({"fail_before": RuntimeError("x")}, id="unexpected-exception"),
        pytest.param({"fail_before": InfraPermanentError("x")}, id="permanent"),
        pytest.param({"verdict": RV.FAILED}, id="verification-failed"),
    ],
)
def test_lock_is_released_after_any_outcome(make_env, setup):
    """EV-014 : le verrou est libéré même après exception."""
    env = make_env(**setup)
    env.execute()
    assert lock_is_free(env)


def test_stale_fencing_token_at_commit_time_is_rejected(make_env):
    """EV-015 : lock expiré + worker lent -> écriture refusée, mutation périmée rejetée."""
    spy = SpyInfra(LIVE)
    env = make_env(infra=spy)

    def steal(count):
        if count == 2:  # relecture juste avant RUNNING
            env.clock.advance(env.action.max_duration_s + 1)
            assert env.store.acquire_lock(TKEY, "voleur", 120, env.clock.now()) == 2

    spy.on_read = steal
    result = env.execute()
    assert result.status in {OS.DENIED, OS.STALE_TARGET}
    assert result.reason_code.value == result.status.value
    assert env.infra.mutations == 0
    assert env.store.lookup(env.action.idempotency_key) is None
    assert env.store.acquire_lock(TKEY, "probe", 120, env.clock.now()) is None  # le verrou du voleur est intact


def test_adapter_rejection_of_stale_token_is_escalated(make_env):
    """EV-015 : jeton refusé par l'adaptateur (permanent) -> ESCALATED, aucune mutation."""
    env = make_env(fail_before=StaleFencingTokenError("jeton périmé"))
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.DENIED)
    assert env.infra.mutations == 0


def test_target_changed_between_gate_and_running_is_stale(make_env):
    """Revérification (TOCTOU) : la cible change après la porte -> STALE_TARGET, rien sous la clé."""
    spy = SpyInfra(LIVE)
    env = make_env(infra=spy)
    spy.on_read = lambda n: spy.set_live(LIVE.model_copy(update={"revision": "rev19"})) if n == 2 else None
    result = env.execute()
    assert_refused(env, result, OS.STALE_TARGET, RC.STALE_TARGET)
    assert env.store.events("OP-000001")[-1] == (OS.READY, OS.STALE_TARGET)
    assert lock_is_free(env)


def test_approval_expiring_between_gate_and_running_is_expired(make_env):
    """Revérification (I3, B08) : l'approbation expire avant RUNNING -> EXPIRED, aucune mutation."""
    spy = SpyInfra(LIVE)
    env = make_env(infra=spy, approval_expires_at="2026-10-16T17:31:00Z")
    spy.on_read = lambda n: env.clock.advance(61) if n == 2 else None
    result = env.execute()
    assert_refused(env, result, OS.EXPIRED, RC.EXPIRED)
    assert env.store.events("OP-000001")[-1] == (OS.READY, OS.EXPIRED)
    assert lock_is_free(env)


def test_key_is_abandoned_when_the_recheck_fails(make_env):
    spy = SpyInfra(LIVE)
    env = make_env(infra=spy)
    spy.on_read = lambda n: spy.set_live(LIVE.model_copy(update={"uid": "uid-recree"})) if n == 2 else None
    env.execute()
    assert env.store.lookup(env.action.idempotency_key) is None


# --------------------------------------------------------------------------
# Échec du rollback (EV-020)
# --------------------------------------------------------------------------
def test_missing_target_revision_is_escalated_no_target(make_env):
    """EV-020 : ROLLBACK_FAILED -> NO_TARGET -> ESCALATED, aucune mutation, aucune boucle."""
    env = make_env("ROLLBACK_FAILED")
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.ESCALATED, RC.NO_TARGET, None)
    assert env.infra.mutations == 0
    assert "restore_revision" not in env.infra.calls
    assert env.store.events("OP-000001")[-2:] == [(OS.RUNNING, OS.FAILED), (OS.FAILED, OS.ESCALATED)]
    assert result.audit_status is AuditStatus.DELIVERED


def test_failed_rollback_is_stored_and_not_retried(make_env):
    """EV-020 : le résultat d'échec est stocké ; un rappel ne relance rien (pas de boucle)."""
    env = make_env("ROLLBACK_FAILED")
    first = env.execute()
    calls = env.infra.calls
    assert env.store.lookup(env.action.idempotency_key).state is KeyState.COMPLETED
    assert env.execute() == first
    assert env.infra.calls == calls


@pytest.mark.parametrize(
    "exc",
    [InfraPermanentError, PreconditionFailedError, StaleFencingTokenError, TargetNotFoundError],
)
def test_permanent_infra_error_is_failed_then_escalated(make_env, exc):
    """EV-020 : erreur permanente (rien appliqué) -> FAILED -> ESCALATED / DENIED, clé COMPLETED."""
    env = make_env(fail_before=exc("refus"))
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.ESCALATED, RC.DENIED, None)
    assert env.infra.mutations == 0
    assert env.store.events("OP-000001")[-2:] == [(OS.RUNNING, OS.FAILED), (OS.FAILED, OS.ESCALATED)]
    assert env.store.lookup(env.action.idempotency_key).state is KeyState.COMPLETED


# --------------------------------------------------------------------------
# Reçu et audit (EV-028, EV-029)
# --------------------------------------------------------------------------
def test_receipt_is_complete_for_a_normal_execution(make_env):
    """EV-028 : le reçu publié porte l'autorisation, les versions et le hash du payload."""
    env = make_env()
    env.execute()
    text = "\n".join(env.audit_lines())
    for expected in (env.action.approval_ref, payload_hash(env.action), "rev17", "rev18", env.action.action_id):
        assert expected in text


def test_receipt_masks_secrets(make_env):
    """EV-028 : secrets masqués dans le reçu (action refusée : params hors allowlist)."""
    env = make_env(params={"api_token": "s3cr3t"})
    result = env.execute()
    assert result.status is OS.DENIED
    text = "\n".join(env.audit_lines())
    assert text
    assert "s3cr3t" not in text
    assert "***" in text


def test_audit_down_keeps_the_receipt_in_the_outbox(make_env):
    """EV-029 : AUDIT_DOWN -> audit_status=PENDING, pas d'audit_ref, outbox conservée."""
    env = make_env("AUDIT_DOWN")
    result = env.execute()
    assert (result.audit_status, result.audit_ref) == (AuditStatus.PENDING, None)
    assert result.reason_code is None
    assert env.infra.mutations == env.fixture.expected.mutations == 1
    assert len(env.store.outbox_pending()) == 1
    assert env.audit_lines() == []


def test_audit_down_does_not_block_or_repeat_the_action(make_env):
    env = make_env("AUDIT_DOWN")
    first = env.execute()
    assert env.execute() == first
    assert env.infra.mutations == 1


def test_outbox_is_republished_idempotently_once_the_sink_is_back(make_env):
    """EV-029 : republication idempotente après retour de BO05."""
    env = make_env("AUDIT_DOWN")
    env.execute()
    env.sink.available = True
    assert flush_outbox(env.store, env.sink, env.clock.now()) == 1
    assert env.store.outbox_pending() == []
    assert len(env.audit_lines()) == 1
    assert flush_outbox(env.store, env.sink, env.clock.now()) == 0
    assert len(env.audit_lines()) == 1


def test_refusal_with_audit_down_is_pending_and_still_zero_mutation(make_env):
    """EV-029 + EV-002 : un refus reste un refus quand l'audit est indisponible."""
    env = make_env("AUTH_EXPIRED", audit_available=False)
    result = env.execute()
    assert_refused(env, result, OS.EXPIRED, RC.EXPIRED)
    assert (result.audit_status, result.audit_ref) == (AuditStatus.PENDING, None)
    assert len(env.store.outbox_pending()) == 1
