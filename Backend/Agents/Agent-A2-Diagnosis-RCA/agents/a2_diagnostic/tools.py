"""Outils de l'agent A2 = les fonctions des démos v3 (S01…S05), exposées au cerveau LLM.

| outil                   | fonction v3 réutilisée                         | technique            |
|-------------------------|------------------------------------------------|----------------------|
| get_incident            | AnomalyEvent A1 (incidents.json)               | accès données        |
| get_timeline            | S01.eligible_evidence (fenêtre temporelle)     | règles if/else       |
| scan_logs               | S05 Drain3 + rareté · S05b DeepLog LSTM        | ML / DL              |
| classify_error          | S04 TF-IDF mots+caractères + LinearSVC         | ML supervisé         |
| search_incident_memory  | S02 embeddings + ChromaDB                      | RAG épisodique       |
| search_knowledge        | base de runbooks / politiques (agentkit.rag)   | RAG procédural       |
| ask_reliability_agent   | bus → agent A6 (drift, latence, budget)        | multi-agents         |
| rank_hypotheses         | S01.validate + S01.support (+ compatibilité)   | validateur + score   |
| submit_diagnosis        | S03 RCAReport Pydantic + ancrage + règles      | garde-fous           |
"""
from __future__ import annotations

import json
import math
import re
from typing import Literal

from pydantic import BaseModel, Field

from a2 import s01_root_cause_analysis as s01
from a2 import s03_incident_report as s03
from a2.s05_log_prediagnosis import DATA as A2_DATA, fit_baseline, prediagnose
from agentkit.ledger import mutating_actions
from agentkit.tools import Tool, ToolContext, tool
from common import OUT, AgentMessage

HypType = Literal["DEPENDENCY_CONFLICT", "RESOURCE_EXHAUSTION", "CODE_REGRESSION", "DATA_ISSUE",
                  "CONFIG_ERROR", "INFRA_OUTAGE", "OTHER"]
SOURCES = Literal["log", "deploy", "ci", "mlflow", "metric", "config", "data"]

# Compatibilité preuve ↔ type d'hypothèse (contrôle plus LARGE que le catalogue de génération v3) :
# une preuve « caractéristique » du type compte plein, un déploiement/changement compte 0,8, le reste 0,4.
# → empêche un LLM de gonfler le score d'une hypothèse en citant des preuves sans rapport.
COMPAT = {
    "DEPENDENCY_CONFLICT": s01.SIGNATURES["DEPENDENCY_CONFLICT"]["patterns"] + [r"cannot import name", r"pip"],
    "RESOURCE_EXHAUSTION": s01.SIGNATURES["RESOURCE_EXHAUSTION"]["patterns"] + [r"memory usage 9\d%", r"batch_size",
                                                                                r"size .*(MB|GB)"],
    "CODE_REGRESSION": s01.SIGNATURES["CODE_REGRESSION"]["patterns"] + [r"refactor", r"KeyError", r"NoneType"],
    "DATA_ISSUE": s01.SIGNATURES["DATA_ISSUE"]["patterns"] + [r"feature", r"column"],
    "CONFIG_ERROR": [r"KeyError: '[A-Z_]+'", r"Helm", r"ConfigMap", r"Secret .* (rotated|renamed)", r"env ",
                     r"FileNotFoundError", r"Settings", r"Field required", r"MODEL_VERSION"],
    "INFRA_OUTAGE": [r"[Tt]imeout", r"unreachable", r"connection refused", r"no space left", r"evicted", r"maxclients"],
    "OTHER": [],
}
CHANGE_SOURCES = {"deploy", "config", "data", "ci"}
# Marge exigée entre les deux meilleures hypothèses. v3 : 0,20 ; v4 : 0,30, calibrée sur les scénarios générés
# (avec 0,20, des incidents à DEUX causes réelles obtenaient un « CLEAR_LEADER » à 0,58 contre 0,34).
AGENT_MARGIN = 0.30


# ─────────────────────────────── accès aux données ───────────────────────────────────────
class IncidentStore:
    """Magasin d'incidents : fixtures v3 (INC-042, INC-085, INC-087, INC-086) + scénarios générés."""

    def __init__(self) -> None:
        self.cases: dict[str, dict] = {}
        cases = json.loads((A2_DATA / "incidents.json").read_text(encoding="utf-8"))
        windows = json.loads((A2_DATA / "incident_log_windows.json").read_text(encoding="utf-8"))
        for iid, c in cases.items():
            self.cases[iid] = dict(c, log_window=windows.get(iid, []))
        self.cases["INC-086"] = {   # fenêtre de logs CUDA OOM déjà présente dans la v3 : on lui donne un incident
            "anomaly_event": {"incident_id": "INC-086", "service_id": "training-pipeline",
                              "detected_at": "2026-10-15T15:00:00Z", "signal": "job_failure_rate", "value": 1.0,
                              "baseline": 0.02, "severity": "SEV3", "environment": "staging"},
            "evidence": [
                {"id": "CFG-861", "ts": "2026-10-15T14:41:00Z", "source": "config",
                 "text": "Training config train.yaml r12: image_size 224 -> 448, batch_size 64 unchanged"},
                {"id": "LOG-201", "ts": "2026-10-15T14:52:00Z", "source": "log",
                 "text": "ERROR torch.cuda.OutOfMemoryError: CUDA out of memory. Tried to allocate 2048 MiB"},
                {"id": "LOG-203", "ts": "2026-10-15T14:53:00Z", "source": "log",
                 "text": "ERROR worker 3 Killed: container exceeded memory limit (OOMKilled)"},
                {"id": "MET-86", "ts": "2026-10-15T14:54:00Z", "source": "metric",
                 "text": "gpu memory usage 99% of 16GB on runner gpu-02"}],
            "log_window": windows["INC-086"]}
        # Idée B02 : preuves NON poussées par A1 mais accessibles en lecture seule si l'agent les demande.
        self.cases["INC-087"]["on_demand"] = {
            "memory_history": [{"id": "MET-871", "ts": "2026-10-15T12:59:00Z", "source": "metric",
                                "text": "fraud-api container memory usage 97% of limit every day since 2026-10-08, "
                                        "unchanged after D-402 (pre-existing saturation)"}],
            "worker_error_split": [{"id": "EVT-874", "ts": "2026-10-15T12:59:00Z", "source": "log",
                                    "text": "ERROR boot split: 6/6 workers raise ImportError: cannot import name "
                                            "'is_categorical' from 'pandas.api.types' at startup since 12:47"}],
            "image_packages": [{"id": "PKG-402", "ts": "2026-10-15T12:59:00Z", "source": "deploy",
                                "text": "image fraud-api:D-402 pip freeze: pandas==2.2.3 installed "
                                        "(is_categorical removed from pandas.api.types)"}],
            "pod_events": [{"id": "EVT-873", "ts": "2026-10-15T12:59:00Z", "source": "metric",
                            "text": "Pod events fraud-api: worker 2 OOMKilled once at 12:50, same as before D-402 "
                                    "(pre-existing, 1 event per day on average)"}]}
        self.baseline = (A2_DATA / "service_logs_baseline.log").read_text(encoding="utf-8").splitlines()
        self._fitted = None

    def add(self, scenario: dict) -> str:
        iid = scenario["anomaly_event"]["incident_id"]
        self.cases[iid] = scenario
        return iid

    def fitted(self):
        if self._fitted is None:
            self._fitted = fit_baseline(self.baseline)
        return self._fitted


_DEEPLOG = None


def deeplog():
    global _DEEPLOG
    if _DEEPLOG is None:
        from a2.s05b_deeplog_lstm import get_deeplog
        _DEEPLOG = get_deeplog()
    return _DEEPLOG


def _case(ctx: ToolContext, iid: str) -> dict | None:
    return ctx.services["store"].cases.get(iid)


def _unknown(ctx, iid):
    known = sorted(ctx.services["store"].cases)[:12]
    return {"error": f"incident inconnu : {iid}", "known_incidents": known}


# ─────────────────────────────────── arguments ───────────────────────────────────────────
class IncidentArgs(BaseModel):
    incident_id: str = Field(description="identifiant de l'incident, ex. INC-042")


class TimelineArgs(BaseModel):
    incident_id: str
    sources: list[SOURCES] | None = Field(None, description="filtrer par source (toutes si absent)")
    lookback_min: int = Field(60, ge=5, le=240, description="fenêtre avant la détection, en minutes")


class ScanArgs(BaseModel):
    incident_id: str
    method: Literal["rare_templates", "sequence", "both"] = Field(
        "both", description="rare_templates = Drain3 (messages jamais vus) ; sequence = LSTM DeepLog (ordre anormal)")


class ClassifyArgs(BaseModel):
    text: str = Field(description="ligne d'erreur à classer (copier le message brut)")


class SearchArgs(BaseModel):
    query: str = Field(description="description de l'incident / message d'erreur")
    k: int = Field(3, ge=1, le=5)


class KnowledgeArgs(BaseModel):
    query: str
    k: int = Field(3, ge=1, le=5)
    doc_type: Literal["runbook", "policy", "postmortem"] | None = None


class AskA6Args(BaseModel):
    service: str
    check: Literal["drift", "freshness", "latency", "error_budget", "recent_incidents"] = Field(
        description="drift : les données d'entrée du modèle servi ont-elles changé ? ; freshness : sont-elles "
                    "périmées / figées ? ; latency ; error_budget ; recent_incidents")


class AskA7Args(BaseModel):
    service: str
    intent: Literal["service_status", "optimization_proposal", "predict_duration", "finops_recommendation", "docker_optimize", "cache_optimize"] = Field(
        default="service_status",
        description="service_status : recommandations et état CI/CD ; optimization_proposal : propositions FinOps et pipeline")


class HypIn(BaseModel):
    type: HypType
    statement: str = Field(description="une phrase, terminée par « (suspecté) »")
    evidence_ids: list[str] = Field(min_length=1, description="identifiants de preuves observées (LOG-…, DEP-…)")
    counter_evidence_ids: list[str] = Field(default_factory=list, description=(
        "preuves observées qui AFFAIBLISSENT cette hypothèse (ex. saturation mémoire préexistante, inchangée "
        "après le déploiement) : chacune divise son soutien par 2"))


class RankArgs(BaseModel):
    incident_id: str
    hypotheses: list[HypIn] = Field(min_length=1, max_length=4)


class HypOut(BaseModel):
    type: HypType
    statement: str
    evidence_ids: list[str] = Field(min_length=1)
    next_checks: list[str] = Field(default_factory=list, description="vérifications en LECTURE SEULE")


class SubmitArgs(BaseModel):
    incident_id: str
    status: Literal["DIAGNOSIS_PROPOSED", "HUMAN_REVIEW", "INSUFFICIENT_EVIDENCE"]
    root_cause_type: HypType | None = Field(None, description="type de l'hypothèse principale (si DIAGNOSIS_PROPOSED)")
    summary: str = Field(min_length=20, max_length=900, description="résumé de relève, 2-4 phrases, cite les preuves")
    hypotheses: list[HypOut] = Field(default_factory=list, max_length=3)
    similar_incidents: list[str] = Field(default_factory=list, description="ids renvoyés par search_incident_memory")
    runbooks: list[str] = Field(default_factory=list, description="ids renvoyés par search_knowledge")
    audience: Literal["sre", "ml_engineer", "product"] = "sre"


# ─────────────────────────────────── outils ──────────────────────────────────────────────
@tool("get_incident", "Lit l'alerte A1 (AnomalyEvent) : service, signal, valeur vs normale, sévérité, "
      "environnement, heure de détection, et les sources de preuves disponibles. Toujours le premier appel.",
      IncidentArgs, category="analysis", idea="S01")
def get_incident(a: IncidentArgs, ctx: ToolContext) -> dict:
    c = _case(ctx, a.incident_id)
    if c is None:
        return _unknown(ctx, a.incident_id)
    ev = c["anomaly_event"]
    ctx.state["current_incident"] = a.incident_id
    srcs: dict[str, int] = {}
    for e in c.get("evidence", []):
        srcs[e["source"]] = srcs.get(e["source"], 0) + 1
    return {"incident": ev, "available_sources": srcs, "log_window_lines": len(c.get("log_window", [])),
            "headline": f"{ev['service_id']} : {ev['signal']}={ev['value']} (normal {ev['baseline']}), "
                        f"{ev['severity']} {ev['environment']} · {sum(srcs.values())} preuves, "
                        f"{len(c.get('log_window', []))} lignes de logs"}


@tool("get_timeline", "Chronologie des preuves horodatées AVANT la détection (déploiements, CI, configs, données, "
      "logs, métriques, MLflow). Les preuves postérieures ou trop anciennes sont exclues avec la raison.",
      TimelineArgs, idea="S01")
def get_timeline(a: TimelineArgs, ctx: ToolContext) -> dict:
    c = _case(ctx, a.incident_id)
    if c is None:
        return _unknown(ctx, a.incident_id)
    raw = [e for e in c.get("evidence", []) if not a.sources or e["source"] in a.sources]
    old = s01.LOOKBACK_MIN
    s01.LOOKBACK_MIN = a.lookback_min
    try:
        ok = s01.eligible_evidence(c["anomaly_event"], raw)
    finally:
        s01.LOOKBACK_MIN = old
    events = sorted(ok.values(), key=lambda e: -e["delta_min"])
    excluded = [{"id": e["id"], "reason": "postérieure à la détection" if e["id"] not in ok and
                 s01._dt(e["ts"]) > s01._dt(c["anomaly_event"]["detected_at"]) else "hors fenêtre (trop ancienne)"}
                for e in raw if e["id"] not in ok]
    ctx.state.setdefault("timeline", {})[a.incident_id] = ok
    return {"window_min": a.lookback_min, "n_events": len(events),
            "events": [{"id": e["id"], "source": e["source"], "minutes_before_detection": e["delta_min"],
                        "text": e["text"]} for e in events],
            "excluded": excluded,
            "headline": f"{len(events)} preuve(s) dans la fenêtre de {a.lookback_min} min, {len(excluded)} exclue(s)"}


@tool("scan_logs", "Réduit le bruit des logs de la fenêtre d'incident : Drain3 trouve les messages RARES "
      "(jamais vus en temps normal) et le LSTM DeepLog trouve les ENCHAÎNEMENTS anormaux de messages connus.",
      ScanArgs, idea="S01")
def scan_logs(a: ScanArgs, ctx: ToolContext) -> dict:
    c = _case(ctx, a.incident_id)
    if c is None:
        return _unknown(ctx, a.incident_id)
    logs = [dict(r, incident_id=a.incident_id) for r in c.get("log_window", [])]
    if not logs:
        return {"status": "NO_LOG_WINDOW", "headline": "aucune fenêtre de logs collectée pour cet incident"}
    store = ctx.services["store"]
    out: dict = {"lines_in_window": len(logs)}
    if a.method in ("rare_templates", "both"):
        m = prediagnose(logs, store.baseline, fitted=store.fitted())
        p = m.payload
        out["rare_templates"] = {"status": m.status, "lines_to_inspect": p["lines_to_inspect"],
                                 "volume_reduction_pct": p["volume_reduction_pct"],
                                 "suspect_lines": [{"evidence_id": s["evidence_id"], "seen_before": s["baseline_count"],
                                                    "raw": s["raw"][:160]} for s in p["suspect_lines"][:6]]}
    if a.method in ("sequence", "both"):
        dl = deeplog()
        m = dl.detect(logs, a.incident_id)
        out["sequence_lstm"] = {"status": m.status, "anomalies": [
            {"evidence_id": x["evidence_id"], "reason": x["reason"], "raw": x["raw"][:120]}
            for x in m.payload.get("anomalies", [])[:6]], "n_anomalies": len(m.payload.get("anomalies", []))}
    r = out.get("rare_templates", {})
    sq = out.get("sequence_lstm", {})
    ctx.state.setdefault("scan", {})[a.incident_id] = out
    out["headline"] = (f"{len(logs)} lignes → {r.get('lines_to_inspect', '?')} rares (Drain3), "
                       f"{sq.get('n_anomalies', '?')} anomalies d'ordre (LSTM)")
    return out


@tool("classify_error", "Classe une ligne d'erreur dans une famille (CODE / DATA / DEPENDENCY / INFRA) avec "
      "un modèle ML supervisé ; renvoie UNKNOWN si le message est hors distribution ou le score trop faible.",
      ClassifyArgs, idea="S01")
def classify_error(a: ClassifyArgs, ctx: ToolContext) -> dict:
    from a2.s04_failure_classification import get_model
    m = get_model().classify(a.text, "agent")
    p = m.payload
    return {"status": m.status, "label": p.get("label"), "score": p.get("score"), "scores": p.get("scores"),
            "top_terms": p.get("top_terms", []), "reason": p.get("reason"),
            "headline": f"{p.get('label')} ({m.status}" + (f", score {p.get('score')})" if p.get("score") else ")")}


@tool("search_incident_memory", "Mémoire d'incidents passés VALIDÉS (embeddings + ChromaDB) : renvoie les "
      "incidents similaires avec leur résolution. Similaire ≠ même cause : c'est du contexte.",
      SearchArgs, category="memory", idea="S02")
def search_incident_memory(a: SearchArgs, ctx: ToolContext) -> dict:
    m = ctx.services["memory"].search("agent", a.query, k=a.k + 1)
    p = m.payload
    cur = ctx.state.get("current_incident")              # un incident n'est pas son propre précédent
    if m.status == "CONTEXT_FOUND":
        p["contexts"] = [x for x in p["contexts"] if x["source_id"] != cur][:a.k]
        if not p["contexts"]:
            m.status = "NO_RELEVANT_MEMORY"
    if m.status != "CONTEXT_FOUND":
        return {"status": m.status, "closest_distance": p.get("closest_distance"),
                "headline": "aucun incident validé assez proche"}
    return {"status": m.status, "incidents": [{"incident_id": c["source_id"], "category": c["category"],
                                               "service": c["service"], "distance": c["distance"],
                                               "summary_and_fix": c["passage"][:300]} for c in p["contexts"]],
            "headline": "similaires : " + ", ".join(f"{c['source_id']} ({c['distance']})" for c in p["contexts"])}


@tool("search_knowledge", "Base de connaissances (runbooks, politiques, postmortems) en recherche hybride "
      "BM25 + sémantique : quoi vérifier pour ce type de panne, quelles règles s'appliquent.",
      KnowledgeArgs, category="knowledge", idea="S02")
def search_knowledge(a: KnowledgeArgs, ctx: ToolContext) -> dict:
    hits = ctx.services["kb"].search(a.query, k=a.k, doc_type=a.doc_type)
    return {"results": [{"doc_id": h["doc_id"], "type": h["type"], "title": h["title"], "section": h["section"],
                         "categories": h.get("categories", []), "passage": h["passage"][:360]} for h in hits],
            "headline": "documents : " + ", ".join(h["doc_id"] for h in hits)}


@tool("ask_reliability_agent", "Pose une question à l'agent A6 (Reliability & Drift) via l'orchestrateur : "
      "drift des données du modèle servi, prévision de latence, budget d'erreur, incidents récents du service. "
      "Utile pour confirmer/infirmer une hypothèse DATA_ISSUE ou RESOURCE_EXHAUSTION.",
      AskA6Args, category="collaboration", idea="S01")
def ask_reliability_agent(a: AskA6Args, ctx: ToolContext) -> dict:
    if ctx.bus is None:
        return {"error": "bus inter-agents indisponible"}
    res = ctx.bus.request("A2", "A6", a.check, {"service": a.service})
    res = dict(res)
    res.setdefault("headline", f"A6 · {a.check} : {res.get('status', res.get('error', '?'))}")
    return res


@tool("ask_cicd_finops_agent", "Pose une question à l'agent A7 (CI/CD Efficiency & FinOps) via l'orchestrateur : "
      "état CI/CD, propositions d'optimisation de pipeline, prédiction de durée, recommandations de ressources runner, Docker et cache. "
      "Utile en cas d'incident de performance, RESOURCE_EXHAUSTION, ou régression de build.",
      AskA7Args, category="collaboration", idea="A2A")
def ask_cicd_finops_agent(a: AskA7Args, ctx: ToolContext) -> dict:
    if ctx.bus is None:
        return {"error": "bus inter-agents indisponible"}
    res = ctx.bus.request("A2", "A7", a.intent, {"service": a.service})
    res = dict(res)
    res.setdefault("headline", f"A7 · {a.intent} : {res.get('status', res.get('error', '?'))}")
    return res


def _support(h: dict, evidence: dict[str, dict]) -> float:
    pats = COMPAT.get(h["type"], [])
    s, sources = 0.0, set()
    for eid in h["evidence_ids"]:
        e = evidence[eid]
        if e["delta_min"] is None:                       # ligne de log de la fenêtre, non horodatée
            prox = 0.5
        else:
            prox = 1.0 if e["source"] in s01.LINEAGE_SOURCES else math.exp(-e["delta_min"] / s01.DECAY_MIN)
        compat = 1.0 if any(re.search(p, e["text"]) for p in pats) else 0.8 if e["source"] in CHANGE_SOURCES else 0.4
        s += s01.SOURCE_WEIGHT.get(e["source"], 0.5) * prox * compat
        sources.add(e["source"])
    return s + 0.5 * (len(sources) - 1)


@tool("rank_hypotheses", "Fait valider et scorer tes hypothèses par le moteur déterministe : rejette toute "
      "preuve inexistante ou hors fenêtre, calcule la part de soutien (poids de la source × proximité temporelle "
      "× compatibilité preuve/type + diversité) et rend un verdict CLEAR_LEADER / TOO_CLOSE.",
      RankArgs, idea="S01")
def rank_hypotheses(a: RankArgs, ctx: ToolContext) -> dict:
    c = _case(ctx, a.incident_id)
    if c is None:
        return _unknown(ctx, a.incident_id)
    collected = collected_items(ctx, a.incident_id)           # preuves ciblées récupérées (idée B02)
    eligible = s01.eligible_evidence(c["anomaly_event"], c.get("evidence", []) + collected)
    store_ids = {e["id"] for e in c.get("evidence", []) + collected}
    window = {r["id"]: r for r in c.get("log_window", [])}
    evidence = dict(eligible)
    for lid, r in window.items():                        # lignes de la fenêtre citables (non horodatées)
        if lid not in evidence and lid not in store_ids:
            evidence[lid] = {"id": lid, "source": "log", "text": r["message"], "delta_min": None}
    all_ids = store_ids | set(window)
    hyps = [h.model_dump() for h in a.hypotheses]
    valid, rejected = s01.validate(hyps, evidence, all_ids)
    if not valid:
        ctx.state["ranking"] = {"incident_id": a.incident_id, "verdict": "NO_VALID_HYPOTHESIS", "ranked": []}
        return {"verdict": "NO_VALID_HYPOTHESIS", "ranked": [], "rejected": rejected,
                "headline": "aucune hypothèse soutenue par une preuve réelle et éligible"}
    for h in valid:
        counter = [i for i in h.get("counter_evidence_ids", []) if i in evidence and i not in h["evidence_ids"]]
        bad = [i for i in h.get("counter_evidence_ids", []) if i not in evidence]
        if bad:
            rejected.append({"type": h["type"], "reason": "contre-preuves inexistantes ou hors fenêtre ignorées",
                             "ids": bad})
        h["counter_evidence_ids"] = counter
        h["_s"] = _support(h, evidence) * (0.5 ** len(counter))
    total = sum(h["_s"] for h in valid) or 1.0
    ranked = sorted(valid, key=lambda h: -h["_s"])
    out = [{"rank": i + 1, "type": h["type"], "statement": h["statement"], "support_share": round(h["_s"] / total, 2),
            "evidence_ids": h["evidence_ids"], "evidence_sources": sorted({evidence[e]["source"] for e in h["evidence_ids"]})}
           | ({"counter_evidence_ids": h["counter_evidence_ids"], "penalty": f"soutien ÷ {2 ** len(h['counter_evidence_ids'])}"}
              if h["counter_evidence_ids"] else {})
           for i, h in enumerate(ranked)]
    margin = out[0]["support_share"] - (out[1]["support_share"] if len(out) > 1 else 0.0)
    same_type = len(out) > 1 and out[0]["type"] == out[1]["type"]
    verdict = "CLEAR_LEADER" if (margin >= AGENT_MARGIN or same_type) else "TOO_CLOSE"
    cited = {i for h in out for i in h["evidence_ids"]}
    unexplained = [e["id"] for e in eligible.values() if e["source"] == "log" and "ERROR" in e["text"]
                   and "status=503" not in e["text"] and e["id"] not in cited]
    ctx.state["ranking"] = {"incident_id": a.incident_id, "verdict": verdict, "ranked": out, "margin": round(margin, 2)}
    ctx.state.setdefault("ranking_history", []).append({"verdict": verdict, "margin": round(margin, 2),
                                                        "ranked": [(h["type"], h["support_share"]) for h in out]})
    return {"verdict": verdict, "margin": round(margin, 2), "ranked": out, "rejected": rejected,
            "unexplained_error_evidence": unexplained,
            "note": "support_share = part de soutien observable, PAS une probabilité calibrée",
            "headline": f"{verdict} · " + " > ".join(f"{h['type']} {h['support_share']}" for h in out)}


@tool("submit_diagnosis", "OUTIL FINAL. Soumet le diagnostic au validateur (preuves observées, cohérence avec le "
      "verdict de rank_hypotheses, pas de certitude, vérifications en lecture seule). S'il est refusé, les "
      "erreurs sont renvoyées : corrige-les et soumets à nouveau.", SubmitArgs, final=True,
      idea="S01")
def submit_diagnosis(a: SubmitArgs, ctx: ToolContext) -> dict:
    errs = validate_submission(a, ctx)
    if errs:
        return {"accepted": False, "errors": errs}
    return publish_diagnosis(a, ctx)


def validate_submission(a: SubmitArgs, ctx: ToolContext) -> list[str]:
    led, errs = ctx.ledger, []
    c = _case(ctx, a.incident_id)
    if c is None:
        return [f"incident inconnu : {a.incident_id}"]
    if not led.called("get_incident"):
        errs.append("l'alerte n'a pas été lue (get_incident)")
    ranking = ctx.state.get("ranking")
    # 1. cohérence avec le moteur de score déterministe (le LLM ne peut pas être PLUS confiant que lui)
    if a.status == "DIAGNOSIS_PROPOSED":
        if not a.hypotheses:
            errs.append("DIAGNOSIS_PROPOSED exige au moins une hypothèse")
        if ranking is None or ranking["incident_id"] != a.incident_id:
            errs.append("appelle rank_hypotheses avant de proposer un diagnostic")
        elif ranking["verdict"] != "CLEAR_LEADER":
            errs.append(f"le verdict du score est {ranking['verdict']} : statut DIAGNOSIS_PROPOSED interdit, "
                        f"utilise HUMAN_REVIEW")
        elif a.hypotheses and a.hypotheses[0].type != ranking["ranked"][0]["type"]:
            errs.append(f"l'hypothèse principale doit être la mieux soutenue ({ranking['ranked'][0]['type']})")
        if a.root_cause_type and a.hypotheses and a.root_cause_type != a.hypotheses[0].type:
            errs.append("root_cause_type doit être le type de la première hypothèse")
    if a.status == "INSUFFICIENT_EVIDENCE" and c.get("evidence") and ranking and ranking.get("verdict") == "CLEAR_LEADER":
        errs.append("des preuves soutiennent une hypothèse : INSUFFICIENT_EVIDENCE n'est pas cohérent")
    if a.status == "HUMAN_REVIEW" and not a.hypotheses and c.get("evidence") and not led.called("rank_hypotheses"):
        errs.append("HUMAN_REVIEW sans hypothèse : fais d'abord scorer des hypothèses (rank_hypotheses)")
    # 2. ancrage : chaque preuve citée doit exister dans l'incident et avoir été observée
    case_ids = ({e["id"] for e in c.get("evidence", []) + collected_items(ctx, a.incident_id)}
                | {r["id"] for r in c.get("log_window", [])})
    for h in a.hypotheses:
        bad = [i for i in h.evidence_ids if i not in case_ids]
        if bad:
            errs.append(f"hypothèse {h.type} : preuves inexistantes {bad}")
        unseen = [i for i in h.evidence_ids if i in case_ids and i not in led.ids]
        if unseen:
            errs.append(f"hypothèse {h.type} : preuves jamais observées via un outil {unseen}")
    mem_ids = led.ids_from("search_incident_memory")
    kb_ids = {r["doc_id"] for res in led.all("search_knowledge") for r in res.get("results", [])}
    if [i for i in a.similar_incidents if i not in mem_ids]:
        errs.append(f"similar_incidents non renvoyés par search_incident_memory : "
                    f"{[i for i in a.similar_incidents if i not in mem_ids]}")
    if [r for r in a.runbooks if r not in kb_ids]:
        errs.append(f"runbooks non récupérés par search_knowledge : {[r for r in a.runbooks if r not in kb_ids]}")
    text = " ".join([a.summary] + [h.statement for h in a.hypotheses] + [x for h in a.hypotheses for x in h.next_checks])
    errs += led.grounding_errors(text)
    # 3. séparation des rôles : A2 ne recommande que des vérifications en lecture seule
    bad_checks = mutating_actions([x for h in a.hypotheses for x in h.next_checks])
    if bad_checks:
        errs.append(f"next_checks doivent être en LECTURE SEULE (A4/A5 agissent) : {bad_checks[:2]}")
    return errs


def publish_diagnosis(a: SubmitArgs, ctx: ToolContext) -> dict:
    c = _case(ctx, a.incident_id)
    ev = c["anomaly_event"]
    ranking = ctx.state.get("ranking") or {"ranked": []}
    share = {h["type"]: h["support_share"] for h in ranking.get("ranked", [])}
    by_id = {e["id"]: e for e in c.get("evidence", []) + collected_items(ctx, a.incident_id)}
    window = {r["id"]: r["message"] for r in c.get("log_window", [])}
    cited = []
    for h in a.hypotheses:
        cited += [i for i in h.evidence_ids if i not in cited]
    timeline = []
    for i in cited:
        if i in by_id:
            e = by_id[i]
            timeline.append(s03.TimelineEvent(ts=e["ts"], source=e["source"], evidence_id=i, text=e["text"]))
        else:
            timeline.append(s03.TimelineEvent(ts=ev["detected_at"], source="log (fenêtre)", evidence_id=i,
                                              text=window.get(i, "")))
    timeline.append(s03.TimelineEvent(ts=ev["detected_at"], source="A1", evidence_id=f"{ev['incident_id']}-DETECT",
                                      text=f"A1 AnomalyEvent: {ev['signal']}={ev['value']} (baseline {ev['baseline']})"))
    hyps = [s03.Hypothesis(rank=i + 1, type=h.type, statement=h.statement, support_share=share.get(h.type, 0.0),
                           evidence_ids=h.evidence_ids, next_checks=h.next_checks) for i, h in enumerate(a.hypotheses)]
    status = {"DIAGNOSIS_PROPOSED": "UNCONFIRMED"}.get(a.status, "NEEDS_HUMAN_REVIEW")
    try:
        report = s03.RCAReport(incident_id=ev["incident_id"], service_id=ev["service_id"], severity=ev["severity"],
                               status=status, summary=a.summary, timeline=timeline, hypotheses=hyps,
                               similar_incidents=a.similar_incidents,
                               limits=["Corrélation temporelle ≠ causalité prouvée",
                                       "support_share n'est pas une probabilité calibrée",
                                       "Données de démonstration synthétiques"])
    except Exception as exc:  # noqa: BLE001 — validateur Pydantic S03 : refus renvoyé au LLM
        return {"accepted": False, "errors": [f"RCAReport (Pydantic) : {str(exc)[:300]}"]}
    md = s03.to_markdown(report)
    extra = []
    dossier = ctx.state.get("context", {}).get(ev["incident_id"])
    graph = ctx.state.get("graph", {}).get(ev["incident_id"])
    hist = ctx.state.get("ranking_history", [])
    if dossier:
        extra.append(f"**Dossier d'enquête (S03) :** {dossier['context_id']} — {len(dossier['facts'])} faits, "
                     f"{len(dossier['missing_data'])} donnée(s) manquante(s), {len(dossier['contradictions'])} point(s) "
                     f"de vigilance, cohérence {'OK' if dossier['coherence']['ok'] else 'ÉCHEC'}")
    checks_done = [x["check"] for x in ctx.state.get("collected_checks", [])]
    if checks_done:
        extra.append(f"**Preuves ciblées collectées (B02) :** {', '.join(checks_done)} · verdict "
                     f"{hist[0]['verdict']} (marge {hist[0]['margin']}) → {hist[-1]['verdict']} (marge {hist[-1]['margin']})")
    if graph:
        top = graph["chains"][0]
        extra.append(f"**Graphe causal candidat (B01) :** branche la plus forte {' → '.join(top['path'])} "
                     f"(force {top['strength']}) · fichier {graph['svg']}")
    if a.runbooks:
        extra.append(f"**Procédures à suivre (RAG) :** {', '.join(a.runbooks)}")
    extra.append(f"**Statut agent :** {a.status} · **audience :** {a.audience} · "
                 f"**prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)")
    md = md + "\n\n" + "\n".join(extra)
    msg = AgentMessage(source_agent="A2", idea_id="A2-AGENT", message_type="DiagnosisReport",
                       input_id=ev["incident_id"], status=a.status,
                       model=f"agent A2 · cerveau {ctx.services.get('brain_name', '?')} · outils S01-S05 + RAG",
                       data_provenance=c.get("provenance", "SYNTHETIC_FIXTURE"),
                       payload=report.model_dump() | {"agent_status": a.status, "runbooks": a.runbooks,
                                                      "audience": a.audience,
                                                      "incident_context": dossier and dossier["context_id"],
                                                      "evidence_collected": checks_done,
                                                      "causal_graph": graph and {"chains": graph["chains"][:3],
                                                                                 "validator": graph["checks"]}})
    out = OUT / "agents"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"A2_{ev['incident_id']}_diagnosis.json").write_text(json.dumps(msg.model_dump(), indent=2, ensure_ascii=False), encoding="utf-8")
    (out / f"A2_{ev['incident_id']}_report.md").write_text(md, encoding="utf-8")
    if ctx.bus is not None:
        ctx.bus.publish(msg)
    if a.status == "DIAGNOSIS_PROPOSED" and ctx.services.get("persist_memory", True):
        from agentkit import memory as ltm          # mémoire longue durée : en attente de validation HUMAINE
        lead = a.hypotheses[0]
        ltm.add_pending({"incident_id": ev["incident_id"], "service": ev["service_id"], "date": ev["detected_at"][:10],
                         "category": _category(a.root_cause_type or lead.type), "root_cause_type": lead.type,
                         "summary": f"{ev['service_id']}: {lead.statement}", "evidence_ids": lead.evidence_ids,
                         "agent_summary": a.summary})
    mem = ctx.services.get("shared_incidents")
    if mem is not None and a.status == "DIAGNOSIS_PROPOSED":     # mémoire partagée (non validée tant qu'un humain n'a pas confirmé)
        mem.append({"id": ev["incident_id"], "date": ev["detected_at"][:10], "service": ev["service_id"],
                    "category": _category(a.root_cause_type or a.hypotheses[0].type), "validated": False})
    return {"accepted": True, "status": a.status, "report_id": f"A2_{ev['incident_id']}",
            "published_to": "orchestrateur", "report_md": md}


def collected_items(ctx: ToolContext, iid: str) -> list[dict]:
    return list(ctx.state.get("collected", {}).get(iid, []))


def _category(t: str) -> str:
    return {"DEPENDENCY_CONFLICT": "DEPENDENCY", "RESOURCE_EXHAUSTION": "INFRA", "CODE_REGRESSION": "CODE",
            "DATA_ISSUE": "DATA", "CONFIG_ERROR": "CONFIG"}.get(t, "OTHER")


from agents.a2_diagnostic.ideas import (build_causal_graph, build_incident_context, collect_evidence,  # noqa: E402
                                        recommend_next_evidence, scout_unknown_cause)

ALL_TOOLS: list[Tool] = [get_incident, get_timeline, scan_logs, build_incident_context, classify_error,
                         scout_unknown_cause, search_incident_memory, search_knowledge, ask_reliability_agent,
                         ask_cicd_finops_agent, rank_hypotheses, recommend_next_evidence, collect_evidence,
                         build_causal_graph, submit_diagnosis]
