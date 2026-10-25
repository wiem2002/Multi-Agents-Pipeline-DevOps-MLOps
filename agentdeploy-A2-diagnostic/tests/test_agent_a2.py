"""Tests v5 de l'agent A2 : outils, cerveaux, garde-fous, RAG, liaison avec A6, fine-tuning."""
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["A6_URL"] = ""                                         # tests hors réseau (ignore le .env)
os.environ.setdefault("AGENTDEPLOY_MEMORY_DIR", __import__("tempfile").mkdtemp(prefix="agentdeploy_mem_"))

from agentkit.ledger import EvidenceLedger                      # noqa: E402
from agentkit.tools import ToolContext                          # noqa: E402
from agents.a2_diagnostic import agent as a2                    # noqa: E402
from agents.a2_diagnostic import tools as t2                    # noqa: E402
from platform_agents import Platform                            # noqa: E402


@pytest.fixture(scope="module")
def platform():
    p = Platform()
    from run_agents import demo_incidents
    demo_incidents(p)
    return p


def test_ledger_grounding():
    led = EvidenceLedger()
    led.register("t", {}, {"ids": ["LOG-122", "DEP-311"], "v": 0.31, "p95": 303.0, "r": 0.706})
    assert led.grounding_errors("Conflit suspecté (DEP-311, LOG-122) : 31 % d'erreurs, 303 ms, risque 71 %, non confirmé.") == []
    errs = led.grounding_errors("Cause confirmée (LOG-999), 47 % perdus.")
    assert any("LOG-999" in e for e in errs) and any("47" in e for e in errs) and any("certitude" in e for e in errs)


@pytest.mark.parametrize("iid,status", [("INC-042", "DIAGNOSIS_PROPOSED"), ("INC-087", "DIAGNOSIS_PROPOSED"),
                                        ("INC-085", "INSUFFICIENT_EVIDENCE"), ("INC-086", "DIAGNOSIS_PROPOSED")])
def test_a2_expert_statuses(platform, iid, status):
    r = platform.diagnose(iid, "expert", verbose=False, save_trace=False)
    assert r.accepted and r.final["status"] == status


def test_a2_inc042_is_dependency_with_memory_and_rag(platform):
    r = platform.diagnose("INC-042", "expert", verbose=False, save_trace=False)
    args = json.loads([c for m in r.messages for c in m.get("tool_calls", []) or []
                       if c["function"]["name"] == "submit_diagnosis"][-1]["function"]["arguments"])
    assert args["root_cause_type"] == "DEPENDENCY_CONFLICT"
    assert "CI-087" in args["similar_incidents"] and "RB-DEP-02" in args["runbooks"]


def test_a2_data_issue_without_a6_still_concludes(platform):
    r = platform.diagnose("INC-101", "expert", verbose=False, save_trace=False)
    assert "ask_reliability_agent" in r.tools_used() and r.final["status"] == "DIAGNOSIS_PROPOSED"
    assert r.ledger.last("ask_reliability_agent")["status"] == "A6_UNAVAILABLE"


def test_a2_remote_a6_link_over_http(platform, monkeypatch):
    """Faux serveur A6 local : A2 l'interroge en HTTP comme il le ferait avec l'ordinateur de A6."""
    from agentkit.remote import serve
    calls = []
    srv = serve({"/request": lambda b: calls.append(b) or {"status": "DRIFT_SUSPECTED", "signal_id": "A6-S02:prediction-api",
                                                           "headline": "churn-xgb : DRIFT_SUSPECTED (stub de test)"},
                 "/incidents": lambda b: calls.append(b) or {"status": "RECORDED"}}, port=8611, background=True)
    try:
        monkeypatch.setenv("A6_URL", "http://127.0.0.1:8611")
        p = Platform()
        r = p.diagnose("INC-101", "expert", verbose=False, save_trace=False)
        assert r.ledger.last("ask_reliability_agent")["status"] == "DRIFT_SUSPECTED"
        assert any(c.get("intent") == "drift" for c in calls) and any(c.get("id") == "INC-101" for c in calls)
    finally:
        srv.shutdown()


def test_a2_config_error_found_by_scout(platform):
    r = platform.diagnose("INC-102", "expert", verbose=False, save_trace=False)
    assert "scout_unknown_cause" in r.tools_used()       # B03 : le catalogue v3 est aveugle à CONFIG_ERROR
    assert r.final["status"] == "DIAGNOSIS_PROPOSED" and "CONFIG_ERROR" in r.final["report_md"]


def test_a2_validator_rejects_hallucinations_and_actions(platform):
    r = platform.diagnose("INC-042", "expert", verbose=False, save_trace=False)
    ctx = ToolContext(agent_id="A2", ledger=r.ledger, services=a2.services(), state={})
    t2.rank_hypotheses.fn(t2.RankArgs(incident_id="INC-042", hypotheses=[t2.HypIn(
        type="DEPENDENCY_CONFLICT", statement="Conflit de version (suspecté)", evidence_ids=["DEP-311", "LOG-122"])]), ctx)
    good = dict(incident_id="INC-042", status="DIAGNOSIS_PROPOSED", root_cause_type="DEPENDENCY_CONFLICT",
                summary="prediction-api : conflit de version scikit-learn suspecté (DEP-311, LOG-122), à vérifier.",
                hypotheses=[{"type": "DEPENDENCY_CONFLICT", "statement": "Conflit de version (suspecté)",
                             "evidence_ids": ["DEP-311", "LOG-122"], "next_checks": ["comparer pip freeze avec MLflow"]}])
    assert t2.validate_submission(t2.SubmitArgs(**good), ctx) == []
    bad = good | {"hypotheses": [good["hypotheses"][0] | {"evidence_ids": ["LOG-999"]}]}
    assert any("inexistantes" in e for e in t2.validate_submission(t2.SubmitArgs(**bad), ctx))
    act = good | {"hypotheses": [good["hypotheses"][0] | {"next_checks": ["redémarrer les pods"]}]}
    assert any("LECTURE SEULE" in e for e in t2.validate_submission(t2.SubmitArgs(**act), ctx))
    sure = good | {"summary": "La cause est confirmée : conflit sklearn (DEP-311), 47 % de pertes."}
    errs = t2.validate_submission(t2.SubmitArgs(**sure), ctx)
    assert any("certitude" in e for e in errs) and any("47" in e for e in errs)


def test_a2_cannot_be_more_confident_than_score(platform):
    r = platform.diagnose("INC-087", "expert", verbose=False, save_trace=False)
    ctx = ToolContext(agent_id="A2", ledger=r.ledger, services=a2.services(),
                      state={"ranking": {"incident_id": "INC-087", "verdict": "TOO_CLOSE",
                                         "ranked": [{"type": "RESOURCE_EXHAUSTION"}]}})
    args = t2.SubmitArgs(incident_id="INC-087", status="DIAGNOSIS_PROPOSED", root_cause_type="RESOURCE_EXHAUSTION",
                         summary="fraud-api : saturation mémoire suspectée (LOG-301).",
                         hypotheses=[{"type": "RESOURCE_EXHAUSTION", "statement": "Saturation (suspecté)",
                                      "evidence_ids": ["LOG-301"]}])
    assert any("TOO_CLOSE" in e for e in t2.validate_submission(args, ctx))


@pytest.fixture(scope="module")
def mock_llm():
    from tests.mock_llm_server import start
    srv = start(8796)
    yield "http://127.0.0.1:8796/v1"
    srv.shutdown()


def _use_mock(monkeypatch, url, model):
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("LLM_BASE_URL", url)
    monkeypatch.setenv("LLM_MODEL", model)


@pytest.mark.parametrize("mode", ["llm", "llm-json"])
def test_llm_brain_self_corrects_after_validator(platform, mock_llm, monkeypatch, mode):
    _use_mock(monkeypatch, mock_llm, "mock-hallucinate")
    r = platform.diagnose("INC-042", mode, verbose=False, save_trace=False)
    assert r.accepted and r.repairs == 1 and not r.handoffs            # refus puis correction


def test_llm_down_hands_off_to_expert(platform, mock_llm, monkeypatch):
    _use_mock(monkeypatch, mock_llm, "mock-down")
    r = platform.diagnose("INC-042", "llm", verbose=False, save_trace=False)
    assert r.accepted and r.handoffs and "repli" in r.brain


def test_llm_lazy_is_nudged(platform, mock_llm, monkeypatch):
    _use_mock(monkeypatch, mock_llm, "mock-lazy")
    r = platform.diagnose("INC-042", "llm", verbose=False, save_trace=False)
    assert r.accepted and any(e["kind"] == "nudge" for e in r.trace.events)


def test_rag_hybrid_retrieval_quality():
    from agentkit.rag import eval_retrieval
    res = eval_retrieval()
    assert res["hybrid"]["recall@3"] >= 0.9 and res["hybrid"]["mrr"] >= 0.85


def test_finetune_dataset_format():
    rec = json.loads((ROOT / "finetune" / "data" / "train.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert rec["messages"][0]["role"] == "system" and rec["tools"] and rec["meta"]["agent"] == "A2"
    names = {t["function"]["name"] for t in rec["tools"]}
    calls = [c["function"]["name"] for m in rec["messages"] for c in m.get("tool_calls", []) or []]
    assert calls and set(calls) <= names and calls[-1] == "submit_diagnosis"
