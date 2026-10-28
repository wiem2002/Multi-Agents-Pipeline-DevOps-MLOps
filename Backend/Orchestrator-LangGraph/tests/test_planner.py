"""Nœud A4 provisoire : table déterministe DiagnosisReport → proposition de rollback, sinon aucun plan."""

from __future__ import annotations

import pytest

from orchestrator.planner import NoPlan, Proposal, lead_hypothesis, propose

TARGET = {"env": "staging", "namespace": "mlops", "deployment": "prediction-api"}
LIVE = {
    **TARGET,
    "revision": "rev18",
    "uid": "uid-prediction-api-0001",
    "resource_version": "4711",
    "available_revisions": ["rev16", "rev17", "rev18"],
    "revision_digests": {
        "rev16": "sha256:" + "1" * 64,
        "rev17": "sha256:" + "7" * 64,
        "rev18": "sha256:" + "8" * 64,
    },
}


def _report(htype: str = "CODE_REGRESSION", share: object = 0.8, rank: int = 1) -> dict:
    return {
        "incident_id": "INC-630",
        "service_id": "prediction-api",
        "hypotheses": [
            {"rank": rank + 1, "type": "INFRA_OUTAGE", "support_share": 0.1},
            {"rank": rank, "type": htype, "support_share": share, "statement": "régression du dernier déploiement"},
        ],
    }


def _propose(report: object, live: object = LIVE, **kw):
    args = {"flow_id": "flow-INC-630-ab12", "incident_id": "INC-630", "expected_target": TARGET, **kw}
    return propose(report, live, **args)  # type: ignore[arg-type]


def test_code_regression_proposes_rollback_to_previous_revision() -> None:
    p = _propose(_report())
    assert isinstance(p, Proposal)
    assert p.proposal_id == "PROP-flow-INC-630-ab12"
    assert p.action_type == "ROLLBACK_DEPLOYMENT"
    assert p.playbook_id == "rollback_deployment"
    assert p.expected_current_revision == "rev18"
    assert p.rollback_revision == "rev17"
    assert p.rollback_digest == "sha256:" + "7" * 64
    assert p.target == {**TARGET, "revision": "rev17"}
    assert p.expected_uid == "uid-prediction-api-0001"
    assert p.expected_resource_version == "4711"
    assert p.scope == {"envs": ["staging"], "namespaces": ["mlops"], "max_targets": 1}
    assert p.source == "A4-PROVISIONAL"
    assert p.hypothesis_type == "CODE_REGRESSION"
    assert p.support_share == 0.8
    assert "non calculé" in p.risk
    assert p.slo_targets == {"max_error_rate": 0.01, "max_p95_ms": 500}
    assert isinstance(p.slo_targets["max_p95_ms"], int)


def test_dependency_conflict_also_rollback() -> None:
    assert isinstance(_propose(_report("DEPENDENCY_CONFLICT")), Proposal)


def test_proposal_id_is_per_flow() -> None:
    a = _propose(_report(), flow_id="flow-a")
    b = _propose(_report(), flow_id="flow-b")
    assert a.proposal_id != b.proposal_id  # type: ignore[union-attr]


def test_proposal_survives_roundtrip() -> None:
    p = _propose(_report())
    assert Proposal(**p.model_dump()) == p  # type: ignore[union-attr]


@pytest.mark.parametrize("htype", ["CONFIG_ERROR", "RESOURCE_EXHAUSTION", "DATA_ISSUE", "INFRA_OUTAGE", "OTHER", ""])
def test_other_families_have_no_automatic_plan(htype: str) -> None:
    res = _propose(_report(htype))
    assert isinstance(res, NoPlan)
    assert "escalade humaine" in res.reason


def test_low_support_no_plan() -> None:
    assert isinstance(_propose(_report(share=0.49)), NoPlan)


@pytest.mark.parametrize("share", [None, "0.9", True, float("nan"), 1.5, -0.1])
def test_invalid_support_no_plan(share: object) -> None:
    assert isinstance(_propose(_report(share=share)), NoPlan)


@pytest.mark.parametrize("report", [{}, {"hypotheses": []}, {"hypotheses": "x"}, {"hypotheses": [None]}, []])
def test_malformed_report_no_plan(report: object) -> None:
    assert isinstance(_propose(report), NoPlan)


def test_rank_tie_is_ambiguous() -> None:
    report = {**_report(), "hypotheses": [{"rank": 1, "type": "CODE_REGRESSION", "support_share": 0.6},
                                          {"rank": 1, "type": "CONFIG_ERROR", "support_share": 0.6}]}
    assert lead_hypothesis(report) is None
    assert isinstance(_propose(report), NoPlan)


def test_lead_hypothesis_without_ranks() -> None:
    assert lead_hypothesis({"hypotheses": [{"type": "X"}]}) is None
    assert lead_hypothesis("x") is None


def test_other_incident_no_plan() -> None:
    res = _propose({**_report(), "incident_id": "INC-999"})
    assert isinstance(res, NoPlan)
    assert "autre incident" in res.reason


def test_target_mismatch_no_plan() -> None:
    res = _propose(_report(), {**LIVE, "namespace": "other"})
    assert isinstance(res, NoPlan)


def test_no_previous_revision_no_plan() -> None:
    assert isinstance(_propose(_report(), {**LIVE, "revision": "rev16"}), NoPlan)


def test_current_revision_unknown_no_plan() -> None:
    assert isinstance(_propose(_report(), {**LIVE, "revision": "rev99"}), NoPlan)


def test_missing_digest_no_plan() -> None:
    assert isinstance(_propose(_report(), {**LIVE, "revision_digests": {"rev18": "sha256:" + "8" * 64}}), NoPlan)


def test_service_mismatch_no_plan() -> None:
    res = _propose({**_report(), "service_id": "billing-api"})
    assert isinstance(res, NoPlan)
    assert "service" in res.reason


def test_non_text_revision_no_plan() -> None:
    live = {**LIVE, "revision": 18, "available_revisions": [17, 18], "revision_digests": {17: "sha256:x"}}
    assert isinstance(_propose(_report(), live), NoPlan)


@pytest.mark.parametrize(
    "live",
    [{}, {**LIVE, "uid": None}, {**LIVE, "available_revisions": "rev17"}, None, {"deployment": "prediction-api"}],
)
def test_malformed_live_no_plan(live: object) -> None:
    assert isinstance(_propose(_report(), live), NoPlan)
