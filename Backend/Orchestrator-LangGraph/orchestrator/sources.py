"""Entrée du workflow : dépôt Git (clonage borné) ou archive zip (extraction sûre) → résumé déterministe (D-045).

La source est un **contexte** montré à l'humain et comparé à la cible : elle n'élargit jamais le
catalogue des cibles, ne déclenche aucune mutation et n'est jamais exécutée (aucun script du dépôt
n'est lancé, aucun hook Git, liens symboliques refusés ou aplatis).

- Git : ``https://<hôte autorisé>/<owner>/<repo>`` seulement ; ``git clone --depth 1`` avec protocoles
  autres que https interdits, redirections refusées, aucun identifiant, ``--`` avant l'URL, délai borné ;
- zip : taille d'archive, nombre de membres et taille décompressée bornés (comptée pendant la copie,
  jamais crue sur l'en-tête) ; chemins absolus, ``..``, lecteurs, flux NTFS, noms réservés Windows,
  liens symboliques, membres chiffrés et doublons → refus de toute l'archive ;
- résumé : fichiers, extensions, workflows CI, Dockerfiles, fichiers de dépendances, objets
  Deployment/StatefulSet/DaemonSet déclarés (lecture par expressions régulières, sans exécuter le YAML).
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import shutil
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import zipfile
import zlib
from collections import Counter
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import Any

from a5.clock import Clock

__all__ = ["GitCli", "SourceBusyError", "SourceError", "SourceLimits", "SourceStore", "git_args", "git_env",
           "parse_git_url", "scan_tree"]

_log = logging.getLogger(__name__)
_MAX_INDEX = 5000
_ZIP_ERRORS = (zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError, EOFError, OSError)

_ID = re.compile(r"^src-[0-9a-f]{12}$")
_SEG = r"[A-Za-z0-9](?:[A-Za-z0-9_.-]{0,98}[A-Za-z0-9_])?"
_GIT_URL = re.compile(rf"^https://(?P<host>[a-z0-9.-]+)/(?P<owner>{_SEG})/(?P<repo>{_SEG})/?$")
_RESERVED = frozenset({"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))})
_BAD_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')
_KIND = re.compile(r"(?m)^kind:\s*[\"']?(Deployment|StatefulSet|DaemonSet)[\"']?\s*$")
_META = re.compile(r"(?m)^metadata:\s*\n((?:[ \t]+.*\n?|\s*\n)*)")
_FIELD = r"(?m)^[ \t]{{2}}{0}:\s*[\"']?([a-z0-9](?:[-a-z0-9]{{0,61}}[a-z0-9])?)[\"']?\s*$"
_NAME, _NAMESPACE = re.compile(_FIELD.format("name")), re.compile(_FIELD.format("namespace"))
_DEP_FILES = frozenset({"requirements.txt", "pyproject.toml", "setup.py", "package.json", "go.mod", "pom.xml",
                        "build.gradle", "cargo.toml", "environment.yml", "pipfile"})
_MAX_LIST = 50
_MAX_YAML_SCAN = 1_000_000
_CHUNK = 64 * 1024

GitRunner = Callable[[str, Path, float], None]


class SourceError(ValueError):
    """Source refusée ; le message est sûr à renvoyer tel quel au client."""


class SourceBusyError(SourceError):
    """Trop d'entrées en cours (clonages ou archives) : réessayer plus tard (HTTP 429)."""


@dataclass(frozen=True)
class SourceLimits:
    """Bornes de l'entrée (valeurs par défaut adaptées à un dépôt de démonstration)."""

    max_archive_bytes: int = 50 * 1024 * 1024
    max_total_bytes: int = 200 * 1024 * 1024
    max_files: int = 20_000
    clone_timeout_s: float = 90.0
    keep_trees: int = 20


def parse_git_url(url: object, allowed_hosts: tuple[str, ...]) -> str:
    """URL canonique ``https://hôte/owner/repo.git`` ou ``SourceError`` (aucune autre forme acceptée)."""
    if not isinstance(url, str) or len(url) > 300:
        raise SourceError("URL Git invalide")
    m = _GIT_URL.fullmatch(url)
    if m is None:
        raise SourceError("URL Git refusée : https://<hôte>/<propriétaire>/<dépôt> attendu")
    if m["host"] not in allowed_hosts:
        raise SourceError(f"hôte Git non autorisé (autorisés : {', '.join(allowed_hosts)})")
    owner, repo = m["owner"], m["repo"].removesuffix(".git")
    if not repo or ".." in owner or ".." in repo:
        raise SourceError("URL Git refusée : propriétaire ou dépôt invalide")
    return f"https://{m['host']}/{owner}/{repo}.git"


def git_args(url: str, dest: Path) -> list[str]:
    """Commande ``git clone`` verrouillée : https seul, sans redirection, identifiants, proxy, hooks, LFS ni sous-modules."""
    tls = ["-c", "http.sslBackend=schannel"] if os.name == "nt" else []  # config système ignorée : magasin Windows
    return ["git", *tls,
            "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
            "-c", "http.followRedirects=false", "-c", "http.proxy=", "-c", "core.symlinks=false",
            "-c", "credential.helper=", "-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}",
            "-c", "filter.lfs.smudge=", "-c", "filter.lfs.process=", "-c", "filter.lfs.required=false",
            "clone", "--depth", "1", "--single-branch", "--no-tags", "--no-recurse-submodules", "--quiet",
            "--", url, str(dest)]


def git_env() -> dict[str, str]:
    """Environnement du clonage : ni invite, ni configuration système ou globale de l'utilisateur, ni LFS."""
    return {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "GIT_ASKPASS": "",
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_LFS_SKIP_SMUDGE": "1"}


def _du(path: Path) -> int:
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(dirpath, f)).st_size
            except OSError:
                pass
    return total


def _kill_tree(proc: subprocess.Popen[bytes]) -> None:
    """Tue git **et ses enfants** (``git-remote-https`` survit à ``kill`` seul sous Windows)."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True, check=False)
    else:  # pragma: no cover - poste Windows
        proc.kill()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:  # pragma: no cover - processus récalcitrant, abandonné
        pass


class GitCli:
    """Clonage par le binaire ``git`` (liste d'arguments, jamais de shell) ; taille et durée surveillées **pendant**
    le clonage : au-delà, l'arbre de processus est tué."""

    def __init__(self, max_bytes: int | None = None, *, poll_s: float = 0.5,
                 now: Callable[[], float] = time.monotonic) -> None:
        self.max_bytes = max_bytes
        self.poll_s = poll_s
        self.now = now

    def __call__(self, url: str, dest: Path, timeout_s: float) -> None:
        try:
            proc = subprocess.Popen(git_args(url, dest), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    env=git_env(), shell=False)
        except OSError as exc:
            raise SourceError("clonage impossible : git introuvable sur ce poste") from exc
        deadline = self.now() + timeout_s
        while True:
            try:
                code = proc.wait(timeout=self.poll_s)
                break
            except subprocess.TimeoutExpired:
                if self.now() > deadline:
                    _kill_tree(proc)
                    raise SourceError(f"clonage interrompu : délai de {timeout_s:.0f} s dépassé") from None
                if self.max_bytes is not None and _du(dest) > self.max_bytes:
                    _kill_tree(proc)
                    raise SourceError("clonage interrompu : dépôt trop volumineux") from None
        if code != 0:
            raise SourceError(f"clonage impossible (git code {code}) : dépôt introuvable ou privé")


def _rmtree_quiet(path: Path) -> None:
    """Nettoyage « au mieux » : un fichier encore tenu (Windows) ne masque jamais l'erreur d'origine."""
    try:
        _rmtree(path)
    except OSError:
        _log.warning("nettoyage incomplet de %s", path)


def _rmtree(path: Path) -> None:
    """Supprime un arbre, y compris les fichiers en lecture seule de ``.git`` sous Windows."""

    def unlock(fn: Callable[..., Any], p: str, *_: Any) -> None:
        os.chmod(p, stat.S_IWRITE)
        fn(p)

    if not path.exists():
        return
    if sys.version_info >= (3, 12):  # pragma: no cover - venv 3.11
        shutil.rmtree(path, onexc=unlock)
    else:
        shutil.rmtree(path, onerror=unlock)


def _safe_member(name: str) -> PurePosixPath | None:
    """Chemin relatif sûr d'un membre zip ; ``None`` pour un dossier ; ``SourceError`` sinon."""
    n = name.replace("\\", "/")
    if n.startswith("/") or re.match(r"^[A-Za-z]:", n):
        raise SourceError(f"archive refusée : chemin absolu ({name[:80]!r})")
    parts = [p for p in n.split("/") if p not in ("", ".")]
    for p in parts:
        if p == ".." or _BAD_CHARS.search(p) or p.endswith((" ", ".")):
            raise SourceError(f"archive refusée : chemin invalide ({name[:80]!r})")
        if p.split(".")[0].lower() in _RESERVED:
            raise SourceError(f"archive refusée : nom réservé ({name[:80]!r})")
    if not parts or n.endswith("/"):
        return None
    return PurePosixPath(*parts)


def _sanitize_name(filename: str) -> str:
    base = re.split(r"[\\/]", filename)[-1]
    return re.sub(r"[^A-Za-z0-9._-]", "_", base)[:100] or "archive.zip"


def _walk(root: Path) -> list[Path]:
    """Fichiers réguliers sous ``root`` (``.git`` ignoré, liens jamais suivis), triés."""
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d != ".git")
        for f in filenames:
            p = Path(dirpath) / f
            if p.is_file() and not p.is_symlink():
                out.append(p)
    return sorted(out, key=lambda p: p.relative_to(root).as_posix())


def _workloads(text: str, rel: str) -> list[dict[str, Any]]:
    found = []
    for doc in re.split(r"(?m)^---\s*$", text):
        kind = _KIND.search(doc)
        meta = _META.search(doc)
        if kind is None or meta is None:
            continue
        name = _NAME.search(meta.group(1))
        if name is None:
            continue
        ns = _NAMESPACE.search(meta.group(1))
        found.append({"kind": kind.group(1), "name": name.group(1), "namespace": ns.group(1) if ns else None,
                      "path": rel})
    return found


def scan_tree(root: Path) -> dict[str, Any]:
    """Résumé déterministe d'un arbre de fichiers (aucun fichier n'est exécuté)."""
    files = _walk(root)
    exts: Counter[str] = Counter()
    ci, docker, deps, workloads = [], [], [], []
    total = 0
    for p in files:
        rel = p.relative_to(root).as_posix()
        low = p.name.lower()
        size = p.stat().st_size
        total += size
        if p.suffix:
            exts[p.suffix.lower()] += 1
        if (re.search(r"(^|/)\.github/workflows/[^/]+\.ya?ml$", rel) or low == ".gitlab-ci.yml"
                or low == "jenkinsfile" or rel.lower() == ".circleci/config.yml"):
            ci.append(rel)
        if low == "dockerfile" or low.startswith("dockerfile.") or low.endswith(".dockerfile"):
            docker.append(rel)
        if low in _DEP_FILES:
            deps.append(rel)
        if p.suffix.lower() in (".yaml", ".yml") and size <= _MAX_YAML_SCAN:
            workloads.extend(_workloads(p.read_text(encoding="utf-8", errors="replace"), rel))
    languages = [{"ext": e, "files": c} for e, c in sorted(exts.items(), key=lambda kv: (-kv[1], kv[0]))[:10]]
    # Index compact de TOUS les workloads (borné) : le contrôle de la cible ne dépend pas de la liste affichée.
    index = sorted({f"{w['namespace'] or '*'}/{w['name']}" for w in workloads})
    return {
        "files": len(files),
        "total_bytes": total,
        "languages": languages,
        "ci_workflows": ci[:_MAX_LIST],
        "dockerfiles": docker[:_MAX_LIST],
        "dependency_files": deps[:_MAX_LIST],
        "deployments": workloads[:_MAX_LIST],
        "workload_index": index[:_MAX_INDEX],
        "workload_index_truncated": len(index) > _MAX_INDEX,
    }


class SourceStore:
    """Sources reçues (arbre sur disque + résumé en SQLite) ; un identifiant opaque ``src-<hex>`` par source."""

    def __init__(self, root: Path, clock: Clock, *, git: GitRunner | None = None,
                 allowed_hosts: tuple[str, ...] = ("github.com",), limits: SourceLimits | None = None) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.clock = clock
        self.allowed_hosts = tuple(allowed_hosts)
        self.limits = limits or SourceLimits()
        # .git compris pendant le clonage : la borne est vérifiée à nouveau, sans .git, après coup.
        self.git: GitRunner = git if git is not None else GitCli(max_bytes=2 * self.limits.max_total_bytes)
        self._db = self.root / "sources.db"
        self._lock = threading.Lock()
        self._clones = threading.BoundedSemaphore(2)
        self._zips = threading.BoundedSemaphore(2)
        with closing(sqlite3.connect(self._db)) as conn, conn:
            conn.execute("CREATE TABLE IF NOT EXISTS sources (source_id TEXT PRIMARY KEY, kind TEXT NOT NULL,"
                         " origin TEXT NOT NULL, created_at TEXT NOT NULL, summary TEXT NOT NULL)")

    # --- entrées -------------------------------------------------------------------------------

    def from_git(self, url: object) -> dict[str, Any]:
        canonical = parse_git_url(url, self.allowed_hosts)
        if not self._clones.acquire(blocking=False):
            raise SourceBusyError("deux clonages sont déjà en cours, réessayer plus tard")
        try:
            return self._ingest("git", canonical, lambda dest: self.git(canonical, dest, self.limits.clone_timeout_s))
        finally:
            self._clones.release()

    def from_zip(self, data: bytes | bytearray, filename: str) -> dict[str, Any]:
        if len(data) > self.limits.max_archive_bytes:
            raise SourceError(f"archive trop lourde (max {self.limits.max_archive_bytes // (1024 * 1024)} Mo)")
        if not filename.lower().endswith(".zip"):
            raise SourceError("seules les archives .zip sont acceptées")
        if not self._zips.acquire(blocking=False):
            raise SourceBusyError("deux archives sont déjà en cours de traitement, réessayer plus tard")
        try:
            try:
                zf = zipfile.ZipFile(BytesIO(data))
            except _ZIP_ERRORS as exc:
                raise SourceError("archive zip illisible") from exc
            with zf:
                return self._ingest("zip", _sanitize_name(filename), lambda dest: self._extract(zf, dest))
        finally:
            self._zips.release()

    def _extract(self, zf: zipfile.ZipFile, dest: Path) -> None:
        lim = self.limits
        infos = zf.infolist()
        plan: list[tuple[zipfile.ZipInfo, PurePosixPath]] = []
        seen: set[str] = set()
        for info in infos:
            if info.flag_bits & 0x1:
                raise SourceError("archive refusée : membre chiffré")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise SourceError("archive refusée : lien symbolique")
            rel = _safe_member(info.filename)
            if rel is None:
                continue
            key = rel.as_posix().lower()
            if key in seen:
                raise SourceError("archive refusée : fichier en double")
            seen.add(key)
            plan.append((info, rel))
        if len(plan) > lim.max_files:
            raise SourceError(f"archive refusée : plus de {lim.max_files} fichiers")
        if sum(i.file_size for i, _ in plan) > lim.max_total_bytes:
            raise SourceError("archive refusée : taille décompressée trop grande")
        written = 0
        base = dest.resolve()
        try:
            for info, rel in plan:
                target = (dest / rel).resolve()
                if base not in target.parents:  # défense en profondeur : jamais hors de la destination
                    raise SourceError("archive refusée : chemin hors du dossier")
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, open(target, "xb") as out:
                    while chunk := src.read(_CHUNK):
                        written += len(chunk)
                        if written > lim.max_total_bytes:  # compté réellement : un en-tête menteur ne passe pas
                            raise SourceError("archive refusée : taille décompressée trop grande")
                        out.write(chunk)
        except _ZIP_ERRORS as exc:  # CRC faux, compression inconnue, fichier et dossier homonymes, chemin trop long…
            raise SourceError("archive refusée : corrompue ou non prise en charge") from exc

    def _ingest(self, kind: str, origin: str, fill: Callable[[Path], None]) -> dict[str, Any]:
        source_id = f"src-{secrets.token_hex(6)}"
        dest = self.root / source_id
        dest.mkdir()
        try:
            fill(dest)
            _rmtree(dest / ".git")
            files = _walk(dest)
            if len(files) > self.limits.max_files:
                raise SourceError(f"dépôt refusé : plus de {self.limits.max_files} fichiers")
            if sum(p.stat().st_size for p in files) > self.limits.max_total_bytes:
                raise SourceError("dépôt refusé : taille trop grande")
            summary = scan_tree(dest)
        except Exception:
            _rmtree_quiet(dest)
            raise
        rec = {"source_id": source_id, "kind": kind, "origin": origin,
               "created_at": self.clock.now().isoformat().replace("+00:00", "Z"), "summary": summary}
        with self._lock, closing(sqlite3.connect(self._db)) as conn, conn:
            conn.execute("INSERT INTO sources VALUES (?, ?, ?, ?, ?)",
                         (source_id, kind, origin, rec["created_at"], json.dumps(summary, ensure_ascii=False)))
            old = conn.execute("SELECT source_id FROM sources ORDER BY rowid DESC LIMIT -1 OFFSET ?",
                               (self.limits.keep_trees,)).fetchall()
        # Hors verrou : garde les ``keep_trees`` derniers arbres sur disque ; les résumés restent consultables.
        for (sid,) in old:
            if _ID.fullmatch(sid):
                _rmtree_quiet(self.root / sid)
        return rec

    # --- lecture -------------------------------------------------------------------------------

    @staticmethod
    def _row(r: tuple[str, str, str, str, str]) -> dict[str, Any]:
        return {"source_id": r[0], "kind": r[1], "origin": r[2], "created_at": r[3], "summary": json.loads(r[4])}

    def get(self, source_id: object) -> dict[str, Any] | None:
        if not isinstance(source_id, str) or not _ID.fullmatch(source_id):
            return None
        with closing(sqlite3.connect(self._db)) as conn:
            r = conn.execute("SELECT * FROM sources WHERE source_id = ?", (source_id,)).fetchone()
        return self._row(r) if r else None

    def list_sources(self, limit: int = 50) -> list[dict[str, Any]]:
        with closing(sqlite3.connect(self._db)) as conn:
            rows = conn.execute("SELECT * FROM sources ORDER BY rowid DESC LIMIT ?", (max(1, min(limit, 200)),)).fetchall()
        return [self._row(r) for r in rows]
