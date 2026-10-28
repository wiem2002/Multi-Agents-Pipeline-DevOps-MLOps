"""Service HTTP A5 (contrat A2A de l'équipe : /health, /api/card, POST /request)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from a5.adapters.base import InfraUncertainError
from a5.adapters.mock import MockInfrastructureAdapter
from a5.clock import FakeClock
from a5.fixtures import FIXTURE_NOW, load_fixture
from a5.policy_client import FakePolicyService
from a5.service import A5Runtime, create_app

FX = load_fixture("AUTH_VALID")
ACTION = FX.approved_action.model_dump(mode="json", exclude_defaults=True)


def _runtime(tmp_path: Path, *, policy_mode: str = "valid", infra: MockInfrastructureAdapter | None = None) -> A5Runtime:
    return A5Runtime(
        policy=FakePolicyService(policy_mode),  # type: ignore[arg-type]
        infra=infra if infra is not None else MockInfrastructureAdapter(FX.live_state),
        data_dir=tmp_path / "a5",
        clock=FakeClock(FIXTURE_NOW),
        infra_mode="SIMULATED",
    )


@pytest.fixture
def rt(tmp_path: Path) -> A5Runtime:
    return _runtime(tmp_path)


@pytest.fixture
def client(rt: A5Runtime) -> TestClient:
    return TestClient(create_app(rt))


def _ask(client: TestClient, intent: str, payload: object) -> dict:
    res = client.post("/request", json={"intent": intent, "payload": payload, "from": "ORCHESTRATOR"})
    assert res.status_code == 200
    return res.json()


def test_health(client: TestClient) -> None:
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["agent"] == "A5"
    assert body["infra_mode"] == "SIMULATED"
    assert body["routes"] == ["/request"]


def test_card_lists_intents_and_mode(client: TestClient) -> None:
    body = client.get("/api/card").json()
    assert body["agent_id"] == "A5"
    assert body["intents"] == ["execute", "preview", "target_state"]
    assert body["infra_mode"] == "SIMULATED"


def test_target_state_read_only(client: TestClient, rt: A5Runtime) -> None:
    body = _ask(client, "target_state", {"env": "staging", "namespace": "mlops", "deployment": "prediction-api"})
    assert body["status"] == "OK"
    assert body["target_state"]["revision"] == "rev18"
    assert body["infra_mode"] == "SIMULATED"
    assert rt.infra.mutations == 0  # type: ignore[attr-defined]


def test_target_state_unknown_target(client: TestClient) -> None:
    body = _ask(client, "target_state", {"env": "staging", "namespace": "mlops", "deployment": "other-api"})
    assert body["status"] == "UNKNOWN_TARGET"


@pytest.mark.parametrize(
    "payload",
    [{}, {"env": "staging"}, {"env": "STAGING", "namespace": "mlops", "deployment": "x"}, [], "x"],
)
def test_target_state_invalid_payload(client: TestClient, payload: object) -> None:
    assert _ask(client, "target_state", payload)["status"] == "INVALID_REQUEST"


def test_target_state_infra_error(tmp_path: Path) -> None:
    infra = MockInfrastructureAdapter(FX.live_state)
    infra.read_target = lambda target: (_ for _ in ()).throw(InfraUncertainError("timeout"))  # type: ignore[method-assign]
    client = TestClient(create_app(_runtime(tmp_path, infra=infra)))
    body = _ask(client, "target_state", {"env": "staging", "namespace": "mlops", "deployment": "prediction-api"})
    assert body["status"] == "INFRA_ERROR"


def test_execute_runs_approved_action_without_telemetry(client: TestClient, rt: A5Runtime) -> None:
    body = _ask(client, "execute", ACTION)
    assert body["infra_mode"] == "SIMULATED"
    result = body["result"]
    # Sans télémétrie réelle, A5 ne déclare jamais RECOVERED (« exécuté » ≠ « résolu »).
    assert result["status"] == "HUMAN_REVIEW"
    assert result["verdict"] == "INCONCLUSIVE"
    assert result["after_revision"] == "rev17"
    assert body["status"] == "HUMAN_REVIEW"
    assert rt.infra.mutations == 1  # type: ignore[attr-defined]


def test_execute_is_idempotent(client: TestClient, rt: A5Runtime) -> None:
    first = _ask(client, "execute", ACTION)["result"]
    second = _ask(client, "execute", ACTION)["result"]
    assert second["status"] == first["status"]
    assert rt.infra.mutations == 1  # type: ignore[attr-defined]


def test_execute_policy_unreachable_is_denied_without_mutation(tmp_path: Path) -> None:
    rt = _runtime(tmp_path, policy_mode="unreachable")
    body = _ask(TestClient(create_app(rt)), "execute", ACTION)
    assert body["result"]["status"] == "DENIED"
    assert rt.infra.mutations == 0  # type: ignore[attr-defined]


@pytest.mark.parametrize("payload", [{}, {**ACTION, "playbook_id": "rm_rf"}, {**ACTION, "extra": 1}, [], "x", None])
def test_execute_invalid_payload_no_mutation(client: TestClient, rt: A5Runtime, payload: object) -> None:
    body = _ask(client, "execute", payload)
    assert body["status"] in ("INVALID_ACTION", "DENIED")
    assert rt.infra.mutations == 0  # type: ignore[attr-defined]


def test_preview_does_not_mutate(client: TestClient, rt: A5Runtime) -> None:
    body = _ask(client, "preview", ACTION)
    assert body["status"] == "OK"
    assert "preview" in body
    assert rt.infra.mutations == 0  # type: ignore[attr-defined]


def test_preview_invalid_payload(client: TestClient) -> None:
    assert _ask(client, "preview", {"x": 1})["status"] == "INVALID_ACTION"


def test_unknown_intent(client: TestClient) -> None:
    body = _ask(client, "drop_database", {})
    assert "error" in body
    assert body["supported"] == ["execute", "preview", "target_state"]


def test_request_body_must_be_object(client: TestClient) -> None:
    assert client.post("/request", json=["execute"]).status_code == 422


def test_results_history(client: TestClient) -> None:
    _ask(client, "execute", ACTION)
    rows = client.get("/api/results").json()["results"]
    assert len(rows) == 1
    assert rows[0]["action_id"] == "ACT-008"
    assert rows[0]["infra_mode"] == "SIMULATED"
    assert rows[0]["from"] == "ORCHESTRATOR"


def test_executor_crash_returns_error_and_keeps_serving(client: TestClient, rt: A5Runtime, monkeypatch) -> None:
    import a5.service as service

    def boom(*args, **kwargs):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(service.Executor, "execute", boom)
    body = _ask(client, "execute", ACTION)
    assert body["status"] == "ERROR"
    assert "secret detail" not in str(body)
    assert client.get("/health").status_code == 200
    (row,) = client.get("/api/results").json()["results"]  # l'échec reste tracé
    assert row["status"] == "ERROR"
    assert row["action_id"] == "ACT-008"


def test_preview_crash_returns_error(client: TestClient, monkeypatch) -> None:
    import a5.service as service

    def boom(*args, **kwargs):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(service.Executor, "preview", boom)
    body = _ask(client, "preview", ACTION)
    assert body["status"] == "ERROR"
    assert "secret detail" not in str(body)


@pytest.mark.parametrize("payload", [[], "x", None])
def test_preview_non_object_payload(client: TestClient, payload: object) -> None:
    assert _ask(client, "preview", payload)["status"] == "INVALID_ACTION"


def test_runtime_rejects_unknown_infra_mode(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        A5Runtime(
            policy=FakePolicyService(),
            infra=MockInfrastructureAdapter(FX.live_state),
            data_dir=tmp_path,
            clock=FakeClock(FIXTURE_NOW),
            infra_mode="MAYBE",  # type: ignore[arg-type]
        )
