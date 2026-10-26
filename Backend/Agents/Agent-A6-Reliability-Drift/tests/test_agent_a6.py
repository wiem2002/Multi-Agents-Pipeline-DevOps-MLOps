"""Tests v4 de l'agent A6 : outils, politiques, garde-fous, RAG, serveur réseau, fine-tuning."""
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("AGENTDEPLOY_FAST", "1")
os.environ.setdefault("AGENTDEPLOY_MEMORY_DIR", __import__("tempfile").mkdtemp(prefix="agentdeploy_mem_"))

from agentkit.ledger import EvidenceLedger                      # noqa: E402
from agents.a6_sentinel import policy                           # noqa: E402
from agents.a6_sentinel.world import World                      # noqa: E402
from platform_agents import Platform                            # noqa: E402

DEPLOY_Q = "Peut-on déployer churn-xgb v15 sur prediction-api cet après-midi ?"


@pytest.fixture(scope="module")
def platform():
    return Platform(World(fast=True))


def test_ledger_grounding():
    led = EvidenceLedger()
    led.register("t", {}, {"ids": ["A6-S03", "RB-SLO-01"], "p95": 303.0, "r": 0.706})
    assert led.grounding_errors("Risque 71 %, p95 prévue 303 ms (RB-SLO-01), non garanti par le modèle.") == []
    errs = led.grounding_errors("Panne certaine dans 2 h, voir RB-NET-99, 47 % perdus.")
    assert any("RB-NET-99" in e for e in errs) and any("47" in e for e in errs)


def test_a6_deploy_gate_hold(platform):
    r = platform.assess(DEPLOY_Q, "expert", verbose=False, save_trace=False)
    assert r.accepted and r.final["deploy_recommendation"] == "HOLD" and r.final["risk_level"] == "CRITICAL"


def test_a6_failure_impact(platform):
    r = platform.assess("Le feature-store est en panne : quels services sont menacés ?", "expert", verbose=False, save_trace=False)
    assert r.accepted and "simulate_cascade" in r.tools_used() and r.final["risk_level"] in ("HIGH", "CRITICAL")


def test_a6_product_audience(platform):
    r = platform.assess("Je suis la PM : est-ce que fraud-api va bien ?", "expert", verbose=False, save_trace=False)
    assert r.accepted and "pour les utilisateurs" in r.final["report_md"]


def test_a6_policy_floors():
    sig = lambda k, st, **f: {"signal_id": f"x:{k}", "kind": k, "status": st, **f}   # noqa: E731
    assert policy.risk_floor([sig("error_budget", "PAGE")])[0] == "CRITICAL"
    assert policy.risk_floor([sig("latency", "SLO_BREACH_LIKELY"), sig("error_budget", "AT_RISK"),
                              sig("drift", "DRIFT_SUSPECTED")])[0] == "CRITICAL"            # escalade
    assert policy.deploy_floor([sig("error_budget", "AT_RISK", budget_remaining_pct=15.4)])[0] == "HOLD"
    assert policy.deploy_floor([sig("error_budget", "AT_RISK", budget_remaining_pct=46.2)])[0] == "PROCEED_WITH_GUARDRAILS"
    assert policy.deploy_floor([sig("error_budget", "OK")])[0] == "PROCEED"


def test_a6_http_server_answers_a2_requests():
    """Le serveur réseau (serve_a6.py) répond aux requêtes que l'agent A2 enverra depuis un autre ordinateur."""
    from agentkit.remote import RemoteAgent, serve
    from agents.a6_sentinel.agent import bus_handler
    w = World(fast=True)
    h = bus_handler(w)
    srv = serve({"/request": lambda b: h(b["intent"], b["payload"]),
                 "/incidents": lambda b: w.extra_incidents.append(b) or {"status": "RECORDED"}}, port=8612, background=True)
    try:
        res = RemoteAgent("http://127.0.0.1:8612").handle("drift", {"service": "prediction-api"})
        assert res["status"] == "DRIFT_SUSPECTED" and res["signal_id"] == "A6-S02:prediction-api"
        from agentkit.remote import RemoteIncidentSink
        RemoteIncidentSink("http://127.0.0.1:8612").append({"id": "INC-777", "date": "2026-10-19",
                                                            "service": "fraud-api", "category": "CONFIG"})
        assert any(i["id"] == "INC-777" for i in w.incident_history())
    finally:
        srv.shutdown()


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
    r = platform.assess(DEPLOY_Q, mode, verbose=False, save_trace=False)
    assert r.accepted and r.repairs == 1 and r.final["deploy_recommendation"] == "HOLD"


def test_llm_down_hands_off_to_expert(platform, mock_llm, monkeypatch):
    _use_mock(monkeypatch, mock_llm, "mock-down")
    r = platform.assess(DEPLOY_Q, "llm", verbose=False, save_trace=False)
    assert r.accepted and r.handoffs and "repli" in r.brain


def test_rag_hybrid_retrieval_quality():
    from agentkit.rag import eval_retrieval
    res = eval_retrieval()
    assert res["hybrid"]["recall@3"] >= 0.9 and res["hybrid"]["mrr"] >= 0.85


def test_finetune_dataset_format():
    rec = json.loads((ROOT / "finetune" / "data" / "train.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert rec["messages"][0]["role"] == "system" and rec["tools"] and rec["meta"]["agent"] == "A6"
    names = {t["function"]["name"] for t in rec["tools"]}
    calls = [c["function"]["name"] for m in rec["messages"] for c in m.get("tool_calls", []) or []]
    assert calls and set(calls) <= names and calls[-1] == "submit_assessment"
