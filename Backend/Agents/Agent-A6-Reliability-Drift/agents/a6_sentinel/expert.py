"""Cerveau EXPERT de A6 : procédure d'astreinte fiabilité écrite à la main (politique déterministe).

Comme pour A2 : repli sans LLM, professeur du fine-tuning, référence du benchmark. Sans état (relit la
conversation), donc capable de reprendre un épisode commencé par le LLM.
Limite : compréhension de la demande par mots-clés (le LLM comprend des formulations libres).
"""
from __future__ import annotations

import re

from agentkit.brains import ConversationView, make_call
from agents.a6_sentinel import policy
from agents.a6_sentinel.world import CATALOG, MODEL_TO_SERVICE

RB_QUERY = {"latency": "latence p95 en hausse continue fuite mémoire SLO",
            "error_budget": "burn rate élevé budget d'erreur 5xx",
            "drift": "data drift features PSI nouvelle population",
            "drift_corr": "drift de corrélation entre variables AUC classifieur",
            "recurrence": "incidents récurrents revue de stabilité",
            "cascade": "panne d'un service partagé cascade services en aval",
            "freshness": "données périmées features figées contrat de fraîcheur",
            "recovery": "préparation de la voie de secours région de secours réplication exercice de bascule"}
RB_PREF = {"latency": "RB-SLO-01", "error_budget": "RB-BUDGET-01", "drift": "RB-DRIFT-01", "drift_corr": "RB-DRIFT-02",
           "recurrence": "RB-REC-01", "cascade": "RB-CASC-01", "freshness": "RB-FRESH-01",
           "recovery": "RB-DR-01"}
CHECKS = {"latency": "consulter la courbe mémoire des pods sur la journée et la corréler avec la latence p95",
          "error_budget": "identifier les endpoints en erreur 5xx et rapprocher le début de la consommation d'un déploiement",
          "drift": "mesurer la performance du modèle sur des labels récents avant toute décision de réentraînement",
          "recurrence": "rechercher la cause commune des incidents récents dans la mémoire d'incidents A2",
          "cascade": "vérifier que timeouts et disjoncteurs sont actifs sur les services critiques en aval",
          "freshness": "lire l'horodatage de la dernière exécution du job amont et ses logs, sans le relancer",
          "recovery": "lire l'état de réplication des dépendances bloquantes et le compte rendu du dernier exercice de bascule"}
LEVEL_FR = {"LOW": "faible", "MEDIUM": "modéré", "HIGH": "élevé", "CRITICAL": "critique"}
GATE_FR = {"HOLD": "il vaut mieux reporter le déploiement", "PROCEED_WITH_GUARDRAILS":
           "le déploiement est possible mais progressivement (canary) avec un plan de retour prêt",
           "PROCEED": "rien ne s'oppose au déploiement"}


def parse_task(task: str) -> tuple[str, list[str], str]:
    t = task.lower()
    services = [s for s in CATALOG if s in t]
    services += [MODEL_TO_SERVICE[m] for m in MODEL_TO_SERVICE if m in t and MODEL_TO_SERVICE[m] not in services]
    deploy = re.search(r"d[ée]ploi|d[ée]ploy|mise en prod|mettre en prod|release|rollout|livrer|feu vert", t)
    failure = re.search(r"\bpanne|tomb[ée]|\bdown\b|indisponible|outage|\bhs\b|crash|ne répond plus", t)
    resil = re.search(r"bascul|failover|fail-over|secours|plan de reprise|\bpra\b|disaster|région|region|"
                      r"résilien|reprise d'activit|survivr", t)
    kind = ("deploy_gate" if deploy else "resilience_check" if resil else "failure_impact" if failure
            else "health_check")
    aud = "product" if re.search(r"\b(pm|product|produit|manager|métier|direction)\b", t) else \
        "ml_engineer" if re.search(r"\b(ml engineer|data scientist|ingénieur ml)\b", t) else "sre"
    return kind, services, aud


def _say(thought, *calls):
    return {"role": "assistant", "content": thought, "tool_calls": [make_call(n, a) for n, a in calls]}


def _finding_text(sig: dict) -> str:
    k = sig["kind"]
    if k == "latency":
        return (f"p95 actuelle {sig['current_p95_ms']} ms, prévue {sig['forecast_p95_ms']} ms à +{sig['horizon_min']} min "
                f"pour un SLO de {sig['slo_p95_ms']} ms (modèle retenu : {sig['decision_model']})")
    if k == "error_budget":
        if sig["status"] == "UNDEFINED":
            return "budget non calculable : aucune requête sur une fenêtre"
        return (f"burn rate 1 h {sig['burn_rate_1h']} et 5 min {sig['burn_rate_5m']}, budget restant "
                f"{sig['budget_remaining_pct']} %")
    if k == "drift":
        if sig["status"] == "INSUFFICIENT_SAMPLES":
            return "trop peu d'observations en production pour conclure sur le drift"
        if sig["drifted_features"]:
            what = f"features en dérive {', '.join(sig['drifted_features'])}"
        elif sig["status"] == "DRIFT_SUSPECTED":
            what = (f"aucune feature au-dessus des seuils PSI mais relation entre variables modifiée "
                    f"({', '.join(sig['top_features_classifier'])})")
        else:
            what = "aucune feature au-dessus des seuils PSI"
        return (f"modèle {sig['model']} : {what} ; AUC du classifieur référence/production {sig['classifier_auc']}"
                + (" ; à confirmer sur labels récents" if sig["status"] == "DRIFT_SUSPECTED" else ""))
    if k == "recurrence":
        return (f"{sig['similar_last_30d']} incident(s) {sig['category']} en 30 j, probabilité de récurrence à 7 j "
                f"{sig['risk_7d']}")
    if k == "freshness":
        if sig["status"] == "FRESH":
            return f"tous les flux du modèle {sig['model']} respectent leur contrat de fraîcheur"
        return (f"modèle {sig['model']} : flux {sig['worst_feed']} à {sig['worst_age_over_contract']} fois son âge "
                f"maximal" + (f", features figées {', '.join(sig['frozen_features'])}" if sig["frozen_features"] else "")
                + ("; le drift paraît stable parce que les valeurs sont figées" if sig.get("interplay_with_drift") else ""))
    if k == "recovery":
        if sig["status"] == "RECOVERY_READY":
            return f"voie de secours prête : {len(sig['checked_services'])} services vérifiés"
        parts = []
        if sig["blocking_dependencies"]:
            parts.append(f"dépendance(s) absente(s) de la région de secours : {', '.join(sig['blocking_dependencies'])}")
        parts += sig["degraded_reasons"][:2]
        return "; ".join(parts)
    if k == "cascade":
        top = sig["at_risk_services"][:2]
        exp = ", ".join(f"{d['service']} ({d['criticality']}, risque {d['risk']})" for d in top) or "aucun service"
        return ("si le service tombait, services exposés : " if sig["mode"] == "blast_radius" else
                "services en aval exposés : ") + exp
    return sig["status"]


def policy_fn(messages: list[dict]) -> dict:
    v = ConversationView(messages)
    kind, services, aud = parse_task(v.task)
    if not services:
        if not v.called("list_services"):
            return _say("La demande ne nomme pas de service : je liste les services pour cibler l'analyse.",
                        ("list_services", {}))
        services = ["prediction-api"]
    s = services[0]
    sigs = {}
    for name, (args, res) in [(n, x) for n in ("forecast_latency", "get_error_budget", "check_drift",
                                                "estimate_recurrence", "simulate_cascade") for x in v.ok_results(n)]:
        if "signal_id" in res:
            sigs[res["signal_id"]] = res

    for name in ("check_data_freshness", "assess_recovery_readiness"):
        for _, res in v.ok_results(name):
            if "signal_id" in res:
                sigs[res["signal_id"]] = res

    # ── résilience (idée B03) : la voie de secours est-elle prête ? ───────────────────────
    if kind == "resilience_check":
        if not v.called("get_service_profile"):
            return _say(f"Question de résilience : je lis d'abord le profil et les dépendances de {s}.",
                        ("get_service_profile", {"service": s}))
        if not v.attempted("assess_recovery_readiness"):
            return _say("J'audite la voie de secours (service + dépendances amont, réplication, capacité, exercices) "
                        "et je mesure le rayon d'impact.", ("assess_recovery_readiness", {"service": s}),
                        ("simulate_cascade", {"service": s, "mode": "blast_radius"}))
    # ── panne en cours : impact en aval ───────────────────────────────────────────────────
    elif kind == "failure_impact":
        casc = v.last("simulate_cascade")
        if casc is None:
            return _say(f"{s} est signalé en panne : je propage le risque dans le graphe de dépendances.",
                        ("simulate_cascade", {"service": s, "mode": "failure"}))
        exposed = [d["service"] for d in casc.get("at_risk_services", [])
                   if CATALOG.get(d["service"], {}).get("availability_slo") and d["criticality"] in ("business-critical", "high")][:3]
        if not v.attempted("assess_recovery_readiness"):
            return _say("Je vérifie le budget d'erreur des services critiques exposés et si la voie de secours du "
                        "service en panne est prête.",
                        *[("get_error_budget", {"service": x}) for x in exposed],
                        ("assess_recovery_readiness", {"service": s}))
    else:
        if not v.called("get_service_profile"):
            what = {"deploy_gate": "Avant un déploiement", "health_check": "Pour ce bilan"}[kind]
            return _say(f"{what}, je lis le profil de {s} : criticité, modèle servi, dépendances.",
                        ("get_service_profile", {"service": s}))
        prof = v.last("get_service_profile") or {}
        if not v.called("get_error_budget"):
            calls = [("forecast_latency", {"service": s}), ("get_error_budget", {"service": s})]
            if prof.get("model"):
                calls += [("check_drift", {"service": s}), ("check_data_freshness", {"service": s})]
            calls += [("get_recent_incidents", {"service": s, "days": 30}),
                      ("get_assessment_history", {"service": s})]
            return _say("Je lance en parallèle les mesures : prévision de latence, budget d'erreur, drift et fraîcheur "
                        "des données du modèle, incidents récents et évaluations passées.", *calls)
        if not v.called("estimate_recurrence") and not v.called("simulate_cascade"):
            calls = []
            cats = (v.last("get_recent_incidents") or {}).get("by_category", {})
            if cats:
                top = max(cats, key=cats.get)
                if top in ("DEPENDENCY", "INFRA", "CODE", "DATA", "CONFIG"):
                    calls.append(("estimate_recurrence", {"service": s, "category": top}))
            if prof.get("used_by") or kind == "deploy_gate":     # rayon d'impact obligatoire avant déploiement
                calls.append(("simulate_cascade", {"service": s, "mode": "blast_radius"}))
            if kind == "deploy_gate":                           # pas de déploiement sans voie de secours connue
                calls.append(("assess_recovery_readiness", {"service": s}))
            if calls:
                return _say("J'estime le risque de récurrence, le rayon d'impact si le service tombait"
                            + (" et la préparation de la voie de secours." if kind == "deploy_gate" else "."), *calls)

    # ── retour du validateur : outil manquant → on l'appelle ──────────────────────────────────
    fb = v.last_final_feedback()
    if fb and not fb.get("accepted"):
        for e in fb.get("errors", []):
            m = re.search(r"exige l'appel de (\w+)|appelle (\w+)", str(e))
            if m:
                t = m.group(1) or m.group(2)
                args = {"service": s, "mode": "blast_radius"} if t == "simulate_cascade" else {"service": s}
                return _say(f"Le validateur demande {t} : je complète la mesure.", (t, args))

    # ── RAG : runbooks des signaux en alerte + politique ─────────────────────────────────────
    target = list(sigs.values()) if kind == "failure_impact" else [x for x in sigs.values() if x["service"] == s]
    alerts = [x for x in target if x["status"] in policy.ALERT_STATUSES]
    if not v.called("search_knowledge"):
        calls, seen = [], set()
        for x in alerts:
            key = "drift_corr" if x["kind"] == "drift" and not x.get("drifted_features") else x["kind"]
            if key not in seen:
                seen.add(key)
                calls.append(("search_knowledge", {"query": RB_QUERY[key], "k": 2, "doc_type": "runbook"}))
        pol = ("politique feu vert de déploiement canary rollback" if kind == "deploy_gate"
               else "grille de niveau de risque fiabilité points par signal")
        calls.append(("search_knowledge", {"query": pol, "k": 1, "doc_type": "policy"}))
        return _say(f"{len(alerts)} signal(aux) en alerte : je récupère les runbooks correspondants et la politique applicable.",
                    *calls)

    retrieved = [r["doc_id"] for _, res in v.ok_results("search_knowledge") for r in res.get("results", [])]
    level, why = policy.risk_floor(target)
    gate = policy.deploy_floor(target)[0] if kind == "deploy_gate" else None
    findings = []
    for x in sorted(target, key=lambda z: -policy.signal_points(z)):
        key = "drift_corr" if x["kind"] == "drift" and not x.get("drifted_features") else x["kind"]
        rb = RB_PREF.get(key) if RB_PREF.get(key) in retrieved else None
        findings.append({"signal_id": x["signal_id"], "status": x["status"], "summary": _finding_text(x),
                         "runbook_id": rb if x["status"] in policy.ALERT_STATUSES else None})
    kinds = sorted({x["kind"] for x in alerts})
    hist = v.last("get_assessment_history") or {}
    trend = (f" (tendance des évaluations passées : {hist['trend']})" if len(hist.get("assessments", [])) >= 2
             else "")
    if kind == "resilience_check":
        rec = next((x for x in target if x["kind"] == "recovery"), {})
        verdict = {"RECOVERY_READY": "la bascule vers la région de secours paraît possible",
                   "RECOVERY_DEGRADED": "la bascule paraît possible mais dégradée",
                   "RECOVERY_NOT_READY": "la bascule ne fonctionnerait pas en l'état"}.get(rec.get("status"), "")
        head = (f"{s} : {verdict} ; risque {LEVEL_FR[level] if aud == 'product' else level}"
                + (f", dépendance(s) bloquante(s) {', '.join(rec['blocking_dependencies'])}"
                   if rec.get("blocking_dependencies") else ""))
    elif aud == "product":
        head = f"{s} présente un risque {LEVEL_FR[level]} pour les utilisateurs"
        head += f" : {GATE_FR[gate]}." if gate else (" ; points à surveiller : " + ", ".join(kinds) + "." if kinds else ".")
    else:
        head = f"{s} : risque {level}, {len(alerts)} signal(aux) en alerte ({', '.join(kinds) or 'aucun'})"
        head += f" · recommandation de déploiement : {gate}" if gate else ""
    head = (head + trend)[:240]
    checks = [CHECKS[k] for k in kinds if k in CHECKS][:4]
    if gate == "HOLD":
        checks.append("redemander un feu vert quand la prévision de latence et le budget d'erreur ne sont plus en alerte")
    args = {"task_type": kind, "service": s, "risk_level": level, "deploy_recommendation": gate, "headline": head,
            "findings": findings[:10], "recommended_checks": checks[:6], "audience": aud}
    return _say(f"Niveau calculé selon POL-RISK-SCORING : {level} ({'; '.join(why[:3]) or 'aucun signal'})"
                + (f" ; POL-DEPLOY-GATE → {gate}." if gate else "."), ("submit_assessment", args))
