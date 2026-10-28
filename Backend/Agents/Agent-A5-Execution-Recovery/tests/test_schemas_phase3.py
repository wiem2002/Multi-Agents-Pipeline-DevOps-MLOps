"""Contrats additifs de la Phase 3 (S04 rollback épinglé, S05 vérification) — phase RED.

Les nouveaux noms sont lus via ``schemas.<Nom>`` **dans** les tests : un nom absent
fait échouer le test concerné, pas la collecte du fichier. Tous les changements
sont additifs : valeurs par défaut, hash de payload existants inchangés.

Correspondance ``notes/evals.md`` : EV-001 (RECOVERED exige des fenêtres saines),
EV-021 (preuves de digest et de replicas dans le rapport et le reçu).
"""

from __future__ import annotations

from typing import Any

import pydantic
import pytest

from a5 import playbooks, schemas, verifier

D1 = "sha256:" + "a" * 64
D2 = "sha256:" + "b" * 64

TARGET = {"env": "staging", "namespace": "mlops", "deployment": "prediction-api", "revision": "rev17"}
STATE = {
    "env": "staging",
    "namespace": "mlops",
    "deployment": "prediction-api",
    "revision": "rev18",
    "uid": "uid-prediction-api-0001",
    "resource_version": "4711",
}
GOOD_SAMPLE = {"samples": 120, "requests": 1200, "error_rate": 0.002, "p95_ms": 310.0}


def state(**over: Any) -> schemas.TargetState:
    return schemas.TargetState(**{**STATE, **over})


def window(index: int = 1, *, healthy: bool = True, **over: Any) -> schemas.WindowCheck:
    return schemas.WindowCheck(**{"index": index, "sample": GOOD_SAMPLE, "healthy": healthy, **over})


def report(**over: Any) -> schemas.RecoveryReport:
    base: dict[str, Any] = {
        "report_id": "RR-ACT-008",
        "action_id": "ACT-008",
        "target": TARGET,
        "verdict": "RECOVERED",
        "criteria": {"max_error_rate": 0.01, "max_p95_ms": 500},
        "observed_revision": "rev17",
        "expected_digest": D1,
        "observed_digest": D1,
        "ready_replicas": 3,
        "desired_replicas": 3,
        "stabilization_s": 30,
        "windows": tuple(window(i) for i in (1, 2, 3)),
        "deviations": (),
        "evidence_ids": ("RR-ACT-008", "READY-OK", "DIGEST-OK"),
        "observed_at": "2026-10-16T17:32:00Z",
    }
    return schemas.RecoveryReport(**{**base, **over})


def receipt(**over: Any) -> schemas.RollbackReceipt:
    base: dict[str, Any] = {
        "receipt_id": "RB-ACT-008-1",
        "action_id": "ACT-008",
        "target": TARGET,
        "before_revision": "rev18",
        "after_revision": "rev17",
        "before_digest": D2,
        "after_digest": D1,
        "expected_digest": D1,
        "ready_replicas": 3,
        "desired_replicas": 3,
        "resource_version_after": "4712",
        "fencing_token": 1,
    }
    return schemas.RollbackReceipt(**{**base, **over})


# --------------------------------------------------------------------------
# TargetState : champs de rollout
# --------------------------------------------------------------------------
def test_target_state_rollout_fields_default_to_unknown():
    s = state()
    assert (s.image_digest, s.ready_replicas, s.desired_replicas) == (None, None, None)
    assert s.revision_digests == {}


def test_target_state_accepts_complete_rollout_data():
    s = state(image_digest=D1, ready_replicas=3, desired_replicas=3, revision_digests={"rev17": D1, "rev18": D2})
    assert s.revision_digests["rev18"] == D2
    assert (s.ready_replicas, s.desired_replicas) == (3, 3)


def test_target_state_accepts_zero_ready_replicas():
    """Frontière : 0 réplica prêt est une valeur valide (le rollout n'a pas abouti)."""
    assert state(ready_replicas=0, desired_replicas=3).ready_replicas == 0


@pytest.mark.parametrize(
    "replicas",
    [{"ready_replicas": 3}, {"desired_replicas": 3}],
    ids=["ready-only", "desired-only"],
)
def test_target_state_replicas_are_both_set_or_both_missing(replicas):
    with pytest.raises(pydantic.ValidationError):
        state(**replicas)


@pytest.mark.parametrize(
    "bad",
    [
        {"ready_replicas": -1, "desired_replicas": 3},
        {"ready_replicas": 0, "desired_replicas": 0},
        {"ready_replicas": 3, "desired_replicas": -2},
    ],
    ids=["ready-negative", "desired-zero", "desired-negative"],
)
def test_target_state_replica_bounds(bad):
    with pytest.raises(pydantic.ValidationError):
        state(**bad)


@pytest.mark.parametrize("value", [True, "3", 3.0], ids=["bool", "str", "float"])
def test_target_state_replicas_are_strict_integers(value):
    with pytest.raises(pydantic.ValidationError):
        state(ready_replicas=value, desired_replicas=3)


@pytest.mark.parametrize(
    "digest",
    ["abc", "sha256:XYZ", "sha256:" + "A" * 64, "sha256:" + "a" * 63, "sha1:" + "a" * 40, ""],
    ids=["no-prefix", "not-hex", "uppercase", "too-short", "other-algo", "empty"],
)
def test_target_state_rejects_malformed_image_digest(digest):
    with pytest.raises(pydantic.ValidationError):
        state(image_digest=digest)


@pytest.mark.parametrize(
    "digests",
    [{"rev17": "nope"}, {"--rev": D1}, {"": D1}, {"rev17": None}],
    ids=["bad-digest", "option-like-key", "empty-key", "null-digest"],
)
def test_target_state_rejects_malformed_revision_digests(digests):
    with pytest.raises(pydantic.ValidationError):
        state(revision_digests=digests)


def test_target_state_revision_digests_boundary_256():
    assert len(state(revision_digests={f"rev{i}": D1 for i in range(256)}).revision_digests) == 256
    with pytest.raises(pydantic.ValidationError):
        state(revision_digests={f"rev{i}": D1 for i in range(257)})


# --------------------------------------------------------------------------
# RollbackDeploymentAction.rollback_digest et hash du payload
# --------------------------------------------------------------------------
def test_rollback_digest_is_required(make_action):
    """D-029 (option a) : plus de défaut ``None``, un rollback sans digest est refusé."""
    with pytest.raises(pydantic.ValidationError):
        make_action(drop=("rollback_digest",))


def test_rollback_digest_cannot_be_null(make_action):
    with pytest.raises(pydantic.ValidationError):
        make_action(rollback_digest=None)


def test_rollback_digest_accepts_a_sha256_ref(make_action):
    assert make_action(rollback_digest=D1).rollback_digest == D1


@pytest.mark.parametrize("bad", ["rev17", "sha256:zz", "sha256:" + "A" * 64, 12], ids=["name", "not-hex", "upper", "int"])
def test_rollback_digest_rejects_malformed_values(make_action, bad):
    with pytest.raises(pydantic.ValidationError):
        make_action(rollback_digest=bad)


def test_same_action_gives_the_same_payload_hash(make_action):
    assert schemas.payload_hash(make_action()) == schemas.payload_hash(make_action())


def test_action_dump_always_carries_the_rollback_digest(make_action, digest_of):
    dumped = make_action().model_dump(mode="json", exclude_defaults=True)
    assert dumped["rollback_digest"] == digest_of("rev17")


def test_pinning_another_digest_changes_the_payload_hash(make_action, digest_of):
    assert digest_of("rev17") != D1
    assert schemas.payload_hash(make_action(rollback_digest=D1)) != schemas.payload_hash(make_action())


def test_other_pinned_digest_gives_another_payload_hash(make_action):
    assert schemas.payload_hash(make_action(rollback_digest=D1)) != schemas.payload_hash(make_action(rollback_digest=D2))


def test_only_rollback_actions_accept_rollback_digest(make_action):
    with pytest.raises(pydantic.ValidationError):
        make_action("CANARY_BAD", rollback_digest=D1)


# --------------------------------------------------------------------------
# RollbackReceipt
# --------------------------------------------------------------------------
def test_rollback_receipt_valid():
    r = receipt()
    assert (r.receipt_id, r.fencing_token, r.after_revision) == ("RB-ACT-008-1", 1, "rev17")


def test_rollback_receipt_optional_fields_accept_none():
    r = receipt(
        before_revision=None, after_revision=None, before_digest=None, after_digest=None,
        expected_digest=None, ready_replicas=None, desired_replicas=None, resource_version_after=None,
    )
    assert r.expected_digest is None


@pytest.mark.parametrize("token", [0, -1, True, "1"], ids=["zero", "negative", "bool", "str"])
def test_rollback_receipt_fencing_token_is_a_positive_integer(token):
    with pytest.raises(pydantic.ValidationError):
        receipt(fencing_token=token)


@pytest.mark.parametrize("missing", ["receipt_id", "action_id", "target", "fencing_token"])
def test_rollback_receipt_requires_identity_fields(missing):
    kwargs = receipt().model_dump()
    kwargs.pop(missing)
    with pytest.raises(pydantic.ValidationError):
        schemas.RollbackReceipt(**kwargs)


def test_rollback_receipt_is_frozen_and_closed():
    r = receipt()
    with pytest.raises(pydantic.ValidationError):
        r.fencing_token = 2
    with pytest.raises(pydantic.ValidationError):
        receipt(extra_field=1)


def test_rollback_receipt_rejects_malformed_digest():
    with pytest.raises(pydantic.ValidationError):
        receipt(after_digest="rev17")


# --------------------------------------------------------------------------
# HealthDeviation, WindowCheck
# --------------------------------------------------------------------------
def test_health_deviation_members():
    assert {d.name for d in schemas.HealthDeviation} == {
        "NO_SLO", "BUDGET_EXCEEDED", "READINESS_UNKNOWN", "NOT_READY", "REVISION_MISMATCH",
        "DIGEST_MISMATCH", "LOW_SAMPLES", "ERROR_RATE", "P95", "INTERMITTENT", "METRICS_ERROR",
        "DEADLINE", "LOCK_LOST",  # Phase 4 (D-031)
    }


def test_health_deviation_values_equal_names():
    assert all(d.value == d.name for d in schemas.HealthDeviation)


def test_window_check_defaults_to_no_deviation():
    w = window()
    assert w.deviations == ()
    assert w.healthy is True


def test_window_check_carries_its_deviations():
    w = window(healthy=False, deviations=("P95",))
    assert w.deviations == (schemas.HealthDeviation.P95,)


@pytest.mark.parametrize("index", [0, -1, True, "1"], ids=["zero", "negative", "bool", "str"])
def test_window_check_index_starts_at_one(index):
    with pytest.raises(pydantic.ValidationError):
        window(index)


@pytest.mark.parametrize("healthy", [1, "true", None], ids=["int", "str", "none"])
def test_window_check_healthy_is_strict_bool(healthy):
    with pytest.raises(pydantic.ValidationError):
        window(healthy=healthy)


def test_window_check_rejects_unknown_deviation():
    with pytest.raises(pydantic.ValidationError):
        window(healthy=False, deviations=("SLOW",))


# --------------------------------------------------------------------------
# RecoveryReport (EV-001 : RECOVERED exige des fenêtres saines, sans écart)
# --------------------------------------------------------------------------
def test_recovered_report_is_valid_with_healthy_windows():
    r = report()
    assert r.verdict is schemas.RecoveryVerdict.RECOVERED
    assert r.deviations == ()
    assert len(r.windows) == 3


def test_recovered_report_rejects_deviations():
    with pytest.raises(pydantic.ValidationError):
        report(deviations=("INTERMITTENT",))


def test_recovered_report_requires_windows():
    with pytest.raises(pydantic.ValidationError):
        report(windows=())


def test_recovered_report_rejects_an_unhealthy_window():
    bad = (window(1), window(2, healthy=False, deviations=("P95",)), window(3))
    with pytest.raises(pydantic.ValidationError):
        report(windows=bad)


@pytest.mark.parametrize(
    ("verdict", "deviations", "windows"),
    [
        ("INCONCLUSIVE", ("NO_SLO",), ()),
        ("FAILED", ("REVISION_MISMATCH",), ()),
        ("PARTIAL", ("P95",), (False,)),
        ("WATCH", ("INTERMITTENT",), (True, False)),
        ("INCONCLUSIVE", ("METRICS_ERROR",), ()),
    ],
    ids=["no-slo", "revision", "partial", "watch", "metrics-error"],
)
def test_non_recovered_report_may_carry_deviations_and_no_window(verdict, deviations, windows):
    built = tuple(window(i, healthy=ok, deviations=() if ok else ("P95",)) for i, ok in enumerate(windows, 1))
    r = report(verdict=verdict, deviations=deviations, windows=built)
    assert r.verdict.value == verdict
    assert [d.value for d in r.deviations] == list(deviations)


def test_report_without_criteria_is_valid_for_an_inconclusive_verdict():
    r = report(verdict="INCONCLUSIVE", criteria=None, deviations=("NO_SLO",), windows=())
    assert r.criteria is None


def test_report_windows_are_bounded_to_ten():
    ten = tuple(window(i) for i in range(1, 11))
    assert len(report(windows=ten).windows) == 10
    with pytest.raises(pydantic.ValidationError):
        report(windows=(*ten, window(11)))


def test_report_stabilization_cannot_be_negative():
    assert report(stabilization_s=0).stabilization_s == 0
    with pytest.raises(pydantic.ValidationError):
        report(stabilization_s=-1)


def test_report_observed_at_must_be_timezone_aware():
    with pytest.raises(pydantic.ValidationError):
        report(observed_at="2026-10-16T17:32:00")


@pytest.mark.parametrize("missing", ["report_id", "action_id", "target", "verdict", "windows", "observed_at"])
def test_report_requires_its_core_fields(missing):
    kwargs = report().model_dump()
    kwargs.pop(missing)
    with pytest.raises(pydantic.ValidationError):
        schemas.RecoveryReport(**kwargs)


def test_report_is_frozen_and_closed():
    r = report()
    with pytest.raises(pydantic.ValidationError):
        r.verdict = "FAILED"
    with pytest.raises(pydantic.ValidationError):
        report(extra_field=1)


def test_report_evidence_ids_reject_option_like_values():
    with pytest.raises(pydantic.ValidationError):
        report(evidence_ids=("--force",))


# --------------------------------------------------------------------------
# Sorties en mémoire : VerificationOutcome.report, PlaybookOutcome.rollback_receipt
# --------------------------------------------------------------------------
def test_verification_outcome_report_defaults_to_none():
    assert verifier.VerificationOutcome(verdict="WATCH").report is None


def test_verification_outcome_carries_a_report():
    r = report()
    out = verifier.VerificationOutcome(verdict="RECOVERED", evidence_ids=("RR-ACT-008",), report=r)
    assert out.report == r


def test_verification_outcome_rejects_a_foreign_report():
    with pytest.raises(pydantic.ValidationError):
        verifier.VerificationOutcome(verdict="RECOVERED", report={"verdict": "RECOVERED"})


def test_playbook_outcome_rollback_receipt_defaults_to_none():
    out = playbooks.PlaybookOutcome(applied=False, reason_code=None, before_revision=None, after_revision=None)
    assert out.rollback_receipt is None


def test_playbook_outcome_carries_a_receipt():
    r = receipt()
    out = playbooks.PlaybookOutcome(
        applied=True, reason_code=None, before_revision="rev18", after_revision="rev17",
        evidence_ids=("MUT-1", "RB-ACT-008-1"), rollback_receipt=r,
    )
    assert out.rollback_receipt == r


def test_action_result_still_has_no_report_field():
    """D-028 §5 : seuls les identifiants des objets en mémoire vont dans ``ActionResult``."""
    assert "report" not in schemas.ActionResult.model_fields
    assert "rollback_receipt" not in schemas.ActionResult.model_fields
