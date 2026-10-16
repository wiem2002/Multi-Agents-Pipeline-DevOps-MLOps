"""Durcissement Phase 2 après revues (security, python, code, database) — tests écrits avant le code.

HIGH : clé orpheline après exception, reçu perdu (receipt_id réutilisé), fermeture
du store multi-threads, fuite de connexions. MEDIUM : détail du refus tracé,
révocation tardive, secrets, JSONL corrompu, horloge naïve.
"""

from __future__ import annotations

import gc
import json
import threading

import pytest

from a5.audit import AuditConflictError, JsonlAuditSink, build_receipt, redact_params
from a5.fixtures import FIXTURE_NOW, load_fixture
from a5.gate import GateCheck, Refusal, authorize, recheck
from a5.policy_client import FakePolicyService, PolicyDecision
from a5.schemas import ActionResult, AuditStatus, OperationStatus, ReasonCode, payload_hash
from a5.store import KeyState, SqliteStateStore, StoreClosedError

OS = OperationStatus
RC = ReasonCode
LIVE = load_fixture("AUTH_VALID").live_state


def refusal_result(action, status: str) -> ActionResult:
    return ActionResult(
        schema_version="1.0",
        incident_id=action.incident_id,
        action_id=action.action_id,
        idempotency_key=action.idempotency_key,
        status=status,
        reason_code=status,
        audit_status="PENDING",
        timestamp=FIXTURE_NOW,
    )


# --------------------------------------------------------------------------
# HIGH — exception après réservation : jamais de clé RESERVED orpheline
# --------------------------------------------------------------------------
def test_persistence_failure_after_mutation_marks_the_key_unknown(make_env):
    """Mutation faite puis ``complete`` échoue → clé UNKNOWN, l'erreur remonte, aucun rejeu."""
    env = make_env()

    def broken_complete(*args, **kwargs):
        raise RuntimeError("disque plein")

    env.store.complete = broken_complete  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="disque plein"):
        env.execute()
    assert env.infra.mutations == 1
    record = env.store.lookup(env.action.idempotency_key)
    assert record.state is KeyState.UNKNOWN
    assert (record.result.status, record.result.reason_code) == (OS.UNKNOWN, RC.RECONCILE_FIRST)
    again = env.execute()
    assert again == record.result
    assert env.infra.mutations == 1


def test_audit_failure_after_mutation_marks_the_key_unknown(make_env, monkeypatch):
    from a5 import executor as executor_module

    env = make_env()

    def broken_deliver(*args, **kwargs):
        raise OSError("outbox illisible")

    monkeypatch.setattr(executor_module, "deliver", broken_deliver)
    with pytest.raises(OSError):
        env.execute()
    assert env.store.lookup(env.action.idempotency_key).state is KeyState.UNKNOWN
    assert env.infra.mutations == 1


def test_quarantine_failures_never_hide_the_original_error(make_env):
    """Si même la mise en quarantaine échoue, l'erreur d'origine remonte (aucun succès inventé)."""
    env = make_env()

    def boom(*args, **kwargs):
        raise RuntimeError("erreur d'origine")

    def secondary(*args, **kwargs):
        raise OSError("base inaccessible")

    env.store.complete = boom  # type: ignore[method-assign]
    env.store.mark_unknown = secondary  # type: ignore[method-assign]
    env.store.get_status = secondary  # type: ignore[method-assign]
    with pytest.raises(RuntimeError, match="erreur d'origine"):
        env.execute()
    assert env.infra.mutations == 1


def test_unreadable_target_is_denied_fail_closed(make_env):
    class BrokenReadInfra:
        calls = ()
        mutations = 0

        def read_target(self, target):
            raise TimeoutError("API injoignable")

        def restore_revision(self, *args, **kwargs):  # pragma: no cover - ne doit jamais être appelé
            raise AssertionError("aucune écriture attendue")

    env = make_env(infra=BrokenReadInfra())
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.DENIED, RC.DENIED)
    assert "GATE-TARGET_NOT_FOUND" in result.evidence_ids


def test_failure_before_running_abandons_the_key(make_env):
    """Exception entre la réservation et RUNNING (aucune mutation) → clé libérée, verrou libéré."""
    env = make_env()
    original = env.store.transition

    def transition(op, src, dst, now):
        if (src, dst) == (OS.READY, OS.RUNNING):
            raise RuntimeError("base verrouillée")
        return original(op, src, dst, now)

    env.store.transition = transition  # type: ignore[method-assign]
    with pytest.raises(RuntimeError):
        env.execute()
    assert env.infra.mutations == 0
    assert env.store.lookup(env.action.idempotency_key) is None
    assert env.store.acquire_lock("staging/mlops/prediction-api", "probe", 60, env.clock.now()) is not None


# --------------------------------------------------------------------------
# HIGH — reçu perdu : même receipt_id, contenu différent
# --------------------------------------------------------------------------
def test_sink_refuses_a_different_receipt_under_an_existing_key(a5_tmp, make_action):
    sink = JsonlAuditSink(a5_tmp)
    action = make_action()
    ph = payload_hash(action)
    first = build_receipt(action, refusal_result(action, "EXPIRED"), "OP-000001", ph)
    second = build_receipt(action, refusal_result(action, "DENIED"), "OP-000001", ph)
    sink.publish_once(first, "RCPT-OP-000001")
    assert sink.publish_once(first, "RCPT-OP-000001").audit_ref == "AUD-0001"  # même contenu : idempotent
    with pytest.raises(AuditConflictError):
        sink.publish_once(second, "RCPT-OP-000001")


def test_reinitialised_store_does_not_lose_the_new_receipt(make_env):
    """Base recréée + même dossier d'audit : le 2ᵉ reçu reste PENDING (visible), jamais faussement DELIVERED."""
    first = make_env("AUTH_EXPIRED")
    first.execute()
    second = make_env("AUTH_WRONG", sink=first.sink)
    result = second.execute()
    assert (result.audit_status, result.audit_ref) == (AuditStatus.PENDING, None)
    assert len(second.store.outbox_pending()) == 1


def test_corrupted_audit_line_does_not_block_publication(make_env):
    env = make_env()
    env.audit_file.write_text('{"key": "RCPT-X", "audit_ref": "AUD-0001"\n', encoding="utf-8")
    result = env.execute()
    assert result.audit_status is AuditStatus.DELIVERED


# --------------------------------------------------------------------------
# HIGH — store : fermeture et connexions des threads
# --------------------------------------------------------------------------
def test_closed_store_fails_cleanly_in_every_thread(a5_tmp):
    s = SqliteStateStore(a5_tmp / "closed.db")
    errors: list[BaseException] = []
    used = threading.Event()
    closed = threading.Event()

    def worker():
        s.lookup("ACT-1")
        used.set()
        closed.wait(timeout=10)
        try:
            s.lookup("ACT-1")
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    t = threading.Thread(target=worker, daemon=True)
    t.start()
    used.wait(timeout=10)
    s.close()
    closed.set()
    t.join(timeout=10)
    assert len(errors) == 1 and isinstance(errors[0], StoreClosedError)
    with pytest.raises(StoreClosedError):
        s.lookup("ACT-1")


def test_connections_of_finished_threads_are_released(a5_tmp):
    s = SqliteStateStore(a5_tmp / "threads.db")
    try:
        for _ in range(5):
            t = threading.Thread(target=lambda: s.lookup("ACT-1"))
            t.start()
            t.join()
            del t
        gc.collect()
        assert s.open_connections == 1  # seule celle du thread principal reste ouverte
    finally:
        s.close()


@pytest.mark.parametrize("method", ["acquire_lock", "create_operation"])
def test_store_rejects_naive_datetimes(store, make_action, method):
    naive = FIXTURE_NOW.replace(tzinfo=None)
    with pytest.raises(ValueError):
        if method == "acquire_lock":
            store.acquire_lock("staging/mlops/prediction-api", "w1", 60, naive)
        else:
            store.create_operation(make_action(), "sha256:" + "a" * 64, naive)


# --------------------------------------------------------------------------
# MEDIUM — traçabilité du refus, révocation tardive, secrets
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("kwargs", "detail"),
    [
        ({"policy_mode": "unreachable"}, GateCheck.POLICY_UNREACHABLE),
        ({"policy_mode": "revoked"}, GateCheck.POLICY_REVOKED),
        ({"playbook_id": "drop_database"}, GateCheck.PLAYBOOK_NOT_ALLOWED),
    ],
    ids=["unreachable", "revoked", "playbook"],
)
def test_refusal_detail_is_kept_in_evidence_and_receipt(make_env, kwargs, detail):
    env = make_env(**kwargs)
    result = env.execute()
    assert f"GATE-{detail.value}" in result.evidence_ids
    assert f"GATE-{detail.value}" in "\n".join(env.audit_lines())


def test_recheck_sees_a_revocation_after_the_gate(make_action, clock):
    action = make_action()
    permit = authorize(action, LIVE, FakePolicyService(), clock)
    out = recheck(permit, action, LIVE, clock, policy=FakePolicyService(mode="revoked"))
    assert isinstance(out, Refusal)
    assert (out.status, out.detail) == (OS.DENIED, GateCheck.POLICY_REVOKED)


def test_revocation_between_gate_and_running_prevents_the_mutation(make_env):
    class RevokingPolicy:
        def __init__(self):
            self.calls = 0

        def verify(self, action):
            self.calls += 1
            return PolicyDecision.VALID if self.calls == 1 else PolicyDecision.REVOKED

    env = make_env(policy=RevokingPolicy())
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.DENIED, RC.DENIED)
    assert env.infra.mutations == 0
    assert env.store.lookup(env.action.idempotency_key) is None


@pytest.mark.parametrize(
    "params",
    [
        {"authorization": "Bearer abc123"},
        {"note": "Bearer abc123"},
        {"note": "AKIAIOSFODNN7EXAMPLE"},
        {"db_passwd": "x"},
        {"session_cookie": "x"},
        {"credential": "x"},
        {"private_pem": "x"},
    ],
    ids=["auth-key", "bearer-value", "aws-key-value", "passwd", "cookie", "credential", "private"],
)
def test_redaction_covers_more_secret_shapes(params):
    assert set(redact_params(params).values()) == {"***"}


def test_published_receipt_never_contains_a_bearer_token(make_env):
    env = make_env(params={"note": "Bearer abc123"})
    env.execute()
    text = "\n".join(env.audit_lines())
    assert "abc123" not in text
    assert all("abc123" not in payload for _, payload in env.store.outbox_pending())
    json.loads(env.audit_lines()[0])
