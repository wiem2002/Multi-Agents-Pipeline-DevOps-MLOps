"""Entrée sûre de A7 (safe_ingest) : URL Git et zip — sans réseau, bibliothèque standard seulement."""

from __future__ import annotations

import io
import stat
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import safe_ingest  # noqa: E402
from safe_ingest import (  # noqa: E402
    IngestError,
    clone,
    git_clone_args,
    repo_name,
    safe_extract_zip,
    safe_rmtree,
    tree_size,
    validate_git_url,
)


def _zip(entries: dict[str, str], symlink: bool = False) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for k, v in entries.items():
            zf.writestr(k, v)
        if symlink:
            info = zipfile.ZipInfo("link")
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(info, "/etc/passwd")
    return buf.getvalue()


def test_valid_url_and_repo_name() -> None:
    url = validate_git_url("https://github.com/techiescamp/mlops-for-devops")
    assert url == "https://github.com/techiescamp/mlops-for-devops.git"
    assert repo_name(url) == "techiescamp/mlops-for-devops"
    assert repo_name(validate_git_url("https://github.com/acme/widget.git")) == "acme/widget"  # ancien bug rstrip


@pytest.mark.parametrize("url", ["file:///C:/x", "--upload-pack=calc", "http://github.com/a/b", "https://evil.io/a/b",
                                 "https://u:p@github.com/a/b", "https://github.com/a/b/tree/x", "ssh://github.com/a/b",
                                 "", None])
def test_bad_urls_refused(url: object) -> None:
    with pytest.raises(IngestError):
        validate_git_url(url)


def test_clone_args_put_url_after_double_dash(tmp_path: Path) -> None:
    args = git_clone_args("https://github.com/a/b.git", tmp_path)
    assert args[args.index("--") + 1:] == ["https://github.com/a/b.git", str(tmp_path)]
    assert "protocol.allow=never" in args


def test_extract_ok(tmp_path: Path) -> None:
    assert safe_extract_zip(_zip({"p/a.txt": "1", "p/b/c.yml": "2", "p/d/": ""}), tmp_path) == 2
    assert (tmp_path / "p" / "b" / "c.yml").read_text(encoding="utf-8") == "2"


@pytest.mark.parametrize("name", ["../evil", "a/../../evil", "/abs", "C:/x", "a\\..\\..\\evil", "a:b", "CON"])
def test_extract_refuses_escapes(tmp_path: Path, name: str) -> None:
    dest = tmp_path / "d"
    dest.mkdir()
    with pytest.raises(IngestError):
        safe_extract_zip(_zip({"ok": "1", name: "x"}), dest)
    assert not (tmp_path / "evil").exists() and list(dest.iterdir()) == []


def test_extract_refuses_symlink_bomb_and_garbage(tmp_path: Path) -> None:
    with pytest.raises(IngestError, match="lien"):
        safe_extract_zip(_zip({"a": "1"}, symlink=True), tmp_path)
    with pytest.raises(IngestError, match="taille"):
        safe_extract_zip(_zip({"big": "0" * 10_000}), tmp_path, max_total_bytes=1000)
    with pytest.raises(IngestError, match="fichiers"):
        safe_extract_zip(_zip({str(i): "x" for i in range(4)}), tmp_path, max_files=3)
    with pytest.raises(IngestError, match="lourde"):
        safe_extract_zip(b"0" * 100, tmp_path, max_archive_bytes=10)
    with pytest.raises(IngestError, match="illisible"):
        safe_extract_zip(b"nope", tmp_path)


def test_extract_refuses_file_and_folder_homonyms(tmp_path: Path) -> None:
    with pytest.raises(IngestError, match="corrompue"):
        safe_extract_zip(_zip({"a": "1", "a/b": "2"}), tmp_path)


class _Proc:
    def __init__(self, polls: int = 0, code: int = 0) -> None:
        self.polls, self.code, self.pid, self.killed = polls, code, 7, False

    def wait(self, timeout: float | None = None) -> int:
        if self.polls > 0 and not self.killed:
            self.polls -= 1
            raise safe_ingest.subprocess.TimeoutExpired("git", timeout or 0)
        return self.code


@pytest.fixture
def fake_git(monkeypatch: pytest.MonkeyPatch) -> dict:
    rec: dict = {"proc": _Proc(), "kills": []}
    monkeypatch.setattr(safe_ingest.subprocess, "Popen", lambda args, **kw: rec.setdefault("args", args) and rec["proc"])

    def run(args, **kw):  # noqa: ANN001, ANN003
        rec["kills"].append(args)
        rec["proc"].killed = True
        return safe_ingest.subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(safe_ingest.subprocess, "run", run)
    return rec


def test_clone_ok_and_hardened(fake_git: dict, tmp_path: Path) -> None:
    clone("https://github.com/a/b.git", tmp_path)
    assert "--no-recurse-submodules" in fake_git["args"] and "filter.lfs.smudge=" in fake_git["args"]
    assert safe_ingest.git_env()["GIT_LFS_SKIP_SMUDGE"] == "1"


def test_clone_timeout_and_size_kill_the_tree(fake_git: dict, tmp_path: Path) -> None:
    fake_git["proc"] = _Proc(polls=5)
    ticks = iter([0.0, 5.0])
    with pytest.raises(IngestError, match="délai"):
        clone("https://github.com/a/b.git", tmp_path, timeout_s=1, poll_s=0.01, now=lambda: next(ticks))
    assert fake_git["kills"]
    (tmp_path / "big").write_bytes(b"\0" * 500)
    fake_git["proc"] = _Proc(polls=5)
    with pytest.raises(IngestError, match="volumineux"):
        clone("https://github.com/a/b.git", tmp_path, max_bytes=100, poll_s=0.01, now=lambda: 0.0)


def test_clone_errors(fake_git: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_git["proc"] = _Proc(code=128)
    with pytest.raises(IngestError, match="128"):
        clone("https://github.com/a/b.git", tmp_path)

    def boom(*a, **k):  # noqa: ANN002, ANN003
        raise FileNotFoundError("git")

    monkeypatch.setattr(safe_ingest.subprocess, "Popen", boom)
    with pytest.raises(IngestError, match="introuvable"):
        clone("https://github.com/a/b.git", tmp_path)


def test_clone_rejects_too_many_files_after_the_fact(fake_git: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(safe_ingest, "MAX_FILES", 1)
    (tmp_path / "a").write_text("1", encoding="utf-8")
    (tmp_path / "b").write_text("2", encoding="utf-8")
    with pytest.raises(IngestError, match="trop"):
        clone("https://github.com/a/b.git", tmp_path)


def test_tree_size_and_rmtree(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    ro = tmp_path / ".git" / "pack"
    ro.write_text("x", encoding="utf-8")
    ro.chmod(stat.S_IREAD)
    (tmp_path / "f.txt").write_text("abc", encoding="utf-8")
    assert tree_size(tmp_path) == (1, 3)
    safe_rmtree(tmp_path)
    assert not tmp_path.exists()
    safe_rmtree(tmp_path)  # absent : sans erreur
