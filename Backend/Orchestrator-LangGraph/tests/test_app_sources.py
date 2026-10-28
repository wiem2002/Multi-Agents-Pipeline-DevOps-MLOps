"""Entrée du workflow par l'API (D-045) : routes /api/sources/*, source jointe au flux, CORS de la console."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import api_orchestrator
from orchestrator.app import FILENAME_HEADER, TOKEN_HEADER, create_app
from orchestrator.sources import SourceLimits, SourceStore
from tests.test_graph import World, _case
from tests.test_sources import DEPLOY, FakeGit, _zip

BASE = "http://127.0.0.1:8605"
TOKEN = "t" * 40
SECRET = b"k" * 40
AUTH = {TOKEN_HEADER: TOKEN}
CONSOLE = "http://localhost:8600"


@pytest.fixture
def world(tmp_path: Path) -> World:
    w = World(tmp_path, {"INC-1": _case()})
    w.deps.sources = SourceStore(tmp_path / "sources", w.clock, git=FakeGit(), limits=SourceLimits(max_archive_bytes=4096))
    return w


@pytest.fixture
def api(world: World) -> TestClient:
    return TestClient(create_app(world.orch, operator_token=TOKEN, policy_secret=SECRET, console_origins=[CONSOLE]),
                      base_url=BASE, headers=AUTH)


def _zip_up(api: TestClient, data: bytes, name: str = "demo.zip"):  # noqa: ANN202
    return api.post("/api/sources/zip", content=data, headers={"content-type": "application/zip", FILENAME_HEADER: name})


def test_git_source_then_flow_with_matching_target(api: TestClient) -> None:
    res = api.post("/api/sources/git", json={"url": "https://github.com/acme/demo"})
    assert res.status_code == 200
    sid = res.json()["source_id"]
    assert api.get(f"/api/sources/{sid}").json()["origin"] == "https://github.com/acme/demo.git"
    assert [s["source_id"] for s in api.get("/api/sources").json()["sources"]] == [sid]

    flow = api.post("/api/a5flow/start", json={"incident_id": "INC-1", "source_id": sid}).json()
    assert flow["status"] == "AWAITING_HUMAN"
    assert flow["source_id"] == sid and flow["source"]["kind"] == "git"
    assert flow["source_check"]["status"] == "MATCH"
    assert any(e["detail"].startswith("source MATCH") for e in flow["events"])
    assert api.get("/api/a5flow").json()["flows"][0]["source_id"] == sid


def test_zip_source_mismatch_is_shown_but_never_changes_target(api: TestClient, world: World) -> None:
    other = DEPLOY.replace("prediction-api", "billing")
    sid = _zip_up(api, _zip({"k8s/app.yaml": other})).json()["source_id"]
    flow = api.post("/api/a5flow/start", json={"incident_id": "INC-1", "source_id": sid}).json()
    assert flow["source_check"]["status"] == "MISMATCH"
    assert flow["target"]["deployment"] == "prediction-api"  # la cible vient du catalogue, jamais de la source
    assert flow["status"] == "AWAITING_HUMAN"
    assert world.infra.mutations == 0


def test_zip_without_manifest(api: TestClient) -> None:
    sid = _zip_up(api, _zip({"README.md": "x"})).json()["source_id"]
    flow = api.post("/api/a5flow/start", json={"incident_id": "INC-1", "source_id": sid}).json()
    assert flow["source_check"]["status"] == "NO_MANIFEST"


def test_flow_without_source_has_no_check(api: TestClient) -> None:
    flow = api.post("/api/a5flow/start", json={"incident_id": "INC-1"}).json()
    assert flow["source"] is None and flow["source_check"] is None


def test_sources_refusals(api: TestClient) -> None:
    assert api.post("/api/sources/git", json={"url": "file:///etc"}).status_code == 422
    assert api.post("/api/sources/git", json={"url": "https://github.com/a/b", "x": 1}).status_code == 422
    assert _zip_up(api, b"garbage").status_code == 422
    assert _zip_up(api, _zip({"../x": "y"})).status_code == 422
    assert _zip_up(api, b"\0" * 5000).status_code == 413
    assert api.get("/api/sources/src-000000000000").status_code == 404
    assert api.post("/api/a5flow/start", json={"incident_id": "INC-1", "source_id": "src-000000000000"}).status_code == 422


def test_zip_stream_cap_without_content_length(api: TestClient) -> None:
    def gen():  # noqa: ANN202 - corps en flux, sans Content-Length
        for _ in range(5):
            yield b"\0" * 1000

    res = api.post("/api/sources/zip", content=gen(), headers={"content-type": "application/zip"})
    assert res.status_code == 413


@pytest.mark.parametrize(("method", "path"), [("post", "/api/sources/git"), ("post", "/api/sources/zip"),
                                              ("get", "/api/sources"), ("get", "/api/sources/src-000000000000")])
def test_sources_need_token(world: World, method: str, path: str) -> None:
    client = TestClient(create_app(world.orch, operator_token=TOKEN, policy_secret=SECRET), base_url=BASE)
    assert getattr(client, method)(path).status_code == 401


def test_sources_disabled_is_503(world: World) -> None:
    world.deps.sources = None
    client = TestClient(create_app(world.orch, operator_token=TOKEN, policy_secret=SECRET), base_url=BASE, headers=AUTH)
    assert client.get("/api/sources").status_code == 503
    assert client.post("/api/a5flow/start", json={"incident_id": "INC-1", "source_id": "src-000000000000"}).status_code == 422


def test_a2a_start_with_source(api: TestClient) -> None:
    sid = api.post("/api/sources/git", json={"url": "https://github.com/acme/demo"}).json()["source_id"]
    out = api.post("/request", json={"intent": "start_remediation", "payload": {"incident_id": "INC-1", "source_id": sid}})
    assert out.json()["flow"]["source_id"] == sid
    bad = api.post("/request", json={"intent": "start_remediation", "payload": {"incident_id": "INC-1", "source_id": 3}})
    assert bad.json()["status"] == "INVALID_REQUEST"


# --- CORS de la console ----------------------------------------------------------------------

def _preflight(client: TestClient, origin: str):  # noqa: ANN202
    return client.options("/api/a5flow", headers={"Origin": origin, "Access-Control-Request-Method": "GET",
                                                   "Access-Control-Request-Headers": f"content-type,{TOKEN_HEADER}"})


def test_console_origin_passes_preflight_but_still_needs_token(world: World) -> None:
    app = create_app(world.orch, operator_token=TOKEN, policy_secret=SECRET, console_origins=[CONSOLE])
    client = TestClient(app, base_url=BASE)
    ok = _preflight(client, CONSOLE)
    assert ok.status_code == 200 and ok.headers["access-control-allow-origin"] == CONSOLE
    assert "access-control-allow-credentials" not in ok.headers
    assert client.get("/api/a5flow", headers={"Origin": CONSOLE}).status_code == 401
    assert client.get("/api/a5flow", headers={"Origin": CONSOLE, **AUTH}).status_code == 200


def test_other_origin_refused(world: World) -> None:
    client = TestClient(create_app(world.orch, operator_token=TOKEN, policy_secret=SECRET, console_origins=[CONSOLE]),
                        base_url=BASE)
    res = _preflight(client, "https://evil.example")
    assert res.status_code == 400 and "access-control-allow-origin" not in res.headers


def test_no_origins_means_no_cors(world: World) -> None:
    client = TestClient(create_app(world.orch, operator_token=TOKEN, policy_secret=SECRET), base_url=BASE)
    assert "access-control-allow-origin" not in _preflight(client, CONSOLE).headers


@pytest.mark.parametrize("origins", [["*"], ["localhost:8600"]])
def test_wildcard_or_bare_origin_refused(world: World, origins: list[str]) -> None:
    with pytest.raises(ValueError, match="origines"):
        create_app(world.orch, operator_token=TOKEN, policy_secret=SECRET, console_origins=origins)


# --- Point d'entrée --------------------------------------------------------------------------

def test_parse_list_defaults_and_refusals() -> None:
    origins = api_orchestrator.parse_list(api_orchestrator.DEFAULT_ORIGINS, api_orchestrator._ORIGIN, "o")  # noqa: SLF001
    assert "http://localhost:8600" in origins and len(origins) == 4
    assert api_orchestrator.parse_list("", api_orchestrator._ORIGIN, "o") == ()  # noqa: SLF001
    assert api_orchestrator.parse_list(" github.com , gitlab.com", api_orchestrator._HOST, "h") == (  # noqa: SLF001
        "github.com", "gitlab.com")
    for bad, pat in (("*", api_orchestrator._ORIGIN), ("https://x/y", api_orchestrator._ORIGIN),  # noqa: SLF001
                     ("evil host", api_orchestrator._HOST)):  # noqa: SLF001
        with pytest.raises(ValueError, match="invalide"):
            api_orchestrator.parse_list(bad, pat, "x")
    assert re.fullmatch(api_orchestrator._HOST, "github.com")  # noqa: SLF001
