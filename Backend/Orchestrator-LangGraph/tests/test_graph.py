"""Graphe LangGraph de bout en bout, sans réseau : faux A2 (MockTransport), vrai service A5 (TestClient)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from a5.adapters.mock import MockInfrastructureAdapter
from a5.clock import FakeClock
from a5.fixtures import FIXTURE_NOW, load_fixture
from a5.policy_client import PolicyDecision
from a5.schemas import ApprovedAction, StopRequest, payload_hash
from a5.service import A5Runtime, create_app
from orchestrator.clients import AgentClient, AgentUnavailableError
from orchestrator.graph import Deps, FlowBusyError, FlowConflictError, FlowNotFoundError, Orchestrator
from orchestrator.policy import PolicyStore

LIVE = load_fixture("AUTH_VALID").live_state  # staging/mlops/prediction-api en rev18


class StorePolicy:
    """PolicyService A5 branché en mémoire sur le PolicyStore (le transport HTTP est testé à part)."""

    def __init__(self, store: PolicyStore) -> None:
        self.store = store

    def verify(self, action: ApprovedAction) -> PolicyDecision:
        return PolicyDecision(
            self.store.verify(
                approval_ref=action.approval_ref,
                action_id=action.action_id,
                incident_id=action.incident_id,
                idempotency_key=action.idempotency_key,
                payload_hash=payload_hash(action),
            )
        )

    def verify_stop(self, request: StopRequest) -> PolicyDecision:  # pragma: no cover - non utilisé
        return PolicyDecision.UNKNOWN_REF


def _a2_handler(incidents: dict[str, dict[str, Any]], down: bool = False):
    def handler(request: httpx.Request) -> httpx.Response:
        if down:
            raise httpx.ConnectError("refused", request=request)
        body = httpx.Request("POST", "/", content=request.content).read()
        import json

        msg = json.loads(body)
        iid = msg["payload"]["incident_id"]
        case = incidents.get(iid)
        if msg["intent"] == "incident":
            if case is None:
                return httpx.Response(200, json={"status": "UNKNOWN_INCIDENT"})
            return httpx.Response(200, json={"status": "OK", "id": iid, "service": case["service"],
                                             "environment": "staging", "simulated": True})
        if msg["intent"] == "diagnosis":
            if case is None or case.get("report") is None:
                return httpx.Response(200, json={"status": "NO_DIAGNOSIS"})
            return httpx.Response(200, json={"status": "DIAGNOSIS_PROPOSED", "report": case["report"]})
        return httpx.Response(200, json={"error": "intent"})

    return handler


def _case(htype: str = "CODE_REGRESSION", service: str = "prediction-api", report: bool = True) -> dict[str, Any]:
    rep = {
        "incident_id": "INC-1",
        "service_id": service,
        "hypotheses": [{"rank": 1, "type": htype, "support_share": 0.81}],
        "limits": ["Données de démonstration synthétiques"],
    }
    return {"service": service, "report": rep if report else None}


class FlakyA5(AgentClient):
    """Client A5 que l'on peut rendre injoignable pour un intent donné."""

    down_for: set[str] = set()

    def ask(self, intent: str, payload: object) -> dict[str, Any]:
        if intent in self.down_for:
            raise AgentUnavailableError("A5 injoignable (simulé)")
        return super().ask(intent, payload)


class World:
    def __init__(self, tmp_path: Path, incidents: dict[str, dict[str, Any]], *, a2_down: bool = False) -> None:
        self.clock = FakeClock(FIXTURE_NOW)
        self.policy = PolicyStore(tmp_path / "policy.db", self.clock)
        self.infra = MockInfrastructureAdapter(LIVE)
        self.a5_rt = A5Runtime(policy=StorePolicy(self.policy), infra=self.infra, data_dir=tmp_path / "a5",
                               clock=self.clock, infra_mode="SIMULATED")
        self.a5 = FlakyA5("A5", "http://a5", client=TestClient(create_app(self.a5_rt), base_url="http://a5"))
        self.a5.down_for = set()
        a2 = AgentClient("A2", "http://a2", transport=httpx.MockTransport(_a2_handler(incidents, a2_down)))
        self.saver = InMemorySaver()
        self.deps = Deps(a2=a2, a5=self.a5, policy=self.policy, clock=self.clock)
        self.index = tmp_path / "flows.db"
        self.orch = Orchestrator(self.deps, self.saver, self.index)


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path, {"INC-1": _case()})


def test_full_loop_waits_for_human_then_executes(world: World) -> None:
    flow = world.orch.start("INC-1")
    assert flow["status"] == "AWAITING_HUMAN"
    assert flow["awaiting_human"] is True
    assert flow["proposal"]["rollback_revision"] == "rev17"
    assert flow["a2_incident_simulated"] is True
    assert flow["a2_limits"] == ["Données de démonstration synthétiques"]
    assert world.infra.mutations == 0  # rien n'est appliqué sans décision humaine

    done = world.orch.decide(flow["thread_id"], approve=True, reviewer="sre-alice", comment="ok")
    assert done["status"] == "DONE"
    assert done["awaiting_human"] is False
    assert done["approval_ref"].startswith("AUTH-")
    assert done["infra_mode"] == "SIMULATED"
    assert done["a5_status"] == "HUMAN_REVIEW"  # sans télémétrie : jamais RECOVERED
    assert done["result"]["after_revision"] == "rev17"
    assert world.infra.mutations == 1
    assert [e["node"] for e in done["events"]] == ["diagnose", "read_target", "plan", "hitl", "authorize", "execute"]


def test_no_second_automatic_plan_after_execution(world: World) -> None:
    """Défaut observé en I1 : relancé après un rollback, le plan proposait de revenir une révision de plus."""
    first = world.orch.start("INC-1")
    world.orch.decide(first["thread_id"], approve=True, reviewer="sre")
    again = world.orch.start("INC-1")
    assert again["status"] == "NO_PLAN"
    assert "déjà été appliquée" in again["no_plan_reason"]
    assert "rev18 → rev17" in again["no_plan_reason"]
    assert again["awaiting_human"] is False
    assert world.infra.mutations == 1
    (row,) = world.policy.executions_for("INC-1")
    assert row["flow_id"] == first["thread_id"]


def test_uncertain_execution_also_blocks_new_plans(world: World) -> None:
    first = world.orch.start("INC-1")
    world.a5.down_for = {"execute"}
    world.orch.decide(first["thread_id"], approve=True, reviewer="sre")
    world.a5.down_for = set()
    assert world.orch.start("INC-1")["status"] == "NO_PLAN"  # relancer le même flux, pas en créer un autre


def test_two_pending_flows_cannot_both_act(world: World) -> None:
    """Revue I2 : deux flux en attente sur le même incident ; le second est bloqué juste avant d'autoriser."""
    a = world.orch.start("INC-1")
    b = world.orch.start("INC-1")
    assert world.orch.decide(a["thread_id"], approve=True, reviewer="sre")["status"] == "DONE"
    late = world.orch.decide(b["thread_id"], approve=True, reviewer="sre")
    assert late["status"] == "POLICY_ERROR"
    assert "déjà été appliquée" in late["error"]
    assert world.infra.mutations == 1


def test_clean_refusal_is_not_recorded(world: World) -> None:
    flow = world.orch.start("INC-1")
    world.a5_rt.executor._policy = type("Down", (), {  # noqa: SLF001 - Policy injoignable → DENIED
        "verify": lambda self, a: (_ for _ in ()).throw(RuntimeError("down")),
        "verify_stop": lambda self, r: (_ for _ in ()).throw(RuntimeError("down")),
    })()
    done = world.orch.decide(flow["thread_id"], approve=True, reviewer="sre")
    assert done["a5_status"] == "DENIED"
    assert world.policy.executions_for("INC-1") == []
    assert world.orch.start("INC-1")["status"] == "AWAITING_HUMAN"  # un nouvel essai reste possible


def test_rejected_flow_does_not_block_a_new_one(world: World) -> None:
    first = world.orch.start("INC-1")
    world.orch.decide(first["thread_id"], approve=False, reviewer="sre")
    assert world.orch.start("INC-1")["status"] == "AWAITING_HUMAN"
    assert world.policy.executions_for("INC-1") == []


def test_reject_never_mutates(world: World) -> None:
    flow = world.orch.start("INC-1")
    done = world.orch.decide(flow["thread_id"], approve=False, reviewer="sre-bob", comment="non")
    assert done["status"] == "REJECTED"
    assert world.infra.mutations == 0
    assert world.policy.decision_of(flow["proposal"]["proposal_id"]) == "REJECTED"


def test_decide_twice_conflict(world: World) -> None:
    flow = world.orch.start("INC-1")
    world.orch.decide(flow["thread_id"], approve=True, reviewer="sre")
    with pytest.raises(FlowConflictError):
        world.orch.decide(flow["thread_id"], approve=True, reviewer="sre")
    assert world.infra.mutations == 1


def test_decide_unknown_thread(world: World) -> None:
    with pytest.raises(FlowNotFoundError):
        world.orch.decide("flow-nope", approve=True, reviewer="sre")


def test_busy_flow_is_refused_not_queued(world: World, monkeypatch) -> None:
    import orchestrator.graph as graph

    flow = world.orch.start("INC-1")
    monkeypatch.setattr(graph, "_LOCK_WAIT_S", 0.01)
    lock = world.orch._locks[flow["thread_id"]]  # noqa: SLF001
    lock.acquire()
    try:
        with pytest.raises(FlowBusyError):
            world.orch.decide(flow["thread_id"], approve=True, reviewer="sre")
    finally:
        lock.release()
    assert world.infra.mutations == 0


def test_report_for_other_incident_has_no_plan(tmp_path: Path) -> None:
    case = _case()
    case["report"]["incident_id"] = "INC-999"
    w = World(tmp_path, {"INC-1": case})
    flow = w.orch.start("INC-1")
    assert flow["status"] == "NO_PLAN"
    assert "autre incident" in flow["no_plan_reason"]


def test_a5_internal_error_is_uncertain_then_retry(world: World, monkeypatch) -> None:
    import a5.service as service

    flow = world.orch.start("INC-1")
    original = service.Executor.execute

    def boom(*args, **kwargs):
        raise RuntimeError("panne")

    monkeypatch.setattr(service.Executor, "execute", boom)
    uncertain = world.orch.decide(flow["thread_id"], approve=True, reviewer="sre")
    assert uncertain["status"] == "A5_UNCERTAIN"
    monkeypatch.setattr(service.Executor, "execute", original)
    done = world.orch.retry(flow["thread_id"], requested_by="sre-alice")
    assert done["status"] == "DONE"
    assert done["error"] is None
    retry_events = [e for e in done["events"] if e["node"] == "retry"]
    assert retry_events and "sre-alice" in retry_events[0]["detail"]
    assert world.infra.mutations == 1


def test_invalid_reviewer_fails_closed(world: World) -> None:
    flow = world.orch.start("INC-1")
    done = world.orch.decide(flow["thread_id"], approve=True, reviewer="rm -rf /")
    assert done["status"] == "REJECTED"
    assert done["decision"]["reviewer"] == "orchestrator"
    assert world.infra.mutations == 0


def test_config_error_has_no_plan(tmp_path: Path) -> None:
    w = World(tmp_path, {"INC-1": _case("CONFIG_ERROR")})
    flow = w.orch.start("INC-1")
    assert flow["status"] == "NO_PLAN"
    assert flow["awaiting_human"] is False
    assert "escalade humaine" in flow["no_plan_reason"]
    assert w.infra.mutations == 0


@pytest.mark.parametrize(
    ("incidents", "a2_down", "status"),
    [
        ({"INC-1": _case()}, True, "A2_UNAVAILABLE"),
        ({}, False, "UNKNOWN_INCIDENT"),
        ({"INC-1": _case(report=False)}, False, "NO_DIAGNOSIS"),
        ({"INC-1": _case(service="billing-api")}, False, "UNKNOWN_SERVICE"),
    ],
)
def test_early_stops(tmp_path: Path, incidents: dict, a2_down: bool, status: str) -> None:
    w = World(tmp_path, incidents, a2_down=a2_down)
    flow = w.orch.start("INC-1")
    assert flow["status"] == status
    assert w.infra.mutations == 0


def test_a5_down_when_reading_target(world: World) -> None:
    world.a5.down_for = {"target_state"}
    assert world.orch.start("INC-1")["status"] == "A5_UNAVAILABLE"


def test_a5_uncertain_then_retry_same_action(world: World) -> None:
    flow = world.orch.start("INC-1")
    world.a5.down_for = {"execute"}
    uncertain = world.orch.decide(flow["thread_id"], approve=True, reviewer="sre")
    assert uncertain["status"] == "A5_UNCERTAIN"
    ref = uncertain["approval_ref"]
    world.a5.down_for = set()
    done = world.orch.retry(flow["thread_id"])
    assert done["status"] == "DONE"
    assert done["approval_ref"] == ref  # même autorisation, jamais une nouvelle
    assert world.infra.mutations == 1


def test_retry_refused_when_not_uncertain(world: World) -> None:
    flow = world.orch.start("INC-1")
    with pytest.raises(FlowConflictError):
        world.orch.retry(flow["thread_id"])
    with pytest.raises(FlowNotFoundError):
        world.orch.retry("flow-nope")


def test_hitl_survives_orchestrator_restart(world: World) -> None:
    flow = world.orch.start("INC-1")
    restarted = Orchestrator(world.deps, world.saver, world.index)
    assert [r["thread_id"] for r in restarted.list_flows()] == [flow["thread_id"]]
    assert restarted.decide(flow["thread_id"], approve=True, reviewer="sre")["status"] == "DONE"


@pytest.mark.parametrize("iid", ["", "../etc", "a b", None, "x" * 65])
def test_invalid_incident_id(world: World, iid: object) -> None:
    with pytest.raises(ValueError):
        world.orch.start(iid)  # type: ignore[arg-type]


def test_view_unknown_is_none(world: World) -> None:
    assert world.orch.view("flow-nope") is None


def test_list_most_recent_first(world: World) -> None:
    a = world.orch.start("INC-1")["thread_id"]
    b = world.orch.start("INC-1")["thread_id"]
    rows = world.orch.list_flows()
    assert [r["thread_id"] for r in rows] == [b, a]
    assert rows[0]["status"] == "AWAITING_HUMAN"
