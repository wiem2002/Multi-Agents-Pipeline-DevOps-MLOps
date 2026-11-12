"""Couche WEB commune à tous les agents AgentDeploy (A2, A6… et les suivants) — NOUVEAU fichier, n'altère rien.

Elle transforme un agent existant en SERVICE HTTP que le frontend et les autres agents peuvent appeler :
  • tâches d'agent en arrière-plan (« jobs ») avec trace EN DIRECT (pensées, outils, observations…) ;
  • choix du cerveau : expert · LLM (.env) · modèle fine-tuné LoRA (outputs/lora*) déjà entraîné sur le poste ;
  • lecture des traces / rapports déjà produits (outputs/traces, outputs/agents) ;
  • CORS (le frontend tourne sur un autre port) + service du frontend compilé (frontend/dist) s'il existe ;
  • petits utilitaires réseau : ping d'un autre agent, IP locale, mise à jour du .env.

Aucune modification des fichiers existants : on « branche » la trace en direct en remplaçant, au chargement,
la classe Trace utilisée par agentkit.runtime par une sous-classe qui publie aussi chaque événement.
Dépendances : fastapi + uvicorn (requirements-api.txt).
"""
from __future__ import annotations

import importlib.util
import json
import os
import socket
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

# Support encodage UTF-8 et patch critique Windows Proactor (WinError 10054)
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if sys.platform == "win32":
    try:
        from asyncio.proactor_events import _ProactorBasePipeTransport

        def _safe_call_connection_lost(self, exc):
            if getattr(self, "_called_connection_lost", False):
                return
            try:
                if getattr(self, "_protocol", None) is not None:
                    self._protocol.connection_lost(exc)
            except Exception:
                pass
            finally:
                sock = getattr(self, "_sock", None)
                if sock is not None:
                    try:
                        if hasattr(sock, "shutdown") and sock.fileno() != -1:
                            sock.shutdown(socket.SHUT_RDWR)
                    except (ConnectionResetError, OSError):
                        pass
                    try:
                        sock.close()
                    except (ConnectionResetError, OSError):
                        pass
                    self._sock = None
                server = getattr(self, "_server", None)
                if server is not None:
                    try:
                        server._detach(self)
                    except Exception:
                        pass
                    self._server = None
                self._called_connection_lost = True

        _ProactorBasePipeTransport._call_connection_lost = _safe_call_connection_lost
    except Exception:
        pass

from agentkit.trace import Trace

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs"
API_VERSION = "1.0"


# ───────────────────────────────── trace en direct ───────────────────────────────────────
_local = threading.local()


class LiveTrace(Trace):
    """Trace identique à l'originale, qui pousse en plus chaque événement vers le job en cours."""

    def add(self, kind: str, step: int, **data) -> None:
        super().add(kind, step, **data)
        sink = getattr(_local, "sink", None)
        if sink is not None:
            try:
                sink(self.events[-1])
            except Exception:  # noqa: BLE001 — la trace en direct ne doit jamais casser l'agent
                pass


def install_live_trace() -> None:
    import agentkit.runtime as rt
    rt.Trace = LiveTrace


def jsonable(obj: Any) -> Any:
    return json.loads(json.dumps(obj, ensure_ascii=False, default=str))


# ───────────────────────────────────── jobs ──────────────────────────────────────────────
@dataclass
class Job:
    id: str
    kind: str
    label: str
    params: dict
    status: str = "queued"            # queued | running | done | error
    events: list[dict] = field(default_factory=list)
    result: dict | None = None
    error: str | None = None
    created: float = field(default_factory=time.time)
    started: float | None = None
    finished: float | None = None

    def view(self, since: int = 0) -> dict:
        return {"id": self.id, "kind": self.kind, "label": self.label, "params": self.params, "status": self.status,
                "events": self.events[since:], "n_events": len(self.events), "result": self.result,
                "error": self.error, "created": self.created, "started": self.started, "finished": self.finished}


class JobManager:
    """File d'exécution à UN travailleur : les agents utilisent des états globaux → un épisode à la fois."""

    def __init__(self, keep: int = 60) -> None:
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="agent-job")
        self.jobs: dict[str, Job] = {}
        self.keep = keep
        self.lock = threading.Lock()

    def submit(self, kind: str, label: str, params: dict, fn: Callable[[], dict]) -> Job:
        job = Job(id=uuid.uuid4().hex[:12], kind=kind, label=label, params=params)
        with self.lock:
            self.jobs[job.id] = job
            for old in sorted(self.jobs.values(), key=lambda j: j.created)[:-self.keep]:
                self.jobs.pop(old.id, None)

        def run():
            job.status, job.started = "running", time.time()
            _local.sink = lambda ev: job.events.append(jsonable(ev))
            try:
                job.result = jsonable(fn())
                job.status = "done"
            except Exception as exc:  # noqa: BLE001
                job.error = f"{exc.__class__.__name__}: {exc}"
                job.events.append({"kind": "error", "step": 0, "t": 0, "text": job.error,
                                   "trace": traceback.format_exc()[-1500:]})
                job.status = "error"
            finally:
                _local.sink = None
                job.finished = time.time()
        self.pool.submit(run)
        return job

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    def recent(self) -> list[dict]:
        return [{k: v for k, v in j.view().items() if k not in ("events", "result")} | {"n_events": len(j.events)}
                for j in sorted(self.jobs.values(), key=lambda j: -j.created)]


def result_view(res) -> dict:
    """AgentResult (agentkit.runtime) → dictionnaire pour le frontend."""
    final = res.final or {}
    return {"status": res.status, "accepted": res.accepted, "brain": res.brain, "steps": res.steps,
            "tool_calls": res.tool_calls, "repairs": res.repairs, "handoffs": res.handoffs,
            "duration_s": res.duration_s, "tools_used": res.tools_used(), "final": final,
            "report_md": final.get("report_md"), "artifacts": res.trace.artifacts,
            "trace_slug": res.trace_html.stem if res.trace_html else None}


# ───────────────────────────────────── cerveaux ──────────────────────────────────────────
class BrainFactory:
    """expert · llm · llm-json · hf (LoRA déjà entraîné) · auto. Le modèle HF est chargé UNE fois puis réutilisé."""

    def __init__(self, agent_id: str, expert_factory: Callable[[], Any]) -> None:
        self.agent_id = agent_id
        self.expert_factory = expert_factory
        self._hf: dict[str, Any] = {}
        self._llm_checked: tuple[float, Any] | None = None

    # -- découverte ------------------------------------------------------------------------
    def adapters(self) -> list[str]:
        found = []
        for env in (f"{self.agent_id}_ADAPTER", "AGENTDEPLOY_ADAPTER"):
            p = os.getenv(env)
            if p and (Path(p) / "adapter_config.json").exists():
                found.append(str(Path(p)))
        if OUT.exists():
            for cfg in sorted(OUT.glob("*/adapter_config.json")) + sorted(OUT.glob("*/*/adapter_config.json")):
                rel = str(cfg.parent.relative_to(ROOT)).replace("\\", "/")
                if rel not in found and str(cfg.parent) not in found:
                    found.append(rel)
        return found

    def llm(self):
        now = time.time()
        if self._llm_checked is None or now - self._llm_checked[0] > 30:
            try:
                from llm import get_llm
                self._llm_checked = (now, get_llm(verbose=False))
            except Exception:  # noqa: BLE001
                self._llm_checked = (now, None)
        return self._llm_checked[1]

    def available(self) -> dict:
        client = self.llm()
        hf_ok = all(importlib.util.find_spec(m) is not None for m in ("torch", "transformers", "peft"))
        adapters = self.adapters()
        brains = [{"kind": "expert", "label": "Expert (procédure déterministe)", "available": True}]
        brains.append({"kind": "llm", "label": f"LLM · {client.name}" if client else "LLM (clé absente du .env)",
                       "available": client is not None})
        brains.append({"kind": "hf", "label": "Modèle fine-tuné (LoRA)" if adapters else "Fine-tuné (aucun adaptateur trouvé)",
                       "available": hf_ok and bool(adapters), "adapters": adapters,
                       "missing": None if hf_ok else "pip install -r requirements-finetune.txt"})
        default = "llm" if client else "expert"
        return {"default": default, "brains": brains}

    # -- construction ----------------------------------------------------------------------
    def build(self, kind: str = "auto", adapter: str | None = None, base_model: str | None = None):
        from agentkit.brains import FallbackBrain, LLMBrain
        expert = self.expert_factory()
        if kind == "expert":
            return expert
        if kind == "hf":
            adapter = adapter or next(iter(self.adapters()), None)
            if adapter and not Path(adapter).is_absolute():
                adapter = str(ROOT / adapter)
            key = f"{adapter}|{base_model}"
            if key not in self._hf:
                from finetune.hf_brain import HFLocalBrain
                self._hf[key] = HFLocalBrain(base_model=base_model, adapter=adapter)
            return FallbackBrain(self._hf[key], expert)
        client = self.llm()
        if client is None:
            return expert
        return FallbackBrain(LLMBrain(client, mode="json" if kind == "llm-json" else "native"), expert)


# ───────────────────────────────────── traces ────────────────────────────────────────────
def list_traces(prefixes: tuple[str, ...] | None = None, limit: int = 200) -> list[dict]:
    d = OUT / "traces"
    rows = []
    if not d.exists():
        return rows
    for p in sorted(d.glob("*.json"), key=lambda x: -x.stat().st_mtime)[:limit]:
        if prefixes and not p.stem.startswith(prefixes):
            continue
        try:
            t = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        ev = t.get("events", [])
        rows.append({"slug": p.stem, "agent": t.get("agent"), "task": t.get("task"), "brain": t.get("brain"),
                     "status": (t.get("meta") or {}).get("status"), "accepted": (t.get("meta") or {}).get("accepted"),
                     "duration_s": t.get("duration_s"), "tool_calls": sum(1 for e in ev if e.get("kind") == "tool_call"),
                     "bus": sum(1 for e in ev if e.get("kind") == "bus"),
                     "handoff": any(e.get("kind") == "handoff" for e in ev),
                     "mtime": time.strftime("%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime)),
                     "html": f"/files/traces/{p.stem}.html" if p.with_suffix(".html").exists() else None})
    return rows


def read_trace(slug: str) -> dict | None:
    p = OUT / "traces" / f"{Path(slug).name}.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


# ───────────────────────────────────── réseau ────────────────────────────────────────────
def lan_ip() -> str:
    """IP de ce poste sur le réseau local (celle à donner à l'autre membre). Aucun paquet n'est envoyé."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def ping(url: str | None, timeout: float = 2.5) -> dict:
    if not url:
        return {"configured": False, "reachable": False, "url": None}
    t0 = time.time()
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/health", timeout=timeout) as r:
            body = json.loads(r.read().decode("utf-8") or "{}")
        return {"configured": True, "reachable": True, "url": url, "latency_ms": round(1000 * (time.time() - t0), 1),
                "health": body}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        return {"configured": True, "reachable": False, "url": url, "error": exc.__class__.__name__}


def post_json(url: str, payload: dict, timeout: float = 30) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def set_env_var(key: str, value: str, path: Path = ROOT / ".env") -> None:
    """Met à jour (ou ajoute) KEY=valeur dans le .env local (jamais commité) et dans l'environnement courant."""
    os.environ[key] = value
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    out, done = [], False
    for line in lines:
        if line.strip().startswith(f"{key}=") or line.strip().startswith(f"# {key}="):
            if not done:
                out.append(f"{key}={value}")
                done = True
            continue
        out.append(line)
    if not done:
        out.append(f"{key}={value}")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


# ───────────────────────────────────── application ───────────────────────────────────────
def create_app(title: str, description: str = ""):
    from fastapi import FastAPI
    from fastapi.middleware.cors import CORSMiddleware
    from fastapi.staticfiles import StaticFiles

    app = FastAPI(title=title, description=description, version=API_VERSION)
    origins = [o.strip() for o in os.getenv("AGENTDEPLOY_CORS", "*").split(",") if o.strip()]
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["*"], allow_headers=["*"])
    for sub in ("traces", "agents"):
        (OUT / sub).mkdir(parents=True, exist_ok=True)
        app.mount(f"/files/{sub}", StaticFiles(directory=OUT / sub), name=f"files-{sub}")
    return app


def frontend_dist() -> Path | None:
    cands = [
        os.getenv("FRONTEND_DIST"),
        ROOT / "frontend" / "dist",
        ROOT.parent / "frontend" / "dist",
        ROOT.parent.parent / "frontend" / "dist",
        ROOT.parent.parent.parent / "frontend" / "dist",
        ROOT.parent.parent.parent.parent / "frontend" / "dist",
    ]
    for c in cands:
        if c and (Path(c) / "index.html").exists():
            return Path(c).resolve()
    return None


def mount_frontend(app) -> Path | None:
    """À appeler EN DERNIER : sert le frontend compilé sur « / » s'il existe (npm run build)."""
    from fastapi.staticfiles import StaticFiles
    from starlette.responses import FileResponse
    dist = frontend_dist()
    if dist is None:
        return None

    assets_dir = dist / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="frontend-assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str):
        target = dist / full_path
        if full_path and target.is_file():
            return FileResponse(target)
        return FileResponse(dist / "index.html")

    return dist


def verify_port_free_or_exit(port: int, agent_id: str, host: str = "127.0.0.1") -> None:
    """Verifie si le port est deja lie par un autre processus. Quitte avec code 1 en cas de conflit."""
    import errno, socket, sys
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
        s.bind((host, port))
    except OSError as exc:
        winerror = getattr(exc, "winerror", None)
        if winerror == 10048 or exc.errno == errno.EADDRINUSE:
            print(f"[FATAL] Conflit de port : le port {port} de l'agent {agent_id} est deja utilise par un autre processus.")
            print(f"        Veuillez arreter l'instance precedente ou liberer le port {port}.")
            sys.exit(1)
    finally:
        try:
            s.close()
        except Exception:
            pass


def run(app, agent_id: str, default_port: int, peer_env: str | None = None) -> None:
    import argparse

    import uvicorn
    ap = argparse.ArgumentParser(description=f"API de l'agent {agent_id}")
    ap.add_argument("--host", default=os.getenv(f"{agent_id}_HOST", "0.0.0.0"),
                    help="0.0.0.0 = visible sur le réseau (autre ordinateur) ; 127.0.0.1 = ce poste uniquement")
    ap.add_argument("--port", type=int, default=int(os.getenv(f"{agent_id}_PORT", default_port)))
    args = ap.parse_args()
    verify_port_free_or_exit(args.port, agent_id)
    os.environ[f"{agent_id}_PORT"] = str(args.port)          # lu par /api/link (adresse à donner à l'autre agent)
    ip = lan_ip() if args.host == "0.0.0.0" else args.host
    dist = frontend_dist()
    line = "═" * 78
    print(f"\n{line}\n  AgentDeploy · agent {agent_id} · API v{API_VERSION}\n{line}")
    print(f"  ce poste      : http://127.0.0.1:{args.port}      (documentation : /docs)")
    print(f"  réseau local  : http://{ip}:{args.port}   ← adresse à donner à l'autre agent")
    if peer_env:
        print(f"  agent pair    : {peer_env}={os.getenv(peer_env) or '(non configuré : voir .env ou la page Connexions)'}")
    print(f"  frontend      : {'http://127.0.0.1:%d/' % args.port if dist else 'non compilé (cd frontend ; npm run dev)'}")
    print(line)
    uvicorn.run(app, host=args.host, port=args.port, log_level=os.getenv("AGENTDEPLOY_LOG", "warning"))
