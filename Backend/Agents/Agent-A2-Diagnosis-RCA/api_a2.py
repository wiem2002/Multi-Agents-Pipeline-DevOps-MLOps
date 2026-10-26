"""API HTTP de l'agent A2 (Diagnostic & Root Cause Analysis) — pour le frontend ET pour l'agent A6 distant.

    pip install -r requirements-api.txt
    python api_a2.py                      # http://127.0.0.1:8601  (docs : /docs) — visible aussi sur le réseau local
    python api_a2.py --port 8601 --host 127.0.0.1

A2 consulte A6 exactement comme avant (agentkit/remote.py + A6_URL dans le .env) ; cette API ajoute :
  • des routes /api/* pour le frontend (incidents, diagnostic avec trace en direct, revue humaine HITL…) ;
  • une route /request pour que A6 (ou l'orchestrateur) interroge A2 À DISTANCE (liaison retour A6 → A2) ;
  • le choix du cerveau, dont le modèle LoRA déjà entraîné (outputs/lora*).
Aucun fichier existant de l'agent n'est modifié.
"""
from __future__ import annotations

import json
import os
import random
import time

from fastapi import Body, HTTPException

import common  # noqa: F401  (charge .env, console UTF-8)
from agentkit import memory as ltm
from agentkit import webapi as w
from agentkit.remote import RemoteIncidentSink
from agents.a2_diagnostic import agent as a2
from agents.a2_diagnostic.scenarios import SERVICES, generate
from common import OUT
from platform_agents import Platform

w.install_live_trace()

AGENT_ID, PEER, PEER_ENV = "A2", "A6", "A6_URL"
FAMILIES = ["DEPENDENCY_CONFLICT", "RESOURCE_EXHAUSTION", "CODE_REGRESSION", "DATA_ISSUE", "CONFIG_ERROR",
            "AMBIGUOUS", "NO_EVIDENCE"]
LABELS = {"INC-042": "Conflit de version scikit-learn après déploiement (fil rouge)",
          "INC-087": "Deux causes plausibles (OOM + pandas) : l'agent cherche la preuve qui départage",
          "INC-101": "Features manquantes : A2 consulte A6 (drift)",
          "INC-102": "Erreur de configuration hors catalogue (éclaireur B03)",
          "INC-085": "Latence ranking-api sans preuve poussée", "INC-086": "CUDA OOM sur l'entraînement"}

platform = Platform()
store = a2.services()["store"]
brains = w.BrainFactory(AGENT_ID, a2.expert_brain)
jobs = w.JobManager()
collab: list[dict] = []
WEB_INCIDENTS = "a2_web_incidents.json"     # incidents simulés depuis le frontend (dossier memory/, propre au poste)


def log_msg(direction: str, src: str, dst: str, intent: str, status: str, detail: str = "") -> None:
    collab.append({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "direction": direction, "src": src, "dst": dst,
                   "intent": intent, "status": status, "detail": detail[:240]})
    del collab[:-300]


# ── la liaison A2 → A6 & A7 (RemoteAgent) ──
_remote = platform.bus.handlers["A6"].__self__
_remote_a7 = platform.bus.handlers["A7"].__self__


def _logged_remote(intent: str, payload: dict) -> dict:
    res = _remote.handle(intent, payload)
    log_msg("out", AGENT_ID, PEER, intent, res.get("status", "ok"), json.dumps(payload, ensure_ascii=False))
    return res


def _logged_remote_a7(intent: str, payload: dict) -> dict:
    res = _remote_a7.handle(intent, payload)
    log_msg("out", AGENT_ID, "A7", intent, res.get("status", "ok"), json.dumps(payload, ensure_ascii=False))
    return res


platform.bus.register("A6", _logged_remote)
platform.bus.register("A7", _logged_remote_a7)


class LoggedSink(RemoteIncidentSink):
    def append(self, incident: dict) -> None:
        super().append(incident)
        if self.url:
            log_msg("out", AGENT_ID, PEER, "incident", "SENT", f"{incident.get('id')} {incident.get('service')}/{incident.get('category')}")


platform.shared_incidents = LoggedSink()


def a6_url() -> str | None:
    return (os.getenv(PEER_ENV) or "").rstrip("/") or None


def a7_url() -> str | None:
    return (os.getenv("A7_URL") or "http://127.0.0.1:8602").rstrip("/") or None


def a1_url() -> str | None:
    return (os.getenv("A1_URL") or "http://127.0.0.1:8603").rstrip("/") or None


def _seed_incidents() -> None:
    store.add(generate(11, "DATA_ISSUE", service="prediction-api", incident_id="INC-101"))      # comme run_agents demo
    store.add(generate(12, "CONFIG_ERROR", service="fraud-api", incident_id="INC-102"))
    p = ltm.memory_dir() / WEB_INCIDENTS
    if p.exists():
        for sc in json.loads(p.read_text(encoding="utf-8")):
            store.add(sc)


_seed_incidents()


def _web_incidents() -> list[dict]:
    p = ltm.memory_dir() / WEB_INCIDENTS
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []


def diagnosis_of(iid: str) -> dict | None:
    p = OUT / "agents" / f"A2_{iid}_diagnosis.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def review_state(iid: str) -> str | None:
    if any(r["incident_id"] == iid for r in ltm.validated()):
        return "validated"
    if any(r["incident_id"] == iid for r in ltm.pending()):
        return "pending"
    if any(r.get("incident_id") == iid for r in ltm._read("rejected_diagnoses.jsonl")):
        return "rejected"
    return None


def incident_row(iid: str, case: dict) -> dict:
    ev = case["anomaly_event"]
    d = diagnosis_of(iid)
    p = (d or {}).get("payload", {})
    lead = (p.get("hypotheses") or [{}])[0]
    return {"id": iid, "service": ev["service_id"], "signal": ev["signal"], "value": ev["value"],
            "baseline": ev["baseline"], "severity": ev["severity"], "environment": ev["environment"],
            "detected_at": ev["detected_at"], "evidence": len(case.get("evidence", [])),
            "log_lines": len(case.get("log_window", [])), "label": LABELS.get(iid, case.get("label")),
            "simulated": bool(case.get("simulated")),
            "diagnosis": d and {"status": d.get("status"), "root_cause": lead.get("type"), "computed_at": d.get("computed_at"),
                                "support": lead.get("support_share"), "model": d.get("model")},
            "review": review_state(iid)}


app = w.create_app("AgentDeploy · A2 Diagnostic & Root Cause Analysis",
                   "Agent A2 : diagnostic d'incident, mémoire d'incidents (RAG), graphe causal, revue humaine. Lecture seule.")


# ─────────────────────── routes inter-agents (A6 / orchestrateur → A2) ───────────────────────
@app.get("/health")
def health():
    return {"status": "ok", "agent": AGENT_ID, "name": "Diagnostic & Root Cause Analysis",
            "routes": ["/request"], "api": w.API_VERSION}


@app.post("/request")
def request(body: dict = Body(...)):
    """Intentions : incident · diagnosis · service_status · pending (réponses déterministes, sans LLM)."""
    intent, payload = body.get("intent", ""), body.get("payload", {})
    if intent == "incident":
        c = store.cases.get(payload.get("incident_id", ""))
        res = {"status": "UNKNOWN_INCIDENT"} if c is None else {"status": "OK", **incident_row(payload["incident_id"], c)}
    elif intent == "diagnosis":
        d = diagnosis_of(payload.get("incident_id", ""))
        res = {"status": "NO_DIAGNOSIS"} if d is None else {"status": d.get("status"), "report": d.get("payload", {})}
    elif intent == "service_status":
        svc = payload.get("service", "")
        rows = [incident_row(i, c) for i, c in store.cases.items() if c["anomaly_event"]["service_id"] == svc]
        open_rows = [r for r in rows if r["review"] != "validated"]
        res = {"status": "OPEN_INCIDENTS" if open_rows else "NO_OPEN_INCIDENT", "service": svc,
               "open_incidents": open_rows, "validated": [r["id"] for r in rows if r["review"] == "validated"],
               "headline": f"A2 : {len(open_rows)} incident(s) non clos sur {svc}"}
    elif intent == "pending":
        rows = ltm.pending()
        res = {"status": "OK", "pending": rows, "headline": f"{len(rows)} diagnostic(s) en attente de validation"}
    else:
        res = {"error": f"intention non supportée par A2 : {intent}",
               "supported": ["incident", "diagnosis", "service_status", "pending"]}
    log_msg("in", body.get("from", PEER), AGENT_ID, intent, res.get("status", "error"), json.dumps(payload, ensure_ascii=False))
    return res


# ───────────────────────────────────── frontend ──────────────────────────────────────────
@app.get("/api/card")
def card():
    return {"agent_id": AGENT_ID, "name": "Diagnostic & Root Cause Analysis", "version": "v5.1", "owner": "BAHAR Wissal",
            "role": "Corrélation · RAG · causes probables", "tools": a2.SPEC.toolbox.names(), "ideas": a2.SPEC.toolbox.ideas(),
            "intents": ["incident", "diagnosis", "service_status", "pending"], "brains": brains.available(),
            "lan_ip": w.lan_ip(), "peer": {"agent": PEER, "env": PEER_ENV, **w.ping(a6_url())}}


@app.get("/api/brains")
def get_brains():
    return brains.available()


@app.get("/api/incidents")
def incidents():
    rows = [incident_row(i, c) for i, c in store.cases.items()]
    return sorted(rows, key=lambda r: r["detected_at"], reverse=True)


@app.get("/api/incidents/{iid}")
def incident(iid: str):
    c = store.cases.get(iid)
    if c is None:
        raise HTTPException(404, f"incident inconnu : {iid}")
    report = OUT / "agents" / f"A2_{iid}_report.md"
    svg = OUT / "agents" / f"A2_{iid}_causal_graph.svg"
    return {"row": incident_row(iid, c), "anomaly_event": c["anomaly_event"], "evidence": c.get("evidence", []),
            "on_demand": sorted((c.get("on_demand") or {}).keys()),
            "log_window": c.get("log_window", [])[-120:], "diagnosis": diagnosis_of(iid),
            "report_md": report.read_text(encoding="utf-8") if report.exists() else None,
            "causal_graph_svg": svg.read_text(encoding="utf-8") if svg.exists() else None}


@app.get("/api/families")
def families():
    return {"families": FAMILIES, "services": SERVICES}


@app.post("/api/incidents/simulate")
def simulate(body: dict = Body(default={})):
    fam = body.get("family") or random.choice(FAMILIES[:5])
    svc = body.get("service") or random.choice(SERVICES)
    existing = set(store.cases)
    n = 200
    while f"INC-{n}" in existing:
        n += 1
    sc = generate(random.randint(1000, 99999), fam, service=svc, incident_id=f"INC-{n}")
    sc["simulated"] = True
    sc["label"] = f"Incident simulé ({fam})"
    store.add(sc)
    rows = [x for x in _web_incidents() if x["anomaly_event"]["incident_id"] != sc["anomaly_event"]["incident_id"]]
    (ltm.memory_dir() / WEB_INCIDENTS).write_text(json.dumps(rows + [sc], ensure_ascii=False), encoding="utf-8")
    return incident_row(sc["anomaly_event"]["incident_id"], sc)


@app.post("/api/diagnose")
def diagnose(body: dict = Body(...)):
    iid = body.get("incident_id", "")
    if iid not in store.cases:
        raise HTTPException(404, f"incident inconnu : {iid}")
    kind = body.get("brain") or brains.available()["default"]
    audience = body.get("audience") if body.get("audience") in ("sre", "ml_engineer", "product") else None

    def run():
        brain = brains.build(kind, body.get("adapter"))
        r = platform.diagnose(iid, brain=brain, audience=audience, verbose=True, slug=f"A2_{iid}")
        return w.result_view(r) | {"incident_id": iid}
    return jobs.submit("diagnose", iid, {"brain": kind, "incident_id": iid, "audience": audience}, run).view()


@app.get("/api/jobs")
def job_list():
    return jobs.recent()


@app.get("/api/jobs/{job_id}")
def job(job_id: str, since: int = 0):
    j = jobs.get(job_id)
    if j is None:
        raise HTTPException(404, "job inconnu (l'API a peut-être redémarré)")
    return j.view(since)


# ── revue humaine (HITL) : la mémoire d'incidents n'apprend que ce qu'un humain a validé ──
@app.get("/api/review")
def review():
    return {"pending": ltm.pending(), "validated": ltm.validated()[::-1],
            "rejected": ltm._read("rejected_diagnoses.jsonl")[::-1], "memory_dir": str(ltm.memory_dir())}


@app.post("/api/review/{iid}/validate")
def validate(iid: str, body: dict = Body(default={})):
    try:
        e = ltm.validate(iid, body.get("resolution") or "résolution non précisée", reviewer=body.get("reviewer") or "humain",
                         category=body.get("category"))
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    a2.reset_memory()
    forwarded = False
    if a6_url():
        sink = LoggedSink(a6_url())
        sink.append({"id": e["incident_id"], "date": e["date"], "service": e["service"], "category": e["category"],
                     "validated": True, "summary": e["summary"], "resolution": e["resolution"]})
        forwarded = True
    return {"validated": e, "forwarded_to_a6": forwarded}


@app.post("/api/review/{iid}/reject")
def reject(iid: str, body: dict = Body(default={})):
    try:
        e = ltm.reject(iid, body.get("reason") or "diagnostic jugé incorrect", reviewer=body.get("reviewer") or "humain")
    except KeyError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"rejected": e}


@app.get("/api/traces")
def traces():
    return w.list_traces(("A2", "IDEA_A2", "chat_A2"))


@app.get("/api/traces/{slug}")
def trace(slug: str):
    t = w.read_trace(slug)
    if t is None:
        raise HTTPException(404, "trace introuvable")
    return t


# ─────────────────────────── collaboration A2 ⇄ A6 (à distance) ──────────────────────────
@app.get("/api/link")
def link():
    return {"self": {"agent": AGENT_ID, "lan_ip": w.lan_ip(), "port": int(os.getenv("A2_PORT", 8601))},
            "peer": {"agent": PEER, "env": PEER_ENV, **w.ping(a6_url())},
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
        _remote_a7.url = url
    else:
        if body.get("persist", True):
            w.set_env_var(PEER_ENV, url)
        else:
            os.environ[PEER_ENV] = url
        _remote.url = url
        platform.shared_incidents.url = url
    return link()


@app.post("/api/ask-a6")
def ask_peer(body: dict = Body(...)):
    """Démo de la liaison : A2 pose une question à A6 via le bus (même chemin que l'outil ask_reliability_agent)."""
    return platform.bus.request("A2", "A6", body.get("check", "drift"), {"service": body.get("service", "prediction-api")})


@app.post("/api/ask-a7")
def ask_peer_a7(body: dict = Body(...)):
    """Démo de la liaison A2A : A2 consulte A7 (CI/CD Efficiency & FinOps)."""
    intent = body.get("intent", "service_status")
    payload = body.get("payload") or {"service": body.get("service", "prediction-api")}
    return platform.bus.request("A2", "A7", intent, payload)


app_dist = w.mount_frontend(app)

if __name__ == "__main__":
    w.run(app, AGENT_ID, 8601, PEER_ENV)
