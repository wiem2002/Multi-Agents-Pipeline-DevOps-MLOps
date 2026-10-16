"""Tests de la porte d'autorisation S01 (``authorize`` / ``recheck``) — phase RED.

EV-002..EV-006 (refus) et EV-031 (allowlist). Un refus ne contient jamais de
permis ; la porte ne mute rien (elle n'a aucun accès à l'adaptateur).
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from conftest import restore_overrides

from a5.clock import FakeClock
from a5.fixtures import FIXTURE_NOW, load_fixture
from a5.gate import GateCheck, Refusal, authorize, recheck
from a5.policy_client import FakePolicyService, PolicyDecision
from a5.schemas import (
    ExecutionPermit,
    OperationStatus,
    ReasonCode,
    payload_hash,
)

OS = OperationStatus
RC = ReasonCode
LIVE = load_fixture("AUTH_VALID").live_state


class RaisingPolicy:
    """Policy dont ``verify`` lève une exception arbitraire (non typée)."""

    def verify(self, action):
        raise RuntimeError("panne inattendue")


class FixedPolicy:
    def __init__(self, decision):
        self.decision = decision
        self.calls = 0

    def verify(self, action):
        self.calls += 1
        return self.decision


def run(action, live=LIVE, policy=None, clock=None):
    return authorize(action, live, policy or FakePolicyService(), clock or FakeClock(FIXTURE_NOW))


def assert_refusal(out, status, reason, detail):
    assert isinstance(out, Refusal)
    assert (out.status, out.reason_code, out.detail) == (status, reason, detail)


# --------------------------------------------------------------------------
# Succès
# --------------------------------------------------------------------------
def test_valid_action_gets_a_permit(make_action, clock):
    action = make_action()
    permit = authorize(action, LIVE, FakePolicyService(), clock)
    assert isinstance(permit, ExecutionPermit)
    assert permit.action_id == action.action_id
    assert permit.incident_id == action.incident_id
    assert permit.idempotency_key == action.idempotency_key
    assert permit.target == action.target
    assert permit.approval_ref == action.approval_ref
    assert permit.approval_expires_at == action.approval_expires_at
    assert permit.issued_at == clock.now()


def test_permit_binds_payload_hash(make_action):
    action = make_action()
    assert run(action).payload_hash == payload_hash(action)


def test_permit_lists_the_passed_checks(make_action):
    assert run(make_action()).checks_passed == (
        "playbook",
        "expiry",
        "policy",
        "scope",
        "target",
        "revision",
    )


def test_gate_check_names():
    assert {c.name for c in GateCheck} == {
        "PLAYBOOK_NOT_ALLOWED", "APPROVAL_EXPIRED", "POLICY_UNREACHABLE", "POLICY_REVOKED",
        "POLICY_UNKNOWN_REF", "ENV_OUT_OF_SCOPE", "NAMESPACE_OUT_OF_SCOPE", "TARGET_MISMATCH",
        "REVISION_CHANGED", "UID_CHANGED", "PAYLOAD_CHANGED", "RESOURCE_VERSION_CHANGED",
        "LOCK_LOST", "TARGET_NOT_FOUND", "DUPLICATE_IN_FLIGHT", "KEY_CONFLICT", "MAX_TARGETS",
        "PINNED_DIGEST_MISMATCH", "CANARY_NO_SLO", "COMPENSATION_NOT_ALLOWED",  # Phase 4 (D-031)
        "CONFIG_CHANGED",  # Phase 5d (D-036)
        "CIRCUIT_OPEN",  # Phase 6b (D-037)
        "PROD_DEPLOY_RERUN",  # Phase 6c (D-038)
        "CI_UNAVAILABLE",  # Phase 6c, revue (D-038)
    }


def test_missing_expected_uid_skips_the_uid_check(make_action):
    action = make_action(drop=("expected_uid",))
    live = LIVE.model_copy(update={"uid": "uid-autre"})
    assert isinstance(run(action, live), ExecutionPermit)


def test_resource_version_is_not_checked_by_the_gate(make_action):
    """Le contrôle de resource_version appartient au préflight (S06)."""
    live = LIVE.model_copy(update={"resource_version": "9999"})
    assert isinstance(run(make_action(), live), ExecutionPermit)


# --------------------------------------------------------------------------
# Refus unitaires
# --------------------------------------------------------------------------
def test_playbook_outside_allowlist_is_denied(make_action):
    out = run(make_action(playbook_id="drop_database"))
    assert_refusal(out, OS.DENIED, RC.DENIED, GateCheck.PLAYBOOK_NOT_ALLOWED)


def test_playbook_with_unexpected_params_is_denied(make_action):
    out = run(make_action(params={"force": True}))
    assert_refusal(out, OS.DENIED, RC.DENIED, GateCheck.PLAYBOOK_NOT_ALLOWED)


def test_playbook_with_wrong_action_type_is_denied(make_action):
    # Lot 5d : une action RESTORE_CONFIG valide, mais avec le playbook d'un autre type (rollback_deployment).
    action = make_action(
        drop=("rollback_revision", "rollback_digest"), **restore_overrides(playbook_id="rollback_deployment")
    )
    assert_refusal(run(action), OS.DENIED, RC.DENIED, GateCheck.PLAYBOOK_NOT_ALLOWED)


def test_expired_approval_is_refused_as_expired():
    fx = load_fixture("AUTH_EXPIRED")
    out = authorize(fx.approved_action, fx.live_state, FakePolicyService(), FakeClock(fx.now))
    assert_refusal(out, OS.EXPIRED, RC.EXPIRED, GateCheck.APPROVAL_EXPIRED)


def test_approval_expires_exactly_at_the_deadline(make_action):
    action = make_action()
    clock = FakeClock(action.approval_expires_at)
    assert_refusal(run(action, clock=clock), OS.EXPIRED, RC.EXPIRED, GateCheck.APPROVAL_EXPIRED)


def test_approval_is_valid_one_second_before_the_deadline(make_action):
    action = make_action()
    clock = FakeClock(action.approval_expires_at - timedelta(seconds=1))
    assert isinstance(run(action, clock=clock), ExecutionPermit)


@pytest.mark.parametrize(
    ("policy", "detail"),
    [
        (FakePolicyService(mode="unreachable"), GateCheck.POLICY_UNREACHABLE),
        (RaisingPolicy(), GateCheck.POLICY_UNREACHABLE),
        (FakePolicyService(mode="revoked"), GateCheck.POLICY_REVOKED),
        (FixedPolicy(PolicyDecision.UNKNOWN_REF), GateCheck.POLICY_UNKNOWN_REF),
        (FixedPolicy(PolicyDecision.REVOKED), GateCheck.POLICY_REVOKED),
    ],
    ids=["unreachable", "raises-runtimeerror", "revoked", "unknown-ref", "revoked-fixed"],
)
def test_policy_failures_are_denied_fail_closed(make_action, policy, detail):
    assert_refusal(run(make_action(), policy=policy), OS.DENIED, RC.DENIED, detail)


def test_unknown_approval_ref_is_denied(make_action):
    out = run(make_action(approval_ref="AUTH-999"))
    assert_refusal(out, OS.DENIED, RC.DENIED, GateCheck.POLICY_UNKNOWN_REF)


def test_environment_outside_scope_is_denied():
    fx = load_fixture("AUTH_WRONG")
    out = authorize(fx.approved_action, fx.live_state, FakePolicyService(), FakeClock(fx.now))
    assert_refusal(out, OS.DENIED, RC.DENIED, GateCheck.ENV_OUT_OF_SCOPE)


def test_namespace_outside_scope_is_denied(make_action):
    action = make_action(target={"env": "staging", "namespace": "other", "deployment": "prediction-api", "revision": "rev17"})
    live = LIVE.model_copy(update={"namespace": "other"})
    assert_refusal(run(action, live), OS.DENIED, RC.DENIED, GateCheck.NAMESPACE_OUT_OF_SCOPE)


@pytest.mark.parametrize(
    "change",
    [{"deployment": "other-api"}, {"namespace": "other"}, {"env": "production"}],
    ids=["deployment", "namespace", "env"],
)
def test_live_target_different_from_action_target_is_denied(make_action, change):
    live = LIVE.model_copy(update=change)
    assert_refusal(run(make_action(), live), OS.DENIED, RC.DENIED, GateCheck.TARGET_MISMATCH)


def test_changed_revision_is_stale_target():
    fx = load_fixture("STALE_TARGET")
    out = authorize(fx.approved_action, fx.live_state, FakePolicyService(), FakeClock(fx.now))
    assert_refusal(out, OS.STALE_TARGET, RC.STALE_TARGET, GateCheck.REVISION_CHANGED)


def test_changed_uid_is_stale_target(make_action):
    live = LIVE.model_copy(update={"uid": "uid-recree"})
    assert_refusal(run(make_action(), live), OS.STALE_TARGET, RC.STALE_TARGET, GateCheck.UID_CHANGED)


# --------------------------------------------------------------------------
# Ordre d'évaluation : le premier échec gagne
# --------------------------------------------------------------------------
def test_playbook_check_precedes_expiry(make_action):
    action = make_action(playbook_id="drop_database")
    clock = FakeClock(action.approval_expires_at + timedelta(seconds=1))
    assert run(action, clock=clock).detail is GateCheck.PLAYBOOK_NOT_ALLOWED


def test_expiry_precedes_policy(make_action):
    action = make_action()
    clock = FakeClock(action.approval_expires_at + timedelta(seconds=1))
    out = run(action, policy=FakePolicyService(mode="unreachable"), clock=clock)
    assert out.detail is GateCheck.APPROVAL_EXPIRED


def test_policy_precedes_scope():
    fx = load_fixture("AUTH_WRONG")
    out = authorize(fx.approved_action, fx.live_state, FakePolicyService(mode="revoked"), FakeClock(fx.now))
    assert out.detail is GateCheck.POLICY_REVOKED


def test_scope_precedes_target_mismatch(make_action):
    """Env hors scope ET live différent : c'est le scope qui est signalé."""
    action = make_action(target={"env": "production", "namespace": "mlops", "deployment": "prediction-api", "revision": "rev17"})
    assert run(action, LIVE).detail is GateCheck.ENV_OUT_OF_SCOPE


def test_target_mismatch_precedes_stale_revision(make_action):
    live = LIVE.model_copy(update={"deployment": "other-api", "revision": "rev19"})
    assert run(make_action(), live).detail is GateCheck.TARGET_MISMATCH


def test_revision_precedes_uid(make_action):
    live = LIVE.model_copy(update={"revision": "rev19", "uid": "uid-recree"})
    assert run(make_action(), live).detail is GateCheck.REVISION_CHANGED


def test_policy_is_not_called_when_playbook_is_refused(make_action):
    policy = FixedPolicy(PolicyDecision.VALID)
    run(make_action(playbook_id="drop_database"), policy=policy)
    assert policy.calls == 0


# --------------------------------------------------------------------------
# Revérification juste avant RUNNING
# --------------------------------------------------------------------------
def test_recheck_passes_when_nothing_changed(make_action, clock):
    action = make_action()
    permit = authorize(action, LIVE, FakePolicyService(), clock)
    assert recheck(permit, action, LIVE, clock) is None


def test_recheck_detects_expiry(make_action, clock):
    action = make_action()
    permit = authorize(action, LIVE, FakePolicyService(), clock)
    clock.set(action.approval_expires_at)
    out = recheck(permit, action, LIVE, clock)
    assert_refusal(out, OS.EXPIRED, RC.EXPIRED, GateCheck.APPROVAL_EXPIRED)


def test_recheck_detects_payload_change(make_action, clock):
    action = make_action()
    permit = authorize(action, LIVE, FakePolicyService(), clock)
    altered = make_action(max_duration_s=60)
    assert_refusal(recheck(permit, altered, LIVE, clock), OS.DENIED, RC.DENIED, GateCheck.PAYLOAD_CHANGED)


def test_recheck_detects_revision_change(make_action, clock):
    action = make_action()
    permit = authorize(action, LIVE, FakePolicyService(), clock)
    live = LIVE.model_copy(update={"revision": "rev19"})
    out = recheck(permit, action, live, clock)
    assert_refusal(out, OS.STALE_TARGET, RC.STALE_TARGET, GateCheck.REVISION_CHANGED)


def test_recheck_detects_uid_change(make_action, clock):
    action = make_action()
    permit = authorize(action, LIVE, FakePolicyService(), clock)
    live = LIVE.model_copy(update={"uid": "uid-recree"})
    out = recheck(permit, action, live, clock)
    assert_refusal(out, OS.STALE_TARGET, RC.STALE_TARGET, GateCheck.UID_CHANGED)


def test_recheck_expiry_precedes_payload_change(make_action, clock):
    action = make_action()
    permit = authorize(action, LIVE, FakePolicyService(), clock)
    clock.set(action.approval_expires_at)
    assert recheck(permit, make_action(max_duration_s=60), LIVE, clock).detail is GateCheck.APPROVAL_EXPIRED


def test_refusal_is_immutable_contract():
    refusal = Refusal(status=OS.DENIED, reason_code=RC.DENIED, detail=GateCheck.TARGET_MISMATCH)
    with pytest.raises(Exception):  # noqa: B017 - ValidationError (modèle gelé)
        refusal.status = OS.EXPIRED


# --------------------------------------------------------------------------
# Phase 3 : digest épinglé (D-028 §1) -> STALE_TARGET / PINNED_DIGEST_MISMATCH
# --------------------------------------------------------------------------
WRONG_DIGEST = "sha256:" + "d" * 64


def test_gate_check_has_the_pinned_digest_mismatch_member():
    assert GateCheck.PINNED_DIGEST_MISMATCH.value == "PINNED_DIGEST_MISMATCH"


def test_pinned_digest_matching_the_revision_gets_a_permit(make_action, digest_of):
    assert isinstance(run(make_action(rollback_digest=digest_of("rev17"))), ExecutionPermit)


def test_pinned_digest_different_from_the_revision_is_stale(make_action):
    out = run(make_action(rollback_digest=WRONG_DIGEST))
    assert_refusal(out, OS.STALE_TARGET, RC.STALE_TARGET, GateCheck.PINNED_DIGEST_MISMATCH)


def test_pinned_digest_of_another_known_revision_is_stale(make_action, digest_of):
    out = run(make_action(rollback_digest=digest_of("rev16")))
    assert_refusal(out, OS.STALE_TARGET, RC.STALE_TARGET, GateCheck.PINNED_DIGEST_MISMATCH)


def test_pinned_digest_with_no_known_digest_for_the_revision_is_stale(make_action, digest_of):
    live = LIVE.model_copy(update={"revision_digests": {"rev18": digest_of("rev18")}})
    out = run(make_action(rollback_digest=digest_of("rev17")), live)
    assert_refusal(out, OS.STALE_TARGET, RC.STALE_TARGET, GateCheck.PINNED_DIGEST_MISMATCH)


def test_pinned_digest_with_an_empty_digest_table_is_stale(make_action, digest_of):
    live = LIVE.model_copy(update={"revision_digests": {}})
    out = run(make_action(rollback_digest=digest_of("rev17")), live)
    assert out.detail is GateCheck.PINNED_DIGEST_MISMATCH


@pytest.mark.parametrize("table", [{}, {"rev17": WRONG_DIGEST}], ids=["empty-table", "other-digests"])
def test_pinned_action_is_refused_when_the_digest_table_is_empty_or_foreign(make_action, table):
    """Plus d'action non épinglée (D-029) : une table vide ou étrangère ne laisse jamais passer le rollback."""
    live = LIVE.model_copy(update={"revision_digests": table})
    assert_refusal(run(make_action(), live), OS.STALE_TARGET, RC.STALE_TARGET, GateCheck.PINNED_DIGEST_MISMATCH)


def test_rollback_without_digest_cannot_reach_the_gate(make_action):
    with pytest.raises(Exception):  # noqa: B017 - ValidationError : le schéma refuse avant la porte
        make_action(drop=("rollback_digest",))


def test_pinned_digest_refusal_is_not_a_permit(make_action):
    assert not isinstance(run(make_action(rollback_digest=WRONG_DIGEST)), ExecutionPermit)


def test_pinned_digest_mismatch_does_not_hide_a_policy_refusal(make_action):
    """La Policy passe avant le contrôle du digest : le premier échec gagne."""
    out = run(make_action(rollback_digest=WRONG_DIGEST), policy=FakePolicyService(mode="revoked"))
    assert out.detail is GateCheck.POLICY_REVOKED


def test_recheck_passes_with_a_matching_pinned_digest(make_action, clock, digest_of):
    action = make_action(rollback_digest=digest_of("rev17"))
    permit = authorize(action, LIVE, FakePolicyService(), clock)
    assert recheck(permit, action, LIVE, clock) is None


def test_recheck_detects_a_digest_that_moved_after_the_gate(make_action, clock, digest_of):
    action = make_action(rollback_digest=digest_of("rev17"))
    permit = authorize(action, LIVE, FakePolicyService(), clock)
    moved = LIVE.model_copy(update={"revision_digests": {**LIVE.revision_digests, "rev17": WRONG_DIGEST}})
    out = recheck(permit, action, moved, clock)
    assert_refusal(out, OS.STALE_TARGET, RC.STALE_TARGET, GateCheck.PINNED_DIGEST_MISMATCH)


def test_recheck_detects_a_digest_that_disappeared(make_action, clock, digest_of):
    action = make_action(rollback_digest=digest_of("rev17"))
    permit = authorize(action, LIVE, FakePolicyService(), clock)
    out = recheck(permit, action, LIVE.model_copy(update={"revision_digests": {}}), clock)
    assert out.detail is GateCheck.PINNED_DIGEST_MISMATCH
