"""Porte S01 pour ``CANARY_ROLLOUT`` (Phase 4) — phase RED.

Soutien d'EV-022/EV-023 : une compensation n'est jamais exécutée si elle n'est pas
préautorisée **et** allowlistée (D-009). La porte refuse en DENIED (zéro mutation : elle n'a
aucun accès à l'adaptateur) quand le SLO est absent (``CANARY_NO_SLO``) ou quand les étapes de
compensation sortent de ``COMPENSATIONS`` (``COMPENSATION_NOT_ALLOWED``).
Position des contrôles : après le contrôle du playbook, avant l'expiration, donc avant Policy.
"""

from __future__ import annotations

import pytest

from a5.fixtures import load_fixture
from a5.gate import GateCheck, Refusal, authorize
from a5.policy_client import FakePolicyService
from a5.schemas import ExecutionPermit, OperationStatus, ReasonCode

OS = OperationStatus
RC = ReasonCode
LIVE = load_fixture("CANARY_BAD").live_state
ABORT = {"playbook_id": "canary_abort", "params": {}}


def comp(*steps):
    return {"compensation_pre_authorized": True, "compensation_steps": list(steps)}


def gate(action, clock, policy=None):
    return authorize(action, LIVE, policy or FakePolicyService(), clock)


def assert_denied(out, detail):
    assert isinstance(out, Refusal)
    assert (out.status, out.reason_code, out.detail) == (OS.DENIED, RC.DENIED, detail)


def test_gate_check_gains_the_two_phase4_values():
    assert GateCheck.CANARY_NO_SLO.value == "CANARY_NO_SLO"
    assert GateCheck.COMPENSATION_NOT_ALLOWED.value == "COMPENSATION_NOT_ALLOWED"


# --------------------------------------------------------------------------
# Permis
# --------------------------------------------------------------------------
def test_canary_without_compensation_gets_a_permit(make_action, clock):
    assert isinstance(gate(make_action("CANARY_BAD"), clock), ExecutionPermit)


def test_ev023_preauthorized_canary_abort_step_gets_a_permit(make_action, clock):
    assert isinstance(gate(make_action("CANARY_BAD", **comp(ABORT)), clock), ExecutionPermit)


def test_flag_without_any_step_is_accepted(make_action, clock):
    """Drapeau vrai sans étape : accepté, il n'y aura simplement aucune compensation."""
    assert isinstance(gate(make_action("CANARY_BAD", compensation_pre_authorized=True), clock), ExecutionPermit)


# --------------------------------------------------------------------------
# CANARY_NO_SLO
# --------------------------------------------------------------------------
def test_canary_without_slo_targets_is_denied(make_action, clock):
    assert_denied(gate(make_action("CANARY_BAD", drop=("slo_targets",)), clock), GateCheck.CANARY_NO_SLO)


def test_rollback_without_slo_targets_is_not_concerned(make_action, clock):
    """Le contrôle ne vise que ``CanaryRolloutAction`` : le rollback sans SLO reste autorisé à la porte."""
    out = authorize(make_action(drop=("slo_targets",)), load_fixture("AUTH_VALID").live_state, FakePolicyService(), clock)
    assert isinstance(out, ExecutionPermit)


# --------------------------------------------------------------------------
# COMPENSATION_NOT_ALLOWED
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "steps",
    [
        [ABORT, ABORT],
        [{"playbook_id": "drop_database", "params": {}}],
        [{"playbook_id": "rollback_deployment", "params": {}}],
        [{"playbook_id": "canary_rollout", "params": {}}],
        [{"playbook_id": "canary_abort", "params": {"force": True}}],
    ],
    ids=["two-steps", "unknown", "main-playbook-only", "canary-main", "extra-param"],
)
def test_ev022_compensation_outside_the_allowlist_is_denied(make_action, clock, steps):
    assert_denied(gate(make_action("CANARY_BAD", **comp(*steps)), clock), GateCheck.COMPENSATION_NOT_ALLOWED)


def test_compensation_playbook_cannot_be_the_main_action(make_action, clock):
    assert_denied(gate(make_action("CANARY_BAD", playbook_id="canary_abort"), clock), GateCheck.PLAYBOOK_NOT_ALLOWED)


# --------------------------------------------------------------------------
# Position dans l'ordre des contrôles
# --------------------------------------------------------------------------
def test_playbook_check_comes_before_the_canary_checks(make_action, clock):
    action = make_action("CANARY_BAD", drop=("slo_targets",), playbook_id="canary_abort")
    assert_denied(gate(action, clock), GateCheck.PLAYBOOK_NOT_ALLOWED)


def test_canary_checks_come_before_expiration(make_action, clock):
    action = make_action("CANARY_BAD", drop=("slo_targets",))
    clock.set(action.approval_expires_at)
    assert_denied(gate(action, clock), GateCheck.CANARY_NO_SLO)


def test_expiration_still_applies_to_a_valid_canary(make_action, clock):
    action = make_action("CANARY_BAD")
    clock.set(action.approval_expires_at)
    out = gate(action, clock)
    assert isinstance(out, Refusal)
    assert (out.status, out.detail) == (OS.EXPIRED, GateCheck.APPROVAL_EXPIRED)


def test_canary_checks_come_before_policy(make_action, clock):
    out = gate(make_action("CANARY_BAD", drop=("slo_targets",)), clock, FakePolicyService(mode="revoked"))
    assert_denied(out, GateCheck.CANARY_NO_SLO)


def test_policy_still_applies_to_a_valid_canary(make_action, clock):
    out = gate(make_action("CANARY_BAD"), clock, FakePolicyService(mode="revoked"))
    assert_denied(out, GateCheck.POLICY_REVOKED)
