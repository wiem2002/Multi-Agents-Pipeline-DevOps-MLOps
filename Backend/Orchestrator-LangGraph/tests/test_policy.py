"""Service Policy/HITL : autorisation émise après décision humaine, liée au payload exact (payload_hash)."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from a5.clock import FakeClock
from a5.fixtures import FIXTURE_NOW
from a5.schemas import parse_approved_action, payload_hash
from orchestrator.planner import Proposal
from orchestrator.policy import PolicyStore
from tests.test_planner import _propose, _report


def _proposal(flow_id: str = "flow-INC-630-ab12") -> Proposal:
    p = _propose(_report(), flow_id=flow_id)
    assert isinstance(p, Proposal)
    return p


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(FIXTURE_NOW)


@pytest.fixture
def store(tmp_path: Path, clock: FakeClock) -> PolicyStore:
    return PolicyStore(tmp_path / "policy.db", clock, ttl_s=900)


@pytest.fixture
def proposal() -> Proposal:
    return _proposal()


def test_new_flow_after_reject_gets_fresh_approval(store: PolicyStore, proposal: Proposal) -> None:
    store.reject(proposal, approver="sre", comment="pas maintenant")
    action = store.approve(_proposal("flow-INC-630-cd34"), approver="sre")
    assert _verify(store, action) == "VALID"


def test_new_flow_after_expiry_gets_fresh_approval(store: PolicyStore, proposal: Proposal, clock: FakeClock) -> None:
    old = store.approve(proposal, approver="sre")
    clock.advance(901)
    new = store.approve(_proposal("flow-INC-630-cd34"), approver="sre")
    assert new["approval_ref"] != old["approval_ref"]
    assert _verify(store, new) == "VALID"
    assert _verify(store, old) == "REVOKED"


def test_approval_ref_has_128_bits(store: PolicyStore, proposal: Proposal) -> None:
    assert len(store.approve(proposal, approver="sre")["approval_ref"]) == len("AUTH-") + 32


def test_too_long_action_id_refused(store: PolicyStore) -> None:
    with pytest.raises(ValueError):
        store.approve(_proposal("f" * 100), approver="sre")


def _verify(store: PolicyStore, action: dict, **override: str) -> str:
    approved = parse_approved_action(action)
    fields = {
        "approval_ref": approved.approval_ref,
        "action_id": approved.action_id,
        "incident_id": approved.incident_id,
        "idempotency_key": approved.idempotency_key,
        "payload_hash": payload_hash(approved),
    }
    return store.verify(**{**fields, **override})


def test_approve_builds_valid_approved_action(store: PolicyStore, proposal: Proposal, clock: FakeClock) -> None:
    action = store.approve(proposal, approver="sre-alice")
    approved = parse_approved_action(action)  # contrat A5 strict
    assert approved.action_type == "ROLLBACK_DEPLOYMENT"
    assert approved.approval_ref.startswith("AUTH-")
    assert approved.approval_expires_at == clock.now() + timedelta(seconds=900)
    assert approved.idempotency_key == approved.action_id
    assert approved.rollback_digest == proposal.rollback_digest
    assert _verify(store, action) == "VALID"


def test_approve_is_idempotent_per_proposal(store: PolicyStore, proposal: Proposal) -> None:
    assert store.approve(proposal, approver="sre-alice") == store.approve(proposal, approver="sre-bob")


def test_two_approval_refs_are_unpredictable(tmp_path: Path, clock: FakeClock, proposal: Proposal) -> None:
    a = PolicyStore(tmp_path / "a.db", clock).approve(proposal, approver="sre")
    b = PolicyStore(tmp_path / "b.db", clock).approve(proposal, approver="sre")
    assert a["approval_ref"] != b["approval_ref"]


def test_unknown_ref(store: PolicyStore, proposal: Proposal) -> None:
    action = store.approve(proposal, approver="sre")
    assert _verify(store, action, approval_ref="AUTH-FORGED") == "UNKNOWN_REF"


@pytest.mark.parametrize("field", ["payload_hash", "action_id", "incident_id", "idempotency_key"])
def test_tampered_binding_is_revoked(store: PolicyStore, proposal: Proposal, field: str) -> None:
    action = store.approve(proposal, approver="sre")
    value = "sha256:" + "0" * 64 if field == "payload_hash" else "OTHER-1"
    assert _verify(store, action, **{field: value}) == "REVOKED"


def test_modified_action_payload_is_revoked(store: PolicyStore, proposal: Proposal) -> None:
    action = store.approve(proposal, approver="sre")
    tampered = {**action, "max_duration_s": 900}
    assert _verify(store, tampered) == "REVOKED"


def test_expired_is_revoked(store: PolicyStore, proposal: Proposal, clock: FakeClock) -> None:
    action = store.approve(proposal, approver="sre")
    clock.advance(901)
    assert _verify(store, action) == "REVOKED"


def test_revoke(store: PolicyStore, proposal: Proposal) -> None:
    action = store.approve(proposal, approver="sre")
    assert store.revoke(action["approval_ref"]) is True
    assert _verify(store, action) == "REVOKED"
    assert store.revoke("AUTH-NOPE") is False


def test_reject_then_approve_refused(store: PolicyStore, proposal: Proposal) -> None:
    store.reject(proposal, approver="sre", comment="trop risqué")
    store.reject(proposal, approver="sre", comment="encore")  # idempotent
    with pytest.raises(PermissionError):
        store.approve(proposal, approver="sre")
    assert store.decision_of(proposal.proposal_id) == "REJECTED"


def test_reject_after_approve_refused(store: PolicyStore, proposal: Proposal) -> None:
    store.approve(proposal, approver="sre")
    with pytest.raises(PermissionError):
        store.reject(proposal, approver="sre", comment="")
    assert store.decision_of(proposal.proposal_id) == "APPROVED"


def test_decision_of_unknown(store: PolicyStore) -> None:
    assert store.decision_of("PROP-X") is None


@pytest.mark.parametrize("approver", ["", "a" * 65, "rm -rf /", "x\ny", None])
def test_invalid_approver_refused(store: PolicyStore, proposal: Proposal, approver: object) -> None:
    with pytest.raises(ValueError):
        store.approve(proposal, approver=approver)  # type: ignore[arg-type]


def test_stop_rights_are_never_issued(store: PolicyStore) -> None:
    assert store.verify_stop(stop_ref="STOP-1", action_id="A", idempotency_key="A", requested_by="x") == "UNKNOWN_REF"


@pytest.mark.parametrize("ttl", [0, -1, 3601, True])
def test_invalid_ttl(tmp_path: Path, clock: FakeClock, ttl: object) -> None:
    with pytest.raises(ValueError):
        PolicyStore(tmp_path / "p.db", clock, ttl_s=ttl)  # type: ignore[arg-type]


def test_persists_across_restart(tmp_path: Path, clock: FakeClock, proposal: Proposal) -> None:
    action = PolicyStore(tmp_path / "p.db", clock).approve(proposal, approver="sre")
    assert _verify(PolicyStore(tmp_path / "p.db", clock), action) == "VALID"


def test_list_approvals(store: PolicyStore, proposal: Proposal) -> None:
    store.approve(proposal, approver="sre-alice")
    (row,) = store.list_decisions()
    assert row["proposal_id"] == proposal.proposal_id
    assert row["status"] == "APPROVED"
    assert row["approver"] == "sre-alice"
    assert "action_json" not in row
