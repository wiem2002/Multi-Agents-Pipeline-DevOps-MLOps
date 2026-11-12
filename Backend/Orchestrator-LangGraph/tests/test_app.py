"""API HTTP de l'orchestrateur, avec la chaîne A5 → Policy **en HTTP signé** (HttpPolicyService → /policy/verify)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from a5.http_policy import HttpPolicyService
from a5.policy_signing import verify_signature
from a5.schemas import parse_approved_action, payload_hash
from orchestrator.app import TOKEN_HEADER, create_app
from orchestrator.planner import Proposal
from tests.test_graph import World, _case

BASE = "http://127.0.0.1:8605"
TOKEN = "t" * 40
SECRET = b"k" * 40
AUTH = {TOKEN_HEADER: TOKEN}


def _relay(client: TestClient) -> httpx.MockTransport:
    """Transport httpx qui rejoue chaque requête sur un TestClient (appel réentrant A5 → orchestrateur)."""

    def handler(request: httpx.Request) -> httpx.Response:
        res = client.request(request.method, request.url.path, content=request.content,
                             headers={"content-type": request.headers.get("content-type", "")})
        return httpx.Response(res.status_code, content=res.content, headers=res.headers)

    return httpx.MockTransport(handler)


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path, {"INC-1": _case(), "INC-2": _case("CONFIG_ERROR")})


@pytest.fixture
def api(world: World) -> TestClient:
    app = create_app(world.orch, operator_token=TOKEN, policy_secret=SECRET)
    # A5 vérifie l'autorisation par HTTP signé, sur la vraie route /policy/verify de l'orchestrateur.
    policy_side = TestClient(app, base_url=BASE)
    world.a5_rt.executor._policy = HttpPolicyService(BASE, secret=SECRET, transport=_relay(policy_side))  # noqa: SLF001
    return TestClient(app, base_url=BASE, headers=AUTH)


def _start(api: TestClient, iid: str = "INC-1") -> dict:
    res = api.post("/api/a5flow/start", json={"incident_id": iid})
    assert res.status_code == 200
    return res.json()


def _decide(api: TestClient, tid: str, **body) -> httpx.Response:
    return api.post(f"/api/a5flow/{tid}/decision", json={"approve": True, "reviewer": "sre", **body})


def test_health_and_card_are_public(world: World) -> None:
    anon = TestClient(create_app(world.orch, operator_token=TOKEN, policy_secret=SECRET), base_url=BASE)
    assert anon.get("/health").json()["agent"] == "ORCHESTRATOR"
    assert anon.get("/api/card").json()["intents"] == ["start_remediation", "flow_status"]


@pytest.mark.parametrize(
    ("method", "path"),
    [("post", "/api/a5flow/start"), ("get", "/api/a5flow"), ("get", "/api/a5flow/x"),
     ("post", "/api/a5flow/x/decision"), ("post", "/api/a5flow/x/retry"), ("get", "/api/policy/decisions"),
     ("post", "/request")],
)
@pytest.mark.parametrize("headers", [{}, {TOKEN_HEADER: "wrong"}, {TOKEN_HEADER: TOKEN[:-1]}])
def test_operator_token_required(world: World, method: str, path: str, headers: dict) -> None:
    anon = TestClient(create_app(world.orch, operator_token=TOKEN, policy_secret=SECRET), base_url=BASE)
    res = getattr(anon, method)(path, headers=headers, **({"json": {}} if method == "post" else {}))
    assert res.status_code == 401
    assert world.infra.mutations == 0


def test_dns_rebinding_host_refused(world: World) -> None:
    evil = TestClient(create_app(world.orch, operator_token=TOKEN, policy_secret=SECRET),
                      base_url="http://evil.example:8605", headers=AUTH)
    assert evil.get("/api/a5flow").status_code == 400
    assert evil.get("/health").status_code == 400


@pytest.mark.parametrize(("token", "secret"), [("short", SECRET), (TOKEN, b"")])
def test_create_app_requires_credentials(world: World, token: str, secret: bytes) -> None:
    with pytest.raises(ValueError):
        create_app(world.orch, operator_token=token, policy_secret=secret)


def test_full_loop_over_http_with_signed_policy(api: TestClient, world: World) -> None:
    flow = _start(api)
    assert flow["status"] == "AWAITING_HUMAN"
    tid = flow["thread_id"]
    assert api.get(f"/api/a5flow/{tid}").json()["awaiting_human"] is True
    res = _decide(api, tid, reviewer="sre-alice")
    assert res.status_code == 200
    done = res.json()
    assert done["status"] == "DONE"
    assert done["a5_status"] == "HUMAN_REVIEW"
    assert world.infra.mutations == 1
    (row,) = api.get("/api/policy/decisions").json()["decisions"]
    assert row["status"] == "APPROVED"
    assert api.get("/api/a5flow").json()["flows"][0]["thread_id"] == tid


def test_policy_answers_are_signed_and_bound(api: TestClient, world: World) -> None:
    flow = _start(api)
    _decide(api, flow["thread_id"])
    action = parse_approved_action(world.policy.approve(Proposal(**flow["proposal"]), approver="sre"))
    body = {
        "approval_ref": action.approval_ref,
        "action_id": action.action_id,
        "incident_id": action.incident_id,
        "idempotency_key": action.idempotency_key,
        "payload_hash": payload_hash(action),
        "nonce": "n" * 32,
    }
    ok = api.post("/policy/verify", json=body).json()
    assert ok["decision"] == "VALID"
    assert verify_signature(SECRET, ok["signature"], nonce="n" * 32, ref=action.approval_ref,
                            payload_hash=payload_hash(action), decision="VALID")
    tampered = api.post("/policy/verify", json={**body, "payload_hash": "sha256:" + "0" * 64}).json()
    assert tampered["decision"] == "REVOKED"
    assert api.post("/policy/verify", json={**body, "approval_ref": "AUTH-X"}).json()["decision"] == "UNKNOWN_REF"


@pytest.mark.parametrize(
    "body",
    [{}, {"approval_ref": "A"},
     {"approval_ref": 1, "action_id": "a", "incident_id": "i", "idempotency_key": "k", "payload_hash": "h",
      "nonce": "n" * 32},
     {"approval_ref": "A", "action_id": "a", "incident_id": "i", "idempotency_key": "k", "payload_hash": "h"},
     {"approval_ref": "A", "action_id": "a", "incident_id": "i", "idempotency_key": "k", "payload_hash": "h",
      "nonce": "short"},
     {"approval_ref": "A", "action_id": "a", "incident_id": "i", "idempotency_key": "k", "payload_hash": "h",
      "nonce": "n" * 32, "x": 1}],
)
def test_policy_verify_strict_body(api: TestClient, body: dict) -> None:
    assert api.post("/policy/verify", json=body).status_code == 422


def test_verify_stop_never_valid(api: TestClient) -> None:
    body = {"stop_ref": "STOP-1", "action_id": "A", "idempotency_key": "A", "requested_by": "sre", "nonce": "n" * 32}
    res = api.post("/policy/verify_stop", json=body).json()
    assert res["decision"] == "UNKNOWN_REF"
    assert verify_signature(SECRET, res["signature"], nonce="n" * 32, ref="STOP-1", payload_hash="",
                            decision="UNKNOWN_REF")


def test_impostor_policy_cannot_validate(api: TestClient, world: World) -> None:
    """Un processus qui répond VALID sans le secret partagé ne fait rien exécuter (revue I1 H2)."""
    flow = _start(api)

    def impostor(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"decision": "VALID", "signature": "0" * 64})

    world.a5_rt.executor._policy = HttpPolicyService(BASE, secret=SECRET,  # noqa: SLF001
                                                     transport=httpx.MockTransport(impostor))
    done = _decide(api, flow["thread_id"]).json()
    assert done["a5_status"] == "DENIED"
    assert world.infra.mutations == 0


def test_policy_unreachable_means_a5_refuses(api: TestClient, world: World) -> None:
    flow = _start(api)
    world.a5_rt.executor._policy = HttpPolicyService("http://127.0.0.1:9", secret=SECRET, timeout_s=0.5)  # noqa: SLF001
    done = _decide(api, flow["thread_id"]).json()
    assert done["status"] == "DONE"
    assert done["a5_status"] == "DENIED"
    assert world.infra.mutations == 0


def test_reject_over_http(api: TestClient, world: World) -> None:
    flow = _start(api)
    done = _decide(api, flow["thread_id"], approve=False, comment="non").json()
    assert done["status"] == "REJECTED"
    assert world.infra.mutations == 0


@pytest.mark.parametrize(
    "body",
    [{"approve": "yes", "reviewer": "sre"}, {"approve": True, "reviewer": "a b"}, {"approve": True},
     {"approve": True, "reviewer": "sre", "comment": "x" * 501}, {"approve": True, "reviewer": "sre", "extra": 1}],
)
def test_decision_body_strict(api: TestClient, body: dict) -> None:
    flow = _start(api)
    assert api.post(f"/api/a5flow/{flow['thread_id']}/decision", json=body).status_code == 422


def test_decision_conflicts(api: TestClient) -> None:
    flow = _start(api, "INC-2")  # CONFIG_ERROR : aucun plan, aucune décision attendue
    assert flow["status"] == "NO_PLAN"
    assert _decide(api, flow["thread_id"]).status_code == 409
    assert api.post(f"/api/a5flow/{flow['thread_id']}/retry").status_code == 409


def test_unknown_flow_404(api: TestClient) -> None:
    assert api.get("/api/a5flow/flow-nope").status_code == 404
    assert _decide(api, "flow-nope").status_code == 404
    assert api.post("/api/a5flow/flow-nope/retry").status_code == 404


def test_invalid_incident_422(api: TestClient) -> None:
    res = api.post("/api/a5flow/start", json={"incident_id": "../x"})
    assert res.status_code == 422
    assert res.json()["detail"] == "incident_id invalide"


def test_internal_error_is_generic_500(api: TestClient, world: World, monkeypatch) -> None:
    def boom(*a, **k):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(world.orch, "start", boom)
    res = api.post("/api/a5flow/start", json={"incident_id": "INC-1"})
    assert res.status_code == 500
    assert "secret detail" not in res.text
    a2a = api.post("/request", json={"intent": "start_remediation", "payload": {"incident_id": "INC-1"}}).json()
    assert a2a["status"] == "ERROR"
    assert "secret detail" not in json.dumps(a2a)


def test_a2a_request_intents(api: TestClient) -> None:
    res = api.post("/request", json={"intent": "start_remediation", "payload": {"incident_id": "INC-1"}}).json()
    assert res["status"] == "OK"
    tid = res["flow"]["thread_id"]
    status = api.post("/request", json={"intent": "flow_status", "payload": {"thread_id": tid}}).json()
    assert status["flow"]["status"] == "AWAITING_HUMAN"
    for bad in ("x", 3, "y" * 200):
        assert api.post("/request", json={"intent": "flow_status", "payload": {"thread_id": bad}}).json() == {
            "status": "UNKNOWN_FLOW"
        }
    assert api.post("/request", json={"intent": "start_remediation", "payload": {"incident_id": "a b"}}).json()[
        "status"
    ] == "INVALID_REQUEST"
    assert api.post("/request", json={"intent": "x", "payload": []}).json()["status"] == "INVALID_REQUEST"
    assert "supported" in api.post("/request", json={"intent": "drop"}).json()
