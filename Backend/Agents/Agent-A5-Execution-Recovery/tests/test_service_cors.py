"""CORS de la console sur le service A5 (D-045) : lectures seulement, origines explicites."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api_a5
from a5.adapters.mock import MockInfrastructureAdapter
from a5.clock import FakeClock
from a5.fixtures import FIXTURE_NOW, load_fixture
from a5.policy_client import FakePolicyService
from a5.service import A5Runtime, create_app

CONSOLE = "http://localhost:8600"


@pytest.fixture
def rt(tmp_path: Path) -> A5Runtime:
    return A5Runtime(policy=FakePolicyService(), infra=MockInfrastructureAdapter(load_fixture("AUTH_VALID").live_state),
                     data_dir=tmp_path, clock=FakeClock(FIXTURE_NOW), infra_mode="SIMULATED")


def _preflight(client: TestClient, origin: str, method: str):  # noqa: ANN202
    return client.options("/health", headers={"Origin": origin, "Access-Control-Request-Method": method,
                                              "Access-Control-Request-Headers": "content-type"})


def test_console_can_read(rt: A5Runtime) -> None:
    client = TestClient(create_app(rt, console_origins=[CONSOLE]))
    assert _preflight(client, CONSOLE, "GET").headers["access-control-allow-origin"] == CONSOLE
    res = client.get("/health", headers={"Origin": CONSOLE})
    assert res.headers["access-control-allow-origin"] == CONSOLE and res.json()["infra_mode"] == "SIMULATED"


def test_console_cannot_post_and_others_cannot_read(rt: A5Runtime) -> None:
    client = TestClient(create_app(rt, console_origins=[CONSOLE]))
    assert _preflight(client, CONSOLE, "POST").status_code == 400
    assert "access-control-allow-origin" not in _preflight(client, "https://evil.example", "GET").headers


def test_no_origins_by_default(rt: A5Runtime) -> None:
    assert "access-control-allow-origin" not in _preflight(TestClient(create_app(rt)), CONSOLE, "GET").headers


@pytest.mark.parametrize("origins", [["*"], ["localhost"], ["http://localhost:8600/path"], ["http://LOCALHOST"]])
def test_wildcard_refused(rt: A5Runtime, origins: list[str]) -> None:
    with pytest.raises(ValueError, match="origines"):
        create_app(rt, console_origins=origins)


def test_console_origins_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("A5_CONSOLE_ORIGINS", raising=False)
    assert len(api_a5.console_origins()) == 4
    monkeypatch.setenv("A5_CONSOLE_ORIGINS", "")
    assert api_a5.console_origins() == ()
    monkeypatch.setenv("A5_CONSOLE_ORIGINS", "http://127.0.0.1:8600, *")
    with pytest.raises(ValueError, match="invalide"):
        api_a5.console_origins()
