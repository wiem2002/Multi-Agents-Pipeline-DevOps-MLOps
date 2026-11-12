"""Outils de l'agent A6 = les fonctions des démos v3 (S01…S05), exposées au cerveau LLM.

| outil                 | fonction v3 réutilisée                               | technique                |
|-----------------------|------------------------------------------------------|--------------------------|
| list_services         | catalogue de services                                | données                  |
| get_service_profile   | catalogue + graphe (amont / aval)                    | données + graphe         |
| forecast_latency      | S01 OLS + intervalle 95 % · S01b LSTM vs OLS vs naïf | régression / DL          |
| get_error_budget      | S03 burn rate multi-fenêtres                         | formules SRE (if/else)   |
| check_drift           | S02 PSI + Wasserstein · S02-ML RandomForest (AUC)    | statistiques + ML        |
| get_recent_incidents  | mémoire d'incidents partagée (alimentée par A2)      | mémoire épisodique       |
| estimate_recurrence   | S04 Poisson + Brier                                  | probabilités             |
| simulate_cascade      | S05 NetworkX noisy-OR                                | graphe                   |
| search_knowledge      | runbooks + politiques (RAG hybride)                  | RAG procédural           |
| submit_assessment     | validateurs + planchers de politique                 | garde-fous               |
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, Field

from a6 import s01_slo_forecast as s01, s02_drift_psi_wasserstein as s02, s03_error_budget as s03
from a6 import s04_recurrence_poisson as s04, s05_cascade_networkx as s05
from agentkit.ledger import mutating_actions
from agentkit.tools import Tool, ToolContext, tool
from agents.a6_sentinel import policy
from agents.a6_sentinel.world import CATALOG, TODAY, resolve_service
from common import OUT, AgentMessage


def _world(ctx):
    return ctx.services["world"]


def _svc(name: str) -> tuple[str | None, dict | None]:
    s = resolve_service(name)
    if s is None:
        return None, {"error": f"service inconnu : {name}", "known_services": sorted(CATALOG)}
    return s, None


def _signal(ctx: ToolContext, kind: str, idea: str, service: str, status: str, **fields) -> dict:
    sig = {"signal_id": f"{idea}:{service}", "kind": kind, "service": service, "status": status} | fields
    ctx.state.setdefault("signals", {})[sig["signal_id"]] = sig
    return sig


# ─────────────────────────────────── arguments ───────────────────────────────────────────
class NoArgs(BaseModel):
    pass


class ServiceArgs(BaseModel):
    service: str = Field(description="nom du service (ex. prediction-api) ou du modèle servi (ex. churn-xgb)")


class ForecastArgs(BaseModel):
    service: str
    method: Literal["auto", "ols", "lstm"] = Field(
        "auto", description="auto = LSTM comparé à OLS et au naïf par backtest si 24 h d'historique, sinon OLS")


class IncidentsArgs(BaseModel):
    service: str
    days: int = Field(30, ge=7, le=180)


class RecurrenceArgs(BaseModel):
    service: str
    category: Literal["DEPENDENCY", "INFRA", "CODE", "DATA", "CONFIG"]


class CascadeArgs(BaseModel):
    service: str
    mode: Literal["failure", "blast_radius"] = Field(
        description="failure = le service est EN PANNE maintenant ; blast_radius = et s'il tombait ? (avant déploiement)")


class KnowledgeArgs(BaseModel):
    query: str
    k: int = Field(3, ge=1, le=5)
    doc_type: Literal["runbook", "policy", "postmortem"] | None = None


class Finding(BaseModel):
    signal_id: str = Field(description="signal_id renvoyé par un outil, ex. A6-S03:prediction-api")
    status: str = Field(description="statut EXACT du signal")
    summary: str = Field(min_length=10, max_length=400)
    runbook_id: str | None = Field(None, description="runbook récupéré par search_knowledge")


class SubmitArgs(BaseModel):
    task_type: Literal["health_check", "deploy_gate", "failure_impact", "resilience_check"]
    service: str = Field(description="service évalué (ou en panne pour failure_impact)")
    risk_level: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    deploy_recommendation: Literal["PROCEED", "PROCEED_WITH_GUARDRAILS", "HOLD"] | None = None
    headline: str = Field(min_length=10, max_length=240)
    findings: list[Finding] = Field(default_factory=list, max_length=10)
    recommended_checks: list[str] = Field(default_factory=list, max_length=6)
    audience: Literal["sre", "ml_engineer", "product"] = "sre"


# ─────────────────────────────────── outils ──────────────────────────────────────────────
@tool("list_services", "Liste les services de la plateforme ML avec criticité, type (online/batch/plateforme) et "
      "modèle servi.", NoArgs, idea="S01")
def list_services(a: NoArgs, ctx: ToolContext) -> dict:
    rows = [{"service": s, "criticality": c["criticality"], "tier": c["tier"], "model": c["model"]}
            for s, c in CATALOG.items()]
    return {"services": rows, "headline": f"{len(rows)} services"}


@tool("get_service_profile", "Profil d'un service : criticité, propriétaire, SLO, modèle servi, dépendances amont "
      "et services qui en dépendent (aval).", ServiceArgs, idea="S03")
def get_service_profile(a: ServiceArgs, ctx: ToolContext) -> dict:
    s, err = _svc(a.service)
    if err:
        return err
    up, down = _world(ctx).neighbours(s)
    c = CATALOG[s]
    return {"service": s, **c, "depends_on": up, "used_by": down,
            "headline": f"{s} ({c['criticality']}, {c['tier']}) · modèle {c['model']} · amont {up} · aval {down}"}


@tool("forecast_latency", "Prévoit la latence p95 à +15 min et la compare au SLO (OLS avec intervalle 95 % ; "
      "LSTM comparé à OLS et au naïf par backtest quand 24 h d'historique sont disponibles). Signal EarlyWarning.",
      ForecastArgs, idea="S01")
def forecast_latency(a: ForecastArgs, ctx: ToolContext) -> dict:
    s, err = _svc(a.service)
    if err:
        return err
    if CATALOG[s]["latency_slo_p95_ms"] is None:
        return {"status": "NOT_APPLICABLE", "headline": f"{s} n'a pas de SLO de latence (service batch/infra)"}
    w = _world(ctx)
    y = w.latency_series(s)
    use_lstm = len(y) >= 1440 and a.method in ("auto", "lstm") and not (w.fast and a.method == "auto")
    if use_lstm:
        from a6 import s01b_lstm_forecast as s01b
        m = w.cached(("lstm", s, len(y), float(y[-1])), lambda: s01b.run(s, y=y)[0])
        p = m.payload
        sig = _signal(ctx, "latency", "A6-S01", s, m.status, current_p95_ms=p["current_p95_ms"],
                      forecast_p95_ms=p["forecast_dl_ms"] if p["decision_model"].startswith(("LSTM", "MLP")) else p["forecast_ols_ms"],
                      slo_p95_ms=p["slo_p95_ms"], horizon_min=p["horizon_min"], decision_model=p["decision_model"],
                      backtest_mae_ms=p["backtest"]["mae_ms"], forecast_ols_upper95_ms=p["forecast_ols_upper95_ms"])
    else:
        m = w.cached(("ols", s, len(y), float(y[-1])), lambda: s01.forecast(y[-180:] if len(y) > 180 else y, s))
        p = m.payload
        if m.status == "INSUFFICIENT_HISTORY":
            return _signal(ctx, "latency", "A6-S01", s, m.status) | {"headline": f"{s} : historique insuffisant pour prévoir"}
        sig = _signal(ctx, "latency", "A6-S01", s, m.status, current_p95_ms=p["current_p95_ms"],
                      forecast_p95_ms=p["forecast_p95_ms"], forecast_upper95_ms=p["forecast_upper95_ms"],
                      slo_p95_ms=p["slo_p95_ms"], horizon_min=p["horizon_min"], decision_model="OLS",
                      backtest_mae_ms=p["backtest_mae_ms"])
    return sig | {"headline": f"{s} p95 {sig['current_p95_ms']} ms → {sig['forecast_p95_ms']} ms à +{sig['horizon_min']} min "
                              f"(SLO {sig['slo_p95_ms']}) · {sig['decision_model']} → {sig['status']}"}


@tool("get_error_budget", "Budget d'erreur du SLO de disponibilité : burn rate 5 min / 1 h / 30 j, budget restant, "
      "temps avant épuisement si le rythme reste constant. Statut OK / AT_RISK / PAGE.", ServiceArgs,
      idea="S01")
def get_error_budget(a: ServiceArgs, ctx: ToolContext) -> dict:
    s, err = _svc(a.service)
    if err:
        return err
    if CATALOG[s]["availability_slo"] is None:
        return {"status": "NOT_APPLICABLE", "headline": f"{s} n'a pas de SLO de disponibilité"}
    w30, w1h, w5m = _world(ctx).budget_counters(s)
    m = s03.error_budget(s, CATALOG[s]["availability_slo"], w30, w1h, w5m)
    p = m.payload
    if m.status == "UNDEFINED":
        sig = _signal(ctx, "error_budget", "A6-S03", s, "UNDEFINED", reason=p["reason"])
        return sig | {"headline": f"{s} : budget non calculable ({p['reason']})"}
    sig = _signal(ctx, "error_budget", "A6-S03", s, m.status, slo=p["slo"], burn_rate_5m=p["burn_rate_5m"],
                  burn_rate_1h=p["burn_rate_1h"], budget_consumed_pct=p["budget_consumed_pct"],
                  budget_remaining_pct=p["budget_remaining_pct"],
                  hours_to_exhaustion_if_constant=p["hours_to_exhaustion_if_constant"])
    return sig | {"headline": f"{s} burn 1 h {p['burn_rate_1h']} · budget restant {p['budget_remaining_pct']} % → {m.status}"}


@tool("check_drift", "Contrôle le drift des features d'entrée du modèle servi par le service : PSI + Wasserstein "
      "par feature et détecteur ML (RandomForest référence vs production, AUC) qui voit aussi les changements de "
      "corrélation. Statut STABLE / DRIFT_SUSPECTED.", ServiceArgs, idea="S02")
def check_drift(a: ServiceArgs, ctx: ToolContext) -> dict:
    s, err = _svc(a.service)
    if err:
        return err
    model = CATALOG[s]["model"]
    if model is None:
        return {"status": "NOT_APPLICABLE", "headline": f"{s} ne sert pas de modèle"}
    w = _world(ctx)
    st = w.states.get(s)
    ref, prod = w.drift_data(s)
    uni = w.cached(("psi", s, st.drift, st.seed), lambda: s02.drift_report(ref, prod, f"{model}/last-24h"))
    if uni.status == "INSUFFICIENT_SAMPLES":
        sig = _signal(ctx, "drift", "A6-S02", s, "INSUFFICIENT_SAMPLES", model=model, n_prod=uni.payload.get("n_min"))
        return sig | {"headline": f"{model} : trop peu d'observations en production pour conclure"}
    ml = w.cached(("rf", s, st.drift, st.seed), lambda: s02.classifier_drift(ref, prod, f"{model}/last-24h"))
    feats = [{"feature": f["feature"], "psi": f["psi"], "w1_norm": f["w1_norm"], "status": f["status"]}
             for f in uni.payload["features"]]
    detectors = [d for d, m_ in (("PSI/Wasserstein", uni), ("classifieur RF", ml)) if m_.status == "DRIFT_SUSPECTED"]
    status = "DRIFT_SUSPECTED" if detectors else "STABLE"
    sig = _signal(ctx, "drift", "A6-S02", s, status, model=model, drifted_features=uni.payload["drifted_features"],
                  features=feats, classifier_auc=ml.payload["auc_ref_vs_prod"],
                  top_features_classifier=[d["feature"] for d in ml.payload["feature_importance"][:2]],
                  detected_by=detectors,
                  caveat="data drift ≠ baisse de performance prouvée : confirmer sur labels récents")
    return sig | {"headline": f"{model} : {status} (PSI : {uni.status}, AUC RF {ml.payload['auc_ref_vs_prod']})"}


@tool("get_recent_incidents", "Incidents récents d'un service (mémoire d'incidents partagée, alimentée par A2) "
      "avec leur catégorie.", IncidentsArgs, category="memory", idea="B01")
def get_recent_incidents(a: IncidentsArgs, ctx: ToolContext) -> dict:
    s, err = _svc(a.service)
    if err:
        return err
    since = TODAY - timedelta(days=a.days)
    rows = [h for h in _world(ctx).incident_history() if h["service"] == s and date.fromisoformat(h["date"]) > since]
    cats = Counter(h["category"] for h in rows)
    return {"service": s, "days": a.days, "incidents": rows[-8:], "by_category": dict(cats),
            "headline": f"{len(rows)} incident(s) en {a.days} j : {dict(cats) or 'aucun'}"}


@tool("estimate_recurrence", "Probabilité qu'un incident de la même catégorie se reproduise sous 7 jours sur ce "
      "service (loi de Poisson sur 30 j, backtest Brier).", RecurrenceArgs, idea="B01")
def estimate_recurrence(a: RecurrenceArgs, ctx: ToolContext) -> dict:
    s, err = _svc(a.service)
    if err:
        return err
    m = s04.recurrence_risk(_world(ctx).incident_history(), s, a.category, TODAY)
    p = m.payload
    if m.status == "NO_ESTIMATE":
        return {"status": m.status, "headline": "historique insuffisant"}
    sig = _signal(ctx, "recurrence", "A6-S04", s, m.status, category=a.category, similar_last_30d=p["similar_last_30d"],
                  source_incidents=p["source_incidents"], risk_7d=p["risk_7d"], lambda_per_day=p["lambda_per_day"],
                  backtest_brier=p["backtest_brier"], backtest_brier_baseline=p["backtest_brier_baseline"],
                  warnings=p["warnings"])
    return sig | {"headline": f"{s}/{a.category} : {p['similar_last_30d']} en 30 j → P(7 j) = {p['risk_7d']} → {m.status}"}


@tool("simulate_cascade", "Propage le risque de panne dans le graphe de dépendances (NetworkX, noisy-OR) : "
      "services en aval exposés, risque, criticité et chemin.", CascadeArgs, idea="S03")
def simulate_cascade(a: CascadeArgs, ctx: ToolContext) -> dict:
    s, err = _svc(a.service)
    if err:
        return err
    m = s05.cascade_risk(_world(ctx).graph(), s)
    p = m.payload
    ranked = [{"service": d["service"], "risk": d["risk"], "criticality": CATALOG.get(d["service"], {}).get("criticality"),
               "path": d["path"], "flag": d["flag"]} for d in p.get("at_risk_services", [])]
    exposed = [d for d in ranked if d["criticality"] == "business-critical" and d["risk"] > 0.5]
    if m.status != "CASCADE_SUSPECTED":
        status = m.status
    elif a.mode == "failure":
        status = "CASCADE_SUSPECTED"
    else:
        status = "BLAST_RADIUS_CRITICAL" if exposed else "BLAST_RADIUS_CONTAINED"
    sig = _signal(ctx, "cascade", "A6-S05", s, status, mode=a.mode, at_risk_services=ranked[:6],
                  business_critical_exposed=[d["service"] for d in exposed])
    return sig | {"headline": f"{a.mode} de {s} : {len(ranked)} service(s) en aval exposé(s)"
                              + (f", dont business-critical {[d['service'] for d in exposed]}" if exposed else "")
                              + f" → {status}"}


@tool("search_knowledge", "Base de connaissances (runbooks, politiques POL-*, postmortems) en recherche hybride "
      "BM25 + sémantique. À utiliser pour les procédures liées aux signaux et pour les règles de décision "
      "(ex. politique de feu vert de déploiement, grille de risque).", KnowledgeArgs, category="knowledge",
      idea="RAG")
def search_knowledge(a: KnowledgeArgs, ctx: ToolContext) -> dict:
    hits = ctx.services["kb"].search(a.query, k=a.k, doc_type=a.doc_type)
    return {"results": [{"doc_id": h["doc_id"], "type": h["type"], "title": h["title"], "section": h["section"],
                         "categories": h.get("categories", []), "passage": h["passage"][:380]} for h in hits],
            "headline": "documents : " + ", ".join(h["doc_id"] for h in hits)}


REQUIRED = {"health_check": ["forecast_latency", "get_error_budget"],
            "deploy_gate": ["forecast_latency", "get_error_budget", "simulate_cascade", "assess_recovery_readiness"],
            "failure_impact": ["simulate_cascade", "assess_recovery_readiness"],
            "resilience_check": ["assess_recovery_readiness", "simulate_cascade"]}
MODEL_TASKS = ("health_check", "deploy_gate")          # tâches qui exigent drift + fraîcheur du modèle servi


@tool("submit_assessment", "OUTIL FINAL. Soumet l'évaluation de fiabilité au validateur : signaux réellement "
      "observés et statuts exacts, tous les signaux en alerte mentionnés, runbooks récupérés, niveau de risque et "
      "recommandation de déploiement au moins aussi prudents que les politiques, vérifications en lecture seule. "
      "En cas de refus, corrige et soumets à nouveau.", SubmitArgs, final=True,
      idea="S01")
def submit_assessment(a: SubmitArgs, ctx: ToolContext) -> dict:
    errs, floors = validate_assessment(a, ctx)
    if errs:
        return {"accepted": False, "errors": errs, "hint": floors}
    return publish_assessment(a, ctx, floors)


def _target_signals(ctx, service: str, task_type: str) -> list[dict]:
    sigs = list(ctx.state.get("signals", {}).values())
    if task_type == "failure_impact":
        return sigs                                   # la panne concerne tout l'aval
    return [s for s in sigs if s["service"] == service]


def validate_assessment(a: SubmitArgs, ctx: ToolContext) -> tuple[list[str], dict]:
    errs = []
    s, err = _svc(a.service)
    if err:
        return [err["error"]], {}
    led = ctx.ledger
    for t in REQUIRED[a.task_type]:
        if not led.called(t):
            errs.append(f"{a.task_type} exige l'appel de {t} pour {s}")
    if a.task_type in MODEL_TASKS and CATALOG[s]["model"]:
        for t in ("check_drift", "check_data_freshness"):
            if not led.called(t):
                errs.append(f"{s} sert le modèle {CATALOG[s]['model']} : appelle {t}")
    signals = ctx.state.get("signals", {})
    target = _target_signals(ctx, s, a.task_type)
    # 1. chaque constat cite un signal réellement observé, avec son statut exact
    for f in a.findings:
        if f.signal_id not in signals:
            errs.append(f"signal inconnu {f.signal_id} (signaux observés : {sorted(signals)[:8]})")
        elif signals[f.signal_id]["status"] != f.status:
            errs.append(f"{f.signal_id} : statut déclaré {f.status} ≠ statut calculé {signals[f.signal_id]['status']}")
    # 2. complétude : aucun signal en alerte ne doit être passé sous silence
    cited = {f.signal_id for f in a.findings}
    missing = [x["signal_id"] for x in target if x["status"] in policy.ALERT_STATUSES and x["signal_id"] not in cited]
    if missing:
        errs.append(f"signaux en alerte non mentionnés : {missing}")
    # 3. runbooks issus du RAG
    kb_ids = {r["doc_id"] for res in led.all("search_knowledge") for r in res.get("results", [])}
    bad_rb = [f.runbook_id for f in a.findings if f.runbook_id and f.runbook_id not in kb_ids]
    if bad_rb:
        errs.append(f"runbooks non récupérés par search_knowledge : {bad_rb}")
    # 4. planchers de politique (le LLM peut être plus prudent, jamais moins)
    floor, why = policy.risk_floor(target)
    floors = {"risk_floor": floor, "risk_reasons": why}
    if policy.LEVELS.index(a.risk_level) < policy.LEVELS.index(floor):
        errs.append(f"risk_level {a.risk_level} sous le plancher POL-RISK-SCORING ({floor} : {why})")
    if a.task_type == "deploy_gate":
        gate, gwhy = policy.deploy_floor(target)
        floors |= {"deploy_floor": gate, "deploy_reasons": gwhy}
        if "POL-DEPLOY-GATE" not in kb_ids:
            errs.append("recommandation de déploiement sans avoir consulté la politique POL-DEPLOY-GATE (search_knowledge)")
        if a.deploy_recommendation is None:
            errs.append("deploy_gate exige deploy_recommendation")
        elif policy.GATES.index(a.deploy_recommendation) < policy.GATES.index(gate):
            errs.append(f"deploy_recommendation {a.deploy_recommendation} moins prudente que la politique ({gate} : {gwhy})")
    elif a.deploy_recommendation is not None:
        errs.append("deploy_recommendation réservée à task_type=deploy_gate")
    # 5. ancrage des chiffres / identifiants, pas de certitude, lecture seule
    text = " ".join([a.headline] + [f.summary for f in a.findings] + a.recommended_checks)
    errs += led.grounding_errors(text)
    bad = mutating_actions(a.recommended_checks)
    if bad:
        errs.append(f"recommended_checks doivent être en LECTURE SEULE (A4/A5 agissent) : {bad[:2]}")
    return errs, floors


def publish_assessment(a: SubmitArgs, ctx: ToolContext, floors: dict) -> dict:
    s_ok = resolve_service(a.service) or a.service
    lines = [f"# Évaluation de fiabilité — {a.service} ({a.task_type})",
             f"**Niveau de risque :** {a.risk_level}" + (f" · **Recommandation de déploiement :** {a.deploy_recommendation}"
                                                         if a.deploy_recommendation else ""),
             f"**Plancher calculé par la politique :** {floors.get('risk_floor')}"
             + (f" / {floors['deploy_floor']}" if floors.get("deploy_floor") else ""), "",
             f"**Synthèse.** {a.headline}", "", "## Constats (signaux calculés par les modèles A6)"]
    for f in a.findings:
        lines.append(f"- **{f.signal_id}** · `{f.status}` — {f.summary}" + (f" → runbook {f.runbook_id}" if f.runbook_id else ""))
    if a.recommended_checks:
        lines += ["", "## Vérifications recommandées (lecture seule)"] + [f"- {c}" for c in a.recommended_checks]
    lines += ["", "## Limites", "- Données de démonstration synthétiques ; prévisions = estimations, pas des certitudes",
              "- A6 n'exécute aucune action : décision par l'orchestrateur, A4 et la politique HITL"]
    md = "\n".join(lines)
    msg = AgentMessage(source_agent="A6", idea_id="A6-AGENT", message_type="ReliabilityAssessment",
                       input_id=f"{a.service}/{a.task_type}", status=a.risk_level,
                       model=f"agent A6 · cerveau {ctx.services.get('brain_name', '?')} · outils S01-S05 + RAG",
                       payload=a.model_dump() | {"policy_floors": floors})
    out = OUT / "agents"
    out.mkdir(parents=True, exist_ok=True)
    slug = f"A6_{a.service}_{a.task_type}"
    (out / f"{slug}.json").write_text(json.dumps(msg.model_dump(), indent=2, ensure_ascii=False), encoding="utf-8")
    (out / f"{slug}.md").write_text(md, encoding="utf-8")
    if ctx.bus is not None:
        ctx.bus.publish(msg)
    if ctx.services.get("persist_memory", True):         # mémoire longue durée (tendance d'un service)
        from agentkit import memory as ltm
        ltm.record_assessment({"service": s_ok, "date": ltm.now()[:16].replace("T", " "), "task_type": a.task_type,
                               "risk_level": a.risk_level, "deploy_recommendation": a.deploy_recommendation,
                               "alert_signals": [f.signal_id for f in a.findings if f.status in policy.ALERT_STATUSES]})
    return {"accepted": True, "status": "ASSESSMENT_READY", "risk_level": a.risk_level,
            "deploy_recommendation": a.deploy_recommendation, "report_id": slug, "report_md": md}


from agents.a6_sentinel.ideas import (assess_recovery_readiness, check_data_freshness,  # noqa: E402
                                       get_assessment_history)

ALL_TOOLS: list[Tool] = [list_services, get_service_profile, forecast_latency, get_error_budget, check_drift,
                         check_data_freshness, get_recent_incidents, estimate_recurrence, simulate_cascade,
                         assess_recovery_readiness, get_assessment_history, search_knowledge, submit_assessment]
