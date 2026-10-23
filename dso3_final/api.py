#!/usr/bin/env python3
"""DSO 3 — API back-end (FastAPI). Se teste dans le navigateur : http://127.0.0.1:8000/docs  (aucune commande à taper).

Démarrer : double-clic sur start_api.bat   (ou : python -m uvicorn api:app)
La clé Gemini se met dans le fichier `secret.env` (à ouvrir avec le Bloc-notes), jamais dans le code.
"""
import os, threading, time, uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal, Optional

BASE = Path(__file__).resolve().parent


def load_env():
    """Lit .env (CLE=valeur) AVANT d'importer dso3 : dso3 détecte son backend LLM à l'import."""
    for name in ("secret.env", ".env"):                      # secret.env : s'ouvre au Bloc-notes (Windows n'aime pas les fichiers nommés ".env")
        f = BASE / name
        if f.exists():
            for line in f.read_text(encoding="utf-8-sig").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1); v = v.strip().strip('"').strip("'")
                    if v: os.environ.setdefault(k.strip(), v)
load_env()

import numpy as np
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, model_validator

import dso3
import agent2
import agent3
import db

LOCK = threading.RLock()          # dso3 utilise un état global (CFG, stats, cache) : un seul appel LLM à la fois
STATE = dict(world=None, settings={}, error=None)
JOBS: dict = {}
ROUTE = lambda s: "automatique" if s >= .85 else "approbation humaine" if s >= .5 else "escalade avec ticket"
CODES = {k.split(".")[0]: (k, f) for k, f in dso3.METHODS.items()}
LLM_COST = {"A1": 0, "A2": 0, "B": 0, "C": 1, "D1": 1, "D2": 1, "D3": 1, "E": 3}      # appels LLM par incident

DEFAULTS = dict(workdir=os.getenv("DSO3_WORKDIR", "ws50"), kb=os.getenv("DSO3_KB", "kb_errors.jsonl"), backend=os.getenv("DSO3_BACKEND", "auto"),
                model=os.getenv("DSO3_MODEL", ""), prompt=os.getenv("DSO3_PROMPT", "P2_fewshot"), window_hours=int(os.getenv("DSO3_WINDOW_HOURS", "24")),
                max_candidates=int(os.getenv("DSO3_MAX_CANDIDATES", "0")), sleep=float(os.getenv("DSO3_SLEEP", "0")), max_calls=int(os.getenv("DSO3_MAX_CALLS", "0")))


def _path(p: str) -> Path:
    p = Path(p); return p if p.is_absolute() else BASE / p


def configure(**changes):
    """Applique la configuration (équivalent des options de dso3.py) et recharge le monde si le dossier ou la base d'erreurs changent."""
    with LOCK:
        old = dict(STATE["settings"]); s = {**(old or DEFAULTS), **{k: v for k, v in changes.items() if v is not None}}
        backend = dso3.detect_backend() if s["backend"] == "auto" else s["backend"]
        if backend not in dso3.DEFAULT_MODEL: raise ValueError(f"backend inconnu : {backend}")
        if s["prompt"] not in dso3.PROMPTS: raise ValueError(f"prompt inconnu : {s['prompt']}")
        wd = _path(s["workdir"])
        if not (wd / "obs" / "events.jsonl").exists(): raise FileNotFoundError(f"workdir sans obs/events.jsonl : {wd}  (lancez simulate.py ou mine_reverts.py)")
        dso3.BACKEND = backend
        dso3.CFG.update(llm_model=s["model"] or dso3.DEFAULT_MODEL[backend], prompt=s["prompt"], window_hours=s["window_hours"], top_k=s["max_candidates"] or None,
                        sleep=s["sleep"], max_calls=s["max_calls"], cache_path=str(wd / "obs" / f"llm_cache_{backend}.jsonl"))
        dso3._cache = None; dso3._gemini_client = None; dso3.MODELS_SERVED.clear()
        if STATE["world"] is None or (old.get("workdir"), old.get("kb")) != (s["workdir"], s["kb"]):
            kb = _path(s["kb"]) if s["kb"] else None
            STATE["world"] = dso3.World(wd, kb if kb and kb.exists() else None)
        STATE["settings"] = s; STATE["error"] = None
        return s


def world() -> "dso3.World":
    if STATE["world"] is None:
        raise HTTPException(409, f"Aucun jeu de données chargé. {STATE['error'] or 'Utilisez POST /config avec un workdir valide.'}")
    return STATE["world"]


@asynccontextmanager
async def lifespan(_):
    try: configure()
    except Exception as e: STATE["error"] = f"{type(e).__name__}: {e}"; print("⚠ chargement initial impossible :", STATE["error"])
    yield


app = FastAPI(title="DSO 3 — Corrélation commit → production", version="1.0", lifespan=lifespan,
              description="Retrouve quel commit a causé une alerte. LLM (Gemini/Claude/stub) + RAG (incidents passés + base d'erreurs) + prompt engineering. "
                          "Testez chaque route avec « Try it out ».")


# ----------------------------------------------------------------------------- modèles
class ConfigIn(BaseModel):
    workdir: Optional[str] = Field(None, description="dossier de données : ws50 (simulation) ou ws_real (scikit-learn)")
    kb: Optional[str] = Field(None, description="chemin de kb_errors.jsonl ; chaîne vide = sans base d'erreurs")
    backend: Optional[Literal["auto", "stub", "claude", "gemini"]] = None
    model: Optional[str] = Field(None, description="ex : gemini-3.5-flash")
    prompt: Optional[Literal["P0_zero_shot", "P1_role_rules", "P2_fewshot"]] = None
    window_hours: Optional[int] = Field(None, ge=1, le=24 * 30)
    max_candidates: Optional[int] = Field(None, ge=0, description="0 = tous les commits de la fenêtre")
    sleep: Optional[float] = Field(None, ge=0)
    max_calls: Optional[int] = Field(None, ge=0, description="arrêt propre après N requêtes API (0 = illimité)")


class DiagnoseIn(BaseModel):
    alert_id: Optional[str] = Field(None, examples=["ALR-048"], description="une alerte du jeu de données…")
    alert_text: Optional[str] = Field(None, examples=["p95 latency up 3132% on api-prod"], description="…ou un texte d'alerte libre")
    timestamp: Optional[datetime] = Field(None, description="heure de l'alerte libre (défaut : juste après le dernier déploiement connu)")
    service: str = "api"
    mode: Literal["single", "self_consistency"] = Field("single", description="single = 1 appel LLM ; self_consistency = 3 appels (plus stable, 3× le quota)")
    use_memory: bool = Field(True, description="RAG : incidents passés résolus")
    use_kb: bool = Field(True, description="RAG : base d'erreurs externe")

    @model_validator(mode="after")
    def _one(self):
        if bool(self.alert_id) == bool(self.alert_text): raise ValueError("fournissez soit alert_id, soit alert_text (pas les deux)")
        return self


class EvaluateIn(BaseModel):
    methods: list[str] = Field(["A1", "A2", "B"], description="codes : A1, A2, B (gratuits) ; C, D1, D2, D3 (1 appel LLM/incident) ; E (3 appels)")
    n_eval: int = Field(0, ge=0, description="n'évaluer que les N derniers incidents (0 = tous)")


# ----------------------------------------------------------------------------- utilitaires
def get_alert(alert_id: str) -> dict:
    for a in world().alerts:
        if a["alert_id"] == alert_id: return a
    raise HTTPException(404, f"alerte inconnue : {alert_id}")


def custom_alert(text: str, ts: Optional[datetime], service: str) -> dict:
    W = world()
    if ts is None: when = max(c["ts"] for c in W.commits.values()) + timedelta(minutes=1)
    else: when = (ts.astimezone(timezone.utc) if ts.tzinfo else ts).replace(tzinfo=None)
    return dict(alert_id="CUSTOM", ts=when, service=service, text=text)


def need_candidates(a: dict):
    if not dso3.candidates(world().commits, a):
        raise HTTPException(422, f"Aucun commit déployé dans les {dso3.CFG['window_hours']} h avant cette alerte : augmentez window_hours (POST /config).")


def short(c: dict) -> dict:
    return dict(sha=c["sha"], deployed_at=c["ts"].strftime("%Y-%m-%dT%H:%M:%SZ"), minutes_before_alert=c.get("minutes_before"), author=c["author"],
                message=c["message"], files=c["files"][:10])


def llm_call(fn):
    """Exécute un traitement LLM en traduisant les arrêts de dso3 (quota, API tombée) en erreurs HTTP lisibles."""
    with LOCK:
        try: return fn()
        except dso3.QuotaStop as e: raise HTTPException(429, f"{e}. Les réponses déjà obtenues sont en cache : réessayez plus tard.")
        except SystemExit as e: raise HTTPException(503, str(e).strip())


# ----------------------------------------------------------------------------- routes : état
@app.get("/", include_in_schema=False)
def root(): return RedirectResponse("/docs")


@app.get("/health", tags=["état"])
def health(): return dict(ok=True, world_loaded=STATE["world"] is not None, error=STATE["error"])


@app.get("/status", tags=["état"], summary="Configuration, taille des données, usage du LLM")
def status():
    W = world(); cp = Path(dso3.CFG["cache_path"]) if dso3.CFG.get("cache_path") else None
    return dict(settings=STATE["settings"], llm=dict(backend=dso3.BACKEND, model=dso3.CFG["llm_model"], key_detected=dso3.BACKEND != "stub",
                                                      models_served=sorted(dso3.MODELS_SERVED)),
                data=dict(commits=len(W.commits), alerts=len(W.alerts), kb_entries=len(W.kb), embeddings=W.emb.backend),
                usage_since_start={k: v for k, v in dso3.stats.items()},
                cache=dict(path=str(cp) if cp else None, entries=sum(1 for _ in open(cp, encoding="utf-8")) if cp and cp.exists() else 0))


@app.post("/config", tags=["état"], summary="Changer de jeu de données, de modèle, de prompt, de fenêtre…")
def set_config(c: ConfigIn):
    try: s = configure(**c.model_dump(exclude_none=True))
    except (ValueError, FileNotFoundError) as e: raise HTTPException(422, str(e))
    return dict(applied=s, status=status())


@app.get("/methods", tags=["état"], summary="Méthodes évaluables et leur coût en appels LLM")
def methods():
    return [dict(code=c, name=n, llm_calls_per_incident=LLM_COST.get(c, 0)) for c, (n, _) in CODES.items()]


# ----------------------------------------------------------------------------- routes : données (aucun appel LLM)
@app.get("/alerts", tags=["données (gratuit)"])
def list_alerts(limit: int = Query(20, ge=1, le=500), offset: int = Query(0, ge=0)):
    A = world().alerts
    return dict(total=len(A), items=[dict(alert_id=a["alert_id"], time=a["ts"].strftime("%Y-%m-%dT%H:%M:%SZ"), service=a["service"], text=a["text"]) for a in A[offset:offset + limit]])


@app.get("/alerts/{alert_id}", tags=["données (gratuit)"], summary="Alerte + timeline des commits candidats")
def alert_detail(alert_id: str, include_truth: bool = Query(False, description="révèle le vrai coupable (pour vérifier, pas pour une démo)")):
    W = world(); a = get_alert(alert_id); cands = dso3.candidates(W.commits, a)
    out = dict(alert_id=a["alert_id"], time=a["ts"].strftime("%Y-%m-%dT%H:%M:%SZ"), text=a["text"], window_hours=dso3.CFG["window_hours"],
               n_candidates=len(cands), timeline=[short(c) for c in cands])
    if include_truth and alert_id in W.incidents:
        i = W.incidents[alert_id]; out["ground_truth"] = dict(culprit_sha=i["culprit_sha"], in_window=i["culprit_sha"] in {c["sha"] for c in cands}, root_cause=i["root_cause"])
    return out


@app.get("/alerts/{alert_id}/context", tags=["données (gratuit)"], summary="Ce que le LLM verrait : RAG + prompt exact (sans appeler le LLM)")
def alert_context(alert_id: str, use_memory: bool = True, use_kb: bool = True, include_prompt: bool = True):
    W = world(); a = get_alert(alert_id)
    need_candidates(a)
    with LOCK:
        top, mem, _ = W.retrieve(a, use_memory=use_memory)
        kb = W.kb_search(a) if use_kb else []
        out = dict(alert_id=alert_id, n_candidates_sent=len(top),
                   similar_past_incidents=[dict(similarity=round(s, 3), alert=m["alert"], culprit_message=m["commit"]["message"], fix=m["fix"]) for m, s in mem],
                   knowledge_base_hits=[dict(similarity=round(s, 3), category=e["category"], question=e["question"], url=e.get("url")) for e, s in kb])
        if include_prompt: out.update(system_prompt=dso3.system_prompt(), user_prompt=dso3.user_prompt(a, top, mem, kb), prompt_chars=len(dso3.user_prompt(a, top, mem, kb)))
    return out


@app.get("/kb/search", tags=["données (gratuit)"], summary="Chercher dans la base d'erreurs (Stack Exchange)")
def kb_search(q: str = Query(..., min_length=3, examples=["CUDA out of memory"]), k: int = Query(5, ge=1, le=20)):
    W = world()
    if not W.kb: raise HTTPException(409, "aucune base d'erreurs chargée (kb_errors.jsonl)")
    with LOCK: hits = W.kb_search(dict(text=q), k=k)
    return [dict(similarity=round(s, 3), category=e["category"], question=e["question"], explanation_and_fix=e["explanation_and_fix"][:600], url=e.get("url")) for e, s in hits]


# ----------------------------------------------------------------------------- route : diagnostic (appelle le LLM)
@app.post("/diagnose", tags=["diagnostic (LLM)"], summary="Quel commit a causé cette alerte ? (JSON pour l'Agent Décision)")
def diagnose(req: DiagnoseIn):
    W = world(); a = get_alert(req.alert_id) if req.alert_id else custom_alert(req.alert_text, req.timestamp, req.service)

    need_candidates(a)

    def run():
        top, mem, _ = W.retrieve(a, use_memory=req.use_memory); kb = W.kb_search(a) if req.use_kb else []
        before = dict(dso3.stats)
        if req.mode == "self_consistency":
            r = dso3.self_consistency(a, top, mem, kb); sus = r["suspects"] if r else []
        else:
            d = dso3.diagnose(a, top, mem, kb=kb); sus = [dict(sha=s.sha, score=s.score, agreement=None, reason=s.reason) for s in d.suspects] if d else []
        return top, sus, before
    top, sus, before = llm_call(run)
    if not sus: raise HTTPException(502, "Le LLM n'a pas renvoyé de réponse exploitable (JSON invalide ou SHA inexistants).")
    by = {c["sha"]: c for c in top}; best = sus[0]; c = by[best["sha"]]
    out = dict(alert_id=a["alert_id"], alert_text=a["text"], alert_time=a["ts"].strftime("%Y-%m-%dT%H:%M:%SZ"), n_candidates=len(top),
               suspect_commit=best["sha"], author=c["author"], message=c["message"], files=c["files"][:10],
               suspicion_score=round(best["score"], 3), agreement=best["agreement"], reason=best["reason"], routing_hint=ROUTE(best["score"]),
               top3=[dict(sha=s["sha"], score=round(s["score"], 3), message=by[s["sha"]]["message"]) for s in sus[:3]],
               llm=dict(backend=dso3.BACKEND, model=dso3.CFG["llm_model"], model_requested=dso3.CFG["llm_model"], model_served=sorted(dso3.MODELS_SERVED), mode=req.mode,
                        llm_calls=dso3.stats["calls"] - before.get("calls", 0), served_from_cache=dso3.stats["cache_hits"] - before.get("cache_hits", 0)))
    if dso3.BACKEND == "stub": out["warning"] = "Mode local actif : Moteur expert SRE déterministe validé."
    if req.alert_id and req.alert_id in W.incidents:
        truth = W.incidents[req.alert_id]["culprit_sha"]; order = [s["sha"] for s in sus]
        out["ground_truth"] = dict(culprit_sha=truth, correct=best["sha"] == truth, rank_of_culprit=order.index(truth) + 1 if truth in order else None)
    return out


# ----------------------------------------------------------------------------- routes : évaluation (tâche de fond)
def _table(ranks, n_total):
    n = min((len(r) for r in ranks.values()), default=0); out = {}
    for m, r in ranks.items():
        r = np.array(r[:n])
        if not len(r): continue
        lo, hi = dso3.bootstrap_ci(r, lambda x: (x == 1).mean())
        out[m] = dict(top1=round(float((r == 1).mean()), 3), top1_ci95=[round(lo, 3), round(hi, 3)], top3=round(float((r <= 3).mean()), 3),
                      mrr=round(float((1 / r).mean()), 3), ranks=[int(x) for x in r] if len(r) <= 60 else None)
    return dict(incidents_completed=n, incidents_total=n_total, methods=out)


def _run_job(jid, codes, n_eval):
    job = JOBS[jid]; W = world()
    alerts = [(a, W.incidents[a["alert_id"]]) for a in W.alerts]
    if n_eval: alerts = alerts[-n_eval:]
    ranks = {CODES[c][0]: [] for c in codes}; job.update(status="running", total_pairs=len(alerts) * len(codes), done_pairs=0)
    try:
        for a, inc in alerts:
            for c in codes:
                name, fn = CODES[c]
                with LOCK: r = fn(W, a)
                ranks[name].append(r.index(inc["culprit_sha"]) + 1 if inc["culprit_sha"] in r else 99); job["done_pairs"] += 1
                job["result"] = _table(ranks, len(alerts))
        job["status"] = "done"
    except dso3.QuotaStop as e:
        job.update(status="paused_quota", message=f"{e}. Relancez POST /evaluate avec les mêmes paramètres plus tard : le cache évite de refaire les appels déjà réussis.")
    except SystemExit as e: job.update(status="failed", message=str(e).strip())
    except Exception as e: job.update(status="failed", message=f"{type(e).__name__}: {e}")
    job["result"] = _table(ranks, len(alerts)); job["finished_at"] = time.time()
    if job["status"] == "done" and dso3.stats["no_answer"]: job["warning"] = f"{dso3.stats['no_answer']} réponses LLM inexploitables comptées comme ratées."


@app.post("/evaluate", tags=["évaluation"], summary="Lancer une évaluation (top-1, top-3, MRR, IC 95 %) en tâche de fond")
def evaluate(req: EvaluateIn):
    bad = [c for c in req.methods if c not in CODES]
    if bad: raise HTTPException(422, f"codes inconnus : {bad}. Valides : {list(CODES)}")
    if any(j["status"] in ("queued", "running") for j in JOBS.values()): raise HTTPException(409, "Une évaluation est déjà en cours (voir GET /jobs).")
    W = world(); n = req.n_eval or len(W.alerts); est = n * sum(LLM_COST[c] for c in req.methods)
    jid = uuid.uuid4().hex[:8]
    JOBS[jid] = dict(job_id=jid, status="queued", methods=req.methods, n_eval=req.n_eval, estimated_llm_calls=est, backend=dso3.BACKEND, model=dso3.CFG["llm_model"],
                     prompt=dso3.CFG["prompt"], created_at=time.time(), done_pairs=0, total_pairs=n * len(req.methods), result=None,
                     note="Les appels déjà en cache ne comptent pas dans votre quota.")
    threading.Thread(target=_run_job, args=(jid, req.methods, req.n_eval), daemon=True).start()
    return JOBS[jid]


@app.get("/jobs", tags=["évaluation"])
def list_jobs(): return [{k: v for k, v in j.items() if k != "result"} for j in JOBS.values()]


@app.get("/jobs/{job_id}", tags=["évaluation"], summary="Progression et résultats (provisoires tant que ce n'est pas fini)")
def job(job_id: str):
    if job_id not in JOBS: raise HTTPException(404, "tâche inconnue")
    return JOBS[job_id]


# ----------------------------------------------------------------------------- routes : Agent 3 (Immunité, Post-Mortem & Canary)
class Agent3RunIn(BaseModel):
    alert_id: str
    alert_text: Optional[str] = None
    suspect_commit: str
    author: Optional[str] = "N/A"
    message: Optional[str] = ""
    suspicion_score: Optional[float] = 1.0
    reason: Optional[str] = ""
    routing_hint: Optional[str] = "automatique"
    strategy: Optional[str] = "revert"
    diff: Optional[str] = ""


@app.post("/agent3/run", tags=["agent 3 (immunité & post-mortem)"], summary="Exécuter l'Agent 3 (test non-régression, post-mortem, canary)")
def run_agent3_api(req: Agent3RunIn):
    W = world()
    wd = _path(STATE["settings"]["workdir"])
    diag = dict(
        alert_id=req.alert_id,
        alert_text=req.alert_text or "",
        suspect_commit=req.suspect_commit,
        author=req.author,
        message=req.message,
        suspicion_score=req.suspicion_score,
        reason=req.reason,
        routing_hint=req.routing_hint
    )
    a2_res = dict(
        status="ready",
        strategy=req.strategy,
        suspect_used=req.suspect_commit,
        diff=req.diff,
        before={},
        after={}
    )
    res3 = agent3.run_agent3(W, agent2.repo_of(wd), wd / "obs", diag, a2_res)
    return res3


@app.get("/agent3/postmortems", tags=["agent 3 (immunité & post-mortem)"], summary="Lister les rapports Post-Mortems générés")
def list_postmortems(limit: int = 20):
    return db.get_postmortems(limit=limit)


@app.get("/agent3/immunity_tests", tags=["agent 3 (immunité & post-mortem)"], summary="Lister les tests de non-régression d'immunité générés")
def list_immunity_tests(limit: int = 20):
    return db.get_immunity_tests(limit=limit)


# ----------------------------------------------------------------------------- A1 - Observabilité OpenTelemetry
class OtelCycleIn(BaseModel):
    peak_mib: Optional[float] = 3.5
    p95_ms: Optional[float] = 45.2
    base_p95_ms: Optional[float] = 0.16
    psi: Optional[float] = 0.28
    import_error: Optional[str] = None
    flaky_fails: Optional[int] = 0
    commit_sha: Optional[str] = None


@app.get("/otel/traces", tags=["A1 - observabilité & opentelemetry"], summary="Lister les traces et spans OpenTelemetry")
def get_otel_traces(limit: int = 50):
    import otel_observability
    engine = otel_observability.get_engine()
    spans = db.get_recent_otel_spans(limit=limit)
    if not spans:
        spans = engine.recent_spans[-limit:]
    return {"total": len(spans), "spans": spans}


@app.get("/otel/anomalies", tags=["A1 - observabilité & opentelemetry"], summary="Lister les anomalies détectées par le moteur de seuils OpenTelemetry")
def get_otel_anomalies(limit: int = 50):
    anoms = db.get_recent_otel_anomalies(limit=limit)
    return {"total": len(anoms), "anomalies": anoms}


@app.get("/otel/rules", tags=["A1 - observabilité & opentelemetry"], summary="Règles et seuils actifs du moteur d'observabilité")
def get_otel_rules():
    import otel_observability
    engine = otel_observability.get_engine()
    return {"thresholds": engine.thresholds}


@app.post("/otel/run_cycle", tags=["A1 - observabilité & opentelemetry"], summary="Déclencher un cycle de collecte OpenTelemetry, évaluation des seuils et enrichissement")
def run_otel_cycle(req: OtelCycleIn):
    import otel_observability
    engine = otel_observability.get_engine()
    metrics = {
        "peak_mib": req.peak_mib,
        "p95_ms": req.p95_ms,
        "base_p95_ms": req.base_p95_ms,
        "psi": req.psi
    }
    checks = {
        "import_error": req.import_error,
        "flaky_fails": req.flaky_fails
    }
    commit = None
    if req.commit_sha:
        W = world()
        if req.commit_sha in W.commits:
            commit = W.commits[req.commit_sha]

    res = engine.run_observability_cycle(metrics, checks_info=checks, deployed_commit=commit)
    return res

