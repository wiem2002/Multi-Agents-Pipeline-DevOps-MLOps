"""Tests unitaires pour M5 - Cache & Dependency Optimizer."""
import pytest
from schemas import OptimizationProposal, ProposalType
from modules.cache_optimizer.analyzer import analyze_and_patch, is_valid
from modules.cache_optimizer.proposal import propose


SAMPLE_PYTHON_YAML = """
name: Python CI
on: [push, pull_request]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v4
        with:
          python-version: '3.10'
      - run: pip install -r requirements.txt
      - run: pytest
"""

SAMPLE_NODE_YAML = """
name: Node CI
on:
  pull_request:
jobs:
  build:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-node@v3
        with:
          node-version: 18
      - run: npm install
"""


def test_analyze_python_cache_and_concurrency():
    findings, patched = analyze_and_patch(SAMPLE_PYTHON_YAML, apply=True, timeout_min=30)
    rules = [f.rule for f in findings]
    assert "python_cache_missing" in rules
    assert "concurrency_missing" in rules
    assert "timeout_missing" in rules
    assert is_valid(patched)
    assert "cache: pip" in patched
    assert "concurrency:" in patched
    assert "timeout-minutes: 30" in patched


def test_analyze_node_cache():
    findings, patched = analyze_and_patch(SAMPLE_NODE_YAML, apply=True)
    rules = [f.rule for f in findings]
    assert "node_cache_missing" in rules
    assert is_valid(patched)
    assert "cache: npm" in patched


def test_propose_optimization():
    prop = propose("owner/repo", ".github/workflows/ci.yml", SAMPLE_PYTHON_YAML, timeout_min=20)
    assert prop is not None
    assert isinstance(prop, OptimizationProposal)
    assert prop.proposal_type == ProposalType.PATCH_CACHE
    assert len(prop.payload["applied_fixes"]) > 0
    assert "diff" in prop.payload
    assert prop.confidence >= 0.7
    assert 0.0 <= prop.risk <= 1.0
