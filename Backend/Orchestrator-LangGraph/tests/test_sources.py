"""Entrée du workflow (D-045) : dépôt Git borné, archive zip sûre, résumé déterministe — sans réseau."""

from __future__ import annotations

import io
import stat
import subprocess
import zipfile
from pathlib import Path

import pytest

from a5.clock import FakeClock
from a5.fixtures import FIXTURE_NOW
from orchestrator import sources as src_mod
from orchestrator.sources import (
    GitCli,
    SourceBusyError,
    SourceError,
    SourceLimits,
    SourceStore,
    parse_git_url,
    scan_tree,
)

DEPLOY = """apiVersion: apps/v1
kind: Deployment
metadata:
  name: prediction-api
  namespace: mlops
spec:
  replicas: 2
---
apiVersion: v1
kind: Service
metadata:
  name: prediction-api
"""


def _zip(entries: dict[str, bytes | str], *, symlink: str | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
        if symlink is not None:
            info = zipfile.ZipInfo(symlink)
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, "/etc/passwd")
    return buf.getvalue()


class FakeGit:
    """Faux clonage : écrit un petit dépôt dans la destination (ou échoue)."""

    def __init__(self, files: dict[str, str] | None = None, fail: str | None = None) -> None:
        self.files = files if files is not None else {"README.md": "# demo", "k8s/deploy.yaml": DEPLOY}
        self.fail = fail
        self.calls: list[str] = []

    def __call__(self, url: str, dest: Path, timeout_s: float) -> None:
        self.calls.append(url)
        if self.fail:
            raise SourceError(self.fail)
        for rel, text in self.files.items():
            p = dest / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        (dest / ".git").mkdir()
        (dest / ".git" / "HEAD").write_text("ref: refs/heads/main", encoding="utf-8")


@pytest.fixture
def store(tmp_path: Path) -> SourceStore:
    return SourceStore(tmp_path / "sources", FakeClock(FIXTURE_NOW), git=FakeGit())


# --- URL Git ---------------------------------------------------------------------------------

@pytest.mark.parametrize("url", [
    "https://github.com/techiescamp/mlops-for-devops",
    "https://github.com/techiescamp/mlops-for-devops.git",
    "https://github.com/a/b/",
])
def test_parse_git_url_accepts_https_repo_on_allowed_host(url: str) -> None:
    parsed = parse_git_url(url, ("github.com",))
    assert parsed.startswith("https://github.com/") and parsed.endswith(".git")


@pytest.mark.parametrize("url", [
    "http://github.com/a/b",                 # pas de https
    "file:///C:/secret",                     # protocole local
    "ssh://git@github.com/a/b",
    "git@github.com:a/b.git",
    "--upload-pack=calc.exe",                # injection d'option
    "https://evil.example/a/b",              # hôte hors allowlist
    "https://github.com.evil.example/a/b",
    "https://user:pw@github.com/a/b",        # identifiants dans l'URL
    "https://github.com:8443/a/b",
    "https://github.com/a/b/tree/main",      # pas une racine de dépôt
    "https://github.com/../b",
    "https://github.com/a/b?x=1",
    "https://github.com/a/b\n",
    "",
    "x" * 400,
])
def test_parse_git_url_refuses_anything_else(url: str) -> None:
    with pytest.raises(SourceError):
        parse_git_url(url, ("github.com",))


def test_from_git_clones_scans_and_drops_dot_git(store: SourceStore, tmp_path: Path) -> None:
    rec = store.from_git("https://github.com/acme/demo")
    assert rec["kind"] == "git" and rec["origin"] == "https://github.com/acme/demo.git"
    assert rec["source_id"].startswith("src-")
    assert rec["summary"]["files"] == 2
    assert rec["summary"]["deployments"] == [{"kind": "Deployment", "name": "prediction-api", "namespace": "mlops",
                                             "path": "k8s/deploy.yaml"}]
    assert not (tmp_path / "sources" / rec["source_id"] / ".git").exists()
    assert store.get(rec["source_id"]) == rec
    assert store.list_sources()[0]["source_id"] == rec["source_id"]


def test_from_git_failure_leaves_nothing(tmp_path: Path) -> None:
    store = SourceStore(tmp_path / "s", FakeClock(FIXTURE_NOW), git=FakeGit(fail="clonage impossible"))
    with pytest.raises(SourceError, match="clonage impossible"):
        store.from_git("https://github.com/acme/demo")
    assert store.list_sources() == []
    assert [p for p in (tmp_path / "s").iterdir() if p.is_dir()] == []


def test_from_git_refuses_bad_url_without_calling_git(tmp_path: Path) -> None:
    git = FakeGit()
    store = SourceStore(tmp_path / "s", FakeClock(FIXTURE_NOW), git=git)
    with pytest.raises(SourceError):
        store.from_git("file:///etc")
    assert git.calls == []


def test_from_git_enforces_file_count_after_clone(tmp_path: Path) -> None:
    git = FakeGit(files={f"f{i}.txt": "x" for i in range(5)})
    store = SourceStore(tmp_path / "s", FakeClock(FIXTURE_NOW), git=git, limits=SourceLimits(max_files=3))
    with pytest.raises(SourceError, match="fichiers"):
        store.from_git("https://github.com/acme/demo")
    assert store.list_sources() == []


class FakeProc:
    """Faux ``Popen`` : reste « en cours » ``polls`` fois, puis rend ``code`` ; tuer l'arrête."""

    def __init__(self, polls: int = 0, code: int = 0) -> None:
        self.polls, self.code, self.pid, self.killed = polls, code, 4242, False

    def wait(self, timeout: float | None = None) -> int:
        if self.polls > 0 and not self.killed:
            self.polls -= 1
            raise subprocess.TimeoutExpired("git", timeout or 0)
        return self.code


@pytest.fixture
def popen(monkeypatch: pytest.MonkeyPatch):  # noqa: ANN201
    """Remplace ``Popen`` et ``taskkill`` ; renvoie l'enregistrement des appels."""
    rec: dict[str, object] = {"proc": FakeProc(), "kills": []}

    def fake_popen(args, **kw):  # noqa: ANN001, ANN003
        rec["args"], rec["kw"] = args, kw
        return rec["proc"]

    def fake_run(args, **kw):  # noqa: ANN001, ANN003
        rec["kills"].append(args)  # type: ignore[union-attr]
        rec["proc"].killed = True  # type: ignore[union-attr]
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(src_mod.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(src_mod.subprocess, "run", fake_run)
    return rec


def test_git_cli_builds_a_locked_down_command(popen: dict, tmp_path: Path) -> None:
    GitCli()("https://github.com/a/b.git", tmp_path / "d", 30.0)
    args = popen["args"]
    assert args[0] == "git"
    for opt in ("protocol.allow=never", "protocol.https.allow=always", "core.symlinks=false",
                "http.followRedirects=false", "http.proxy=", "credential.helper=", "filter.lfs.smudge=",
                "filter.lfs.process=", "--no-recurse-submodules", "--depth", "--no-tags"):
        assert opt in args
    i = args.index("--")
    assert args[i + 1:] == ["https://github.com/a/b.git", str(tmp_path / "d")]
    kw = popen["kw"]
    assert kw["shell"] is False
    env = kw["env"]
    assert env["GIT_TERMINAL_PROMPT"] == "0" and env["GIT_LFS_SKIP_SMUDGE"] == "1"
    assert env["GIT_CONFIG_NOSYSTEM"] == "1" and env["GIT_CONFIG_GLOBAL"] == src_mod.os.devnull


def test_git_cli_kills_the_tree_on_timeout(popen: dict, tmp_path: Path) -> None:
    popen["proc"] = FakeProc(polls=10)
    ticks = iter([0.0, 0.5, 2.0])
    with pytest.raises(SourceError, match="délai"):
        GitCli(poll_s=0.01, now=lambda: next(ticks))("https://github.com/a/b.git", tmp_path, 1.0)
    assert popen["kills"] and popen["kills"][0][:3] == ["taskkill", "/T", "/F"]


def test_git_cli_kills_the_tree_when_repo_grows_too_big(popen: dict, tmp_path: Path) -> None:
    (tmp_path / "blob").write_bytes(b"\0" * 2000)
    popen["proc"] = FakeProc(polls=10)
    with pytest.raises(SourceError, match="volumineux"):
        GitCli(max_bytes=1000, poll_s=0.01, now=lambda: 0.0)("https://github.com/a/b.git", tmp_path, 60.0)
    assert popen["kills"]


def test_git_cli_missing_binary(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def boom(*a, **k):  # noqa: ANN002, ANN003
        raise FileNotFoundError("git")

    monkeypatch.setattr(src_mod.subprocess, "Popen", boom)
    with pytest.raises(SourceError, match="introuvable"):
        GitCli()("https://github.com/a/b.git", tmp_path / "d", 1.0)


def test_git_cli_nonzero_exit_is_an_error(popen: dict, tmp_path: Path) -> None:
    popen["proc"] = FakeProc(code=128)
    with pytest.raises(SourceError, match="128"):
        GitCli()("https://github.com/a/b.git", tmp_path / "d", 1.0)


def test_concurrent_clones_are_refused_with_busy(tmp_path: Path) -> None:
    store = SourceStore(tmp_path / "s", FakeClock(FIXTURE_NOW), git=FakeGit())
    store._clones.acquire()  # noqa: SLF001
    store._clones.acquire()  # noqa: SLF001
    with pytest.raises(SourceBusyError):
        store.from_git("https://github.com/acme/demo")


def test_concurrent_zips_are_refused_with_busy(store: SourceStore) -> None:
    store._zips.acquire()  # noqa: SLF001
    store._zips.acquire()  # noqa: SLF001
    with pytest.raises(SourceBusyError):
        store.from_zip(_zip({"a": "x"}), "x.zip")


def test_failed_cleanup_never_hides_the_original_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = SourceStore(tmp_path / "s", FakeClock(FIXTURE_NOW), git=FakeGit(fail="clonage impossible"))

    def locked(path: Path) -> None:
        raise PermissionError("fichier tenu")

    monkeypatch.setattr(src_mod, "_rmtree", locked)
    with pytest.raises(SourceError, match="clonage impossible"):
        store.from_git("https://github.com/acme/demo")


def test_failed_prune_keeps_the_new_source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = SourceStore(tmp_path / "s", FakeClock(FIXTURE_NOW), git=FakeGit(), limits=SourceLimits(keep_trees=1))
    store.from_zip(_zip({"a": "1"}), "1.zip")
    real = src_mod._rmtree  # noqa: SLF001

    def flaky(path: Path) -> None:
        if path.name.startswith("src-"):
            raise PermissionError("fichier tenu")
        real(path)

    monkeypatch.setattr(src_mod, "_rmtree", flaky)
    rec = store.from_zip(_zip({"a": "2"}), "2.zip")
    assert store.get(rec["source_id"]) is not None


# --- Zip -------------------------------------------------------------------------------------

def test_from_zip_extracts_and_scans(store: SourceStore) -> None:
    data = _zip({"demo-main/Dockerfile": "FROM python:3.11", "demo-main/.github/workflows/ci.yml": "on: push",
                 "demo-main/requirements.txt": "x", "demo-main/k8s/app.yml": DEPLOY, "demo-main/docs/": ""})
    rec = store.from_zip(data, "demo-main.zip")
    s = rec["summary"]
    assert rec["kind"] == "zip" and rec["origin"] == "demo-main.zip"
    assert s["files"] == 4
    assert s["ci_workflows"] == ["demo-main/.github/workflows/ci.yml"]
    assert s["dockerfiles"] == ["demo-main/Dockerfile"]
    assert s["dependency_files"] == ["demo-main/requirements.txt"]
    assert s["deployments"][0]["name"] == "prediction-api"


@pytest.mark.parametrize("name", ["../evil.txt", "a/../../evil.txt", "/abs.txt", "C:/win.txt", "C:evil",
                                  "a\\..\\..\\evil.txt", "a/b:stream", "a/CON", "a/nul.txt"])
def test_from_zip_refuses_path_escapes(store: SourceStore, tmp_path: Path, name: str) -> None:
    with pytest.raises(SourceError):
        store.from_zip(_zip({"ok.txt": "x", name: "pwn"}), "x.zip")
    assert not (tmp_path / "evil.txt").exists()
    assert store.list_sources() == []


def test_from_zip_refuses_symlinks(store: SourceStore) -> None:
    with pytest.raises(SourceError, match="lien"):
        store.from_zip(_zip({"ok.txt": "x"}, symlink="link"), "x.zip")


def test_from_zip_refuses_duplicates(store: SourceStore) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf, pytest.warns(UserWarning):
        zf.writestr("a.txt", "1")
        zf.writestr("a.txt", "2")
    with pytest.raises(SourceError, match="double"):
        store.from_zip(buf.getvalue(), "x.zip")


def test_from_zip_refuses_encrypted(store: SourceStore) -> None:
    data = bytearray(_zip({"a.txt": "x"}))
    # Bit 0 du drapeau général dans l'en-tête local et le répertoire central → membre chiffré.
    for sig in (b"PK\x03\x04", b"PK\x01\x02"):
        i = data.index(sig)
        off = i + (6 if sig == b"PK\x03\x04" else 8)
        data[off] |= 0x01
    with pytest.raises(SourceError, match="chiffr"):
        store.from_zip(bytes(data), "x.zip")


def test_from_zip_bounds_total_size_while_streaming(tmp_path: Path) -> None:
    store = SourceStore(tmp_path / "s", FakeClock(FIXTURE_NOW), git=FakeGit(),
                        limits=SourceLimits(max_total_bytes=1000))
    with pytest.raises(SourceError, match="taille"):
        store.from_zip(_zip({"big.bin": b"\0" * 5000}), "x.zip")  # bombe : très compressible
    assert store.list_sources() == []


def test_from_zip_bounds_member_count_and_archive_size(tmp_path: Path) -> None:
    store = SourceStore(tmp_path / "s", FakeClock(FIXTURE_NOW), git=FakeGit(),
                        limits=SourceLimits(max_files=2, max_archive_bytes=10_000))
    with pytest.raises(SourceError, match="fichiers"):
        store.from_zip(_zip({f"{i}.txt": "x" for i in range(3)}), "x.zip")
    with pytest.raises(SourceError, match="archive"):
        store.from_zip(b"\0" * 10_001, "x.zip")


def test_from_zip_refuses_garbage_and_names(store: SourceStore) -> None:
    with pytest.raises(SourceError, match="zip"):
        store.from_zip(b"not a zip", "x.zip")
    with pytest.raises(SourceError, match="zip"):
        store.from_zip(_zip({"a": "x"}), "x.tar")


def test_origin_of_zip_is_sanitised(store: SourceStore) -> None:
    rec = store.from_zip(_zip({"a.txt": "x"}), "..\\..\\<evil> name.zip")
    assert rec["origin"] == "_evil__name.zip"


def test_store_prunes_old_trees_but_keeps_summaries(tmp_path: Path) -> None:
    store = SourceStore(tmp_path / "s", FakeClock(FIXTURE_NOW), git=FakeGit(), limits=SourceLimits(keep_trees=2))
    ids = [store.from_zip(_zip({"a.txt": str(i)}), f"{i}.zip")["source_id"] for i in range(3)]
    assert not (tmp_path / "s" / ids[0]).exists()
    assert (tmp_path / "s" / ids[2]).exists()
    assert store.get(ids[0]) is not None and len(store.list_sources()) == 3


def test_get_refuses_odd_ids(store: SourceStore) -> None:
    assert store.get("../x") is None
    assert store.get("src-000000000000") is None


# --- Résumé ----------------------------------------------------------------------------------

def test_scan_tree_is_deterministic_and_bounded(tmp_path: Path) -> None:
    root = tmp_path / "r"
    (root / "a").mkdir(parents=True)
    (root / "a" / "x.py").write_text("print(1)", encoding="utf-8")
    (root / "b.PY").write_text("x", encoding="utf-8")
    (root / "Jenkinsfile").write_text("x", encoding="utf-8")
    (root / ".gitlab-ci.yml").write_text("x", encoding="utf-8")
    (root / "deploy.yaml").write_text("kind: StatefulSet\nmetadata:\n  name: db\n", encoding="utf-8")
    (root / "huge.yaml").write_bytes(b"kind: Deployment\nmetadata:\n  name: big\n" + b"#" * 2_000_000)
    s = scan_tree(root)
    assert s["files"] == 6
    assert s["languages"] == [{"ext": ".py", "files": 2}, {"ext": ".yaml", "files": 2}, {"ext": ".yml", "files": 1}]
    assert s["ci_workflows"] == [".gitlab-ci.yml", "Jenkinsfile"]
    assert s["deployments"] == [{"kind": "StatefulSet", "name": "db", "namespace": None, "path": "deploy.yaml"}]
    assert scan_tree(root) == s
