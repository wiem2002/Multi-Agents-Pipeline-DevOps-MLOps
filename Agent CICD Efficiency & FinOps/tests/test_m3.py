"""Tests unitaires pour le module M3 (Smart Test Selection)."""
import pytest
from modules.test_selector.selector import TestImpactAnalyzer, propose_test_selection
from schemas import ProposalType


def test_test_impact_analyzer():
    analyzer = TestImpactAnalyzer()
    all_tests = [
        "tests/test_m1.py",
        "tests/test_m2.py",
        "tests/test_m3.py",
        "tests/test_auth.py",
        "tests/test_billing.py",
    ]
    res = analyzer.select_tests(
        modified_files=["src/auth/service.py"],
        all_tests=all_tests,
        smoke_tests=["tests/test_m1.py"],
    )
    assert "tests/test_auth.py" in res["selected_tests"]
    assert "tests/test_m1.py" in res["selected_tests"]
    assert "tests/test_billing.py" in res["skipped_tests"]
    assert res["reduction_pct"] > 0


def test_propose_test_selection():
    proposal = propose_test_selection(
        modified_files=["modules/docker_optimizer/proposal.py"],
        all_tests=["tests/test_m1.py", "tests/test_m4.py", "tests/test_billing.py"],
        baseline_test_time_s=300.0,
    )
    assert proposal.proposal_type == ProposalType.SELECT_TESTS
    assert proposal.expected_gain.time_pct > 0
    assert proposal.confidence >= 0.80
    assert proposal.is_auto_executable() is True
