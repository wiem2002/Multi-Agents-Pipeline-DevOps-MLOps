"""Client A2A : toute réponse inexploitable devient AgentUnavailableError (jamais une valeur par défaut)."""

from __future__ import annotations

import json

import httpx
import pytest

from orchestrator.clients import AgentClient, AgentUnavailableError


def _client(handler) -> AgentClient:
    return AgentClient("A2", "http://a2/", transport=httpx.MockTransport(handler))


def test_sends_team_contract() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"status": "OK"})

    assert _client(handler).ask("diagnosis", {"incident_id": "INC-1"}) == {"status": "OK"}
    assert str(seen[0].url) == "http://a2/request"
    assert json.loads(seen[0].content) == {"intent": "diagnosis", "payload": {"incident_id": "INC-1"},
                                           "from": "ORCHESTRATOR"}


@pytest.mark.parametrize(
    "handler",
    [
        lambda r: httpx.Response(500, json={}),
        lambda r: httpx.Response(302, headers={"location": "http://evil/request"}),
        lambda r: httpx.Response(200, content=b"<html>"),
        lambda r: httpx.Response(200, json=["x"]),
        lambda r: httpx.Response(200, content=b'"' + b"x" * (2 * 1024 * 1024 + 1) + b'"'),
    ],
    ids=["500", "redirect", "not-json", "not-object", "too-big"],
)
def test_bad_answers(handler) -> None:
    with pytest.raises(AgentUnavailableError):
        _client(handler).ask("x", {})


def test_network_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("t", request=request)

    with pytest.raises(AgentUnavailableError):
        _client(handler).ask("x", {})
