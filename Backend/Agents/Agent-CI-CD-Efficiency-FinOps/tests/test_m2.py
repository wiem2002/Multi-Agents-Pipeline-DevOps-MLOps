"""Tests unitaires pour le module M2 (Smart FinOps Advisor)."""
import pytest
from modules.finops_advisor.advisor import WorkflowProfile, recommend, best_candidate, load_cfg
from modules.finops_advisor.pricing import GITHUB_CATALOG
from schemas import ProposalType


def test_finops_catalog():
    assert "linux_2_core" in GITHUB_CATALOG
    assert GITHUB_CATALOG["linux_2_core"].price_per_min == 0.006


def test_finops_recommend_proposal():
    cfg = load_cfg()
    prof = WorkflowProfile(
        repo="test/repo",
        workflow="build.yml",
        job_type="build",
        q10=180.0,
        q50=300.0,
        q90=500.0,
        current_runner="linux_4_core",
        n_prev_runs=25,
    )
    proposal = recommend(prof, cfg)
    assert proposal is not None
    assert proposal.proposal_type == ProposalType.CHANGE_RUNNER
    assert proposal.expected_gain.cost_pct >= 10.0
    assert 0.0 <= proposal.risk <= 1.0
    assert 0.0 <= proposal.confidence <= 1.0
