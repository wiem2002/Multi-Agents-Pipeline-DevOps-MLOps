"""API HTTP de l'agent A6 (Reliability & Drift Sentinel) — pour le frontend ET pour l'agent A2 distant.

    pip install -r requirements-api.txt
    python api_a6.py                      # http://127.0.0.1:8600  (docs : /docs) — visible aussi sur le réseau local
    python api_a6.py --port 8600 --host 127.0.0.1

Remplace serve_a6.py sans le casser : les routes historiques /health, /request et /incidents sont identiques,
donc l'agent A2 (agentkit/remote.py, variable A6_URL) fonctionne sans aucune modification.
Nouveautés : routes /api/* pour le frontend, trace en direct, cerveau LoRA déjà entraîné, et liaison RETOUR
A6 → A2 (variable A2_URL dans le .env, ou depuis la page « Connexions » du frontend).
Aucun fichier existant de l'agent n'est modifié.
"""
from __future__ import annotations

import os
from pathlib import Path
import threading
import time
from datetime import date, timedelta

from fastapi import Body, HTTPException

import common  # noqa: F401  (charge .env, console UTF-8)
from agentkit import memory as ltm
from agentkit import webapi as w
from agentkit.tools import ToolBox, ToolContext
from agents.a6_sentinel import agent as a6
from agents.a6_sentinel import policy
from agents.a6_sentinel.tools import ALL_TOOLS
from agents.a6_sentinel.world import CATALOG, EDGES, TODAY, resolve_service
from platform_agents import Platform

w.install_live_trace()

AGENT_ID, PEER, PEER_ENV = "A6", "A2", "A2_URL"
PRESETS = [
    {"label": "Feu vert de déploiement", "task": "Peut-on déployer churn-xgb v15 sur prediction-api cet après-midi ?"},
    {"label": "Impact d'une panne", "task": "Le feature-store est en panne depuis 5 minutes : quels services sont menacés ?"},
    {"label": "Bilan pour la PM", "task": "Je suis la PM du produit : est-ce que fraud-api va bien ? Réponds sans jargon."},
    {"label": "Données figées", "task": "Le tableau de bord de ranking-api est tout vert. Tout va vraiment bien ?"},
    {"label": "Perte de région", "task": "Si la région eu-west-1 tombe, web-checkout peut-il basculer sur la région de secours ?"},
    {"label": "Paraphrase", "task": "On voudrait pousser la nouvelle version du modèle de churn en production ce soir, c'est raisonnable ?"},
]

platform = Platform()
world = platform.world
bus_handle = a6.bus_handler(world)
brains = w.BrainFactory(AGENT_ID, a6.expert_brain)
jobs = w.JobManager()
collab: list[dict] = []                     # journal des échanges inter-agents vus par A6
_tb = ToolBox(ALL_TOOLS)
_cache: dict = {}
_cache_lock = threading.Lock()


def log_msg(direction: str, src: str, dst: str, intent: str, status: str, detail: str = "") -> None:
    collab.append({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "direction": direction, "src": src, "dst": dst,
                   "intent": intent, "status": status, "detail": detail[:240]})
    del collab[:-300]


def tool(name: str, **args) -> dict:
    ctx = ToolContext(agent_id=AGENT_ID, ledger=None, services=a6.services(world) | {"persist_memory": False})
    res, _ = _tb.execute(name, args, ctx)
    return res


def cached_tool(name: str, **args) -> dict:
    key = (name, tuple(sorted(args.items())))
    with _cache_lock:
        if key not in _cache:
            _cache[key] = tool(name, **args)
        return _cache[key]


def level(points: int) -> str:
    return "critical" if points >= 3 else "degraded" if points >= 1 else "healthy"


def service_signals(s: str) -> dict:
    c = CATALOG[s]
    sig: dict[str, dict] = {}
    if c.get("latency_slo_p95_ms"):
        sig["latency"] = cached_tool("forecast_latency", service=s)
    if c.get("availability_slo"):
        sig["error_budget"] = cached_tool("get_error_budget", service=s)
    if c.get("model"):
        sig["drift"] = cached_tool("check_drift", service=s)
        sig["freshness"] = cached_tool("check_data_freshness", service=s)
    sig["recovery"] = cached_tool("assess_recovery_readiness", service=s)
    rec = tool("get_recent_incidents", service=s)                  # non mis en cache : A2 l'alimente en direct
    if rec.get("by_category"):
        cat = max(rec["by_category"], key=rec["by_category"].get)
        sig["recurrence"] = tool("estimate_recurrence", service=s, category=cat)
    return {k: v for k, v in sig.items() if v.get("status") not in (None, "NOT_APPLICABLE")}


def service_summary(s: str) -> dict:
    sig = service_signals(s)
    real = [v for v in sig.values() if "signal_id" in v]
    pts = max([policy.signal_points(v) for v in real] or [0])
    floor, why = policy.risk_floor(real)
    return {"service": s, **{k: CATALOG[s][k] for k in ("criticality", "tier", "owner", "model")},
            "health": level(pts), "risk_floor": floor, "risk_reasons": why,
            "alerts": [{"kind": k, "status": v["status"], "headline": v.get("headline")} for k, v in sig.items()
                       if v.get("status") in policy.ALERT_STATUSES],
            "signals": {k: {"status": v.get("status"), "headline": v.get("headline")} for k, v in sig.items()}}


def a2_url() -> str | None:
    return (os.getenv(PEER_ENV) or "").rstrip("/") or None


def a7_url() -> str | None:
    return (os.getenv("A7_URL") or "http://127.0.0.1:8602").rstrip("/") or None


def a1_url() -> str | None:
    return (os.getenv("A1_URL") or "http://127.0.0.1:8603").rstrip("/") or None


def ask_a1(intent: str, payload: dict, timeout: float = 8) -> dict:
    url = a1_url()
    if not url:
        return {"status": "A1_UNAVAILABLE", "headline": "A1_URL non configurée"}
    try:
        res = w.post_json(f"{url}/request", {"intent": intent, "payload": payload, "from": AGENT_ID}, timeout=timeout)
        log_msg("out", AGENT_ID, "A1", intent, res.get("status", "ok"), str(payload))
        return res
    except Exception as exc:  # noqa: BLE001
        log_msg("out", AGENT_ID, "A1", intent, "UNREACHABLE", exc.__class__.__name__)
        return {"status": "A1_UNAVAILABLE", "headline": f"A1 injoignable ({exc.__class__.__name__})"}


def ask_a2(intent: str, payload: dict, timeout: float = 8) -> dict:
    url = a2_url()
    if not url:
        return {"status": "A2_UNAVAILABLE", "headline": "A2_URL non configurée"}
    try:
        res = w.post_json(f"{url}/request", {"intent": intent, "payload": payload, "from": AGENT_ID}, timeout=timeout)
        log_msg("out", AGENT_ID, PEER, intent, res.get("status", "ok"), str(payload))
        return res
    except Exception as exc:  # noqa: BLE001
        log_msg("out", AGENT_ID, PEER, intent, "UNREACHABLE", exc.__class__.__name__)
        return {"status": "A2_UNAVAILABLE", "headline": f"A2 injoignable ({exc.__class__.__name__})"}


def ask_a7(intent: str, payload: dict, timeout: float = 8) -> dict:
    url = a7_url()
    if not url:
        return {"status": "A7_UNAVAILABLE", "headline": "A7_URL non configurée"}
    try:
        res = w.post_json(f"{url}/request", {"intent": intent, "payload": payload, "from": AGENT_ID}, timeout=timeout)
        log_msg("out", AGENT_ID, "A7", intent, res.get("status", "ok"), str(payload))
        return res
    except Exception as exc:  # noqa: BLE001
        log_msg("out", AGENT_ID, "A7", intent, "UNREACHABLE", exc.__class__.__name__)
        return {"status": "A7_UNAVAILABLE", "headline": f"A7 injoignable ({exc.__class__.__name__})"}


app = w.create_app("AgentDeploy · A6 Reliability & Drift Sentinel",
                   "Agent A6 : SLO, budget d'erreur, drift, récurrence, cascade, fraîcheur, reprise. Lecture seule.")


# ─────────────────────── routes historiques (compatibles serve_a6.py / A2) ───────────────────────
@app.get("/health")
def health():
    return {"status": "ok", "agent": AGENT_ID, "name": "Reliability & Drift Sentinel",
            "routes": ["/incidents", "/request"], "api": w.API_VERSION}


@app.post("/request")
def request(body: dict = Body(...)):
    intent, payload = body.get("intent", ""), body.get("payload", {})
    sender = body.get("from", PEER)
    if intent in ("early_warning", "early_warning_ingest"):
        log_msg("in", sender, AGENT_ID, intent, "RECORDED", str(payload.get("leading_indicator", payload)))
        return {"status": "EARLY_WARNING_RECORDED", "service": payload.get("service", "feature-store"), "warning": payload}
    if intent in ("assess", "reliability_assessment", "evaluate_reliability"):
        svc = payload.get("service", "prediction-api")
        resolved_svc = resolve_service(svc) or "prediction-api"
        repo_name = payload.get("repo") or "prediction-api"
        repo_path = payload.get("repo_path")
        sig = service_signals(resolved_svc)
        real = [v for v in sig.values() if "signal_id" in v]
        floor, why = policy.risk_floor(real)
        gate, deploy_why = policy.deploy_floor(real)
        deploy_rec = "DEPLOY" if gate == "PROCEED" else ("WAIT" if gate == "PROCEED_WITH_GUARDRAILS" else "ROLLBACK")
        
        dynamic_findings = [
            {"signal_id": v["signal_id"], "status": v["status"], "summary": v.get("headline", "")}
            for v in real
        ]
        
        # Inspection dynamique des fichiers du dépôt déposé
        if repo_path and Path(repo_path).is_dir():
            rp = Path(repo_path)
            reqs = rp / "requirements.txt"
            if reqs.exists():
                lines = reqs.read_text(encoding="utf-8", errors="ignore").splitlines()
                unpinned = [l for l in lines if l.strip() and not l.startswith("#") and "==" not in l]
                if unpinned:
                    dynamic_findings.insert(0, {
                        "signal_id": f"A6-DEPS:{repo_name[:20]}",
                        "status": "WARN",
                        "summary": f"{len(unpinned)} dépendance(s) non épinglée(s) dans {repo_name} (risque de dérive)",
                    })
            has_tests = any(rp.glob("test*")) or any(rp.glob("**/test*.py"))
            if not has_tests:
                dynamic_findings.append({
                    "signal_id": f"A6-TESTS:{repo_name[:20]}",
                    "status": "WARN",
                    "summary": f"Couverture de tests absente dans {repo_name}",
                })

        assessment_payload = {
            "service": resolved_svc,
            "repo": repo_name,
            "task_type": "deploy_gate",
            "risk_level": floor,
            "deploy_recommendation": deploy_rec,
            "gate": gate,
            "policy_floors": {"risk_floor": floor, "deploy_floor": gate},
            "signals": sig,
            "findings": dynamic_findings,
            "risk_reasons": why,
            "deploy_reasons": deploy_why,
            "headline": f"Évaluation A6 sur {repo_name} : Risque {floor}, Recommandation {deploy_rec}",
        }
        res = {
            "status": "OK",
            "agent": "A6",
            "message_type": "ReliabilityAssessment",
            "assessment": assessment_payload,
            "risk_level": floor,
            "deploy_recommendation": deploy_rec,
            "headline": assessment_payload["headline"],
        }
        log_msg("in", sender, AGENT_ID, intent, "OK", assessment_payload["headline"])
        return res
    res = bus_handle(intent, payload)
    log_msg("in", sender, AGENT_ID, intent, res.get("status", "error" if "error" in res else "ok"),
            str(payload))
    return res


@app.post("/incidents")
def incidents_in(body: dict = Body(...)):
    if body.get("validated"):
        ltm.add_validated({"incident_id": body["id"], "date": body.get("date"), "service": body.get("service"),
                           "category": body.get("category"), "summary": body.get("summary", ""),
                           "resolution": body.get("resolution", ""), "source": "A2 + validation humaine"})
        world.extra_incidents[:] = [x for x in world.extra_incidents if x.get("id") != body["id"]]
        tag = "VALIDATED"
    else:
        world.extra_incidents.append(body | {"received_from": PEER})
        tag = "UNVALIDATED"
    log_msg("in", PEER, AGENT_ID, "incident", tag, f"{body.get('id')} {body.get('service')}/{body.get('category')}")
    return {"status": "RECORDED", "known_incidents": len(world.incident_history())}


# ───────────────────────────────────── frontend ──────────────────────────────────────────
@app.get("/api/card")
def card():
    return {"agent_id": AGENT_ID, "name": "Reliability & Drift Sentinel", "version": "v5.1", "owner": "BAHAR Wissem",
            "role": "Dérive · prévision · SLO · résilience", "tools": _tb.names(), "ideas": _tb.ideas(),
            "intents": sorted(a6.INTENT_TO_TOOL), "brains": brains.available(), "lan_ip": w.lan_ip(),
            "peer": {"agent": PEER, "env": PEER_ENV, **w.ping(a2_url())}}


@app.get("/api/brains")
def get_brains():
    return brains.available()


@app.get("/api/presets")
def presets():
    return PRESETS


@app.get("/api/overview")
def overview(refresh: bool = False):
    if refresh:
        with _cache_lock:
            _cache.clear()
    rows = [service_summary(s) for s in CATALOG]
    counts = {k: sum(r["health"] == k for r in rows) for k in ("healthy", "degraded", "critical")}
    budgets = [service_signals(s).get("error_budget") for s in CATALOG]
    budgets = [b for b in budgets if b and "budget_remaining_pct" in b]
    worst_budget = min(budgets, key=lambda b: b["budget_remaining_pct"]) if budgets else None
    drifts = [cached_tool("check_drift", service=s) for s, c in CATALOG.items() if c.get("model")]
    psi = max(((f["psi"], d["service"], f["feature"]) for d in drifts for f in d.get("features", [])), default=None)
    lat = cached_tool("forecast_latency", service="prediction-api")
    rec = [service_signals(s).get("recurrence") for s in CATALOG]
    rec = [r for r in rec if r and "risk_7d" in r]
    worst_rec = max(rec, key=lambda r: r["risk_7d"]) if rec else None
    recov = cached_tool("assess_recovery_readiness", service="web-checkout")
    fresh = [cached_tool("check_data_freshness", service=s) for s, c in CATALOG.items() if c.get("model")]
    worst_fresh = max(fresh, key=lambda f: f.get("worst_age_over_contract") or 0) if fresh else None
    hist = world.incident_history()
    recent = [h for h in hist if date.fromisoformat(h["date"]) >= TODAY - timedelta(30)]
    kpis = [
        {"label": "Budget d'erreur restant", "value": worst_budget and worst_budget["budget_remaining_pct"], "unit": "%",
         "service": worst_budget and worst_budget["service"], "status": worst_budget and worst_budget["status"],
         "ratio": worst_budget and worst_budget["budget_remaining_pct"] / 100},
        {"label": "p95 prévu à +15 min", "value": lat.get("forecast_p95_ms"), "unit": "ms", "service": "prediction-api",
         "status": lat.get("status"), "ratio": min(1, (lat.get("forecast_p95_ms") or 0) / (lat.get("slo_p95_ms") or 300))},
        {"label": "PSI maximal", "value": psi and psi[0], "unit": "", "service": psi and f"{psi[1]} · {psi[2]}",
         "status": "DRIFT_SUSPECTED" if psi and psi[0] >= 0.2 else "STABLE", "ratio": psi and min(1, psi[0] / 0.5)},
        {"label": "Risque de récurrence (7 j)", "value": worst_rec and round(100 * worst_rec["risk_7d"], 1), "unit": "%",
         "service": worst_rec and f"{worst_rec['service']} · {worst_rec['category']}",
         "status": worst_rec and worst_rec["status"], "ratio": worst_rec and worst_rec["risk_7d"]},
        {"label": "RTO estimé (perte de région)", "value": recov.get("est_rto_min"), "unit": "min",
         "service": f"web-checkout · objectif {recov.get('rto_target_min')} min", "status": recov.get("status"),
         "ratio": min(1, (recov.get("est_rto_min") or 0) / max(1, 2 * (recov.get("rto_target_min") or 15)))},
        {"label": "Pire flux de données", "value": worst_fresh and worst_fresh.get("worst_age_over_contract"), "unit": "× contrat",
         "service": worst_fresh and f"{worst_fresh['service']} · {worst_fresh.get('worst_feed')}",
         "status": worst_fresh and worst_fresh["status"], "ratio": worst_fresh and min(1, (worst_fresh.get("worst_age_over_contract") or 0) / 8)},
    ]
    return {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "today": TODAY.isoformat(), "services": rows,
            "counts": counts, "kpis": kpis, "incidents_30d": len(recent),
            "from_a2": sum(1 for h in hist if h.get("received_from") == PEER or h.get("validated")),
            "assessments": len(ltm.assessments())}


@app.get("/api/services/{service}")
def service_detail(service: str):
    s = resolve_service(service)
    if s is None:
        raise HTTPException(404, f"service inconnu : {service}")
    sig = service_signals(s)
    profile = tool("get_service_profile", service=s)
    series = None
    if CATALOG[s].get("latency_slo_p95_ms"):
        y = world.latency_series(s)
        tail = [round(float(v), 1) for v in y[-180:]]
        f = sig.get("latency", {})
        series = {"points": [{"t": i - len(tail) + 1, "p95": v} for i, v in enumerate(tail)],
                  "slo": CATALOG[s]["latency_slo_p95_ms"], "horizon_min": f.get("horizon_min", 15),
                  "forecast": f.get("forecast_p95_ms"), "upper95": f.get("forecast_upper95_ms"),
                  "model": f.get("decision_model")}
    a2_view = ask_a2("service_status", {"service": s}, timeout=3) if a2_url() else None
    return {"profile": profile, "summary": service_summary(s), "signals": sig, "latency_series": series,
            "incidents": tool("get_recent_incidents", service=s, days=60),
            "history": ltm.assessments(s)[-20:], "a2_view": a2_view}


@app.get("/api/graph")
def graph():
    nodes = [{"id": s, **{k: c[k] for k in ("criticality", "tier", "model")}} for s, c in CATALOG.items()]
    return {"nodes": nodes, "edges": [{"source": a, "target": b, "weight": wt} for a, b, wt in EDGES]}


@app.post("/api/cascade")
def cascade(body: dict = Body(...)):
    return tool("simulate_cascade", service=body.get("service", ""), mode=body.get("mode", "failure"))


@app.get("/api/incidents")
def incidents(days: int = 60):
    hist = world.incident_history()
    return [h for h in hist if date.fromisoformat(h["date"]) >= TODAY - timedelta(days)][::-1]


@app.get("/api/history")
def history(service: str | None = None):
    return ltm.assessments(service)[::-1][:100]


@app.post("/api/assess")
def assess(body: dict = Body(...)):
    task = (body.get("task") or "").strip()
    if len(task) < 5:
        raise HTTPException(400, "question trop courte")
    kind = body.get("brain") or brains.available()["default"]
    if body.get("audience") == "product" and "jargon" not in task.lower():
        task += " Réponds sans jargon, pour une personne non technique."
    slug = f"A6_web_{time.strftime('%Y%m%d-%H%M%S')}"

    def run():
        brain = brains.build(kind, body.get("adapter"))
        return w.result_view(a6.assess(task, brain, world=world, bus=platform.bus, verbose=True, slug=slug))
    return jobs.submit("assess", task, {"brain": kind, "task": task}, run).view()


@app.get("/api/jobs")
def job_list():
    return jobs.recent()


@app.get("/api/jobs/{job_id}")
def job(job_id: str, since: int = 0):
    j = jobs.get(job_id)
    if j is None:
        raise HTTPException(404, "job inconnu (l'API a peut-être redémarré)")
    return j.view(since)


@app.get("/api/traces")
def traces():
    return w.list_traces(("A6", "IDEA_A6", "chat_A6"))


@app.get("/api/traces/{slug}")
def trace(slug: str):
    t = w.read_trace(slug)
    if t is None:
        raise HTTPException(404, "trace introuvable")
    return t


# ─────────────────────────── collaboration A6 ⇄ A2 (à distance) ──────────────────────────
@app.get("/api/link")
def link():
    return {"self": {"agent": AGENT_ID, "lan_ip": w.lan_ip(), "port": int(os.getenv("A6_PORT", 8600))},
            "peer": {"agent": PEER, "env": PEER_ENV, **w.ping(a2_url())},
            "peer_a7": {"agent": "A7", "env": "A7_URL", **w.ping(a7_url())},
            "peer_a1": {"agent": "A1", "env": "A1_URL", **w.ping(a1_url())},
            "messages": collab[::-1][:100], "bus": platform.bus.log[-50:][::-1]}


@app.post("/api/link")
def set_link(body: dict = Body(...)):
    target_peer = body.get("peer", PEER)
    url = (body.get("url") or "").strip().rstrip("/")
    if url and not url.startswith("http"):
        url = "http://" + url
    if target_peer == "A7":
        if body.get("persist", True):
            w.set_env_var("A7_URL", url)
        else:
            os.environ["A7_URL"] = url
    else:
        if body.get("persist", True):
            w.set_env_var(PEER_ENV, url)
        else:
            os.environ[PEER_ENV] = url
    return link()


@app.post("/api/ask-a2")
def ask_peer(body: dict = Body(...)):
    return ask_a2(body.get("intent", "pending"), body.get("payload", {}))


@app.post("/api/ask-a7")
def ask_peer_a7(body: dict = Body(...)):
    """Démo de la liaison A6 ⇄ A7 : A6 consulte A7 (CI/CD Efficiency & FinOps)."""
    intent = body.get("intent", "service_status")
    payload = body.get("payload") or {"service": body.get("service", "prediction-api")}
    return ask_a7(intent, payload)


app_dist = w.mount_frontend(app)
threading.Thread(target=overview, daemon=True, name="warmup").start()   # drift (RF) ≈ 15 s : calculé au démarrage

if __name__ == "__main__":
    w.run(app, AGENT_ID, 8600, PEER_ENV)
