"""Tests du magasin d'état SQLite (``SqliteStateStore``) — phase RED.

Couvre : opérations et transitions, clés d'idempotence (EV-007..010), verrous
avec jeton de fencing (EV-014, EV-015) et outbox d'audit (EV-029).
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import timedelta

import pytest

from a5.fixtures import FIXTURE_NOW
from a5.schemas import (
    TERMINAL_STATES,
    ActionResult,
    OperationStatus,
    payload_hash,
)
from a5.store import (
    Conflict,
    Existing,
    InvalidTransitionError,
    KeyRecord,
    KeyState,
    KeyStateError,
    Reserved,
    SqliteStateStore,
    target_key,
)

OS = OperationStatus
NOW = FIXTURE_NOW
TARGET_KEY = "staging/mlops/prediction-api"
HASH_A = "sha256:" + "a" * 64
HASH_B = "sha256:" + "b" * 64


def result_for(action, **changes) -> ActionResult:
    base = {
        "schema_version": "1.0",
        "incident_id": action.incident_id,
        "action_id": action.action_id,
        "idempotency_key": action.idempotency_key,
        "status": "HUMAN_REVIEW",
        "verdict": "INCONCLUSIVE",
        "audit_status": "DELIVERED",
        "audit_ref": "AUD-0001",
        "timestamp": NOW,
    }
    base.update(changes)
    return ActionResult(**base)


@pytest.fixture
def action(make_action):
    return make_action()


@pytest.fixture
def op(store, action):
    return store.create_operation(action, payload_hash(action), NOW)


def walk(store, op_id, path):
    for src, dst in zip(path, path[1:], strict=False):
        store.transition(op_id, src, dst, NOW)


# --------------------------------------------------------------------------
# Constantes
# --------------------------------------------------------------------------
def test_target_key_format(action):
    assert target_key(action.target) == TARGET_KEY


def test_key_state_values():
    assert {s.value for s in KeyState} == {"RESERVED", "COMPLETED", "UNKNOWN"}


# --------------------------------------------------------------------------
# Opérations et machine à états
# --------------------------------------------------------------------------
def test_create_operation_ids_are_sequential(store, action):
    first = store.create_operation(action, HASH_A, NOW)
    second = store.create_operation(action, HASH_A, NOW)
    assert (first, second) == ("OP-000001", "OP-000002")


def test_new_operation_is_received(store, op):
    assert store.get_status(op) is OS.RECEIVED


def test_valid_transition_updates_status_and_events(store, op):
    store.transition(op, OS.RECEIVED, OS.VALIDATING, NOW)
    assert store.get_status(op) is OS.VALIDATING
    assert store.events(op) == [(OS.RECEIVED, OS.VALIDATING)]


def test_events_keep_the_order_of_transitions(store, op):
    path = [OS.RECEIVED, OS.VALIDATING, OS.READY, OS.RUNNING, OS.VERIFYING, OS.HUMAN_REVIEW]
    walk(store, op, path)
    assert store.events(op) == list(zip(path, path[1:], strict=False))


def test_forbidden_transition_is_rejected_and_status_unchanged(store, op):
    with pytest.raises(InvalidTransitionError):
        store.transition(op, OS.RECEIVED, OS.RUNNING, NOW)
    assert store.get_status(op) is OS.RECEIVED
    assert store.events(op) == []


def test_transition_from_wrong_current_status_is_rejected(store, op):
    """``READY -> RUNNING`` est permise par la table mais l'opération est en RECEIVED."""
    with pytest.raises(InvalidTransitionError):
        store.transition(op, OS.READY, OS.RUNNING, NOW)
    assert store.get_status(op) is OS.RECEIVED


@pytest.mark.parametrize("terminal", sorted(TERMINAL_STATES, key=str))
def test_terminal_status_has_no_outgoing_transition(store, action, terminal):
    op_id = store.create_operation(action, HASH_A, NOW)
    paths = {
        OS.DENIED: [OS.RECEIVED, OS.VALIDATING, OS.DENIED],
        OS.EXPIRED: [OS.RECEIVED, OS.VALIDATING, OS.EXPIRED],
        OS.STALE_TARGET: [OS.RECEIVED, OS.VALIDATING, OS.STALE_TARGET],
        OS.CANCELLED: [OS.RECEIVED, OS.CANCELLED],
        OS.RECOVERED: [OS.RECEIVED, OS.VALIDATING, OS.READY, OS.RUNNING, OS.VERIFYING, OS.RECOVERED],
        OS.HUMAN_REVIEW: [OS.RECEIVED, OS.VALIDATING, OS.READY, OS.RUNNING, OS.VERIFYING, OS.HUMAN_REVIEW],
        OS.ESCALATED: [OS.RECEIVED, OS.VALIDATING, OS.READY, OS.RUNNING, OS.FAILED, OS.ESCALATED],
    }
    walk(store, op_id, paths[terminal])
    with pytest.raises(InvalidTransitionError):
        store.transition(op_id, terminal, OS.RUNNING, NOW)
    assert store.get_status(op_id) is terminal


def test_ready_to_stale_target_is_persistable(store, op):
    walk(store, op, [OS.RECEIVED, OS.VALIDATING, OS.READY])
    store.transition(op, OS.READY, OS.STALE_TARGET, NOW)
    assert store.get_status(op) is OS.STALE_TARGET


# --------------------------------------------------------------------------
# Clés d'idempotence (EV-007, EV-009, EV-010)
# --------------------------------------------------------------------------
def test_lookup_unknown_key_is_none(store):
    assert store.lookup("ACT-404") is None


def test_reserve_new_key_returns_reserved(store, action, op):
    out = store.reserve(action.idempotency_key, HASH_A, op, NOW)
    assert isinstance(out, Reserved)
    assert out.operation_id == op


def test_reserved_key_is_visible_with_hash_and_no_result(store, action, op):
    store.reserve(action.idempotency_key, HASH_A, op, NOW)
    rec = store.lookup(action.idempotency_key)
    assert isinstance(rec, KeyRecord)
    assert (rec.key, rec.payload_hash, rec.state, rec.operation_id, rec.result) == (
        action.idempotency_key,
        HASH_A,
        KeyState.RESERVED,
        op,
        None,
    )


def test_reserve_same_key_same_hash_returns_existing(store, action, op):
    store.reserve(action.idempotency_key, HASH_A, op, NOW)
    other = store.create_operation(action, HASH_A, NOW)
    out = store.reserve(action.idempotency_key, HASH_A, other, NOW)
    assert isinstance(out, Existing)
    assert out.record.operation_id == op


def test_reserve_same_key_other_hash_returns_conflict_with_original(store, action, op):
    store.reserve(action.idempotency_key, HASH_A, op, NOW)
    other = store.create_operation(action, HASH_B, NOW)
    out = store.reserve(action.idempotency_key, HASH_B, other, NOW)
    assert isinstance(out, Conflict)
    assert out.record.payload_hash == HASH_A
    assert store.lookup(action.idempotency_key).payload_hash == HASH_A


def test_complete_stores_result_roundtrip(store, action, op):
    store.reserve(action.idempotency_key, HASH_A, op, NOW)
    result = result_for(action)
    store.complete(action.idempotency_key, op, result)
    rec = store.lookup(action.idempotency_key)
    assert rec.state is KeyState.COMPLETED
    assert rec.result == result


def test_reserve_after_complete_returns_existing_with_result(store, action, op):
    result = result_for(action)
    store.reserve(action.idempotency_key, HASH_A, op, NOW)
    store.complete(action.idempotency_key, op, result)
    other = store.create_operation(action, HASH_A, NOW)
    out = store.reserve(action.idempotency_key, HASH_A, other, NOW)
    assert isinstance(out, Existing)
    assert out.record.state is KeyState.COMPLETED
    assert out.record.result == result


def test_complete_twice_is_rejected(store, action, op):
    store.reserve(action.idempotency_key, HASH_A, op, NOW)
    store.complete(action.idempotency_key, op, result_for(action))
    with pytest.raises(KeyStateError):
        store.complete(action.idempotency_key, op, result_for(action))


def test_complete_without_reservation_is_rejected(store, action, op):
    with pytest.raises(KeyStateError):
        store.complete(action.idempotency_key, op, result_for(action))


def test_mark_unknown_stores_result_and_state(store, action, op):
    store.reserve(action.idempotency_key, HASH_A, op, NOW)
    result = result_for(action, status="UNKNOWN", reason_code="RECONCILE_FIRST", verdict=None)
    store.mark_unknown(action.idempotency_key, op, result)
    rec = store.lookup(action.idempotency_key)
    assert rec.state is KeyState.UNKNOWN
    assert rec.result == result


def test_complete_after_unknown_is_rejected(store, action, op):
    store.reserve(action.idempotency_key, HASH_A, op, NOW)
    store.mark_unknown(
        action.idempotency_key, op, result_for(action, status="UNKNOWN", reason_code="RECONCILE_FIRST", verdict=None)
    )
    with pytest.raises(KeyStateError):
        store.complete(action.idempotency_key, op, result_for(action))
    assert store.lookup(action.idempotency_key).state is KeyState.UNKNOWN


def test_mark_unknown_without_reservation_is_rejected(store, action, op):
    with pytest.raises(KeyStateError):
        store.mark_unknown(action.idempotency_key, op, result_for(action))


def test_abandon_removes_a_reservation(store, action, op):
    store.reserve(action.idempotency_key, HASH_A, op, NOW)
    store.abandon(action.idempotency_key, op)
    assert store.lookup(action.idempotency_key) is None


def test_key_can_be_reserved_again_after_abandon(store, action, op):
    store.reserve(action.idempotency_key, HASH_A, op, NOW)
    store.abandon(action.idempotency_key, op)
    other = store.create_operation(action, HASH_B, NOW)
    assert isinstance(store.reserve(action.idempotency_key, HASH_B, other, NOW), Reserved)


def test_abandon_by_another_operation_keeps_the_reservation(store, action, op):
    store.reserve(action.idempotency_key, HASH_A, op, NOW)
    other = store.create_operation(action, HASH_A, NOW)
    store.abandon(action.idempotency_key, other)
    assert store.lookup(action.idempotency_key).state is KeyState.RESERVED


def test_abandon_does_not_delete_a_completed_key(store, action, op):
    store.reserve(action.idempotency_key, HASH_A, op, NOW)
    store.complete(action.idempotency_key, op, result_for(action))
    store.abandon(action.idempotency_key, op)
    assert store.lookup(action.idempotency_key).state is KeyState.COMPLETED


# --------------------------------------------------------------------------
# Verrous et jetons de fencing (EV-014, EV-015)
# --------------------------------------------------------------------------
def test_first_lock_gets_token_one(store):
    assert store.acquire_lock(TARGET_KEY, "w1", 60, NOW) == 1


def test_held_lock_is_refused_to_another_owner(store):
    store.acquire_lock(TARGET_KEY, "w1", 60, NOW)
    assert store.acquire_lock(TARGET_KEY, "w2", 60, NOW) is None


def test_held_lock_is_not_reentrant(store):
    store.acquire_lock(TARGET_KEY, "w1", 60, NOW)
    assert store.acquire_lock(TARGET_KEY, "w1", 60, NOW) is None


def test_expired_lock_is_taken_over_with_higher_token(store):
    store.acquire_lock(TARGET_KEY, "w1", 60, NOW)
    assert store.acquire_lock(TARGET_KEY, "w2", 60, NOW + timedelta(seconds=61)) == 2


def test_release_frees_the_lock_and_token_stays_monotonic(store):
    token = store.acquire_lock(TARGET_KEY, "w1", 60, NOW)
    assert store.release_lock(TARGET_KEY, "w1", token) is True
    assert store.acquire_lock(TARGET_KEY, "w2", 60, NOW) == 2


def test_tokens_strictly_increase_over_many_cycles(store):
    tokens = []
    for _ in range(5):
        token = store.acquire_lock(TARGET_KEY, "w1", 60, NOW)
        tokens.append(token)
        store.release_lock(TARGET_KEY, "w1", token)
    assert tokens == [1, 2, 3, 4, 5]


@pytest.mark.parametrize(
    ("owner", "token"),
    [("intrus", 1), ("w1", 99)],
    ids=["wrong-owner", "wrong-token"],
)
def test_release_with_wrong_identity_is_refused(store, owner, token):
    store.acquire_lock(TARGET_KEY, "w1", 60, NOW)
    assert store.release_lock(TARGET_KEY, owner, token) is False
    assert store.acquire_lock(TARGET_KEY, "w2", 60, NOW) is None


def test_locks_are_independent_per_target(store):
    assert store.acquire_lock("staging/mlops/api-a", "w1", 60, NOW) == 1
    assert store.acquire_lock("staging/mlops/api-b", "w1", 60, NOW) == 1


def test_check_token_accepts_current_holder(store):
    token = store.acquire_lock(TARGET_KEY, "w1", 60, NOW)
    assert store.check_token(TARGET_KEY, token, NOW) is True


def test_check_token_rejects_superseded_token(store):
    old = store.acquire_lock(TARGET_KEY, "w1", 60, NOW)
    store.acquire_lock(TARGET_KEY, "w2", 60, NOW + timedelta(seconds=61))
    assert store.check_token(TARGET_KEY, old, NOW + timedelta(seconds=62)) is False


def test_check_token_rejects_expired_lock(store):
    token = store.acquire_lock(TARGET_KEY, "w1", 60, NOW)
    assert store.check_token(TARGET_KEY, token, NOW + timedelta(seconds=61)) is False


def test_check_token_rejects_unknown_target(store):
    assert store.check_token("staging/mlops/inconnu", 1, NOW) is False


# --------------------------------------------------------------------------
# Outbox d'audit (EV-029)
# --------------------------------------------------------------------------
def test_outbox_append_first_time_then_duplicate(store, op):
    assert store.outbox_append("RCPT-1", op, '{"a": 1}', NOW) is True
    assert store.outbox_append("RCPT-1", op, '{"a": 1}', NOW) is False


def test_outbox_pending_lists_receipt_and_payload(store, op):
    store.outbox_append("RCPT-1", op, '{"a": 1}', NOW)
    assert store.outbox_pending() == [("RCPT-1", '{"a": 1}')]


def test_outbox_mark_delivered_removes_from_pending(store, op):
    store.outbox_append("RCPT-1", op, "{}", NOW)
    store.outbox_mark_delivered("RCPT-1", "AUD-0001", NOW)
    assert store.outbox_pending() == []


def test_delivered_receipt_cannot_be_appended_again(store, op):
    store.outbox_append("RCPT-1", op, "{}", NOW)
    store.outbox_mark_delivered("RCPT-1", "AUD-0001", NOW)
    assert store.outbox_append("RCPT-1", op, "{}", NOW) is False
    assert store.outbox_pending() == []


def test_record_attempt_keeps_receipt_pending(store, op):
    store.outbox_append("RCPT-1", op, "{}", NOW)
    store.outbox_record_attempt("RCPT-1")
    assert store.outbox_pending() == [("RCPT-1", "{}")]


def test_outbox_requires_an_existing_operation(store):
    with pytest.raises(sqlite3.IntegrityError):
        store.outbox_append("RCPT-X", "OP-999999", "{}", NOW)


# --------------------------------------------------------------------------
# Persistance, fichier, schéma
# --------------------------------------------------------------------------
def test_state_survives_close_and_reopen(a5_tmp, action):
    path = a5_tmp / "persist.db"
    with SqliteStateStore(path) as first:
        op_id = first.create_operation(action, HASH_A, NOW)
        first.reserve(action.idempotency_key, HASH_A, op_id, NOW)
        first.complete(action.idempotency_key, op_id, result_for(action))
    with SqliteStateStore(path) as second:
        rec = second.lookup(action.idempotency_key)
        assert rec.state is KeyState.COMPLETED
        assert second.get_status(op_id) is OS.RECEIVED


def test_close_releases_connections_opened_by_other_threads(a5_tmp, action):
    """Sous Windows, un fichier encore ouvert ne peut pas être supprimé."""
    path = a5_tmp / "handles.db"
    s = SqliteStateStore(path)
    worker = threading.Thread(target=lambda: s.lookup("ACT-1"), daemon=True)
    worker.start()
    worker.join(timeout=30)
    assert not worker.is_alive()
    s.lookup("ACT-1")
    s.close()
    for suffix in ("", "-wal", "-shm"):
        candidate = path.parent / (path.name + suffix)
        if candidate.exists():
            candidate.unlink()
    assert not path.exists()


def test_context_manager_closes_the_store(a5_tmp):
    path = a5_tmp / "ctx.db"
    with SqliteStateStore(path) as s:
        s.lookup("ACT-1")
    for suffix in ("", "-wal", "-shm"):
        candidate = path.parent / (path.name + suffix)
        if candidate.exists():
            candidate.unlink()
    assert not path.exists()


def test_database_uses_wal_journal(a5_tmp):
    path = a5_tmp / "wal.db"
    with SqliteStateStore(path) as s:
        s.lookup("ACT-1")
        raw = sqlite3.connect(path)
        try:
            assert raw.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        finally:
            raw.close()


def test_schema_rejects_unknown_operation_status(a5_tmp):
    path = a5_tmp / "check1.db"
    with SqliteStateStore(path):
        raw = sqlite3.connect(path)
        try:
            with pytest.raises(sqlite3.IntegrityError):
                raw.execute(
                    "INSERT INTO operations(operation_id, action_id, incident_id, idempotency_key,"
                    " payload_hash, status, created_at, updated_at)"
                    " VALUES ('OP-X','A','I','K','h','NOPE','t','t')"
                )
        finally:
            raw.close()


def test_schema_rejects_lock_token_below_one(a5_tmp):
    path = a5_tmp / "check2.db"
    with SqliteStateStore(path):
        raw = sqlite3.connect(path)
        try:
            with pytest.raises(sqlite3.IntegrityError):
                raw.execute("INSERT INTO locks(target_key, owner, fencing_token) VALUES ('k','o',0)")
        finally:
            raw.close()


# --------------------------------------------------------------------------
# Concurrence
# --------------------------------------------------------------------------
def test_concurrent_reserve_has_exactly_one_winner(store, action, run_concurrently):
    ops = [store.create_operation(action, HASH_A, NOW) for _ in range(8)]
    outcomes = run_concurrently(
        [lambda o=o: store.reserve(action.idempotency_key, HASH_A, o, NOW) for o in ops]
    )
    assert sum(isinstance(o, Reserved) for o in outcomes) == 1
    assert sum(isinstance(o, Existing) for o in outcomes) == 7


def test_concurrent_reserve_across_two_stores(a5_tmp, action, run_concurrently):
    path = a5_tmp / "shared.db"
    s1, s2 = SqliteStateStore(path), SqliteStateStore(path)
    try:
        op1 = s1.create_operation(action, HASH_A, NOW)
        op2 = s2.create_operation(action, HASH_A, NOW)
        outcomes = run_concurrently(
            [
                lambda: s1.reserve(action.idempotency_key, HASH_A, op1, NOW),
                lambda: s2.reserve(action.idempotency_key, HASH_A, op2, NOW),
            ]
        )
    finally:
        s1.close()
        s2.close()
    assert sorted(type(o).__name__ for o in outcomes) == ["Existing", "Reserved"]


def test_concurrent_acquire_lock_has_exactly_one_holder(store, run_concurrently):
    tokens = run_concurrently(
        [lambda i=i: store.acquire_lock(TARGET_KEY, f"w{i}", 60, NOW) for i in range(8)]
    )
    assert sorted(t for t in tokens if t is not None) == [1]


def test_concurrent_create_operation_ids_are_unique(store, action, run_concurrently):
    ids = run_concurrently([lambda: store.create_operation(action, HASH_A, NOW) for _ in range(8)])
    assert len(set(ids)) == 8
    assert set(ids) == {f"OP-{n:06d}" for n in range(1, 9)}
