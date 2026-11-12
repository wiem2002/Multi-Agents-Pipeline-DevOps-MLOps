"""Cas issus des revues I3 (D-045) : archives corrompues, index de workloads, 429, origines strictes."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from a5.clock import FakeClock
from a5.fixtures import FIXTURE_NOW
from orchestrator import sources as src_mod
from orchestrator.app import FILENAME_HEADER, TOKEN_HEADER, create_app
from orchestrator.graph import check_source
from orchestrator.sources import SourceError, SourceStore, scan_tree
from tests.test_graph import World, _case
from tests.test_sources import DEPLOY, FakeGit, _zip

TARGET = {"env": "staging", "namespace": "mlops", "deployment": "prediction-api"}


@pytest.fixture
def store(tmp_path: Path) -> SourceStore:
    return SourceStore(tmp_path / "s", FakeClock(FIXTURE_NOW), git=FakeGit())


def test_corrupted_member_is_a_clean_refusal(store: SourceStore, tmp_path: Path) -> None:
    data = bytearray(_zip({"a.txt": "hello world " * 50}))
    i = data.index(b"PK\x03\x04") + 30 + len("a.txt") + 3  # dans les données compressées
    data[i] ^= 0xFF
    with pytest.raises(SourceError, match="corrompue|illisible"):
        store.from_zip(bytes(data), "x.zip")
    assert [p for p in (tmp_path / "s").iterdir() if p.is_dir()] == []


def test_file_and_folder_with_same_name(store: SourceStore) -> None:
    with pytest.raises(SourceError, match="corrompue"):
        store.from_zip(_zip({"a": "x", "a/b": "y"}), "x.zip")


def test_scan_builds_a_full_workload_index(tmp_path: Path) -> None:
    (tmp_path / "k.yaml").write_text(DEPLOY + "\n---\nkind: DaemonSet\nmetadata:\n  name: agent\n", encoding="utf-8")
    s = scan_tree(tmp_path)
    assert s["workload_index"] == ["*/agent", "mlops/prediction-api"]
    assert s["workload_index_truncated"] is False


@pytest.mark.parametrize(("index", "truncated", "status"), [
    (["mlops/prediction-api"], False, "MATCH"),
    (["*/prediction-api"], False, "MATCH"),
    (["other/prediction-api"], False, "MISMATCH"),
    (["mlops/billing"], True, "UNKNOWN"),
    ([], False, "NO_MANIFEST"),
])
def test_check_source_uses_the_full_index(index: list[str], truncated: bool, status: str) -> None:
    src = {"summary": {"workload_index": index, "workload_index_truncated": truncated, "deployments": []}}
    assert check_source(src, TARGET)["status"] == status
    assert check_source(None, TARGET) is None


def test_more_than_fifty_workloads_still_match(tmp_path: Path) -> None:
    docs = [f"kind: Deployment\nmetadata:\n  name: svc-{i:03d}\n  namespace: mlops\n" for i in range(80)]
    docs.append("kind: Deployment\nmetadata:\n  name: prediction-api\n  namespace: mlops\n")
    (tmp_path / "all.yaml").write_text("\n---\n".join(docs), encoding="utf-8")
    s = scan_tree(tmp_path)
    assert len(s["deployments"]) == 50
    assert check_source({"summary": s}, TARGET)["status"] == "MATCH"


def test_index_truncation_flag(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(src_mod, "_MAX_INDEX", 2)
    docs = [f"kind: Deployment\nmetadata:\n  name: s{i}\n" for i in range(3)]
    (tmp_path / "a.yaml").write_text("\n---\n".join(docs), encoding="utf-8")
    s = scan_tree(tmp_path)
    assert s["workload_index_truncated"] is True and len(s["workload_index"]) == 2


def test_busy_store_answers_429(tmp_path: Path) -> None:
    w = World(tmp_path, {"INC-1": _case()})
    w.deps.sources = SourceStore(tmp_path / "src", w.clock, git=FakeGit())
    api = TestClient(create_app(w.orch, operator_token="t" * 40, policy_secret=b"k" * 40),
                     base_url="http://127.0.0.1:8605", headers={TOKEN_HEADER: "t" * 40})
    w.deps.sources._zips.acquire()  # noqa: SLF001
    w.deps.sources._zips.acquire()  # noqa: SLF001
    res = api.post("/api/sources/zip", content=_zip({"a": "x"}), headers={FILENAME_HEADER: "a.zip"})
    assert res.status_code == 429


@pytest.mark.parametrize("origin", ["http://localhost:8600/x", "http://LOCALHOST:8600", "localhost:8600", "*"])
def test_strict_console_origins(tmp_path: Path, origin: str) -> None:
    w = World(tmp_path, {"INC-1": _case()})
    with pytest.raises(ValueError, match="origines"):
        create_app(w.orch, operator_token="t" * 40, policy_secret=b"k" * 40, console_origins=[origin])


def test_foreign_host_preflight_is_refused_before_cors(tmp_path: Path) -> None:
    w = World(tmp_path, {"INC-1": _case()})
    app = create_app(w.orch, operator_token="t" * 40, policy_secret=b"k" * 40, console_origins=["http://localhost:8600"])
    res = TestClient(app, base_url="http://evil.example").options(
        "/api/a5flow", headers={"Origin": "http://localhost:8600", "Access-Control-Request-Method": "GET"})
    assert res.status_code == 400 and "access-control-allow-origin" not in res.headers
