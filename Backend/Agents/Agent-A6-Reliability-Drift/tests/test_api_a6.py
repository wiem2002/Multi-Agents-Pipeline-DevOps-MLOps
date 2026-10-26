"""Tests de l'API A6 (api_a6.py) — routes historiques compatibles A2 + routes du frontend. Sans réseau ni LLM."""
from __future__ import annotations

import os
import time

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
os.environ.setdefault("AGENTDEPLOY_FAST", "1")
os.environ["A2_URL"] = ""      # vide (et non supprimée) : le .env ne la réinjecte pas → tests hors réseau

from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    old = os.environ.get("AGENTDEPLOY_MEMORY_DIR")
    os.environ["AGENTDEPLOY_MEMORY_DIR"] = str(tmp_path_factory.mktemp("mem"))
    import api_a6
    yield TestClient(api_a6.app)
    # isolation : on retire ce que ces tests ont ajouté au monde simulé partagé
    api_a6.world.extra_incidents[:] = [x for x in api_a6.world.extra_incidents if x.get("id") != "INC-T1"]
    if old is None:
        os.environ.pop("AGENTDEPLOY_MEMORY_DIR", None)
    else:
        os.environ["AGENTDEPLOY_MEMORY_DIR"] = old


def test_health_and_card(client):
    assert client.get("/health").json()["agent"] == "A6"
    card = client.get("/api/card").json()
    assert "check_drift" in card["tools"] and card["brains"]["brains"][0]["kind"] == "expert"


def test_legacy_request_route_used_by_a2(client):
    r = client.post("/request", json={"intent": "drift", "payload": {"service": "prediction-api"}}).json()
    assert r["status"] == "DRIFT_SUSPECTED" and r["answered_by"].startswith("A6")


def test_incident_from_a2_feeds_shared_memory(client):
    client.post("/incidents", json={"id": "INC-T1", "date": "2026-10-18", "service": "fraud-api", "category": "DATA"})
    assert any(i["id"] == "INC-T1" for i in client.get("/api/incidents").json())
    assert client.get("/api/link").json()["messages"][0]["intent"] == "incident"


def test_overview_and_service_detail(client):
    ov = client.get("/api/overview").json()
    assert len(ov["services"]) == 10 and sum(ov["counts"].values()) == 10
    d = client.get("/api/services/prediction-api").json()
    assert d["latency_series"]["slo"] == 300 and d["a2_view"] is None


def test_assess_job_with_expert_brain(client):
    j = client.post("/api/assess", json={"task": "Peut-on déployer churn-xgb v15 sur prediction-api cet après-midi ?",
                                          "brain": "expert"}).json()
    for _ in range(120):
        v = client.get(f"/api/jobs/{j['id']}").json()
        if v["status"] in ("done", "error"):
            break
        time.sleep(0.25)
    assert v["status"] == "done", v.get("error")
    assert v["result"]["accepted"] and v["result"]["final"]["deploy_recommendation"] == "HOLD"
    assert any(e["kind"] == "tool_call" for e in v["events"])          # trace en direct
