"""Tests unitaires pour l'Agent central BO07 Optimizer."""
import pytest
from agent import OptimizerAgent
from schemas import JobFeatures, JobType


def test_optimizer_agent_initialization():
    agent = OptimizerAgent()
    assert agent.memory is not None
    assert agent.llm is not None
    assert agent.rag is not None


def test_agent_run_pipeline():
    agent = OptimizerAgent()
    res = agent.analyze_full_pipeline(
        repo="org/sample-repo",
        workflow=".github/workflows/ci.yml",
        dockerfile="Dockerfile.original",
        modified_files=["modules/docker_optimizer/proposal.py"],
    )
    assert res["target_repo"] == "org/sample-repo"
    assert res["proposals_count"] >= 3
    assert len(res["execution_trace"]) >= 4
