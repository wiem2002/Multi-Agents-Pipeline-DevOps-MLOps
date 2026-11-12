"""Entrée sûre d'un projet pour A7 : URL Git validée et archive zip extraite sans échappement (D-045, A5).

Corrige les deux failles de ``/api/clone-repo`` et ``/api/upload-zip`` :
- Git : seule ``https://github.com/<owner>/<repo>`` est acceptée (pas de ``file://``, ``ssh``, ``--option``,
  identifiants, autre hôte) ; ``--`` sépare toujours les options de l'URL ; protocoles non https interdits ;
- zip : chemins absolus, ``..``, lecteurs, flux NTFS, noms réservés, liens symboliques, membres chiffrés et
  doublons refusés ; taille d'archive, nombre de fichiers et taille décompressée bornés (comptée à la copie).

Bibliothèque standard seulement.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
import time
import zipfile
import zlib
from collections.abc import Callable
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import Any

__all__ = ["ALLOWED_HOSTS", "MAX_ARCHIVE_BYTES", "IngestError", "clone", "git_clone_args", "git_env", "normalize_rel_path", "repo_name",
           "safe_extract_zip", "safe_rmtree", "tree_size", "validate_git_url"]

_ZIP_ERRORS = (zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError, EOFError, OSError)

ALLOWED_HOSTS = ("github.com",)
MAX_ARCHIVE_BYTES = 100 * 1024 * 1024
MAX_TOTAL_BYTES = 400 * 1024 * 1024
MAX_FILES = 20_000

_SEG = r"[A-Za-z0-9](?:[A-Za-z0-9_.-]{0,98}[A-Za-z0-9_])?"
_GIT_URL = re.compile(rf"^https://(?P<host>[a-z0-9.-]+)/(?P<owner>{_SEG})/(?P<repo>{_SEG})/?$")
_RESERVED = frozenset({"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))})
_BAD_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')
_CHUNK = 64 * 1024


class IngestError(ValueError):
    """Entrée refusée ; le message est sûr à renvoyer au client."""


def validate_git_url(url: object, allowed_hosts: tuple[str, ...] = ALLOWED_HOSTS) -> str:
    """URL canonique ``https://hôte/owner/repo.git`` ou ``IngestError``."""
    if not isinstance(url, str) or len(url) > 300:
        raise IngestError("URL Git invalide")
    m = _GIT_URL.fullmatch(url.strip())
    if m is None:
        raise IngestError("URL Git refusée : https://github.com/<propriétaire>/<dépôt> attendu")
    if m["host"] not in allowed_hosts:
        raise IngestError(f"hôte Git non autorisé (autorisés : {', '.join(allowed_hosts)})")
    owner, repo = m["owner"], m["repo"].removesuffix(".git")
    if not repo or ".." in owner or ".." in repo:
        raise IngestError("URL Git refusée : propriétaire ou dépôt invalide")
    return f"https://{m['host']}/{owner}/{repo}.git"


def repo_name(canonical_url: str) -> str:
    """``owner/repo`` depuis une URL canonique (sans ``rstrip`` qui mangerait des lettres)."""
    return "/".join(canonical_url.removesuffix(".git").split("/")[-2:])


def normalize_rel_path(path: str | Path | None) -> str:
    """Normalise un chemin relatif en style POSIX forward slashes, sans ./ initial ni double slash."""
    if not path:
        return ""
    p = str(path).replace("\\", "/").strip()
    p = re.sub(r"^(\./)+", "", p)
    p = re.sub(r"/+", "/", p)
    return p


def git_clone_args(canonical_url: str, dest: Path) -> list[str]:
    """Commande ``git clone`` verrouillée : https seul, sans redirection, identifiants, proxy, hooks, LFS ni sous-modules.

    Même règle que ``orchestrator.sources.git_args`` (copie volontaire : chaque agent reste installable seul).
    """
    tls = ["-c", "http.sslBackend=schannel"] if os.name == "nt" else []
    return ["git", *tls,
            "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
            "-c", "http.followRedirects=false", "-c", "http.proxy=", "-c", "core.symlinks=false",
            "-c", "credential.helper=", "-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}",
            "-c", "filter.lfs.smudge=", "-c", "filter.lfs.process=", "-c", "filter.lfs.required=false",
            "clone", "--depth", "2", "--single-branch", "--no-tags", "--no-recurse-submodules", "--quiet",
            "--", canonical_url, str(dest)]


def git_env() -> dict[str, str]:
    """Ni invite, ni configuration système ou globale de l'utilisateur, ni LFS."""
    return {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "GIT_ASKPASS": "",
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_LFS_SKIP_SMUDGE": "1"}


def safe_rmtree(path: Path) -> None:
    """Supprime un arbre, fichiers en lecture seule de ``.git`` compris (Windows) ; au mieux, sans lever."""

    def unlock(fn: Callable[..., Any], p: str, *_: Any) -> None:
        try:
            os.chmod(p, stat.S_IWRITE)
        except Exception:
            pass
        try:
            fn(p)
        except Exception:
            pass

    if path.exists():
        import gc
        gc.collect()
        for _ in range(3):
            try:
                if sys.version_info >= (3, 12):
                    shutil.rmtree(path, onexc=unlock)
                else:
                    shutil.rmtree(path, onerror=unlock)
                break
            except OSError:
                gc.collect()
                time.sleep(0.05)


def tree_size(path: Path) -> tuple[int, int]:
    """(nombre de fichiers, octets) sous ``path``, ``.git`` exclu."""
    files = total = 0
    for dirpath, dirs, names in os.walk(path):
        dirs[:] = [d for d in dirs if d != ".git"]
        for n in names:
            try:
                total += os.lstat(os.path.join(dirpath, n)).st_size
                files += 1
            except OSError:
                pass
    return files, total


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, check=False)
    else:  # pragma: no cover
        proc.kill()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:  # pragma: no cover
        pass


def clone(canonical_url: str, dest: Path, *, timeout_s: float = 60.0, max_bytes: int = 2 * MAX_TOTAL_BYTES,
          poll_s: float = 0.5, now: Callable[[], float] = time.monotonic) -> None:
    """Clone en surveillant durée et taille ; au-delà, l'arbre de processus est tué → ``IngestError``."""
    try:
        proc = subprocess.Popen(git_clone_args(canonical_url, dest), stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, env=git_env(), shell=False)
    except OSError as exc:
        raise IngestError("clonage impossible : git introuvable sur ce poste") from exc
    deadline = now() + timeout_s
    while True:
        try:
            code = proc.wait(timeout=poll_s)
            break
        except subprocess.TimeoutExpired:
            if now() > deadline:
                _kill_tree(proc)
                raise IngestError(f"clonage interrompu : délai de {timeout_s:.0f} s dépassé") from None
            if tree_size(dest)[1] > max_bytes:
                _kill_tree(proc)
                raise IngestError("clonage interrompu : dépôt trop volumineux") from None
    if code != 0:
        raise IngestError(f"clonage impossible (git code {code}) : dépôt introuvable ou privé")
    files, total = tree_size(dest)
    if files > MAX_FILES or total > MAX_TOTAL_BYTES:
        raise IngestError("dépôt refusé : trop de fichiers ou trop volumineux")


def _safe_member(name: str) -> PurePosixPath | None:
    n = name.replace("\\", "/")
    if "__MACOSX" in n or ".DS_Store" in n:
        return None
    if n.startswith("/") or re.match(r"^[A-Za-z]:", n):
        raise IngestError(f"archive refusée : chemin absolu ({name[:80]!r})")
    parts = [p for p in n.split("/") if p not in ("", ".")]
    for p in parts:
        if p == ".." or _BAD_CHARS.search(p) or p.endswith((" ", ".")):
            raise IngestError(f"archive refusée : chemin invalide ({name[:80]!r})")
        if p.split(".")[0].lower() in _RESERVED:
            raise IngestError(f"archive refusée : nom réservé ({name[:80]!r})")
    if not parts or n.endswith("/"):
        return None
    return PurePosixPath(*parts)


def safe_extract_zip(data: bytes, dest: Path, *, max_archive_bytes: int = MAX_ARCHIVE_BYTES,
                     max_total_bytes: int = MAX_TOTAL_BYTES, max_files: int = MAX_FILES) -> int:
    """Extrait ``data`` dans ``dest`` (qui doit exister) ; renvoie le nombre de fichiers, ou ``IngestError``.

    Tout est vérifié **avant** la première écriture, sauf la taille réelle, comptée pendant la copie.
    """
    if len(data) > max_archive_bytes:
        raise IngestError(f"archive trop lourde (max {max_archive_bytes // (1024 * 1024)} Mo)")
    try:
        zf = zipfile.ZipFile(BytesIO(data))
    except _ZIP_ERRORS as exc:
        raise IngestError("archive zip illisible") from exc
    with zf:
        plan: list[tuple[zipfile.ZipInfo, PurePosixPath]] = []
        seen: set[str] = set()
        for info in zf.infolist():
            if info.flag_bits & 0x1:
                raise IngestError("archive refusée : membre chiffré")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise IngestError("archive refusée : lien symbolique interdit")
            rel = _safe_member(info.filename)
            if rel is None:
                continue
            key = rel.as_posix().lower()
            if key in seen:
                continue
            seen.add(key)
            plan.append((info, rel))
        if len(plan) > max_files:
            raise IngestError(f"archive refusée : plus de {max_files} fichiers")
        if sum(i.file_size for i, _ in plan) > max_total_bytes:
            raise IngestError("archive refusée : taille décompressée trop grande")
        base = dest.resolve()
        written = 0
        try:
            for info, rel in plan:
                target = (dest / rel).resolve()
                if base not in target.parents:
                    raise IngestError("archive refusée : chemin hors du dossier")
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, open(target, "wb") as out:
                    while chunk := src.read(_CHUNK):
                        written += len(chunk)
                        if written > max_total_bytes:
                            raise IngestError("archive refusée : taille décompressée trop grande")
                        out.write(chunk)
        except _ZIP_ERRORS as exc:
            raise IngestError("archive refusée : corrompue ou non prise en charge") from exc
    return len(plan)
