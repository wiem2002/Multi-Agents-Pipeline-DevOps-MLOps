"""Un test de bout en bout par idée A2 : entrée → outils réellement appelés → observation → validation → sortie."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("AGENTDEPLOY_FAST", "1")
os.environ.setdefault("AGENTDEPLOY_MEMORY_DIR", __import__("tempfile").mkdtemp(prefix="agentdeploy_mem_"))

import pytest  # noqa: E402

from agentkit import memory as ltm  # noqa: E402
from agents.a2_diagnostic import agent as a2  # noqa: E402
from agents.a2_diagnostic.scenarios import generate  # noqa: E402
from platform_agents import Platform  # noqa: E402
from run_agents import demo_incidents  # noqa: E402


@pytest.fixture(scope="module")
def platform():
    p = Platform()
    demo_incidents(p)
    return p


def _obs(r, tool):
    return [e["result"] for e in r.trace.events if e["kind"] == "observation" and e["name"] == tool]


def test_s01_rca_inc042(platform):
    r = platform.diagnose("INC-042", "expert", verbose=False, save_trace=False)
    assert {"scan_logs", "classify_error", "rank_hypotheses"} <= set(r.tools_used())
    assert r.final["status"] == "DIAGNOSIS_PROPOSED" and "DEPENDENCY_CONFLICT" in r.final["report_md"]


def test_s02_memory_rag_inc042(platform):
    r = platform.diagnose("INC-042", "expert", verbose=False, save_trace=False)
    mem = _obs(r, "search_incident_memory")[0]
    assert any(i["incident_id"] == "CI-087" for i in mem["incidents"])
    assert "RB-DEP-02" in r.final["report_md"]


def test_s03_incident_context_is_coherent_and_lists_gaps(platform):
    r = platform.diagnose("INC-087", "expert", verbose=False, save_trace=False)
    ctx = _obs(r, "build_incident_context")[0]
    assert ctx["coherence"]["ok"] and ctx["context_id"] == "CTX-INC-087"
    assert any("familles différentes" in c for c in ctx["contradictions"])
    r = platform.diagnose("INC-085", "expert", verbose=False, save_trace=False)       # aucune preuve
    ctx = _obs(r, "build_incident_context")[0]
    assert len(ctx["missing_data"]) >= 3 and r.final["status"] == "INSUFFICIENT_EVIDENCE"


def test_b01_causal_graph_is_a_valid_dag(platform):
    r = platform.diagnose("INC-042", "expert", verbose=False, save_trace=False)
    g = _obs(r, "build_causal_graph")[0]
    assert all(g["validator"].values())
    assert g["chains"][0]["type"] == "DEPENDENCY_CONFLICT" and g["chains"][0]["has_cause_node"]
    assert not any(e["status"] == "PROUVÉ" for e in g["edges"])        # jamais de causalité « démontrée »
    assert any(a["title"].startswith("Idée B01") for a in r.trace.artifacts)


def test_b02_next_best_evidence_resolves_inc087(platform):
    r = platform.diagnose("INC-087", "expert", verbose=False, save_trace=False)
    tools = r.tools_used()
    assert "recommend_next_evidence" in tools and tools.count("collect_evidence") >= 2
    assert tools.count("rank_hypotheses") == 2
    ranks = _obs(r, "rank_hypotheses")
    assert ranks[0]["verdict"] == "TOO_CLOSE" and ranks[-1]["verdict"] == "CLEAR_LEADER"
    assert r.final["status"] == "DIAGNOSIS_PROPOSED"


def test_b02_keeps_true_ambiguity_for_humans(platform):
    sc = generate(50_005, "AMBIGUOUS", incident_id="INC-950")
    a2.services()["store"].add(sc)
    r = platform.diagnose("INC-950", "expert", verbose=False, save_trace=False)
    assert "collect_evidence" in r.tools_used() and r.final["status"] == "HUMAN_REVIEW"


def test_b03_scout_finds_config_error(platform):
    r = platform.diagnose("INC-102", "expert", verbose=False, save_trace=False)
    sc = _obs(r, "scout_unknown_cause")[0]
    assert sc["status"] == "NOVEL_FAMILY_CANDIDATE" and sc["candidate_family"] == "CONFIG_ERROR"
    assert any("RB-CFG-01" in b for b in sc["basis"]) and sc["classifier_disagreement"]


def test_memory_pending_then_human_validation(platform):
    platform.diagnose("INC-042", "expert", verbose=False, save_trace=False)
    assert any(p["incident_id"] == "INC-042" for p in ltm.pending())
    ltm.validate("INC-042", "image reconstruite avec scikit-learn épinglé", reviewer="test")
    assert any(v["incident_id"] == "INC-042" for v in ltm.validated())
    a2.reset_memory()
    hit = a2.services()["memory"].search("t", "prediction-api sklearn version conflict after deployment", k=5)
    assert "INC-042" in hit.payload.get("source_ids", [])
