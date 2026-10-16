"""Tests du port de vérification (``Verifier``) et de la table verdict -> statut — phase RED."""

from __future__ import annotations

import pytest
import pydantic

from a5.fixtures import load_fixture
from a5.schemas import OperationStatus, RecoveryVerdict
from a5.verifier import (
    VERDICT_TO_STATUS,
    NoTelemetryVerifier,
    VerificationOutcome,
)
from conftest import StaticVerifier

OS = OperationStatus
RV = RecoveryVerdict
LIVE = load_fixture("AUTH_VALID").live_state


def test_no_telemetry_verifier_is_always_inconclusive(make_action):
    out = NoTelemetryVerifier().verify(make_action(), LIVE)
    assert out.verdict is RV.INCONCLUSIVE
    assert out.evidence_ids == ("VERIF-PENDING-S05",)


def test_no_telemetry_verifier_never_claims_recovery(make_action):
    after = LIVE.model_copy(update={"revision": "rev17"})
    assert NoTelemetryVerifier().verify(make_action(), after).verdict is not RV.RECOVERED


def test_verdict_table_is_exact():
    assert dict(VERDICT_TO_STATUS) == {
        RV.RECOVERED: OS.RECOVERED,
        RV.INCONCLUSIVE: OS.HUMAN_REVIEW,
        RV.PARTIAL: OS.HUMAN_REVIEW,
        RV.WATCH: OS.HUMAN_REVIEW,
        RV.FAILED: OS.FAILED,
    }


def test_verdict_table_covers_every_verdict():
    assert set(VERDICT_TO_STATUS) == set(RV)


def test_verdict_table_is_read_only():
    with pytest.raises(TypeError):
        VERDICT_TO_STATUS[RV.RECOVERED] = OS.DENIED  # type: ignore[index]


def test_only_recovered_verdict_maps_to_recovered_status():
    assert [v for v, s in VERDICT_TO_STATUS.items() if s is OS.RECOVERED] == [RV.RECOVERED]


def test_outcome_evidence_defaults_to_empty():
    assert VerificationOutcome(verdict=RV.WATCH).evidence_ids == ()


def test_outcome_is_immutable():
    out = VerificationOutcome(verdict=RV.WATCH)
    with pytest.raises(pydantic.ValidationError):
        out.verdict = RV.FAILED


def test_outcome_rejects_unknown_fields():
    with pytest.raises(pydantic.ValidationError):
        VerificationOutcome(verdict=RV.WATCH, extra=1)  # type: ignore[call-arg]


def test_outcome_rejects_unsafe_evidence_id():
    with pytest.raises(pydantic.ValidationError):
        VerificationOutcome(verdict=RV.WATCH, evidence_ids=("--option",))


@pytest.mark.parametrize("verdict", list(RV))
def test_static_test_verifier_returns_requested_verdict(make_action, verdict):
    stub = StaticVerifier(verdict)
    assert stub.verify(make_action(), LIVE).verdict is verdict
    assert len(stub.seen) == 1
