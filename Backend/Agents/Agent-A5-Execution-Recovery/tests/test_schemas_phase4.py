"""Contrats de la Phase 4 (S03 canary progressif) — phase RED.

Couvre ``TargetState`` (état canary), ``CanaryDecision``, ``CanaryStepResult``,
``CanaryOutcome`` et les deux nouveaux écarts de ``HealthDeviation``. Soutien des
évaluations EV-022..EV-025 : le résultat d'un canary est un objet typé et cohérent
(PROMOTED exige des étapes saines jusqu'à 100 %).
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from a5.fixtures import load_fixture
from a5.schemas import (
    ALLOWED_TRANSITIONS,
    CanaryDecision,
    CanaryOutcome,
    CanaryStepResult,
    HealthDeviation,
    MetricsSample,
    OperationStatus,
    TargetState,
)

LIVE = load_fixture("AUTH_VALID").live_state
DIGEST = "sha256:" + "a" * 64
OS = OperationStatus
HD = HealthDeviation


def state(**over) -> TargetState:
    return TargetState.model_validate({**LIVE.model_dump(), **over})


def canary_fields(percent=20, digest=DIGEST, revision="rev19") -> dict:
    return {"canary_percent": percent, "canary_digest": digest, "canary_revision": revision}


def sample() -> MetricsSample:
    return MetricsSample(samples=60, requests=600, error_rate=0.004, p95_ms=320.0)


def step(percent=5, *, healthy=True, deviations=(), monitor_sec=60, with_sample=True) -> CanaryStepResult:
    return CanaryStepResult(
        percent=percent,
        monitor_sec=monitor_sec,
        sample=sample() if with_sample else None,
        healthy=healthy,
        deviations=deviations,
    )


# --------------------------------------------------------------------------
# TargetState : état canary (tout ou rien)
# --------------------------------------------------------------------------
def test_target_state_has_no_canary_by_default():
    assert (LIVE.canary_percent, LIVE.canary_digest, LIVE.canary_revision) == (None, None, None)


def test_target_state_accepts_the_three_canary_fields_together():
    s = state(**canary_fields())
    assert (s.canary_percent, s.canary_digest, s.canary_revision) == (20, DIGEST, "rev19")


@pytest.mark.parametrize(
    "present",
    [("canary_percent",), ("canary_digest",), ("canary_revision",), ("canary_percent", "canary_digest")],
    ids=["percent", "digest", "revision", "percent+digest"],
)
def test_target_state_rejects_a_partial_canary(present):
    full = canary_fields()
    with pytest.raises(ValidationError):
        state(**{k: full[k] for k in present})


@pytest.mark.parametrize("percent", [1, 50, 99], ids=["min", "mid", "max"])
def test_canary_percent_accepts_1_to_99(percent):
    assert state(**canary_fields(percent=percent)).canary_percent == percent


@pytest.mark.parametrize("percent", [0, 100, -1, 101], ids=["zero", "hundred", "negative", "over"])
def test_canary_percent_rejects_out_of_range(percent):
    with pytest.raises(ValidationError):
        state(**canary_fields(percent=percent))


@pytest.mark.parametrize("percent", [True, 5.0, "5"], ids=["bool", "float", "str"])
def test_canary_percent_is_strict(percent):
    with pytest.raises(ValidationError):
        state(**canary_fields(percent=percent))


@pytest.mark.parametrize("digest", ["sha256:xyz", "latest", "SHA256:" + "a" * 64], ids=["short", "tag", "upper"])
def test_canary_digest_must_be_a_sha256_ref(digest):
    with pytest.raises(ValidationError):
        state(**canary_fields(digest=digest))


@pytest.mark.parametrize("revision", ["--rm", "../x", ""], ids=["option", "path", "empty"])
def test_canary_revision_must_be_an_identifier(revision):
    with pytest.raises(ValidationError):
        state(**canary_fields(revision=revision))


def test_target_state_without_canary_keeps_its_previous_dump_valid():
    """Additif : un état de la Phase 3 (sans champs canary) reste valide."""
    assert TargetState.model_validate(LIVE.model_dump(exclude={"canary_percent", "canary_digest", "canary_revision"}))


# --------------------------------------------------------------------------
# CanaryDecision
# --------------------------------------------------------------------------
def test_canary_decision_values():
    assert {d.value for d in CanaryDecision} == {"PROMOTED", "ABORTED", "PAUSED"}


# --------------------------------------------------------------------------
# CanaryStepResult
# --------------------------------------------------------------------------
def test_step_result_minimal_and_defaults():
    r = CanaryStepResult(percent=5, monitor_sec=60, sample=None, healthy=False)
    assert r.deviations == ()
    assert r.sample is None


def test_step_result_keeps_the_sample_and_deviations():
    r = step(20, healthy=False, deviations=(HD.ERROR_RATE, HD.P95))
    assert r.sample == sample()
    assert r.deviations == (HD.ERROR_RATE, HD.P95)


@pytest.mark.parametrize("percent", [0, 101, -5], ids=["zero", "over", "negative"])
def test_step_result_percent_range(percent):
    with pytest.raises(ValidationError):
        step(percent)


@pytest.mark.parametrize("monitor", [0, -1], ids=["zero", "negative"])
def test_step_result_monitor_sec_is_positive(monitor):
    with pytest.raises(ValidationError):
        step(monitor_sec=monitor)


def test_step_result_healthy_is_strict():
    with pytest.raises(ValidationError):
        CanaryStepResult(percent=5, monitor_sec=60, sample=None, healthy=1)


def test_step_result_is_frozen_and_rejects_unknown_fields():
    r = step()
    with pytest.raises(ValidationError):
        r.percent = 6  # type: ignore[misc]
    with pytest.raises(ValidationError):
        CanaryStepResult(percent=5, monitor_sec=60, sample=None, healthy=True, extra=1)  # type: ignore[call-arg]


def test_step_result_accepts_the_new_deviations():
    assert step(healthy=False, deviations=(HD.DEADLINE, HD.LOCK_LOST), with_sample=False).deviations == (
        HD.DEADLINE,
        HD.LOCK_LOST,
    )


# --------------------------------------------------------------------------
# CanaryOutcome
# --------------------------------------------------------------------------
def promoted_steps():
    return (step(5), step(20), step(100, monitor_sec=120))


def test_promoted_outcome_requires_all_steps_healthy_up_to_100():
    out = CanaryOutcome(decision=CanaryDecision.PROMOTED, steps=promoted_steps(), applied_steps=3, last_percent=100)
    assert out.decision is CanaryDecision.PROMOTED
    assert out.evidence_ids == ()


def test_promoted_outcome_rejects_an_unhealthy_step():
    steps = (step(5), step(20, healthy=False, deviations=(HD.P95,)), step(100))
    with pytest.raises(ValidationError):
        CanaryOutcome(decision=CanaryDecision.PROMOTED, steps=steps, applied_steps=3, last_percent=100)


@pytest.mark.parametrize("last", [0, 20, 99], ids=["zero", "mid", "ninety-nine"])
def test_promoted_outcome_requires_last_percent_100(last):
    with pytest.raises(ValidationError):
        CanaryOutcome(decision=CanaryDecision.PROMOTED, steps=promoted_steps(), applied_steps=3, last_percent=last)


@pytest.mark.parametrize("decision", [CanaryDecision.ABORTED, CanaryDecision.PAUSED], ids=["aborted", "paused"])
def test_non_promoted_outcome_may_end_on_an_unhealthy_step(decision):
    steps = (step(5), step(20, healthy=False, deviations=(HD.ERROR_RATE,)))
    out = CanaryOutcome(decision=decision, steps=steps, applied_steps=2, last_percent=20)
    assert (out.applied_steps, out.last_percent) == (2, 20)


def test_outcome_may_have_no_step_and_no_mutation():
    out = CanaryOutcome(decision=CanaryDecision.PAUSED, steps=(), applied_steps=0, last_percent=0)
    assert out.steps == ()


def test_outcome_accepts_at_most_ten_steps():
    ok = tuple(step(p) for p in range(1, 11))
    assert len(CanaryOutcome(decision=CanaryDecision.ABORTED, steps=ok, applied_steps=10, last_percent=10).steps) == 10
    with pytest.raises(ValidationError):
        CanaryOutcome(decision=CanaryDecision.ABORTED, steps=(*ok, step(11)), applied_steps=10, last_percent=11)


@pytest.mark.parametrize(("applied", "last"), [(-1, 0), (0, -1), (0, 101)], ids=["applied<0", "last<0", "last>100"])
def test_outcome_numeric_bounds(applied, last):
    with pytest.raises(ValidationError):
        CanaryOutcome(decision=CanaryDecision.PAUSED, steps=(), applied_steps=applied, last_percent=last)


def test_outcome_carries_evidence_ids():
    out = CanaryOutcome(
        decision=CanaryDecision.PAUSED, steps=(), applied_steps=0, last_percent=0, evidence_ids=("CANARY-PAUSED",)
    )
    assert out.evidence_ids == ("CANARY-PAUSED",)


def test_outcome_rejects_a_bad_evidence_identifier():
    with pytest.raises(ValidationError):
        CanaryOutcome(
            decision=CanaryDecision.PAUSED, steps=(), applied_steps=0, last_percent=0, evidence_ids=("--x",)
        )


# --------------------------------------------------------------------------
# HealthDeviation et machine à états
# --------------------------------------------------------------------------
def test_health_deviation_gains_deadline_and_lock_lost():
    assert (HD.DEADLINE.value, HD.LOCK_LOST.value) == ("DEADLINE", "LOCK_LOST")


@pytest.mark.parametrize("name", ["NO_SLO", "BUDGET_EXCEEDED", "LOW_SAMPLES", "ERROR_RATE", "P95", "METRICS_ERROR"])
def test_existing_deviation_values_are_unchanged(name):
    assert HealthDeviation[name].value == name


def test_state_machine_is_unchanged_for_the_compensation_path():
    """``ALLOWED_TRANSITIONS`` est inchangée : FAILED -> COMPENSATING -> ESCALATED / HUMAN_REVIEW (D-025)."""
    assert ALLOWED_TRANSITIONS[OS.FAILED] == {OS.COMPENSATING, OS.ESCALATED}
    assert ALLOWED_TRANSITIONS[OS.COMPENSATING] == {OS.ESCALATED, OS.HUMAN_REVIEW}
    assert ALLOWED_TRANSITIONS[OS.RUNNING] == {OS.VERIFYING, OS.FAILED, OS.UNKNOWN, OS.CANCELLED}
    assert ALLOWED_TRANSITIONS[OS.VERIFYING] == {OS.RECOVERED, OS.FAILED, OS.HUMAN_REVIEW}
