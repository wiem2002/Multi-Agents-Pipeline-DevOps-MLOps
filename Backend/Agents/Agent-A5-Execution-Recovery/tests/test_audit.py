"""Tests de l'audit : reçu, masquage, faux BO05 JSONL, outbox (EV-028, EV-029) — phase RED."""

from __future__ import annotations

import json

import pydantic
import pytest

from a5.audit import (
    AuditAck,
    AuditUnavailableError,
    JsonlAuditSink,
    build_receipt,
    deliver,
    flush_outbox,
    receipt_id,
    redact_params,
)
from a5.fixtures import FIXTURE_NOW
from a5.schemas import (
    ActionReceipt,
    ActionResult,
    AuditStatus,
    OperationStatus,
    payload_hash,
)

NOW = FIXTURE_NOW
FILE_NAME = "bo05_audit.jsonl"


def make_result(action, **changes) -> ActionResult:
    base = {
        "schema_version": "1.0",
        "incident_id": action.incident_id,
        "action_id": action.action_id,
        "idempotency_key": action.idempotency_key,
        "status": "HUMAN_REVIEW",
        "verdict": "INCONCLUSIVE",
        "before_revision": "rev18",
        "after_revision": "rev17",
        "audit_status": "PENDING",
        "timestamp": NOW,
    }
    base.update(changes)
    return ActionResult(**base)


def lines(directory):
    path = directory / FILE_NAME
    if not path.exists():
        return []
    return [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]


@pytest.fixture
def audit_dir(a5_tmp):
    d = a5_tmp / "bo05"
    d.mkdir()
    return d


@pytest.fixture
def sink(audit_dir):
    return JsonlAuditSink(audit_dir)


@pytest.fixture
def receipt_setup(store, make_action):
    """Crée une opération et renvoie (action, operation_id, reçu)."""

    def _build(**overrides):
        action = make_action(**overrides)
        ph = payload_hash(action)
        op = store.create_operation(action, ph, NOW)
        return action, op, build_receipt(action, make_result(action), op, ph)

    return _build


# --------------------------------------------------------------------------
# Masquage des secrets (EV-028)
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "key",
    ["api_token", "API_TOKEN", "Db_Password", "client_secret", "api_key", "SECRET"],
)
def test_sensitive_keys_are_masked(key):
    assert redact_params({key: "s3cr3t"}) == {key: "***"}


def test_non_sensitive_keys_are_kept():
    assert redact_params({"replicas": 3, "mode": "fast", "dry_run": True}) == {
        "replicas": 3,
        "mode": "fast",
        "dry_run": True,
    }


def test_non_string_sensitive_values_are_masked():
    assert redact_params({"auth_token": 12345, "secret_flag": True}) == {
        "auth_token": "***",
        "secret_flag": "***",
    }


def test_redact_empty_params():
    assert redact_params({}) == {}


def test_redact_does_not_mutate_its_input():
    original = {"api_token": "s3cr3t", "replicas": 2}
    result = redact_params(original)
    assert original == {"api_token": "s3cr3t", "replicas": 2}
    assert result is not original


# --------------------------------------------------------------------------
# Reçu (EV-028)
# --------------------------------------------------------------------------
def test_receipt_id_format():
    assert receipt_id("OP-000001") == "RCPT-OP-000001"


def test_receipt_carries_authorization_versions_and_hash(make_action):
    action = make_action()
    ph = payload_hash(action)
    receipt = build_receipt(action, make_result(action), "OP-000001", ph)
    assert isinstance(receipt, ActionReceipt)
    assert receipt.actor == "A5"
    assert receipt.action_id == action.action_id
    assert receipt.incident_id == action.incident_id
    assert receipt.target == action.target
    assert receipt.approval_ref == action.approval_ref
    assert receipt.payload_hash == ph
    assert (receipt.before_revision, receipt.after_revision) == ("rev18", "rev17")
    assert receipt.status is OperationStatus.HUMAN_REVIEW
    assert receipt.reason_code is None
    assert receipt.timestamp == NOW


def test_receipt_of_a_refusal_keeps_the_reason(make_action):
    action = make_action()
    result = make_result(
        action, status="EXPIRED", reason_code="EXPIRED", verdict=None, before_revision=None, after_revision=None
    )
    receipt = build_receipt(action, result, "OP-000001", payload_hash(action))
    assert (receipt.status, receipt.reason_code) == (OperationStatus.EXPIRED, "EXPIRED")


def test_receipt_masks_secret_params(make_action):
    action = make_action(params={"api_token": "s3cr3t", "replicas": 2})
    receipt = build_receipt(action, make_result(action), "OP-000001", payload_hash(action))
    assert receipt.params_redacted == {"api_token": "***", "replicas": 2}
    assert "s3cr3t" not in receipt.model_dump_json()


# --------------------------------------------------------------------------
# Faux BO05
# --------------------------------------------------------------------------
def test_audit_ack_requires_a_safe_reference():
    assert AuditAck(audit_ref="AUD-0001").audit_ref == "AUD-0001"
    with pytest.raises(pydantic.ValidationError):
        AuditAck(audit_ref="--bad")


def test_first_publication_gets_aud_0001(sink, receipt_setup):
    _, op, receipt = receipt_setup()
    assert sink.publish_once(receipt, receipt_id(op)) == AuditAck(audit_ref="AUD-0001")


def test_references_are_sequential_per_key(sink, receipt_setup):
    _, _, receipt = receipt_setup()
    assert sink.publish_once(receipt, "RCPT-A").audit_ref == "AUD-0001"
    assert sink.publish_once(receipt, "RCPT-B").audit_ref == "AUD-0002"


def test_publication_is_idempotent_per_key(sink, audit_dir, receipt_setup):
    _, _, receipt = receipt_setup()
    first = sink.publish_once(receipt, "RCPT-A")
    second = sink.publish_once(receipt, "RCPT-A")
    assert first == second
    assert len(lines(audit_dir)) == 1


def test_published_lines_are_json_utf8(sink, audit_dir, receipt_setup):
    _, _, receipt = receipt_setup()
    sink.publish_once(receipt, "RCPT-A")
    (line,) = lines(audit_dir)
    assert isinstance(json.loads(line), dict)


def test_unavailable_sink_raises_and_writes_nothing(audit_dir, receipt_setup):
    _, _, receipt = receipt_setup()
    sink = JsonlAuditSink(audit_dir, available=False)
    with pytest.raises(AuditUnavailableError):
        sink.publish_once(receipt, "RCPT-A")
    assert lines(audit_dir) == []


def test_availability_can_be_toggled(audit_dir, receipt_setup):
    _, _, receipt = receipt_setup()
    sink = JsonlAuditSink(audit_dir, available=False)
    assert sink.available is False
    sink.available = True
    assert sink.publish_once(receipt, "RCPT-A").audit_ref == "AUD-0001"


# --------------------------------------------------------------------------
# deliver / flush_outbox (EV-029)
# --------------------------------------------------------------------------
class SpySink:
    """Sink qui observe l'état de l'outbox au moment de la publication."""

    def __init__(self, store):
        self.store = store
        self.pending_at_publish: list[tuple[str, str]] | None = None
        self.keys: list[str] = []

    def publish_once(self, receipt, key):
        self.pending_at_publish = self.store.outbox_pending()
        self.keys.append(key)
        return AuditAck(audit_ref="AUD-0001")


class ExplodingSink:
    def publish_once(self, receipt, key):
        raise RuntimeError("BO05 en panne")


def test_deliver_success_returns_delivered_with_ref(store, sink, receipt_setup):
    _, op, receipt = receipt_setup()
    out = deliver(store, sink, receipt, receipt_id(op), op, NOW)
    assert out == (AuditStatus.DELIVERED, "AUD-0001")
    assert store.outbox_pending() == []


def test_deliver_writes_the_outbox_before_publishing(store, receipt_setup):
    _, op, receipt = receipt_setup()
    spy = SpySink(store)
    deliver(store, spy, receipt, receipt_id(op), op, NOW)
    assert [rid for rid, _ in spy.pending_at_publish] == [receipt_id(op)]


def test_deliver_uses_the_receipt_id_as_publication_key(store, receipt_setup):
    _, op, receipt = receipt_setup()
    spy = SpySink(store)
    deliver(store, spy, receipt, receipt_id(op), op, NOW)
    assert spy.keys == [receipt_id(op)]


def test_deliver_with_unavailable_sink_stays_pending(store, audit_dir, receipt_setup):
    _, op, receipt = receipt_setup()
    sink = JsonlAuditSink(audit_dir, available=False)
    assert deliver(store, sink, receipt, receipt_id(op), op, NOW) == (AuditStatus.PENDING, None)
    assert [rid for rid, _ in store.outbox_pending()] == [receipt_id(op)]


def test_deliver_absorbs_unexpected_sink_exceptions(store, receipt_setup):
    _, op, receipt = receipt_setup()
    assert deliver(store, ExplodingSink(), receipt, receipt_id(op), op, NOW) == (AuditStatus.PENDING, None)
    assert len(store.outbox_pending()) == 1


def test_deliver_twice_publishes_once(store, sink, audit_dir, receipt_setup):
    _, op, receipt = receipt_setup()
    deliver(store, sink, receipt, receipt_id(op), op, NOW)
    deliver(store, sink, receipt, receipt_id(op), op, NOW)
    assert len(lines(audit_dir)) == 1


def test_outbox_payload_does_not_leak_secrets(store, audit_dir, receipt_setup):
    _, op, receipt = receipt_setup(params={"api_token": "s3cr3t"})
    deliver(store, JsonlAuditSink(audit_dir, available=False), receipt, receipt_id(op), op, NOW)
    payload = store.outbox_pending()[0][1]
    assert "s3cr3t" not in payload
    assert "***" in payload


def test_flush_republishes_pending_receipts_once(store, audit_dir, make_action):
    sink = JsonlAuditSink(audit_dir, available=False)
    for n in (1, 2):
        action = make_action(action_id=f"ACT-00{n}", idempotency_key=f"ACT-00{n}")
        ph = payload_hash(action)
        op = store.create_operation(action, ph, NOW)
        deliver(store, sink, build_receipt(action, make_result(action), op, ph), receipt_id(op), op, NOW)
    assert len(store.outbox_pending()) == 2
    sink.available = True
    assert flush_outbox(store, sink, NOW) == 2
    assert store.outbox_pending() == []
    assert len(lines(audit_dir)) == 2


def test_flush_is_idempotent(store, audit_dir, receipt_setup):
    _, op, receipt = receipt_setup()
    sink = JsonlAuditSink(audit_dir, available=False)
    deliver(store, sink, receipt, receipt_id(op), op, NOW)
    sink.available = True
    assert flush_outbox(store, sink, NOW) == 1
    assert flush_outbox(store, sink, NOW) == 0
    assert len(lines(audit_dir)) == 1


def test_flush_keeps_receipts_pending_while_sink_is_down(store, audit_dir, receipt_setup):
    _, op, receipt = receipt_setup()
    sink = JsonlAuditSink(audit_dir, available=False)
    deliver(store, sink, receipt, receipt_id(op), op, NOW)
    assert flush_outbox(store, sink, NOW) == 0
    assert len(store.outbox_pending()) == 1


def test_flush_on_empty_outbox_delivers_nothing(store, sink):
    assert flush_outbox(store, sink, NOW) == 0
