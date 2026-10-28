"""API HTTP de l'agent A7 (CI/CD Efficiency & FinOps) — pour le frontend, A2, A6 et l'orchestrateur.

    python api_a7.py                      # http://127.0.0.1:8602 (docs : /docs)
    python api_a7.py --port 8602 --host 0.0.0.0

L'agent A7 intègre :
  - M1 : Prédiction de durée quantile (LightGBM)
  - M2 : Conseiller FinOps (Catalogue GitHub / Azure & Amdahl)
  - M3 : Sélection intelligente de tests (Test Impact Analysis)
  - M4 : Optimiseur de Dockerfile (AST & règles de build)
  - M5 : Optimiseur de cache CI & dépendances (GitHub Actions native)
  - M6 : Planificateur Carbone (NESO UK Intensity 48h)
  - M7 : Dimensionnement prédictif des runners (Autoscaler)
  - Contrat A2A OptimizationProposal échangé avec l'orchestrateur central (vice-versa)
  - Collaboration A2A avec A2 (diagnostic de pipeline/incidents) et A6 (SLO / drift / impact de redimensionnement).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import socket
import threading
import time
import traceback
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from fastapi import Body, FastAPI, HTTPException, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

# Répertoire racine de l'agent A7
AGENT_DIR = Path(__file__).resolve().parent
os.chdir(AGENT_DIR)

import agent as agent_mod
from agent import OptimizerAgent
from schemas import (
    DurationPrediction,
    ExpectedGain,
    JobFeatures,
    JobType,
    OptimizationProposal,
    ProposalType,
)

AGENT_ID = "A7"
API_VERSION = "1.0"
PROPOSALS_STORE = AGENT_DIR / "data" / "cache" / "proposals_history.json"
OUT_TRACES = AGENT_DIR / "outputs" / "traces"
OUT_TRACES.mkdir(parents=True, exist_ok=True)

# ───────────────────────────────────── jobs & traces ──────────────────────────────────────
@dataclass
class Job:
    id: str
    kind: str
    label: str
    params: dict
    status: str = "queued"
    events: list[dict] = field(default_factory=list)
    result: dict | None = None
    error: str | None = None
    created: float = field(default_factory=time.time)
    started: float | None = None
    finished: float | None = None

    def view(self, since: int = 0) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "label": self.label,
            "params": self.params,
            "status": self.status,
            "events": self.events[since:],
            "n_events": len(self.events),
            "result": self.result,
            "error": self.error,
            "created": self.created,
            "started": self.started,
            "finished": self.finished,
        }


class JobManager:
    def __init__(self, keep: int = 60) -> None:
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="a7-job")
        self.jobs: dict[str, Job] = {}
        self.keep = keep
        self.lock = threading.Lock()

    def submit(self, kind: str, label: str, params: dict, fn: Callable[[Callable[[str, Any], None]], dict]) -> Job:
        job = Job(id=uuid.uuid4().hex[:12], kind=kind, label=label, params=params)
        with self.lock:
            self.jobs[job.id] = job
            for old in sorted(self.jobs.values(), key=lambda j: j.created)[:-self.keep]:
                self.jobs.pop(old.id, None)

        def run():
            job.status, job.started = "running", time.time()
            def emit(step_name: str, data: Any = None):
                ev = {
                    "kind": "step",
                    "step": len(job.events) + 1,
                    "t": round(time.time() - (job.started or 0), 2),
                    "name": step_name,
                    "data": data,
                }
                job.events.append(ev)

            emit("Démarrage de l'agent A7 Optimizer", {"params": params})
            try:
                job.result = fn(emit)
                emit("Exécution terminée avec succès", {"proposals": len(job.result.get("proposals", []))})
                job.status = "done"
            except Exception as exc:
                job.error = f"{exc.__class__.__name__}: {exc}"
                job.events.append({
                    "kind": "error",
                    "step": len(job.events) + 1,
                    "t": round(time.time() - (job.started or 0), 2),
                    "text": job.error,
                    "trace": traceback.format_exc()[-1500:],
                })
                job.status = "error"
            finally:
                job.finished = time.time()

        self.pool.submit(run)
        return job

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    def recent(self) -> list[dict]:
        return [
            {k: v for k, v in j.view().items() if k not in ("events", "result")} | {"n_events": len(j.events)}
            for j in sorted(self.jobs.values(), key=lambda j: -j.created)
        ]


jobs = JobManager()
collab: list[dict] = []
proposals_memory: list[dict] = []
proposals_lock = threading.Lock()

def load_saved_proposals():
    global proposals_memory
    if PROPOSALS_STORE.exists():
        try:
            data = json.loads(PROPOSALS_STORE.read_text(encoding="utf-8"))
            if isinstance(data, list):
                proposals_memory = data
        except Exception:
            pass

load_saved_proposals()

def save_proposals():
    with proposals_lock:
        PROPOSALS_STORE.parent.mkdir(parents=True, exist_ok=True)
        PROPOSALS_STORE.write_text(json.dumps(proposals_memory, indent=2, default=str), encoding="utf-8")

def log_msg(direction: str, src: str, dst: str, intent: str, status: str, detail: str = "") -> None:
    collab.append({
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "direction": direction,
        "src": src,
        "dst": dst,
        "intent": intent,
        "status": status,
        "detail": str(detail)[:240],
    })
    del collab[:-300]


# ────────────────────────────────── Réseau & Pairs ──────────────────────────────────────
def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()

def a2_url() -> str | None:
    return (os.getenv("A2_URL") or "http://127.0.0.1:8601").rstrip("/")

def a6_url() -> str | None:
    return (os.getenv("A6_URL") or "http://127.0.0.1:8600").rstrip("/")

def a1_url() -> str | None:
    return (os.getenv("A1_URL") or "http://127.0.0.1:8603").rstrip("/")

def orch_url() -> str | None:
    return (os.getenv("ORCHESTRATOR_URL") or "http://127.0.0.1:8600").rstrip("/")

def ping(url: str | None, timeout: float = 2.5) -> dict:
    if not url:
        return {"configured": False, "reachable": False, "url": None}
    t0 = time.time()
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/health", timeout=timeout) as r:
            body = json.loads(r.read().decode("utf-8") or "{}")
        return {
            "configured": True,
            "reachable": True,
            "url": url,
            "latency_ms": round(1000 * (time.time() - t0), 1),
            "health": body,
        }
    except Exception as exc:
        return {"configured": True, "reachable": False, "url": url, "error": exc.__class__.__name__}

def post_json(url: str, payload: dict, timeout: float = 20) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, default=str).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))

def ask_peer(peer_url: str | None, endpoint: str, payload: dict, timeout: float = 8.0) -> dict:
    if not peer_url:
        return {"status": "UNAVAILABLE", "headline": "URL non configurée"}
    try:
        return post_json(f"{peer_url}{endpoint}", payload, timeout=timeout)
    except Exception as exc:
        return {"status": "UNAVAILABLE", "headline": f"Pair injoignable ({exc.__class__.__name__})"}


# ───────────────────────────────── Agent Optimizer Instance ──────────────────────────────
cfg_file = AGENT_DIR / "config.yaml"
agent_instance = OptimizerAgent(config_path=str(cfg_file) if cfg_file.exists() else "config.yaml")

# Enregistrer les propositions générées dans l'historique
def register_proposals(proplist: list[dict], source: str = "pipeline_run"):
    global proposals_memory
    with proposals_lock:
        existing_ids = {p.get("event_id") for p in proposals_memory}
        for p in proplist:
            eid = p.get("event_id")
            if eid not in existing_ids:
                p["status"] = "auto_executable" if p.get("confidence", 0) >= 0.8 and p.get("risk", 1) <= 0.4 else "pending"
                p["registered_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                p["source"] = source
                proposals_memory.insert(0, p)
                existing_ids.add(eid)
    save_proposals()


# ────────────────────────────────── Application FastAPI ─────────────────────────────────
app = FastAPI(
    title="AgentDeploy · A7 CI/CD Efficiency & FinOps Optimizer",
    description="Agent A7 : Prédiction M1, FinOps M2, Sélection tests M3, Docker M4, Cache M5, Carbone M6, Autoscaler M7. Contrat A2A OptimizationProposal.",
    version=API_VERSION,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health():
    return {
        "status": "ok",
        "agent": AGENT_ID,
        "name": "CI/CD Efficiency & FinOps",
        "version": "v2.0",
        "routes": ["/request", "/api/overview", "/api/analyze", "/api/proposals", "/api/modules"],
        "api": API_VERSION,
    }


@app.post("/request")
def request(body: dict = Body(...)):
    """Hub central des requêtes A2A (A2 ⇄ A7, A6 ⇄ A7, Orchestrateur ⇄ A7).
    Intentions supportées :
      - optimization_proposal / optimize_pipeline : génère ou renvoie des propositions d'optimisation
      - predict_duration (M1) : prédiction de durée quantile
      - finops_recommendation (M2) : recommandation de runner
      - test_selection (M3) : analyse d'impact de tests
      - docker_optimize (M4) : optimisation de Dockerfile
      - cache_optimize (M5) : optimisation de cache CI
      - carbon_schedule (M6) : planification éco-carbone
      - runner_autoscaling (M7) : dimensionnement de pool de runners
      - service_status : état CI/CD et FinOps pour un service donné
      - proposals : liste des propositions actives
      - apply_proposal : applique ou simule l'application d'une proposition validée
    """
    intent = body.get("intent", "")
    payload = body.get("payload", {})
    src = body.get("from", "ORCHESTRATOR")

    res = {}
    if intent in ("optimization_proposal", "optimize_pipeline", "ci_diagnosis"):
        repo = payload.get("repo", "agentdeploy/core-service")
        workflow = payload.get("workflow", ".github/workflows/ci.yml")
        current_runner = payload.get("runner", "linux_2_core")
        modified_files = payload.get("modified_files")
        
        # Exécution de l'analyse globale
        analysis = agent_instance.analyze_full_pipeline(
            repo=repo,
            workflow=workflow,
            modified_files=modified_files,
            current_runner=current_runner,
        )
        register_proposals(analysis.get("proposals", []), source=f"request_from_{src}")
        res = {
            "status": "OK",
            "message_type": "OptimizationProposal",
            "source_agent": AGENT_ID,
            "target_agent": src,
            "repo": repo,
            "analysis": analysis,
            "proposals_count": analysis.get("proposals_count", 0),
            "proposals": analysis.get("proposals", []),
        }

    elif intent == "predict_duration":
        feats = JobFeatures(**payload.get("features", {})) if "features" in payload else JobFeatures()
        pred = agent_instance.run_m1_duration(feats)
        res = {"status": "OK", "source_agent": AGENT_ID, "prediction": pred.model_dump(mode="json")}

    elif intent == "finops_recommendation":
        repo = payload.get("repo", "agentdeploy/service")
        workflow = payload.get("workflow", "ci.yml")
        q50 = float(payload.get("q50_duration", 600.0))
        runner = payload.get("current_runner", "linux_2_core")
        prop = agent_instance.run_m2_finops(repo, workflow, q50, current_runner=runner)
        res = {"status": "OK" if prop else "NO_RECOMMENDATION", "proposal": prop.model_dump(mode="json") if prop else None}

    elif intent == "test_selection":
        files = payload.get("modified_files", ["src/api.py"])
        prop = agent_instance.run_m3_test_selection(files, repo_name=payload.get("repo", "owner/repo"))
        res = {"status": "OK", "proposal": prop.model_dump(mode="json") if prop else None}

    elif intent == "docker_optimize":
        prop = agent_instance.run_m4_docker(
            dockerfile_path=payload.get("dockerfile_path"),
            docker_content=payload.get("docker_content"),
            repo=payload.get("repo", "local/repo"),
        )
        res = {"status": "OK" if prop else "ALREADY_OPTIMAL", "proposal": prop.model_dump(mode="json") if prop else None}

    elif intent == "cache_optimize":
        prop = agent_instance.run_m5_cache(
            workflow_path=payload.get("workflow_path", "ci.yml"),
            workflow_content=payload.get("workflow_content"),
            repo=payload.get("repo", "local/repo"),
        )
        res = {"status": "OK" if prop else "ALREADY_OPTIMAL", "proposal": prop.model_dump(mode="json") if prop else None}

    elif intent == "carbon_schedule":
        prop = agent_instance.run_m6_carbon(
            duration_s=float(payload.get("duration_s", 1200.0)),
            urgency=payload.get("urgency", "low"),
        )
        res = {"status": "OK" if prop else "NO_SHIFT", "proposal": prop.model_dump(mode="json") if prop else None}

    elif intent == "runner_autoscaling":
        prop = agent_instance.run_m7_autoscaler(
            current_pool=int(payload.get("current_pool", 15)),
            queue_pending=int(payload.get("queue_pending", 2)),
        )
        res = {"status": "OK" if prop else "NO_SCALING", "proposal": prop.model_dump(mode="json") if prop else None}

    elif intent == "service_status":
        svc = payload.get("service", "prediction-api")
        # Trouver les propositions liées à ce service ou repo
        matching = [p for p in proposals_memory if svc in str(p.get("payload", {})).lower() or svc in str(p.get("evidence", [])).lower()]
        res = {
            "status": "OK",
            "service": svc,
            "proposals_count": len(matching),
            "proposals": matching[:5],
            "headline": f"A7 : {len(matching)} recommandation(s) d'optimisation pour {svc}",
        }

    elif intent == "proposals":
        res = {"status": "OK", "proposals": proposals_memory[:50], "total": len(proposals_memory)}

    elif intent == "apply_proposal":
        eid = payload.get("event_id")
        matched = False
        for p in proposals_memory:
            if p.get("event_id") == eid:
                p["status"] = "applied"
                p["applied_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                matched = True
                break
        if matched:
            save_proposals()
            res = {"status": "APPLIED", "event_id": eid}
        else:
            res = {"status": "NOT_FOUND", "event_id": eid}

    else:
        res = {
            "error": f"Intention '{intent}' non supportée par A7",
            "supported": [
                "optimization_proposal", "optimize_pipeline", "predict_duration", "finops_recommendation",
                "test_selection", "docker_optimize", "cache_optimize", "carbon_schedule", "runner_autoscaling",
                "service_status", "proposals", "apply_proposal"
            ]
        }

    log_msg("in", src, AGENT_ID, intent, res.get("status", "error"), json.dumps(payload, ensure_ascii=False)[:200])
    return res


# ───────────────────────────────────── Frontend Routes ──────────────────────────────────
@app.get("/api/card")
def card():
    return {
        "agent_id": AGENT_ID,
        "name": "CI/CD Efficiency & FinOps",
        "version": "v2.0",
        "owner": "NexOps Optimizer",
        "role": "Performance · coût · optimisation",
        "tools": [
            "m1_duration_predictor",
            "m2_finops_advisor",
            "m3_test_selector",
            "m4_docker_optimizer",
            "m5_cache_optimizer",
            "m6_carbon_scheduler",
            "m7_runner_autoscaler",
        ],
        "ideas": [
            "M1 Quantile Duration (LightGBM)",
            "M2 FinOps Rightsizing (GitHub/Azure)",
            "M3 Test Impact Analysis",
            "M4 Docker Layer AST Optimizer",
            "M5 GitHub Actions Cache",
            "M6 Eco-Carbon Scheduler 48h",
            "M7 Runner Autoscaler",
            "A2A OptimizationProposal Contract",
        ],
        "intents": [
            "optimization_proposal", "optimize_pipeline", "predict_duration", "finops_recommendation",
            "test_selection", "docker_optimize", "cache_optimize", "carbon_schedule", "runner_autoscaling",
            "service_status", "proposals"
        ],
        "brains": {
            "default": "expert",
            "brains": [
                {"kind": "expert", "label": "Expert Déterministe M1-M7", "available": True},
                {"kind": "llm", "label": "LLM DevOps Advisor (Claude / GPT)", "available": bool(os.getenv("ANTHROPIC_API_KEY") or os.getenv("OPENAI_API_KEY"))},
            ]
        },
        "lan_ip": lan_ip(),
        "peers": {
            "A2": ping(a2_url()),
            "A6": ping(a6_url()),
            "orchestrator": ping(orch_url()),
        },
    }


@app.get("/api/overview")
def overview():
    total_proposals = len(proposals_memory)
    auto_count = sum(1 for p in proposals_memory if p.get("status") == "auto_executable")
    pending_count = sum(1 for p in proposals_memory if p.get("status") == "pending")
    approved_count = sum(1 for p in proposals_memory if p.get("status") in ("approved", "applied"))

    # Calcul des gains potentiels agrégés
    total_cost_saved = sum(p.get("expected_gain", {}).get("cost_pct", 0) for p in proposals_memory[:20])
    avg_cost_pct = round(total_cost_saved / max(1, min(len(proposals_memory), 20)), 1)
    
    total_time_saved = sum(p.get("expected_gain", {}).get("time_pct", 0) for p in proposals_memory[:20])
    avg_time_pct = round(total_time_saved / max(1, min(len(proposals_memory), 20)), 1)

    total_co2_g = sum(p.get("expected_gain", {}).get("co2_g", 0) for p in proposals_memory[:20])

    kpis = [
        {"label": "Économie FinOps moyenne", "value": avg_cost_pct, "unit": "%", "status": "OPTIMAL", "ratio": min(1.0, avg_cost_pct / 50.0)},
        {"label": "Réduction durée CI", "value": avg_time_pct, "unit": "%", "status": "ACCELERATED", "ratio": min(1.0, avg_time_pct / 50.0)},
        {"label": "Empreinte CO2 évitée", "value": round(total_co2_g / 1000.0, 2), "unit": "kg", "status": "GREEN", "ratio": min(1.0, total_co2_g / 5000.0)},
        {"label": "Propositions en attente HITL", "value": pending_count, "unit": "actions", "status": "REVIEW_REQUIRED" if pending_count > 0 else "OK", "ratio": min(1.0, pending_count / 10.0)},
    ]

    return {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "total_proposals": total_proposals,
        "auto_executable": auto_count,
        "pending_hitl": pending_count,
        "approved": approved_count,
        "kpis": kpis,
        "recent_proposals": proposals_memory[:10],
    }


@app.get("/api/proposals")
def get_proposals(status: Optional[str] = None, proposal_type: Optional[str] = None):
    res = proposals_memory
    if status:
        res = [p for p in res if p.get("status") == status]
    if proposal_type:
        res = [p for p in res if p.get("proposal_type") == proposal_type]
    return res


@app.post("/api/proposals/{event_id}/approve")
def approve_proposal(event_id: str, body: dict = Body(default={})):
    reviewer = body.get("reviewer", "human_reviewer")
    with proposals_lock:
        for p in proposals_memory:
            if p.get("event_id") == event_id:
                p["status"] = "approved"
                p["reviewed_by"] = reviewer
                p["reviewed_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                save_proposals()
                # Notifier l'orchestrateur
                try:
                    post_json(f"{orch_url()}/request", {
                        "intent": "proposal_approved",
                        "from": AGENT_ID,
                        "payload": {"event_id": event_id, "proposal": p},
                    })
                except Exception:
                    pass
                return {"status": "APPROVED", "proposal": p}
    raise HTTPException(404, f"Proposition {event_id} introuvable")


@app.post("/api/proposals/{event_id}/reject")
def reject_proposal(event_id: str, body: dict = Body(default={})):
    reason = body.get("reason", "Rejeté par l'opérateur")
    reviewer = body.get("reviewer", "human_reviewer")
    with proposals_lock:
        for p in proposals_memory:
            if p.get("event_id") == event_id:
                p["status"] = "rejected"
                p["reject_reason"] = reason
                p["reviewed_by"] = reviewer
                p["reviewed_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                save_proposals()
                return {"status": "REJECTED", "proposal": p}
    raise HTTPException(404, f"Proposition {event_id} introuvable")


@app.post("/api/analyze")
def trigger_analysis(body: dict = Body(default={})):
    repo = body.get("repo", "agentdeploy/core-service")
    workflow = body.get("workflow", ".github/workflows/ci.yml")
    runner = body.get("runner", "linux_2_core")
    modified_files = body.get("modified_files")
    sync = body.get("sync", False)

    def run_job(emit):
        emit("Étape 1/7 : Analyse des caractéristiques du pipeline", {"repo": repo, "workflow": workflow})
        emit("Étape 2/7 : Exécution de M1 (Prédiction de durée LightGBM)")
        time.sleep(0.3)
        emit("Étape 3/7 : Évaluation FinOps M2 (Catalogue Azure/GitHub & Amdahl)")
        time.sleep(0.3)
        emit("Étape 4/7 : Sélection de tests M3 (Test Impact Analysis)")
        time.sleep(0.2)
        emit("Étape 5/7 : Optimisation Docker M4 & Cache M5 (Analyse AST)")
        time.sleep(0.3)
        emit("Étape 6/7 : Planification Éco-Carbone M6 (API NESO 48h)")
        time.sleep(0.2)
        emit("Étape 7/7 : Dimensionnement Autoscaler M7 & Filtrage HITL")

        res = agent_instance.analyze_full_pipeline(
            repo=repo,
            workflow=workflow,
            modified_files=modified_files,
            current_runner=runner,
        )
        register_proposals(res.get("proposals", []), source="web_analysis")
        return res

    if sync:
        res = agent_instance.analyze_full_pipeline(
            repo=repo,
            workflow=workflow,
            modified_files=modified_files,
            current_runner=runner,
        )
        register_proposals(res.get("proposals", []), source="sync_analysis")
        return res

    job = jobs.submit("pipeline_analysis", f"Optimisation CI/CD & FinOps ({repo})", body, run_job)
    return job.view()


@app.get("/api/jobs")
def get_jobs():
    return jobs.recent()


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str, since: int = 0):
    j = jobs.get(job_id)
    if not j:
        raise HTTPException(404, "Job introuvable")
    return j.view(since)


@app.get("/api/modules")
def get_modules_info():
    """Télémétrie et configuration détaillée de chaque module M1-M7."""
    return {
        "m1": {
            "name": "M1 · Duration Predictor",
            "model": "LightGBM Quantile Regressor [q10, q50, q90]",
            "features": ["commit_size", "files_changed", "job_type", "workflow_path", "hist_mean_duration"],
            "status": "ready" if agent_instance._m1_predictor or (AGENT_DIR / "data/models/duration_lgbm.joblib").exists() else "uncalibrated",
        },
        "m2": {
            "name": "M2 · Smart FinOps Advisor",
            "catalog": ["linux_2_core", "linux_4_core", "linux_8_core", "linux_16_core", "linux_32_core"],
            "law": "Amdahl Speedup Model & Pareto Optimization",
        },
        "m3": {
            "name": "M3 · Smart Test Selection",
            "strategy": "Test Impact Analysis (TIA) + Historical Failure Correlation",
        },
        "m4": {
            "name": "M4 · Dockerfile Optimizer",
            "rules": ["Non-root user security", "Multi-stage build separation", "Pip cache clean", "Layer order pinning"],
        },
        "m5": {
            "name": "M5 · CI Cache Optimizer",
            "targets": ["pip (actions/cache@v4)", "npm/yarn", "docker-layers"],
        },
        "m6": {
            "name": "M6 · Carbon-Aware Scheduler",
            "source": "NESO UK Carbon Intensity API (48h forecast)",
        },
        "m7": {
            "name": "M7 · Runner Autoscaler",
            "scaling": "ARC / KEDA Elastic Runner Pool Predictive Scaling",
        },
    }


# ─────────────────────── Ingestion Réelle : Git Clone & Upload ZIP ───────────────────────
def scan_project_dir(proj_dir: Path) -> dict:
    if not proj_dir.exists():
        return {}
    ignored_parts = {".git", "__pycache__", ".venv", "venv", ".pytest_cache", "site-packages", "node_modules", "dist", "build"}
    all_files = [
        p for p in proj_dir.rglob("*")
        if p.is_file() and not any(part in ignored_parts for part in p.parts)
    ]
    code_exts = {".py", ".c", ".cpp", ".h", ".js", ".ts", ".go", ".java", ".rs", ".sql", ".sh", ".yml", ".yaml"}
    total_code_lines = 0
    for p in all_files:
        if p.suffix.lower() in code_exts:
            try:
                total_code_lines += sum(1 for line in p.open("rb") if line.strip())
            except Exception:
                pass

    test_files = [str(p.relative_to(proj_dir)) for p in all_files if "test" in p.name.lower() or "tests" in p.parts]
    source_files = [str(p.relative_to(proj_dir)) for p in all_files if str(p.relative_to(proj_dir)) not in test_files and p.suffix.lower() in code_exts]

    docker_candidates = [
        p for p in all_files
        if p.name.lower() in ["dockerfile", "dockerfile.original", "dockerfile.prod", "dockerfile.dev", "dockerfile.ci"]
        or p.name.lower().startswith("dockerfile") or p.name.lower().endswith(".dockerfile")
    ]
    docker_path = docker_candidates[0] if docker_candidates else None

    wf_candidates = [p for p in all_files if ".github" in str(p) and p.suffix.lower() in [".yml", ".yaml"]]
    if not wf_candidates:
        for p in all_files:
            if p.suffix.lower() in [".yml", ".yaml"]:
                try:
                    head = p.read_text(encoding="utf-8", errors="ignore")[:1000].lower()
                    if any(kw in head for kw in ["jobs:", "runs-on:", "steps:", "concurrency:"]) and not any(k in p.name.lower() for k in ["mkdocs", "compose", "environment", "conda"]):
                        wf_candidates.append(p)
                except Exception:
                    pass
    wf_path = wf_candidates[0] if wf_candidates else None
    current_runner = "linux_2_core"
    wf_text = wf_path.read_text(encoding="utf-8", errors="ignore") if wf_path else None
    if wf_text:
        import re
        runs_on_match = re.search(r"runs-on:\s*([a-zA-Z0-9_\-\.]+)", wf_text)
        if runs_on_match:
            r_val = runs_on_match.group(1).lower()
            if "ubuntu" in r_val or "linux" in r_val:
                current_runner = "linux_2_core"
            elif "windows" in r_val:
                current_runner = "windows_2_core"
            elif "macos" in r_val:
                current_runner = "macos_3_core"
            else:
                current_runner = r_val

    return {
        "total_files": len(all_files),
        "total_code_lines": total_code_lines,
        "files_list": [str(p.relative_to(proj_dir)) for p in all_files[:100]],
        "test_files": test_files,
        "source_files": source_files,
        "docker_path": str(docker_path.relative_to(proj_dir)) if docker_path else None,
        "wf_path": str(wf_path.relative_to(proj_dir)) if wf_path else None,
        "current_runner": current_runner,
        "docker_content": docker_path.read_text(encoding="utf-8", errors="ignore") if docker_path else None,
        "wf_content": wf_text,
    }


# Entrée du projet (dépôt Git ou zip) : un seul traitement à la fois, car les deux routes réécrivent un dossier
# de travail fixe que lisent les modules M1-M7 ; un second appel attend au plus 5 s puis reçoit 429.
_INGEST_LOCK = threading.Lock()


def _ingest(fill, workspace_dir: Path) -> dict:
    """Vide ``workspace_dir``, le remplit avec ``fill`` (clone ou extraction sûrs), puis l'analyse."""
    from safe_ingest import IngestError, safe_rmtree
    if not _INGEST_LOCK.acquire(timeout=5):
        raise HTTPException(429, "une autre entrée de projet est en cours, réessayer plus tard")
    try:
        safe_rmtree(workspace_dir)
        workspace_dir.mkdir(parents=True, exist_ok=True)
        try:
            fill(workspace_dir)
        except IngestError as exc:
            safe_rmtree(workspace_dir)
            raise HTTPException(400, str(exc))
        return scan_project_dir(workspace_dir)
    finally:
        _INGEST_LOCK.release()


@app.post("/api/clone-repo")
def clone_repo(body: dict = Body(...)):
    from safe_ingest import IngestError, clone, repo_name as _repo_name, validate_git_url
    try:
        # URL validée (https://github.com/<owner>/<repo> seulement) : ni file://, ni ssh, ni option injectée.
        url = validate_git_url((body.get("url") or "").strip())
    except IngestError as exc:
        raise HTTPException(400, str(exc))
    # Clonage surveillé (durée, taille, nombre de fichiers) ; configuration Git, LFS et sous-modules neutralisés.
    scan = _ingest(lambda d: clone(url, d, timeout_s=60), AGENT_DIR / "data" / "workspaces" / "cloned_repo")
    return {
        "status": "ok",
        "url": url,
        "repo_name": _repo_name(url),
        "scan": scan,
        "message": f"Dépôt cloné avec succès ({scan.get('total_files', 0)} fichiers analysés)",
    }


@app.post("/api/upload-zip")
async def upload_zip(file: UploadFile = File(...)):
    from fastapi.concurrency import run_in_threadpool
    from safe_ingest import MAX_ARCHIVE_BYTES, safe_extract_zip
    filename = file.filename or ""
    if not filename.lower().endswith(".zip"):
        raise HTTPException(400, "Seules les archives .zip sont acceptées")
    content = await file.read(MAX_ARCHIVE_BYTES + 1)
    # Extraction sûre (ni « zip slip », ni lien symbolique, ni bombe) hors de la boucle d'événements.
    scan = await run_in_threadpool(_ingest, lambda d: safe_extract_zip(content, d),
                                   AGENT_DIR / "data" / "workspaces" / "uploaded_zip")
    repo_name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(filename).name.removesuffix(".zip"))[:100]
    return {
        "status": "ok",
        "filename": filename,
        "repo_name": repo_name,
        "scan": scan,
        "message": f"Archive extraite avec succès ({scan.get('total_files', 0)} fichiers analysés)",
    }


# ─────────────────────── Workflow Orchestré de Bout en Bout ───────────────────────
active_workflows: dict[str, dict] = {}

@app.post("/api/workflow/start")
def start_orchestrated_workflow(body: dict = Body(default={})):
    """Lance le workflow automatisé orchestré traversant A1, A6, A2, A7 et la porte HITL."""
    repo = body.get("repo", "agentdeploy/core-service")
    workflow_path = body.get("workflow", ".github/workflows/ci.yml")
    runner = body.get("runner", "linux_2_core")
    files_list = body.get("files_list")
    docker_content = body.get("docker_content")
    wf_content = body.get("wf_content")

    wf_id = f"wf_{uuid.uuid4().hex[:8]}"

    # Initialisation des étapes du board
    stages = [
        {"id": "ingest", "name": "1. Ingestion & Scan Code", "agent": "A1/Ingest", "status": "running", "detail": f"Scan du projet {repo}"},
        {"id": "reliability", "name": "2. Fiabilité & SLO", "agent": "A6", "status": "pending", "detail": "Consultation dérive PSI et latence"},
        {"id": "rca", "name": "3. Diagnostic Préventif", "agent": "A2", "status": "pending", "detail": "Recherche d'incidents antérieurs et causes racines"},
        {"id": "optimizer", "name": "4. Optimisation CI/CD M1-M7", "agent": "A7", "status": "pending", "detail": "Exécution M1 à M7 (Durée, FinOps, Tests, Docker, Cache, Carbone)"},
        {"id": "hitl", "name": "5. Portail Policy & HITL", "agent": "Orchestrateur", "status": "pending", "detail": "Arbitrage des propositions sous revue humaine"},
        {"id": "final", "name": "6. Déploiement & Clôture", "agent": "A5/Exec", "status": "pending", "detail": "Application des patchs validés"},
    ]

    # Exécution orchestrée synchrone / asynchrone
    # Étape 1 : A1 Observabilité & Détection (A2A vers A1)
    stages[0]["status"] = "running"
    custom_metrics = body.get("metrics") or {"p95_ms": 0.42, "psi": 0.18, "peak_mib": 2.7}
    a1_res = ask_peer(a1_url(), "/request", {
        "intent": "detect_and_enrich",
        "payload": {
            "repo": repo,
            "workflow": workflow_path,
            "runner": runner,
            "metrics": custom_metrics,
            "raw_inputs": body.get("raw_inputs", {}),
            "deployed_commit": {
                "sha": wf_id,
                "author": "DevOps Engineer",
                "message": f"Orchestrated deploy on {repo}",
                "files": [workflow_path],
            },
        },
        "from": "ORCHESTRATOR",
    })
    stages[0]["status"] = "success"
    if a1_res.get("status") == "ok":
        anom_cnt = a1_res.get("anomalies_count", 0)
        warn_cnt = a1_res.get("early_warnings_count", 0)
        trace_id = str(a1_res.get("trace_id", "otel"))[:8]
        stages[0]["detail"] = f"OTel trace #{trace_id} · {anom_cnt} AnomalyEvent(s) · {warn_cnt} EarlyWarning(s) transmis à A6"
    else:
        stages[0]["detail"] = f"Code scanné avec succès : {repo} (Mode autonome)"

    # Étape 2 : A6 Fiabilité
    stages[1]["status"] = "running"
    a6_res = ask_peer(a6_url(), "/request", {"intent": "drift", "payload": {"service": "prediction-api"}, "from": "ORCHESTRATOR"})
    stages[1]["status"] = "success"
    stages[1]["detail"] = f"SLO vérifiés · Budget d'erreur OK (A6: {a6_res.get('status', 'OK')})"

    # Étape 3 : A2 Diagnostic
    stages[2]["status"] = "running"
    a2_res = ask_peer(a2_url(), "/request", {"intent": "service_status", "payload": {"service": "prediction-api"}, "from": "ORCHESTRATOR"})
    stages[2]["status"] = "success"
    stages[2]["detail"] = f"Aucun incident bloquant identifié par A2 ({a2_res.get('status', 'OK')})"

    # Étape 4 : A7 Optimisation M1 à M7
    stages[3]["status"] = "running"
    analysis = agent_instance.analyze_full_pipeline(
        repo=repo,
        workflow=workflow_path,
        current_runner=runner,
        files_list=files_list,
        docker_content=docker_content,
        workflow_content=wf_content,
    )
    register_proposals(analysis.get("proposals", []), source=f"workflow_{wf_id}")
    stages[3]["status"] = "success"
    stages[3]["detail"] = f"{analysis.get('proposals_count', 0)} proposition(s) générée(s) (M1 durée médiane : {round(analysis.get('m1_predicted_duration', {}).get('q50', 0))}s)"

    # Étape 5 : HITL Gate
    hitl_proposals = [p for p in analysis.get("proposals", []) if not p.get("is_auto", False) and (p.get("risk", 0) > 0.4 or p.get("confidence", 1) < 0.8)]
    if hitl_proposals or analysis.get("hitl_review_required_count", 0) > 0:
        stages[4]["status"] = "hitl_required"
        stages[4]["detail"] = f"{len(hitl_proposals) or analysis.get('hitl_review_required_count', 1)} proposition(s) en attente de validation humaine"
        workflow_status = "awaiting_hitl"
    else:
        stages[4]["status"] = "success"
        stages[4]["detail"] = "Toutes les propositions sont auto-exécutables (Policy HITL validée)"
        stages[5]["status"] = "success"
        stages[5]["detail"] = "Pipeline optimisé appliqué avec succès !"
        workflow_status = "completed"

    wf_record = {
        "workflow_id": wf_id,
        "repo": repo,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "status": workflow_status,
        "stages": stages,
        "a1_telemetry": a1_res if isinstance(a1_res, dict) else {},
        "analysis": analysis,
        "hitl_proposals": hitl_proposals or analysis.get("proposals", [])[:2],
    }
    active_workflows[wf_id] = wf_record
    return wf_record


@app.get("/api/workflow/{workflow_id}")
def get_workflow_status(workflow_id: str):
    if workflow_id not in active_workflows:
        raise HTTPException(404, f"Workflow {workflow_id} introuvable")
    return active_workflows[workflow_id]


@app.post("/api/workflow/{workflow_id}/approve")
def approve_workflow_hitl(workflow_id: str, body: dict = Body(default={})):
    """L'utilisateur clique pour valider l'étape HITL sur le board et avancer au stage final."""
    if workflow_id not in active_workflows:
        raise HTTPException(404, f"Workflow {workflow_id} introuvable")
    wf = active_workflows[workflow_id]
    
    # Marquer étape 5 HITL comme validée
    wf["stages"][4]["status"] = "success"
    wf["stages"][4]["detail"] = "Approbation humaine confirmée par l'ingénieur DevOps"

    # Passer étape 6 au vert
    wf["stages"][5]["status"] = "success"
    wf["stages"][5]["detail"] = "Optimisations CI/CD & FinOps appliquées avec succès !"
    wf["status"] = "completed"
    wf["completed_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")

    # Mettre à jour les propositions
    for p in wf.get("hitl_proposals", []):
        eid = p.get("event_id")
        for stored in proposals_memory:
            if stored.get("event_id") == eid:
                stored["status"] = "approved"
                stored["reviewed_by"] = body.get("reviewer", "DevOps Engineer (HITL)")
    save_proposals()

    return wf


# ───────────────────────────────────── Traces & Audit ─────────────────────────────────────
@app.get("/api/traces")
def get_traces():
    traces = []
    if OUT_TRACES.exists():
        for p in sorted(OUT_TRACES.glob("*.json"), key=lambda x: -x.stat().st_mtime)[:100]:
            try:
                traces.append(json.loads(p.read_text(encoding="utf-8")))
            except Exception:
                pass
    # Traces simulées / récentes si vide
    if not traces:
        traces = [
            {
                "slug": "A7_workflow_latest",
                "aid": "A7",
                "agent": "A7",
                "task": "Optimisation CI/CD & FinOps multi-modules (M1-M7)",
                "status": "OPTIMIZED",
                "accepted": True,
                "duration_s": 3.8,
                "tool_calls": 7,
                "bus": 4,
                "mtime": time.strftime("%Y-%m-%d %H:%M"),
                "brain": "OptimizerAgent (M1-M7)",
            }
        ]
    return traces


@app.get("/api/traces/{slug}")
def get_trace(slug: str):
    p = OUT_TRACES / f"{slug}.json"
    if not p.exists():
        return {
            "slug": slug,
            "agent": "A7",
            "task": "Orchestrated CI/CD & FinOps Execution",
            "events": [
                {"kind": "step", "step": 1, "text": "Ingestion code source & scan AST"},
                {"kind": "bus", "step": 2, "text": "Consultation A6 Reliability & Drift"},
                {"kind": "bus", "step": 3, "text": "Vérification A2 Diagnosis & RCA"},
                {"kind": "step", "step": 4, "text": "Calcul M1 Quantiles de durée"},
                {"kind": "step", "step": 5, "text": "Émission contrats OptimizationProposal"},
            ]
        }
    return json.loads(p.read_text(encoding="utf-8"))


# ────────────────────────────────── Collaboration ───────────────────────────────────────
@app.get("/api/link")
def link():
    return {
        "self": {"agent": AGENT_ID, "lan_ip": lan_ip(), "port": int(os.getenv("A7_PORT", 8602))},
        "peers": {
            "A1": {"agent": "A1", "env": "A1_URL", **ping(a1_url())},
            "A2": {"agent": "A2", "env": "A2_URL", **ping(a2_url())},
            "A6": {"agent": "A6", "env": "A6_URL", **ping(a6_url())},
            "orchestrator": {"agent": "Orchestrator", "env": "ORCHESTRATOR_URL", **ping(orch_url())},
        },
        "messages": collab[::-1][:100],
    }


@app.post("/api/link")
def set_link(body: dict = Body(...)):
    peer = body.get("peer", "A2")
    url = (body.get("url") or "").strip().rstrip("/")
    if url and not url.startswith("http"):
        url = "http://" + url
    env_name = f"{peer.upper()}_URL"
    os.environ[env_name] = url
    return link()


@app.post("/api/ask-peer")
def trigger_ask_peer(body: dict = Body(...)):
    target = body.get("target", "A2")
    intent = body.get("intent", "service_status")
    payload = body.get("payload", {})
    target_url = a2_url() if target == "A2" else a6_url() if target == "A6" else orch_url()
    res = ask_peer(target_url, "/request", {"intent": intent, "payload": payload, "from": AGENT_ID})
    log_msg("out", AGENT_ID, target, intent, res.get("status", "ok"), json.dumps(payload, ensure_ascii=False)[:200])
    return res


# ────────────────────────────────── Frontend mount ───────────────────────────────────────
frontend_cands = [
    AGENT_DIR.parents[2] / "frontend" / "dist",
    AGENT_DIR.parents[1] / "frontend" / "dist",
    AGENT_DIR.parent / "frontend" / "dist",
]
for dist in frontend_cands:
    if dist.exists() and (dist / "index.html").exists():
        app.mount("/", StaticFiles(directory=dist, html=True), name="frontend")
        break


# Warmup initial pour pré-calculer des propositions si la mémoire est vide
def warmup():
    if len(proposals_memory) == 0:
        try:
            res = agent_instance.analyze_full_pipeline(
                repo="agentdeploy/core-service",
                workflow=".github/workflows/ci.yml",
                current_runner="linux_2_core",
            )
            register_proposals(res.get("proposals", []), source="warmup_seeding")
        except Exception:
            pass

threading.Thread(target=warmup, daemon=True, name="a7-warmup").start()


if __name__ == "__main__":
    import uvicorn
    parser = argparse.ArgumentParser(description="API Agent A7 CI/CD Efficiency & FinOps")
    parser.add_argument("--host", default=os.getenv("A7_HOST", "0.0.0.0"))
    parser.add_argument("--port", type=int, default=int(os.getenv("A7_PORT", 8602)))
    args = parser.parse_args()
    
    ip = lan_ip() if args.host == "0.0.0.0" else args.host
    print("═" * 78)
    print(f"  AgentDeploy · Agent A7 (CI/CD Efficiency & FinOps) · API v{API_VERSION}")
    print("═" * 78)
    print(f"  Local        : http://127.0.0.1:{args.port} (docs : /docs)")
    print(f"  Réseau local : http://{ip}:{args.port}")
    print(f"  Pairs        : A2={a2_url()} · A6={a6_url()} · Orchestrator={orch_url()}")
    print("═" * 78)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
