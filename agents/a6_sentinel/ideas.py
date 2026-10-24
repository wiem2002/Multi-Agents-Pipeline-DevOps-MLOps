"""Outils A6 des idées B02 et B03 + mémoire longue durée (en plus de S01 SLO, S02 drift, S03 cascade,
B01 récurrence, dans tools.py).

| idée | outil                       | rôle                                                                 |
|------|-----------------------------|----------------------------------------------------------------------|
| B02  | check_data_freshness        | données PÉRIMÉES ou FIGÉES alors que l'API répond normalement        |
| B03  | assess_recovery_readiness   | la voie de secours est-elle prête ? (audit lecture seule, simulation) |
| mém. | get_assessment_history      | évaluations passées du service (tendance), mémoire persistante        |

Tout est en LECTURE SEULE : A6 audite et simule, A5 exécute (bascule, rollback) après décision HITL.
"""
from __future__ import annotations

import numpy as np
from pydantic import BaseModel, Field

from agentkit.tools import ToolContext, tool
from agents.a6_sentinel.tools import ServiceArgs, _signal, _svc, _world
from agents.a6_sentinel.world import CATALOG, REGIONS, RTO_TARGET_MIN


# ═══════════════════════════════ B02 · Silent Data Staleness Sentinel ═════════════════════════
def _max_run_share(v: np.ndarray) -> float:
    """Part de la plus longue série de valeurs identiques consécutives (1.0 = valeur figée)."""
    if len(v) == 0:
        return 0.0
    best = run = 1
    for a, b in zip(v[:-1], v[1:]):
        run = run + 1 if a == b else 1
        best = max(best, run)
    return round(best / len(v), 3)


@tool("check_data_freshness", "Idée B02 · Vérifie la FRAÎCHEUR des données qui alimentent le modèle servi : âge de "
      "chaque flux de features comparé à son contrat (âge maximal), criticité du flux, et valeurs FIGÉES (même "
      "valeur servie en boucle). Détecte un modèle qui répond normalement avec des données périmées. Statut "
      "FRESH / STALENESS_RISK / STALE_INPUT_RISK. Distinct du drift : des données figées peuvent sembler stables.",
      ServiceArgs, idea="B02")
def check_data_freshness(a: ServiceArgs, ctx: ToolContext) -> dict:
    s, err = _svc(a.service)
    if err:
        return err
    if CATALOG[s]["model"] is None:
        return {"status": "NOT_APPLICABLE", "headline": f"{s} ne sert pas de modèle"}
    rows, stale_crit, stale_non, aging, frozen = [], [], [], [], []
    for f in _world(ctx).feeds(s):
        ratio = round(f["age_min"] / f["contract_min"], 2)
        st = "STALE" if ratio > 1 else "AGING" if ratio >= 0.8 else "FRESH"
        fz = [name for name, v in f["values"].items() if _max_run_share(v) >= 0.9]
        frozen += fz
        rows.append({"feed": f["feed"], "critical": f["critical"], "age_min": f["age_min"],
                     "contract_min": f["contract_min"], "age_over_contract": ratio, "status": st,
                     "frozen_features": fz})
        if st == "STALE":
            (stale_crit if f["critical"] else stale_non).append(f["feed"])
        elif st == "AGING" and f["critical"]:
            aging.append(f["feed"])
    status = "STALE_INPUT_RISK" if stale_crit else "STALENESS_RISK" if (stale_non or aging) else "FRESH"
    worst = max(rows, key=lambda r: r["age_over_contract"])
    drift = ctx.state.get("signals", {}).get(f"A6-S02:{s}")
    note = None
    if drift and drift["status"] == "STABLE" and frozen:
        note = "le drift paraît STABLE alors que des features sont figées : stabilité trompeuse, pas une bonne nouvelle"
    sig = _signal(ctx, "freshness", "A6-S06", s, status, model=CATALOG[s]["model"], feeds=rows,
                  stale_critical_feeds=stale_crit, stale_noncritical_feeds=stale_non, aging_critical_feeds=aging,
                  frozen_features=frozen, worst_feed=worst["feed"], worst_age_over_contract=worst["age_over_contract"],
                  caveat="fraîcheur ≠ drift ≠ baisse de performance : à vérifier sur les prédictions récentes",
                  **({"interplay_with_drift": note} if note else {}))
    return sig | {"headline": f"{s} : {status} · pire flux {worst['feed']} à {worst['age_over_contract']}× son contrat"
                              + (f" · features figées {frozen}" if frozen else "")}


# ═══════════════════════════════ B03 · Recovery Readiness Auditor ═════════════════════════════
@tool("assess_recovery_readiness", "Idée B03 · Audite en LECTURE SEULE la préparation de la voie de secours d'un "
      "service : présence en région de secours du service ET de toutes ses dépendances amont, retard de "
      "réplication des services à état (RPO), capacité de secours, ancienneté du dernier exercice de bascule, "
      "RTO estimé vs objectif ; simule la perte de la région primaire (quels services survivent). Statut "
      "RECOVERY_READY / RECOVERY_DEGRADED / RECOVERY_NOT_READY. N'effectue aucune bascule (rôle d'A5).",
      ServiceArgs, idea="B03")
def assess_recovery_readiness(a: ServiceArgs, ctx: ToolContext) -> dict:
    import networkx as nx
    s, err = _svc(a.service)
    if err:
        return err
    w = _world(ctx)
    G = w.graph()
    chain = [s] + sorted(nx.ancestors(G, s))
    profs = {x: w.recovery_profile(x) for x in G.nodes}
    blocking = [x for x in chain if not profs[x]["secondary"]]
    reasons = []
    for x in chain:
        p = profs[x]
        if p["secondary"] and p.get("lag_s") is not None and p["lag_s"] > p["lag_slo_s"]:
            reasons.append(f"{x} : retard de réplication {p['lag_s']} s > objectif {p['lag_slo_s']} s (perte de données possible)")
        if p["secondary"] and p["replicas_secondary"] / p["replicas_primary"] < 0.5:
            reasons.append(f"{x} : capacité de secours {p['replicas_secondary']}/{p['replicas_primary']} réplicas")
        if p["secondary"] and p["last_drill_days"] > 90:
            reasons.append(f"{x} : dernier exercice de bascule il y a {p['last_drill_days']} jours (> 90)")
    est_rto = round(4 + 1.5 * len(chain) + (20 if any(profs[x]["last_drill_days"] > 90 for x in chain) else 0), 1)
    target = RTO_TARGET_MIN.get(CATALOG[s]["criticality"], 60)
    if est_rto > target:
        reasons.append(f"RTO estimé {est_rto} min > objectif {target} min")
    # simulation (sur une COPIE du graphe) : perte de la région primaire
    down = set()
    for x in nx.topological_sort(G):
        if not profs[x]["secondary"] or any(u in down for u in G.predecessors(x)):
            down.add(x)
    status = "RECOVERY_NOT_READY" if blocking else "RECOVERY_DEGRADED" if reasons else "RECOVERY_READY"
    worst_lag = max([profs[x].get("lag_s", 0) for x in chain] or [0])
    sig = _signal(ctx, "recovery", "A6-S07", s, status, primary_region=REGIONS[0], secondary_region=REGIONS[1],
                  checked_services=chain, blocking_dependencies=blocking, degraded_reasons=reasons[:6],
                  est_rto_min=est_rto, rto_target_min=target, worst_replication_lag_s=worst_lag,
                  region_loss_simulation={"services_down": sorted(down & set(chain)),
                                          "can_fail_over": s not in down,
                                          "platform_services_down": sorted(down)},
                  boundary="audit en lecture seule : la bascule éventuelle est exécutée par A5 après décision HITL")
    return sig | {"headline": f"{s} : {status} · {len(chain)} service(s) vérifiés · bloquants {blocking or 'aucun'}"
                              f" · {len(reasons)} faiblesse(s) · RTO estimé {est_rto} / objectif {target} min"}


# ═══════════════════════════════ Mémoire longue durée · tendance ══════════════════════════════
class HistoryArgs(BaseModel):
    service: str
    limit: int = Field(5, ge=1, le=20)


@tool("get_assessment_history", "Mémoire longue durée d'A6 : les évaluations passées de ce service (date, type, "
      "niveau de risque, recommandation, signaux en alerte) pour situer la tendance (amélioration ou dégradation). "
      "Contexte uniquement : la décision repose sur les mesures du jour.", HistoryArgs, category="memory",
      idea="mémoire")
def get_assessment_history(a: HistoryArgs, ctx: ToolContext) -> dict:
    from agentkit import memory as ltm
    s, err = _svc(a.service)
    if err:
        return err
    rows = ltm.assessments(s)[-a.limit:]
    if not rows:
        return {"service": s, "assessments": [], "headline": f"aucune évaluation antérieure de {s} en mémoire"}
    levels = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    trend = "stable"
    if len(rows) >= 2:
        d = levels.index(rows[-1]["risk_level"]) - levels.index(rows[0]["risk_level"])
        trend = "en hausse" if d > 0 else "en baisse" if d < 0 else "stable"
    return {"service": s, "assessments": [{k: r.get(k) for k in ("date", "task_type", "risk_level",
                                                                    "deploy_recommendation", "alert_signals")}
                                          for r in rows], "trend": trend,
            "headline": f"{len(rows)} évaluation(s) passée(s) : " + " → ".join(r["risk_level"] for r in rows)
                        + f" ({trend})"}


IDEA_TOOLS = [check_data_freshness, assess_recovery_readiness, get_assessment_history]
