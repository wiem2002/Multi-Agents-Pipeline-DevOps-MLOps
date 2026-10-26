#!/usr/bin/env python3
"""API HTTP de l'agent A1 (Observability & Detection Studio) — Protocoles A2A & Tableau de bord.

Ce module implémente le composant A1 :
  1. Collecte standardisée OpenTelemetry (Traces, Spans, Métriques, Événements)
  2. Normalisation conforme aux Semantic Conventions OTel (OTLP JSON / W3C TraceContext)
  3. Moteur de Règles & Seuils (Mémoire, Latence p95, Dérive PSI, Dépendances, CI)
  4. Détection automatique et classification d'anomalies
  5. Sortie 1 : AnomalyEvent (contexte enrichi) ──► Orchestrateur Central
  6. Sortie 2 : EarlyWarning (tendances, dérive) ──► A6 (Reliability & Drift)
  7. Protocole de communication inter-agents (A2A) via /health et /request
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

# Chargement configuration environnement
BASE = Path(__file__).resolve().parent
for env_file in (".env", "secret.env"):
    ef = BASE / env_file
    if ef.exists():
        for line in ef.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

import db
import agent1_observability_detection as obs_agent
from otel_observability import get_engine, DEFAULT_THRESHOLDS

AGENT_ID = "A1"
AGENT_NAME = "Observability & Detection"
API_VERSION = "2.0"
DEFAULT_PORT = 8603

app = FastAPI(
    title=f"AgentDeploy · {AGENT_ID} {AGENT_NAME}",
    description="Agent A1 : Collecte · normalisation OpenTelemetry · détection d'anomalies · alertes précoces · A2A.",
    version=API_VERSION,
)

# Configuration CORS pour autoriser l'accès depuis le frontend React / Vite
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Journal de collaboration inter-agents (A2A)
collab_log: List[Dict[str, Any]] = []


def log_collab(direction: str, src: str, dst: str, intent: str, status: str, detail: str = "") -> None:
    collab_log.append({
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "direction": direction,
        "src": src,
        "dst": dst,
        "intent": intent,
        "status": status,
        "detail": detail[:240],
    })
    del collab_log[:-300]


def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def a6_url() -> str:
    return (os.getenv("A6_URL") or "http://127.0.0.1:8600").rstrip("/")


def a2_url() -> str:
    return (os.getenv("A2_URL") or "http://127.0.0.1:8601").rstrip("/")


def a7_url() -> str:
    return (os.getenv("A7_URL") or "http://127.0.0.1:8602").rstrip("/")


def ping_agent(url: str, timeout: float = 2.5) -> Dict[str, Any]:
    if not url:
        return {"configured": False, "reachable": False, "url": None}
    t0 = time.time()
    try:
        req = urllib.request.Request(f"{url}/health", headers={"User-Agent": "AgentDeploy-A1"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return {
                "configured": True,
                "reachable": True,
                "url": url,
                "latency_ms": round((time.time() - t0) * 1000, 1),
                "agent": data.get("agent"),
                "name": data.get("name"),
            }
    except Exception as exc:
        return {"configured": True, "reachable": False, "url": url, "error": exc.__class__.__name__}


def post_json(url: str, payload: dict, timeout: float = 8.0) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, default=str).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": "AgentDeploy-A1"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def ask_peer(peer_url: str, endpoint: str, payload: dict, timeout: float = 8.0) -> dict:
    if not peer_url:
        return {"status": "UNAVAILABLE", "headline": "URL non configurée"}
    try:
        return post_json(f"{peer_url}{endpoint}", payload, timeout=timeout)
    except Exception as exc:
        return {"status": "UNAVAILABLE", "headline": f"Pair injoignable ({exc.__class__.__name__})"}


# ─────────────────────── Modèles Pydantic pour l'API ───────────────────────
class DetectRequest(BaseModel):
    service: str = Field("mlservice", description="Service concerné")
    metrics: Dict[str, Any] = Field(
        default_factory=lambda: {"p95_ms": 0.45, "psi": 0.22, "peak_mib": 3.2},
        description="Métriques observées (p95_ms, psi, peak_mib, etc.)",
    )
    checks: Optional[Dict[str, Any]] = Field(
        default_factory=dict,
        description="Contrôles spécifiques (import_error, flaky_fails, etc.)",
    )
    deployed_commit: Optional[Dict[str, Any]] = Field(
        None,
        description="Détails du commit déployé (sha, author, message, diff)",
    )
    push_early_warning_to_a6: bool = Field(True, description="Transmettre automatiquement les alertes précoces à A6")
    push_anomaly_to_orchestrator: bool = Field(True, description="Transmettre automatiquement l'anomalie à l'Orchestrateur")


class EarlyWarningPayload(BaseModel):
    service: str = "feature-store"
    trend_category: str = "drift_trend"
    risk_level: str = "HIGH"
    leading_indicator: str
    observed_metric: float
    threshold_limit: float
    recommended_action: str


# ─────────────────────── 1. Routes de Base & Contrat A2A ───────────────────────
@app.get("/health", tags=["A2A & Santé"])
def health():
    """Vérification de la disponibilité et des capacités de l'Agent A1."""
    return {
        "status": "ok",
        "agent": AGENT_ID,
        "name": AGENT_NAME,
        "port": int(os.getenv("A1_PORT", DEFAULT_PORT)),
        "routes": ["/health", "/request", "/api/card", "/api/overview", "/api/detect", "/api/anomalies", "/api/early-warnings", "/api/traces", "/api/multi-source"],
        "capabilities": [
            "opentelemetry_1.45.1",
            "w3c_tracecontext",
            "threshold_engine",
            "anomaly_event_generation",
            "early_warning_drift",
            "context_enrichment_rag",
            "a2a_communication",
        ],
    }


@app.post("/request", tags=["A2A & Santé"])
def handle_a2a_request(body: dict = Body(...)):
    """Gestionnaire principal des requêtes inter-agents (A2A).

    Intents supportés :
      - 'detect' / 'observability_cycle' / 'detect_and_enrich' : exécute le cycle d'observabilité
      - 'early_warning' : consultation des alertes précoces
      - 'anomalies' : consultation des anomalies actives
      - 'metrics' : consultation de l'état télémétrique
      - 'ping' : test de joignabilité
    """
    intent = body.get("intent", "")
    sender = body.get("from", "UNKNOWN")
    payload = body.get("payload", {})
    engine = get_engine()

    if intent in ("detect", "observability_cycle", "detect_and_enrich"):
        metrics = payload.get("metrics") or {"p95_ms": 0.42, "psi": 0.18, "peak_mib": 2.7}
        checks = payload.get("checks") or {}
        deployed_commit = payload.get("deployed_commit")
        if not deployed_commit and payload.get("repo"):
            deployed_commit = {
                "sha": "c1a9f38e",
                "author": "devops-engineer",
                "message": f"Pipeline update on {payload.get('repo')}",
                "files": [payload.get("workflow", "ci.yml")],
            }

        result = engine.run_observability_cycle(metrics, checks, deployed_commit)

        # Envoi A2A vers A6 pour chaque EarlyWarning
        if result.get("early_warnings"):
            for ew in result["early_warnings"]:
                try:
                    a6_res = ask_peer(a6_url(), "/request", {"intent": "early_warning", "payload": ew, "from": AGENT_ID})
                    log_collab("out", AGENT_ID, "A6", "early_warning", a6_res.get("status", "SENT"), ew.get("leading_indicator", ""))
                except Exception:
                    pass

        log_collab("in", sender, AGENT_ID, intent, "SUCCESS", f"{result.get('anomalies_count')} anomalies, {result.get('early_warnings_count')} warnings")
        return {
            "status": "ok",
            "answered_by": f"{AGENT_ID} ({AGENT_NAME})",
            "intent": intent,
            **result,
        }

    elif intent == "early_warning":
        service = payload.get("service")
        warnings = get_early_warnings(limit=10)
        if service:
            warnings = [w for w in warnings if w.get("service") == service]
        log_collab("in", sender, AGENT_ID, intent, "SUCCESS", f"{len(warnings)} warnings retournés")
        return {"status": "ok", "service": service, "early_warnings": warnings}

    elif intent == "anomalies":
        anomalies = get_anomalies(limit=10)
        log_collab("in", sender, AGENT_ID, intent, "SUCCESS", f"{len(anomalies)} anomalies retournées")
        return {"status": "ok", "anomalies": anomalies}

    elif intent == "metrics":
        raw = engine.load_multi_source_raw_data()
        return {"status": "ok", "metrics": raw.get("metrics", {}), "thresholds": engine.thresholds}

    elif intent == "ping":
        return {"status": "ok", "agent": AGENT_ID, "pong": True, "time": time.time()}

    else:
        log_collab("in", sender, AGENT_ID, intent, "NOT_SUPPORTED", f"Intention non reconnue : {intent}")
        return {
            "error": f"Intention non supportée par A1 : {intent}",
            "supported_intents": ["detect", "observability_cycle", "detect_and_enrich", "early_warning", "anomalies", "metrics", "ping"],
        }


# ─────────────────────── 2. Métadonnées d'Agent & Liaison Réseau ───────────────────────
@app.get("/api/card", tags=["Front-end & Métadonnées"])
def agent_card():
    """Fiche d'identité technique de l'Agent A1 pour la console web."""
    engine = get_engine()
    return {
        "agent_id": AGENT_ID,
        "name": AGENT_NAME,
        "version": API_VERSION,
        "owner": "Observability & SRE Platform",
        "role": "Collecte · normalisation · détection d'anomalies · alertes précoces",
        "tools": [
            "start_trace",
            "evaluate_rules",
            "evaluate_early_warnings",
            "load_multi_source_raw_data",
            "run_observability_cycle",
            "enrich_context",
        ],
        "intents": ["detect", "detect_and_enrich", "observability_cycle", "early_warning", "anomalies", "metrics", "ping"],
        "lan_ip": lan_ip(),
        "peers": {
            "A6": {"agent": "A6", "env": "A6_URL", **ping_agent(a6_url())},
            "A2": {"agent": "A2", "env": "A2_URL", **ping_agent(a2_url())},
            "A7": {"agent": "A7", "env": "A7_URL", **ping_agent(a7_url())},
        },
        "thresholds": engine.thresholds,
    }


@app.get("/api/link", tags=["Front-end & Métadonnées"])
def get_link_info():
    """Statut de la topologie réseau multi-agents vu par A1."""
    return {
        "self": {
            "agent": AGENT_ID,
            "name": AGENT_NAME,
            "lan_ip": lan_ip(),
            "port": int(os.getenv("A1_PORT", DEFAULT_PORT)),
        },
        "peers": {
            "A6": {"agent": "A6", "env": "A6_URL", **ping_agent(a6_url())},
            "A2": {"agent": "A2", "env": "A2_URL", **ping_agent(a2_url())},
            "A7": {"agent": "A7", "env": "A7_URL", **ping_agent(a7_url())},
        },
        "messages": collab_log[::-1][:100],
    }


@app.post("/api/link", tags=["Front-end & Métadonnées"])
def set_link_info(body: dict = Body(...)):
    target_peer = body.get("peer")
    new_url = (body.get("url") or "").strip().rstrip("/")
    if target_peer in ("A6", "A2", "A7") and new_url:
        os.environ[f"{target_peer}_URL"] = new_url
        return {"status": "UPDATED", "peer": target_peer, "url": new_url, "ping": ping_agent(new_url)}
    raise HTTPException(400, "Pair ou URL invalide")


# ─────────────────────── 3. Routes Données Télémétriques (Front-end) ───────────────────────
@app.get("/api/overview", tags=["Observabilité"])
def get_overview():
    """Synthèse complète de l'état d'observabilité pour le tableau de bord."""
    engine = get_engine()
    raw = engine.load_multi_source_raw_data()
    anomalies = get_anomalies(limit=50)
    warnings = get_early_warnings(limit=50)
    spans = get_traces(limit=20)

    # Comptage réel en base
    total_anomalies = len(anomalies)
    total_warnings = len(warnings)
    try:
        conn = db.get_connection()
        cur = conn.cursor()
        total_anomalies = cur.execute("SELECT count(*) FROM otel_anomalies").fetchone()[0]
        total_warnings = cur.execute("SELECT count(*) FROM otel_early_warnings").fetchone()[0]
        conn.close()
    except Exception:
        pass

    # Répartition par sévérité
    severity_counts = {"CRITICAL": 0, "ERROR": 0, "WARNING": 0, "INFO": 0}
    for a in anomalies:
        sev = a.get("severity", "ERROR")
        severity_counts[sev] = severity_counts.get(sev, 0) + 1

    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "status": "active",
        "agent": AGENT_ID,
        "name": AGENT_NAME,
        "thresholds": engine.thresholds,
        "anomalies_count": total_anomalies,
        "early_warnings_count": total_warnings,
        "traces_count": len(spans),
        "severity_counts": severity_counts,
        "recent_anomalies": anomalies[:5],
        "recent_early_warnings": warnings[:5],
        "metrics_summary": raw.get("metrics", {}),
        "multi_sources_ready": 8,
    }


@app.get("/api/anomalies", tags=["Observabilité"])
def get_anomalies(limit: int = Query(50, ge=1, le=500)):
    """Liste des anomalies critiques détectées (Sortie 1 : AnomalyEvent enrichi)."""
    try:
        return db.get_recent_otel_anomalies(limit)
    except Exception:
        return []


@app.get("/api/early-warnings", tags=["Observabilité"])
def get_early_warnings(limit: int = Query(50, ge=1, le=500)):
    """Liste des alertes précoces prédictives (Sortie 2 : EarlyWarning tendances, dérive)."""
    try:
        return db.get_recent_early_warnings(limit)
    except Exception:
        return []


@app.get("/api/traces", tags=["Observabilité"])
def get_traces(limit: int = Query(50, ge=1, le=500)):
    """Liste des traces et spans OpenTelemetry normalisés OTLP."""
    try:
        conn = db.get_connection()
        cur = conn.cursor()
        cur.execute("SELECT * FROM otel_spans ORDER BY id DESC LIMIT ?", (limit,))
        rows = [dict(r) for r in cur.fetchall()]
        conn.close()
        for r in rows:
            r["slug"] = r.get("trace_id") or str(r.get("id"))
            r["task"] = r.get("name") or "Span OTel"
            r["accepted"] = (r.get("status_code") != "ERROR")
            r["brain"] = "OpenTelemetry OTLP"
            r["created_at"] = r.get("start_time")
            for field in ("attributes", "events"):
                if r.get(field) and isinstance(r[field], str):
                    try:
                        r[field] = json.loads(r[field])
                    except Exception:
                        pass
        return rows
    except Exception:
        # Repli sur les traces récentes en mémoire si la table est vide
        return get_engine().recent_spans[-limit:][::-1]


@app.get("/api/multi-source", tags=["Observabilité"])
def get_multi_source_data():
    """Collecte unifiée des 8 sources brutes (Spécification d'architecture A1)."""
    return get_engine().load_multi_source_raw_data()


@app.post("/api/detect", tags=["Observabilité"])
def trigger_detection(req: DetectRequest):
    """Déclenchement interactif d'un cycle d'observabilité avec métriques personnalisées."""
    engine = get_engine()
    res = engine.run_observability_cycle(
        metrics=req.metrics,
        checks_info=req.checks,
        deployed_commit=req.deployed_commit,
    )

    # Transmission A2A EarlyWarning vers A6
    if req.push_early_warning_to_a6 and res.get("early_warnings"):
        for ew in res["early_warnings"]:
            try:
                a6_res = ask_peer(a6_url(), "/request", {"intent": "early_warning", "payload": ew, "from": AGENT_ID})
                log_collab("out", AGENT_ID, "A6", "early_warning", a6_res.get("status", "SENT"), ew.get("leading_indicator", ""))
            except Exception:
                pass

    # Transmission A2A AnomalyEvent vers Orchestrateur
    if req.push_anomaly_to_orchestrator and res.get("anomalies"):
        for anom in res["anomalies"]:
            try:
                orch_res = ask_peer(a7_url(), "/request", {"intent": "anomaly_event", "payload": anom, "from": AGENT_ID})
                log_collab("out", AGENT_ID, "ORCHESTRATOR", "anomaly_event", orch_res.get("status", "SENT"), anom.get("message", ""))
            except Exception:
                pass

    return res


@app.post("/api/send-early-warning", tags=["A2A Actions"])
def push_early_warning_to_a6(payload: EarlyWarningPayload):
    """Envoi explicite d'un EarlyWarning vers l'Agent A6 (Reliability & Drift) via A2A."""
    data = payload.model_dump()
    res = ask_peer(a6_url(), "/request", {"intent": "early_warning", "payload": data, "from": AGENT_ID})
    log_collab("out", AGENT_ID, "A6", "early_warning", res.get("status", "SENT"), data.get("leading_indicator", ""))
    return {"status": "ok", "target": "A6", "response": res}


@app.post("/api/send-anomaly-event", tags=["A2A Actions"])
def push_anomaly_to_orchestrator(body: dict = Body(...)):
    """Envoi explicite d'un AnomalyEvent vers l'Orchestrateur via A2A."""
    res = ask_peer(a7_url(), "/request", {"intent": "anomaly_event", "payload": body, "from": AGENT_ID})
    log_collab("out", AGENT_ID, "ORCHESTRATOR", "anomaly_event", res.get("status", "SENT"), body.get("message", ""))
    return {"status": "ok", "target": "ORCHESTRATOR", "response": res}


# ─────────────────────── Démarrage Serveur ───────────────────────
if __name__ == "__main__":
    import uvicorn
    parser = argparse.ArgumentParser(description=f"API Agent {AGENT_ID}")
    parser.add_argument("--host", default=os.getenv("A1_HOST", "0.0.0.0"), help="Hôte d'écoute")
    parser.add_argument("--port", type=int, default=int(os.getenv("A1_PORT", DEFAULT_PORT)), help="Port HTTP")
    args = parser.parse_args()

    line = "═" * 78
    print(f"\n{line}\n  AgentDeploy · Agent {AGENT_ID} {AGENT_NAME} · API v{API_VERSION}\n{line}")
    print(f"  Ce poste      : http://127.0.0.1:{args.port}      (Documentation Swagger : /docs)")
    print(f"  Réseau local  : http://{lan_ip()}:{args.port}   ← Adresse A2A pour l'Orchestrateur et A6")
    print(f"  Liaison A6    : A6_URL={a6_url()}")
    print(f"  Liaison A2    : A2_URL={a2_url()}")
    print(f"  Liaison A7    : A7_URL={a7_url()}")
    print(line)

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
