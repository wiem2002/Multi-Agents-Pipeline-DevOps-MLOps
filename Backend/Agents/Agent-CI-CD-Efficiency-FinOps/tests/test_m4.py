"""Tests unitaires pour M4 - Docker Build Optimizer."""
import pytest
from schemas import OptimizationProposal, ProposalType
from modules.docker_optimizer.analyzer import analyze_and_patch, is_valid, parse
from modules.docker_optimizer.proposal import propose


SAMPLE_DOCKERFILE = """FROM python:3.11
WORKDIR /app
COPY . /app
RUN apt-get update && apt-get install -y curl
RUN pip install -r requirements.txt
CMD ["python", "main.py"]
"""


def test_parse_dockerfile():
    insts = parse(SAMPLE_DOCKERFILE)
    kws = [i.kw for i in insts if i.kw]
    assert "FROM" in kws
    assert "WORKDIR" in kws
    assert "COPY" in kws
    assert "RUN" in kws
    assert "CMD" in kws


def test_analyze_and_patch_docker():
    findings, patched = analyze_and_patch(SAMPLE_DOCKERFILE, apply=True)
    rules = [f.rule for f in findings]
    assert "base_not_slim" in rules
    assert "copy_before_deps" in rules
    assert "apt_recommends" in rules
    assert "apt_no_cleanup" in rules
    assert "pip_cache_dir" in rules

    assert is_valid(SAMPLE_DOCKERFILE, patched)
    assert "python:3.11-slim" in patched
    assert "--no-install-recommends" in patched
    assert "rm -rf /var/lib/apt/lists/*" in patched
    assert "--no-cache-dir" in patched
    # Vérifier que COPY requirements.txt est inséré avant pip install
    assert patched.find("COPY requirements.txt") < patched.find("pip install")
    # Et que COPY . /app est après pip install
    assert patched.find("pip install") < patched.find("COPY . /app")


def test_propose_docker_optimization():
    prop = propose("owner/repo", "Dockerfile", SAMPLE_DOCKERFILE)
    assert prop is not None
    assert isinstance(prop, OptimizationProposal)
    assert prop.proposal_type == ProposalType.PATCH_DOCKERFILE
    assert len(prop.payload["applied_fixes"]) >= 4
    assert "diff" in prop.payload
    assert prop.confidence >= 0.8
    assert 0.0 <= prop.risk <= 1.0
