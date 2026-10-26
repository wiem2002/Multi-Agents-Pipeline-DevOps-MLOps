"""Tests de l'API A2 (api_a2.py) — routes inter-agents + frontend + revue humaine. Sans réseau ni LLM."""
from __future__ import annotations

import os
import time

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
os.environ["A6_URL"] = ""      # vide (et non supprimée) : le .env ne la réinjecte pas → tests hors réseau

from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    old = os.environ.get("AGENTDEPLOY_MEMORY_DIR")
    os.environ["AGENTDEPLOY_MEMORY_DIR"] = str(tmp_path_factory.mktemp("mem"))
    import api_a2
    from agents.a2_diagnostic import agent as a2
    yield TestClient(api_a2.app)
    # isolation : les autres tests de la suite ne doivent pas voir la mémoire / les incidents créés ici
    if old is None:
        os.environ.pop("AGENTDEPLOY_MEMORY_DIR", None)
    else:
        os.environ["AGENTDEPLOY_MEMORY_DIR"] = old
    for iid in [i for i, c in api_a2.store.cases.items() if c.get("simulated")]:
        api_a2.store.cases.pop(iid, None)
    a2.reset_memory()


def wait(client, job_id):
    for _ in range(240):
        v = client.get(f"/api/jobs/{job_id}").json()
        if v["status"] in ("done", "error"):
            return v
        time.sleep(0.25)
    raise AssertionError("job trop long")


def test_health_and_incidents(client):
    assert client.get("/health").json()["agent"] == "A2"
    ids = {i["id"] for i in client.get("/api/incidents").json()}
    assert {"INC-042", "INC-087", "INC-101", "INC-102"} <= ids


def test_request_route_for_a6(client):
    r = client.post("/request", json={"intent": "service_status", "payload": {"service": "prediction-api"}, "from": "A6"}).json()
    assert r["service"] == "prediction-api" and "open_incidents" in r
    assert client.post("/request", json={"intent": "nope"}).json()["error"]


def test_diagnose_then_hitl_validation(client):
    j = client.post("/api/diagnose", json={"incident_id": "INC-042", "brain": "expert"}).json()
    v = wait(client, j["id"])
    assert v["status"] == "done", v.get("error")
    assert v["result"]["accepted"] and v["result"]["final"]["status"] == "DIAGNOSIS_PROPOSED"
    assert any(p["incident_id"] == "INC-042" for p in client.get("/api/review").json()["pending"])
    res = client.post("/api/review/INC-042/validate", json={"resolution": "sklearn épinglé", "reviewer": "test"}).json()
    assert res["validated"]["validated"] and res["forwarded_to_a6"] is False      # A6_URL absente
    assert client.get("/api/incidents/INC-042").json()["row"]["review"] == "validated"


def test_a6_unreachable_is_not_blocking(client):
    r = client.post("/api/ask-a6", json={"service": "prediction-api", "check": "drift"}).json()
    assert r["status"] == "A6_UNAVAILABLE"


def test_simulate_incident(client):
    row = client.post("/api/incidents/simulate", json={"family": "DATA_ISSUE", "service": "fraud-api"}).json()
    assert row["simulated"] and row["service"] == "fraud-api"
