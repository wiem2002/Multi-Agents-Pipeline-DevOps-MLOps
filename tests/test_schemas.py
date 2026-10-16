"""Tests des schémas A5 (contrat §4, machine à états §5) — phase RED."""

from __future__ import annotations

import copy
import json
from datetime import UTC, datetime

import pydantic
import pytest

from a5 import schemas
from a5.schemas import (
    ALLOWED_TRANSITIONS,
    TERMINAL_STATES,
    ActionReceipt,
    ActionResult,
    ActionType,
    AuditStatus,
    CanaryPlan,
    CanaryRolloutAction,
    CanaryStep,
    CompensationStep,
    DeployImageAction,
    ExecutionPermit,
    MetricsSample,
    OperationStatus,
    PreflightResult,
    PreflightStatus,
    ReasonCode,
    RecoveryVerdict,
    RestoreConfigAction,
    RollbackDeploymentAction,
    Scope,
    SloTargets,
    Target,
    TargetState,
    is_allowed_transition,
    parse_approved_action,
    payload_hash,
)

DIGEST = "sha256:" + "a" * 64
OS = OperationStatus


# --------------------------------------------------------------------------
# Helpers de payloads valides
# --------------------------------------------------------------------------
def target_dict() -> dict:
    return {"env": "staging", "namespace": "mlops", "deployment": "prediction-api", "revision": "rev17"}


def rollback_payload() -> dict:
    """Payload de référence (contrat §4.1)."""
    return {
        "schema_version": "1.0",
        "incident_id": "INC-042",
        "action_id": "ACT-008",
        "action_type": "ROLLBACK_DEPLOYMENT",
        "target": target_dict(),
        "approval_ref": "AUTH-551",
        "approval_expires_at": "2026-10-16T18:00:00Z",
        "expected_current_revision": "rev18",
        "idempotency_key": "ACT-008",
        "max_duration_s": 120,
        "rollback_revision": "rev17",
        "rollback_digest": "sha256:" + "c" * 64,
        "playbook_id": "rollback_deployment",
        "scope": {"envs": ["staging"], "namespaces": ["mlops"], "max_targets": 1},
    }


def deploy_payload() -> dict:
    p = rollback_payload()
    del p["rollback_revision"]
    del p["rollback_digest"]
    p["action_type"] = "DEPLOY_IMAGE"
    p["image_digest"] = DIGEST
    p["expected_uid"] = "uid-123"
    p["expected_resource_version"] = "4711"  # obligatoire pour un déploiement (revue sécurité Phase 5b)
    p["playbook_id"] = "deploy_image"
    return p


def canary_payload() -> dict:
    p = rollback_payload()
    del p["rollback_revision"]
    del p["rollback_digest"]
    p["action_type"] = "CANARY_ROLLOUT"
    p["image_digest"] = DIGEST
    p["canary_plan"] = {
        "steps": [
            {"percent": 10, "monitor_sec": 30},
            {"percent": 50, "monitor_sec": 30},
            {"percent": 100, "monitor_sec": 30},
        ]
    }
    p["playbook_id"] = "canary_rollout"
    return p


def restore_payload() -> dict:
    p = rollback_payload()
    del p["rollback_revision"]
    del p["rollback_digest"]
    p["action_type"] = "RESTORE_CONFIG"
    p["playbook_id"] = "restore_config"
    p["config_digest"] = "sha256:" + "c" * 64  # lot 5d : config à appliquer
    p["expected_config_digest"] = "sha256:" + "b" * 64  # config live attendue avant l'étape 1
    p["expected_resource_version"] = "4711"  # obligatoire (précondition d'écriture)
    p["target"]["revision"] = p["expected_current_revision"]  # la saga ne change pas de révision
    return p


def mutated(base: dict, **changes) -> dict:
    p = copy.deepcopy(base)
    p.update(changes)
    return p


def without(base: dict, key: str) -> dict:
    p = copy.deepcopy(base)
    del p[key]
    return p


def result_payload(**changes) -> dict:
    p = {
        "schema_version": "1.0",
        "incident_id": "INC-042",
        "action_id": "ACT-008",
        "idempotency_key": "ACT-008",
        "status": "ESCALATED",
        "audit_status": "PENDING",
        "timestamp": "2026-10-16T17:30:00Z",
    }
    p.update(changes)
    return p


def permit_payload(**changes) -> dict:
    p = {
        "action_id": "ACT-008",
        "incident_id": "INC-042",
        "idempotency_key": "ACT-008",
        "target": target_dict(),
        "approval_ref": "AUTH-551",
        "approval_expires_at": "2026-10-16T18:00:00Z",
        "payload_hash": DIGEST,
        "checks_passed": ["scope", "expiry"],
        "issued_at": "2026-10-16T17:30:00Z",
    }
    p.update(changes)
    return p


def receipt_payload(**changes) -> dict:
    p = {
        "action_id": "ACT-008",
        "incident_id": "INC-042",
        "target": target_dict(),
        "approval_ref": "AUTH-551",
        "payload_hash": DIGEST,
        "before_revision": "rev18",
        "after_revision": "rev17",
        "status": "RECOVERED",
        "reason_code": None,
        "timestamp": "2026-10-16T17:30:00Z",
    }
    p.update(changes)
    return p


# --------------------------------------------------------------------------
# Énumérations
# --------------------------------------------------------------------------
def test_operation_status_has_exactly_16_values():
    expected = {
        "RECEIVED", "VALIDATING", "READY", "RUNNING", "VERIFYING", "RECOVERED",
        "FAILED", "COMPENSATING", "ESCALATED", "DENIED", "EXPIRED",
        "STALE_TARGET", "CANCELLED", "UNKNOWN", "RECONCILING", "HUMAN_REVIEW",
    }
    assert {s.value for s in OperationStatus} == expected
    assert len(OperationStatus) == 16


def test_recovery_verdict_values():
    assert {v.value for v in RecoveryVerdict} == {
        "RECOVERED", "PARTIAL", "WATCH", "INCONCLUSIVE", "FAILED",
    }


def test_reason_code_values_without_not_found():
    expected = {
        "DENIED", "EXPIRED", "STALE_TARGET", "BUSY", "KEY_CONFLICT", "NO_TARGET",
        "PAUSED", "RETRY_EXHAUSTED", "RECONCILE_FIRST", "PARTIAL", "COMPENSATED",
        "CIRCUIT_OPEN", "STOP_PENDING", "INVALID", "PREVIEW", "ALREADY_RUNNING",
    }
    assert {r.value for r in ReasonCode} == expected
    assert len(ReasonCode) == 16
    assert "NOT_FOUND" not in ReasonCode.__members__


def test_audit_status_values():
    assert {a.value for a in AuditStatus} == {"DELIVERED", "PENDING", "INCOMPLETE"}


def test_audit_codes_are_not_reason_codes():
    assert "AUDIT_PENDING" not in ReasonCode.__members__
    assert "AUDIT_INCOMPLETE" not in ReasonCode.__members__


def test_preflight_status_values():
    assert {s.value for s in PreflightStatus} == {"READY", "STALE", "BUSY", "DENIED"}


def test_action_type_values():
    assert {a.value for a in ActionType} == {
        "ROLLBACK_DEPLOYMENT", "DEPLOY_IMAGE", "CANARY_ROLLOUT", "RESTORE_CONFIG", "RERUN_CI_JOB",
    }


@pytest.mark.parametrize(
    "enum_cls", [OperationStatus, RecoveryVerdict, ReasonCode, PreflightStatus, ActionType, AuditStatus]
)
def test_enums_are_str_enums(enum_cls):
    member = next(iter(enum_cls))
    assert isinstance(member, str)
    assert member == member.value


# --------------------------------------------------------------------------
# parse_approved_action : variantes valides
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("factory", "cls"),
    [
        (rollback_payload, RollbackDeploymentAction),
        (deploy_payload, DeployImageAction),
        (canary_payload, CanaryRolloutAction),
        (restore_payload, RestoreConfigAction),
    ],
)
def test_parse_returns_matching_variant(factory, cls):
    assert isinstance(parse_approved_action(factory()), cls)


def test_parse_accepts_json_str():
    action = parse_approved_action(json.dumps(rollback_payload()))
    assert isinstance(action, RollbackDeploymentAction)


def test_parse_accepts_json_bytes():
    action = parse_approved_action(json.dumps(rollback_payload()).encode("utf-8"))
    assert isinstance(action, RollbackDeploymentAction)


def test_reference_payload_values():
    action = parse_approved_action(rollback_payload())
    assert action.incident_id == "INC-042"
    assert action.target.revision == "rev17"
    assert action.scope.max_targets == 1
    assert action.rollback_revision == "rev17"


def test_rollback_without_digest_is_refused():
    """Option (a) de D-029 : un rollback sans digest épinglé est refusé (D-008)."""
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(without(rollback_payload(), "rollback_digest"))


def test_rollback_with_a_null_digest_is_refused():
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(mutated(rollback_payload(), rollback_digest=None))


@pytest.mark.parametrize("factory", [deploy_payload, canary_payload, restore_payload])
def test_rollback_digest_is_still_forbidden_on_other_action_types(factory):
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(mutated(factory(), rollback_digest="sha256:" + "c" * 64))


def test_optional_fields_defaults():
    action = parse_approved_action(rollback_payload())
    assert action.params == {}
    assert action.expected_uid is None
    assert action.expected_resource_version is None
    assert action.compensation_pre_authorized is False
    assert action.compensation_steps == ()
    assert action.slo_targets is None


@pytest.mark.parametrize("bad_type", ["RERUN_CI_JOB", "MODEL_ROLLBACK", "FAILOVER", "NOPE", ""])
def test_parse_rejects_unknown_action_type(bad_type):
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(mutated(rollback_payload(), action_type=bad_type))


def test_parse_rejects_missing_action_type():
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(without(rollback_payload(), "action_type"))


# --------------------------------------------------------------------------
# Champs communs : obligatoires
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "field",
    [
        "schema_version", "incident_id", "action_id", "target", "approval_ref",
        "approval_expires_at", "expected_current_revision", "idempotency_key",
        "max_duration_s", "playbook_id", "scope",
    ],
)
def test_missing_common_field_rejected(field):
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(without(rollback_payload(), field))


def test_schema_version_2_rejected():
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(mutated(rollback_payload(), schema_version="2.0"))


def test_unknown_field_rejected():
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(mutated(rollback_payload(), surprise="x"))


def test_unknown_nested_field_rejected():
    p = rollback_payload()
    p["target"]["extra"] = "x"
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(p)


def test_action_is_frozen():
    action = parse_approved_action(rollback_payload())
    with pytest.raises(pydantic.ValidationError):
        action.incident_id = "INC-999"


# --------------------------------------------------------------------------
# Identifiants
# --------------------------------------------------------------------------
BAD_IDS = ["", "a b", ";rm", "a/b", "x" * 129, "é", "--all", "-", ".", "..", ".hidden", "abc\n"]


@pytest.mark.parametrize("field", ["incident_id", "action_id", "approval_ref", "idempotency_key"])
@pytest.mark.parametrize("bad", BAD_IDS)
def test_invalid_identifier_rejected(field, bad):
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(mutated(rollback_payload(), **{field: bad}))


@pytest.mark.parametrize("good", ["a", "A.b_c:d-1", "x" * 128])
def test_valid_identifier_accepted(good):
    action = parse_approved_action(mutated(rollback_payload(), incident_id=good))
    assert action.incident_id == good


# --------------------------------------------------------------------------
# Datetimes
# --------------------------------------------------------------------------
def test_naive_datetime_rejected():
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(mutated(rollback_payload(), approval_expires_at="2026-10-16T18:00:00"))


def test_offset_datetime_normalized_to_utc():
    action = parse_approved_action(
        mutated(rollback_payload(), approval_expires_at="2026-10-16T20:00:00+02:00")
    )
    value = action.approval_expires_at
    assert value == datetime(2026, 10, 16, 18, 0, tzinfo=UTC)
    assert value.utcoffset().total_seconds() == 0


def test_z_datetime_is_utc():
    action = parse_approved_action(rollback_payload())
    assert action.approval_expires_at.utcoffset().total_seconds() == 0


def test_action_result_naive_timestamp_rejected():
    with pytest.raises(pydantic.ValidationError):
        ActionResult(**result_payload(timestamp="2026-10-16T17:30:00"))


def test_action_result_offset_timestamp_normalized():
    r = ActionResult(**result_payload(timestamp="2026-10-16T20:00:00+02:00"))
    assert r.timestamp == datetime(2026, 10, 16, 18, 0, tzinfo=UTC)
    assert r.timestamp.utcoffset().total_seconds() == 0


def test_permit_naive_issued_at_rejected():
    with pytest.raises(pydantic.ValidationError):
        ExecutionPermit(**permit_payload(issued_at="2026-10-16T17:30:00"))


def test_permit_offset_issued_at_normalized():
    permit = ExecutionPermit(**permit_payload(issued_at="2026-10-16T20:00:00+02:00"))
    assert permit.issued_at == datetime(2026, 10, 16, 18, 0, tzinfo=UTC)


# --------------------------------------------------------------------------
# Champs numériques / motifs
# --------------------------------------------------------------------------
@pytest.mark.parametrize("bad", [0, -1, 901])
def test_max_duration_out_of_range_rejected(bad):
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(mutated(rollback_payload(), max_duration_s=bad))


@pytest.mark.parametrize("good", [1, 900])
def test_max_duration_boundaries_accepted(good):
    action = parse_approved_action(mutated(rollback_payload(), max_duration_s=good))
    assert action.max_duration_s == good


@pytest.mark.parametrize("bad", ["Rollback", "1x", "rm -rf", "", "a" * 65])
def test_invalid_playbook_id_rejected(bad):
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(mutated(rollback_payload(), playbook_id=bad))


def test_playbook_id_max_length_accepted():
    pid = "a" * 64
    assert parse_approved_action(mutated(rollback_payload(), playbook_id=pid)).playbook_id == pid


@pytest.mark.parametrize("params", [{"k": "v", "n": 3, "b": True}, {}])
def test_params_accepts_scalars(params):
    assert parse_approved_action(mutated(rollback_payload(), params=params)).params == params


@pytest.mark.parametrize("params", [{"k": [1]}, {"k": {"a": 1}}, {"k": None}])
def test_params_rejects_non_scalars(params):
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(mutated(rollback_payload(), params=params))


def test_compensation_steps_without_flag_rejected():
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(
            mutated(
                rollback_payload(),
                compensation_pre_authorized=False,
                compensation_steps=[{"playbook_id": "undo"}],
            )
        )


def test_compensation_steps_with_flag_accepted():
    action = parse_approved_action(
        mutated(
            rollback_payload(),
            compensation_pre_authorized=True,
            compensation_steps=[{"playbook_id": "rollback_deployment", "params": {"revision": "rev18"}}],
        )
    )
    assert action.compensation_steps == (
        CompensationStep(playbook_id="rollback_deployment", params={"revision": "rev18"}),
    )


def test_slo_targets_accepted_in_action():
    action = parse_approved_action(
        mutated(rollback_payload(), slo_targets={"max_error_rate": 0.05, "max_p95_ms": 500})
    )
    assert action.slo_targets == SloTargets(max_error_rate=0.05, max_p95_ms=500)


# --------------------------------------------------------------------------
# Variantes : règles spécifiques
# --------------------------------------------------------------------------
def test_rollback_requires_rollback_revision():
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(without(rollback_payload(), "rollback_revision"))


def test_rollback_revision_must_equal_target_revision():
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(mutated(rollback_payload(), rollback_revision="rev16"))


def test_rollback_revision_must_differ_from_current():
    p = rollback_payload()
    p["expected_current_revision"] = "rev17"
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(p)


@pytest.mark.parametrize(
    "bad", ["latest", "sha256:abc", "sha256:" + "A" * 64, "sha1:" + "a" * 40, ""]
)
def test_deploy_invalid_digest_rejected(bad):
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(mutated(deploy_payload(), image_digest=bad))


@pytest.mark.parametrize("field", ["image_digest", "expected_uid"])
def test_deploy_required_fields(field):
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(without(deploy_payload(), field))


@pytest.mark.parametrize("field", ["image_digest", "canary_plan"])
def test_canary_required_fields(field):
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(without(canary_payload(), field))


def test_canary_invalid_digest_rejected():
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(mutated(canary_payload(), image_digest="latest"))


def test_restore_config_valid_without_extras():
    assert isinstance(parse_approved_action(restore_payload()), RestoreConfigAction)


def test_variant_rejects_foreign_field():
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(mutated(restore_payload(), image_digest=DIGEST))


# --------------------------------------------------------------------------
# Sous-modèles
# --------------------------------------------------------------------------
def test_target_valid():
    assert Target(**target_dict()).deployment == "prediction-api"


@pytest.mark.parametrize("field", ["env", "namespace", "deployment", "revision"])
def test_target_empty_field_rejected(field):
    with pytest.raises(pydantic.ValidationError):
        Target(**{**target_dict(), field: ""})


def test_target_frozen():
    t = Target(**target_dict())
    with pytest.raises(pydantic.ValidationError):
        t.env = "production"


def test_target_extra_forbidden():
    with pytest.raises(pydantic.ValidationError):
        Target(**target_dict(), foo="x")


@pytest.mark.parametrize(
    "kwargs",
    [
        {"envs": (), "namespaces": ("a",), "max_targets": 1},
        {"envs": ("a",), "namespaces": (), "max_targets": 1},
        {"envs": ("a",), "namespaces": ("a",), "max_targets": 0},
        {"envs": ("a",), "namespaces": ("a",), "max_targets": 11},
    ],
)
def test_scope_invalid_rejected(kwargs):
    with pytest.raises(pydantic.ValidationError):
        Scope(**kwargs)


@pytest.mark.parametrize("n", [1, 10])
def test_scope_max_targets_boundaries(n):
    assert Scope(envs=("a",), namespaces=("b",), max_targets=n).max_targets == n


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_error_rate": -0.1, "max_p95_ms": 100},
        {"max_error_rate": 1.1, "max_p95_ms": 100},
        {"max_error_rate": 0.1, "max_p95_ms": 0},
        {"max_error_rate": 0.1, "max_p95_ms": -5},
    ],
)
def test_slo_targets_invalid_rejected(kwargs):
    with pytest.raises(pydantic.ValidationError):
        SloTargets(**kwargs)


@pytest.mark.parametrize("rate", [0.0, 1.0])
def test_slo_targets_rate_boundaries(rate):
    assert SloTargets(max_error_rate=rate, max_p95_ms=1).max_error_rate == rate


@pytest.mark.parametrize(
    "kwargs",
    [
        {"percent": 0, "monitor_sec": 10},
        {"percent": 101, "monitor_sec": 10},
        {"percent": 10, "monitor_sec": 0},
    ],
)
def test_canary_step_invalid_rejected(kwargs):
    with pytest.raises(pydantic.ValidationError):
        CanaryStep(**kwargs)


def _steps(*percents):
    return tuple(CanaryStep(percent=p, monitor_sec=5) for p in percents)


def test_canary_plan_valid():
    plan = CanaryPlan(steps=_steps(10, 100))
    assert plan.steps[-1].percent == 100


@pytest.mark.parametrize("percents", [(), (10, 50), (10, 10, 100), (50, 10, 100)])
def test_canary_plan_invalid_rejected(percents):
    with pytest.raises(pydantic.ValidationError):
        CanaryPlan(steps=_steps(*percents))


# --------------------------------------------------------------------------
# ActionResult
# --------------------------------------------------------------------------
def test_action_result_defaults():
    r = ActionResult(**result_payload())
    assert r.source_agent == "A5"
    assert r.reason_code is None
    assert r.verdict is None
    assert r.before_revision is None
    assert r.after_revision is None
    assert r.evidence_ids == ()
    assert r.audit_ref is None
    assert r.correlation_id is None
    assert r.audit_status == AuditStatus.PENDING


def test_action_result_rejects_other_source_agent():
    with pytest.raises(pydantic.ValidationError):
        ActionResult(**result_payload(source_agent="A4"))


def test_action_result_rejects_bad_schema_version():
    with pytest.raises(pydantic.ValidationError):
        ActionResult(**result_payload(schema_version="2.0"))


def test_action_result_frozen():
    r = ActionResult(**result_payload())
    with pytest.raises(pydantic.ValidationError):
        r.status = OS.FAILED


def test_action_result_extra_forbidden():
    with pytest.raises(pydantic.ValidationError):
        ActionResult(**result_payload(foo=1))


def test_action_result_recovered_requires_recovered_verdict():
    with pytest.raises(pydantic.ValidationError):
        ActionResult(**result_payload(status="RECOVERED", verdict="PARTIAL"))


def test_action_result_recovered_without_verdict_rejected():
    with pytest.raises(pydantic.ValidationError):
        ActionResult(**result_payload(status="RECOVERED"))


def test_action_result_recovered_with_matching_verdict_accepted():
    r = ActionResult(**result_payload(status="RECOVERED", verdict="RECOVERED"))
    assert r.verdict == RecoveryVerdict.RECOVERED


@pytest.mark.parametrize("status", ["DENIED", "EXPIRED", "STALE_TARGET"])
def test_action_result_refusal_requires_reason_code(status):
    with pytest.raises(pydantic.ValidationError):
        ActionResult(**result_payload(status=status))


@pytest.mark.parametrize("status", ["DENIED", "EXPIRED", "STALE_TARGET"])
def test_action_result_refusal_with_reason_accepted(status):
    r = ActionResult(**result_payload(status=status, reason_code=status))
    assert r.reason_code == ReasonCode(status)


def test_action_result_evidence_ids_tuple():
    r = ActionResult(**result_payload(evidence_ids=["e1", "e2"]))
    assert r.evidence_ids == ("e1", "e2")


# --------------------------------------------------------------------------
# ExecutionPermit
# --------------------------------------------------------------------------
def test_permit_valid():
    permit = ExecutionPermit(**permit_payload())
    assert permit.checks_passed == ("scope", "expiry")


def test_permit_empty_checks_rejected():
    with pytest.raises(pydantic.ValidationError):
        ExecutionPermit(**permit_payload(checks_passed=[]))


@pytest.mark.parametrize(
    "bad", ["", "abc", "sha256:xyz", "sha256:" + "A" * 64, "sha1:" + "a" * 64]
)
def test_permit_bad_payload_hash_rejected(bad):
    with pytest.raises(pydantic.ValidationError):
        ExecutionPermit(**permit_payload(payload_hash=bad))


def test_permit_frozen():
    permit = ExecutionPermit(**permit_payload())
    with pytest.raises(pydantic.ValidationError):
        permit.action_id = "other"


def test_permit_extra_forbidden():
    with pytest.raises(pydantic.ValidationError):
        ExecutionPermit(**permit_payload(foo=1))


# --------------------------------------------------------------------------
# PreflightResult
# --------------------------------------------------------------------------
def test_preflight_ready_with_token_accepted():
    r = PreflightResult(status="READY", target=target_dict(), fencing_token=1)
    assert r.fencing_token == 1
    assert r.checks == ()


def test_preflight_ready_without_token_rejected():
    with pytest.raises(pydantic.ValidationError):
        PreflightResult(status="READY", target=target_dict())


def test_preflight_ready_with_zero_token_rejected():
    with pytest.raises(pydantic.ValidationError):
        PreflightResult(status="READY", target=target_dict(), fencing_token=0)


@pytest.mark.parametrize("status", ["STALE", "BUSY", "DENIED"])
def test_preflight_non_ready_with_token_rejected(status):
    with pytest.raises(pydantic.ValidationError):
        PreflightResult(status=status, target=target_dict(), fencing_token=3)


@pytest.mark.parametrize("status", ["STALE", "BUSY", "DENIED"])
def test_preflight_non_ready_without_token_accepted(status):
    assert PreflightResult(status=status, target=target_dict()).fencing_token is None


def test_preflight_frozen():
    r = PreflightResult(status="BUSY", target=target_dict())
    with pytest.raises(pydantic.ValidationError):
        r.status = PreflightStatus.READY


# --------------------------------------------------------------------------
# TargetState / ActionReceipt
# --------------------------------------------------------------------------
def test_target_state_valid_and_default():
    ts = TargetState(**target_dict(), uid="u1", resource_version="42")
    assert ts.available_revisions == ()


def test_target_state_missing_uid_rejected():
    with pytest.raises(pydantic.ValidationError):
        TargetState(**target_dict(), resource_version="42")


def test_target_state_available_revisions_tuple():
    ts = TargetState(
        **target_dict(), uid="u1", resource_version="42", available_revisions=["rev16", "rev17"]
    )
    assert ts.available_revisions == ("rev16", "rev17")


def test_target_state_frozen():
    ts = TargetState(**target_dict(), uid="u1", resource_version="42")
    with pytest.raises(pydantic.ValidationError):
        ts.uid = "u2"


def test_receipt_valid_default_actor():
    r = ActionReceipt(**receipt_payload())
    assert r.actor == "A5"
    assert r.status == OS.RECOVERED


def test_receipt_rejects_other_actor():
    with pytest.raises(pydantic.ValidationError):
        ActionReceipt(**receipt_payload(actor="A4"))


def test_receipt_naive_timestamp_rejected():
    with pytest.raises(pydantic.ValidationError):
        ActionReceipt(**receipt_payload(timestamp="2026-10-16T17:30:00"))


def test_receipt_frozen():
    r = ActionReceipt(**receipt_payload())
    with pytest.raises(pydantic.ValidationError):
        r.status = OS.FAILED


def test_receipt_extra_forbidden():
    with pytest.raises(pydantic.ValidationError):
        ActionReceipt(**receipt_payload(foo=1))


# --------------------------------------------------------------------------
# payload_hash
# --------------------------------------------------------------------------
def test_payload_hash_format():
    h = payload_hash(parse_approved_action(rollback_payload()))
    assert h.startswith("sha256:")
    assert len(h) == len("sha256:") + 64
    int(h.removeprefix("sha256:"), 16)
    assert h == h.lower()


def test_payload_hash_deterministic():
    a = parse_approved_action(rollback_payload())
    b = parse_approved_action(rollback_payload())
    assert payload_hash(a) == payload_hash(b)


def test_payload_hash_independent_of_key_order():
    p = rollback_payload()
    reordered = dict(reversed(list(p.items())))
    assert list(reordered) != list(p)
    assert payload_hash(parse_approved_action(p)) == payload_hash(parse_approved_action(reordered))


def test_payload_hash_changes_with_target_revision():
    p = rollback_payload()
    q = rollback_payload()
    q["target"]["revision"] = "rev16"
    q["rollback_revision"] = "rev16"
    assert payload_hash(parse_approved_action(p)) != payload_hash(parse_approved_action(q))


def test_payload_hash_changes_with_params():
    base = parse_approved_action(rollback_payload())
    other = parse_approved_action(mutated(rollback_payload(), params={"k": "v"}))
    assert payload_hash(base) != payload_hash(other)


# --------------------------------------------------------------------------
# Machine à états
# --------------------------------------------------------------------------
EXPECTED_TRANSITIONS = {
    OS.RECEIVED: {OS.VALIDATING, OS.CANCELLED},
    OS.VALIDATING: {OS.READY, OS.DENIED, OS.EXPIRED, OS.STALE_TARGET},
    OS.READY: {OS.RUNNING, OS.EXPIRED, OS.DENIED, OS.STALE_TARGET, OS.CANCELLED},
    OS.RUNNING: {OS.VERIFYING, OS.FAILED, OS.UNKNOWN, OS.CANCELLED},
    OS.UNKNOWN: {OS.RECONCILING},
    OS.RECONCILING: {OS.RUNNING, OS.VERIFYING, OS.HUMAN_REVIEW},
    OS.VERIFYING: {OS.RECOVERED, OS.FAILED, OS.HUMAN_REVIEW},
    OS.FAILED: {OS.COMPENSATING, OS.ESCALATED},
    OS.COMPENSATING: {OS.ESCALATED, OS.HUMAN_REVIEW},
}


def test_terminal_states_exact():
    assert TERMINAL_STATES == frozenset(
        {OS.RECOVERED, OS.DENIED, OS.EXPIRED, OS.STALE_TARGET, OS.CANCELLED, OS.ESCALATED, OS.HUMAN_REVIEW}
    )


def test_allowed_transitions_covers_all_states():
    assert set(ALLOWED_TRANSITIONS) == set(OperationStatus)


@pytest.mark.parametrize("src", sorted(EXPECTED_TRANSITIONS, key=str))
def test_allowed_transitions_exact_for_state(src):
    assert ALLOWED_TRANSITIONS[src] == frozenset(EXPECTED_TRANSITIONS[src])


@pytest.mark.parametrize("src", sorted(TERMINAL_STATES, key=str))
def test_terminal_states_have_no_outgoing(src):
    assert ALLOWED_TRANSITIONS[src] == frozenset()


def test_allowed_transitions_values_are_frozensets():
    assert all(isinstance(v, frozenset) for v in ALLOWED_TRANSITIONS.values())


def test_is_allowed_transition_matches_table():
    for src in OperationStatus:
        for dst in OperationStatus:
            assert is_allowed_transition(src, dst) is (dst in ALLOWED_TRANSITIONS[src])


def test_is_allowed_transition_examples():
    assert is_allowed_transition(OS.READY, OS.RUNNING) is True
    assert is_allowed_transition(OS.READY, OS.RECOVERED) is False
    assert is_allowed_transition(OS.RECOVERED, OS.RUNNING) is False


def test_recovered_reachable_only_from_verifying():
    sources = {s for s, dsts in ALLOWED_TRANSITIONS.items() if OS.RECOVERED in dsts}
    assert sources == {OS.VERIFYING}


def test_refusal_states_reachable_only_before_running():
    for refusal in (OS.DENIED, OS.EXPIRED, OS.STALE_TARGET):
        sources = {s for s, dsts in ALLOWED_TRANSITIONS.items() if refusal in dsts}
        assert sources <= {OS.VALIDATING, OS.READY}


def test_running_reachable_only_from_ready_or_reconciling():
    sources = {s for s, dsts in ALLOWED_TRANSITIONS.items() if OS.RUNNING in dsts}
    assert sources == {OS.READY, OS.RECONCILING}


def _reaches_terminal(start: OperationStatus) -> bool:
    seen, stack = set(), [start]
    while stack:
        cur = stack.pop()
        if cur in TERMINAL_STATES:
            return True
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(ALLOWED_TRANSITIONS[cur])
    return False


@pytest.mark.parametrize("state", sorted(set(OperationStatus) - TERMINAL_STATES, key=str))
def test_no_dead_end_non_terminal_reaches_terminal(state):
    assert _reaches_terminal(state)


def test_module_exposes_public_names():
    for name in ("OperationStatus", "parse_approved_action", "payload_hash", "ALLOWED_TRANSITIONS"):
        assert hasattr(schemas, name)


# ==========================================================================
# Durcissement après revues Phase 1 (python-reviewer, code-reviewer, architect)
# ==========================================================================

# --- Typage strict : pas de coercition silencieuse sur les champs de contrat ---
@pytest.mark.parametrize("bad", [True, "120", 120.0])
def test_max_duration_rejects_coercible_values(bad):
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(mutated(rollback_payload(), max_duration_s=bad))


@pytest.mark.parametrize("bad", ["yes", 1, "true"])
def test_compensation_flag_requires_real_bool(bad):
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(mutated(rollback_payload(), compensation_pre_authorized=bad))


def test_scope_max_targets_rejects_bool():
    with pytest.raises(pydantic.ValidationError):
        Scope(envs=("staging",), namespaces=("mlops",), max_targets=True)


def test_fencing_token_rejects_bool():
    with pytest.raises(pydantic.ValidationError):
        PreflightResult(status="READY", target=target_dict(), fencing_token=True)


@pytest.mark.parametrize("bad", [1760637600, 1760637600.0, True])
def test_epoch_datetime_rejected(bad):
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(mutated(rollback_payload(), approval_expires_at=bad))


@pytest.mark.parametrize("bad", ["9999-12-31T23:59:59-05:00", "0001-01-01T00:00:00+05:00"])
def test_datetime_overflow_is_validation_error(bad):
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(mutated(rollback_payload(), approval_expires_at=bad))


@pytest.mark.parametrize("bad", [float("inf"), float("nan")])
def test_slo_rate_rejects_inf_nan(bad):
    with pytest.raises(pydantic.ValidationError):
        SloTargets(max_error_rate=bad, max_p95_ms=500)


def test_negative_zero_rate_normalized():
    assert str(SloTargets(max_error_rate=-0.0, max_p95_ms=1).max_error_rate) == "0.0"


# --- Noms de ressources (DNS-1123) ---
@pytest.mark.parametrize("bad", ["Staging", "-x", "x-", "a_b", "a.b", "x" * 64])
def test_target_names_must_be_dns_labels(bad):
    with pytest.raises(pydantic.ValidationError):
        Target(**{**target_dict(), "env": bad})


@pytest.mark.parametrize("bad", ["Staging", "--all"])
def test_scope_names_must_be_dns_labels(bad):
    with pytest.raises(pydantic.ValidationError):
        Scope(envs=(bad,), namespaces=("mlops",), max_targets=1)


# --- params bornés ---
@pytest.mark.parametrize(
    "params",
    [
        {"Bad-Key": "v"},
        {"k": "x" * 257},
        {"k": "a\nb"},
        {"k": "\u202e"},
        {"k": 10**10},
        {f"k{i}": i for i in range(33)},
    ],
)
def test_params_bounded(params):
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(mutated(rollback_payload(), params=params))


def test_params_limits_accepted():
    params = {f"k{i}": i for i in range(32)}
    params["k0"] = "x" * 256
    assert parse_approved_action(mutated(rollback_payload(), params=params)).params["k0"] == "x" * 256


# --- Collections bornées, sans doublons ---
def test_scope_duplicates_rejected():
    with pytest.raises(pydantic.ValidationError):
        Scope(envs=("staging", "staging"), namespaces=("mlops",), max_targets=1)


def test_scope_too_many_envs_rejected():
    with pytest.raises(pydantic.ValidationError):
        Scope(envs=tuple(f"e{i}" for i in range(11)), namespaces=("mlops",), max_targets=1)


def test_canary_step_monitor_upper_bound():
    with pytest.raises(pydantic.ValidationError):
        CanaryStep(percent=10, monitor_sec=901)


def test_canary_plan_too_many_steps_rejected():
    with pytest.raises(pydantic.ValidationError):
        CanaryPlan(steps=_steps(*range(10, 100, 8), 100))


def test_canary_total_monitoring_must_fit_max_duration():
    p = canary_payload()
    p["max_duration_s"] = 60  # 3 paliers x 30 s = 90 s > 60 s
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(p)


def test_compensation_step_rejects_bad_playbook():
    with pytest.raises(pydantic.ValidationError):
        CompensationStep(playbook_id="rm -rf")


# --- JSON : clés dupliquées refusées (ambiguïté entre parseurs) ---
def test_duplicate_json_keys_rejected():
    raw = json.dumps(rollback_payload())[:-1] + ', "max_duration_s": 1}'
    with pytest.raises(ValueError, match="dupliqu"):
        parse_approved_action(raw)


def test_duplicate_nested_json_keys_rejected():
    raw = json.dumps(rollback_payload()).replace(
        '"env": "staging"', '"env": "staging", "env": "production"', 1
    )
    with pytest.raises(ValueError, match="dupliqu"):
        parse_approved_action(raw)


# --- Messages d'erreur : pas de recopie de l'entrée ---
def test_validation_error_does_not_echo_input():
    with pytest.raises(pydantic.ValidationError) as exc:
        parse_approved_action(mutated(rollback_payload(), approval_ref="SECRET token"))
    assert "SECRET" not in str(exc.value)


# --- payload_hash : revalidation et stabilité ---
def test_payload_hash_rejects_unvalidated_model_construct():
    forged = RollbackDeploymentAction.model_construct(**{**rollback_payload(), "max_duration_s": 10**9})
    with pytest.raises(pydantic.ValidationError):
        payload_hash(forged)


def test_payload_hash_ignores_explicit_defaults():
    explicit = mutated(
        rollback_payload(), params={}, compensation_pre_authorized=False, compensation_steps=[]
    )
    assert payload_hash(parse_approved_action(explicit)) == payload_hash(
        parse_approved_action(rollback_payload())
    )


def test_payload_hash_offset_equals_z():
    a = parse_approved_action(rollback_payload())
    b = parse_approved_action(
        mutated(rollback_payload(), approval_expires_at="2026-10-16T18:00:00+00:00")
    )
    assert payload_hash(a) == payload_hash(b)


# --- ActionResult : cohérence statut / verdict / audit ---
def test_action_result_verdict_recovered_requires_status_recovered():
    with pytest.raises(pydantic.ValidationError):
        ActionResult(**result_payload(status="FAILED", verdict="RECOVERED"))


def test_action_result_refusal_forbids_verdict():
    with pytest.raises(pydantic.ValidationError):
        ActionResult(**result_payload(status="DENIED", reason_code="DENIED", verdict="FAILED"))


def test_action_result_delivered_requires_audit_ref():
    with pytest.raises(pydantic.ValidationError):
        ActionResult(**result_payload(audit_status="DELIVERED"))


@pytest.mark.parametrize("status", ["PENDING", "INCOMPLETE"])
def test_action_result_undelivered_forbids_audit_ref(status):
    with pytest.raises(pydantic.ValidationError):
        ActionResult(**result_payload(audit_status=status, audit_ref="AUD-1"))


def test_action_result_delivered_with_ref_accepted():
    r = ActionResult(**result_payload(audit_status="DELIVERED", audit_ref="AUD-1008"))
    assert r.audit_ref == "AUD-1008"


@pytest.mark.parametrize("field", ["idempotency_key", "audit_status"])
def test_action_result_required_fields(field):
    p = result_payload()
    del p[field]
    with pytest.raises(pydantic.ValidationError):
        ActionResult(**p)


def test_action_result_keeps_correlation_id():
    assert ActionResult(**result_payload(correlation_id="corr-1")).correlation_id == "corr-1"


# --- ActionReceipt / ExecutionPermit ---
@pytest.mark.parametrize("status", ["DENIED", "EXPIRED", "STALE_TARGET"])
def test_receipt_refusal_requires_reason_code(status):
    with pytest.raises(pydantic.ValidationError):
        ActionReceipt(**receipt_payload(status=status, reason_code=None))


@pytest.mark.parametrize("field", ["incident_id", "approval_expires_at"])
def test_permit_required_fields(field):
    p = permit_payload()
    del p[field]
    with pytest.raises(pydantic.ValidationError):
        ExecutionPermit(**p)


# --- MetricsSample vit dans les contrats (port MetricsSource) ---
def test_metrics_sample_is_a_contract():
    m = MetricsSample(samples=1, requests=10, error_rate=0.0, p95_ms=100.0)
    assert m.requests == 10
    with pytest.raises(pydantic.ValidationError):
        MetricsSample(samples=1, requests=10, error_rate=0.0, p95_ms=float("inf"))


def test_transitions_table_is_immutable():
    with pytest.raises(TypeError):
        ALLOWED_TRANSITIONS[OS.READY] = frozenset()  # type: ignore[index]


# --- Contre-revue (code-reviewer M1, M3, M4) ---
@pytest.mark.parametrize("bad", ["1760000000", "-1", "+1760000000", "0", "1760000000.5", "2026-10-16"])
def test_datetime_requires_full_iso_string(bad):
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(mutated(rollback_payload(), approval_expires_at=bad))


def test_datetime_object_accepted_when_aware_rejected_when_naive():
    aware = datetime(2026, 10, 16, 18, 0, tzinfo=UTC)
    assert parse_approved_action(mutated(rollback_payload(), approval_expires_at=aware)).approval_expires_at == aware
    with pytest.raises(pydantic.ValidationError):
        parse_approved_action(mutated(rollback_payload(), approval_expires_at=aware.replace(tzinfo=None)))


@pytest.mark.parametrize(
    "raw", ["[" * 100_000, '{"a":' * 5_000 + "1" + "}" * 5_000], ids=["deep_array", "deep_object"]
)
def test_deeply_nested_json_is_value_error(raw):
    with pytest.raises(ValueError):
        parse_approved_action(raw)


def test_oversized_json_rejected():
    with pytest.raises(ValueError, match="taille"):
        parse_approved_action(" " * 1_000_001 + "{}")


@pytest.mark.parametrize("dst", [OS.EXPIRED, OS.DENIED, OS.STALE_TARGET, OS.CANCELLED])
def test_ready_can_fail_closed_before_running(dst):
    """Revérification juste avant RUNNING (I3, B08) : READY peut encore refuser."""
    assert is_allowed_transition(OS.READY, dst)


def test_receipt_params_redacted_defaults_to_empty():
    assert ActionReceipt(**receipt_payload()).params_redacted == {}


def test_receipt_params_redacted_accepts_masked_values():
    r = ActionReceipt(**receipt_payload(params_redacted={"api_token": "***"}))
    assert r.params_redacted == {"api_token": "***"}
