"""Générateur de tâches A6 (avec vérité terrain) — sert au fine-tuning et au benchmark.

Chaque scénario = un état aléatoire de la plateforme (latence, budget, drift, récurrence par service)
+ une DEMANDE en langage naturel (formulation explicite OU paraphrase sans mot-clé évident, pour mesurer
la compréhension du langage : c'est là qu'un cerveau LLM dépasse une procédure à mots-clés)
+ la vérité terrain (type de tâche, service, niveau de risque, recommandation de déploiement)
calculée par les outils déterministes et les politiques.
"""
from __future__ import annotations

import random

from agentkit.ledger import EvidenceLedger
from agentkit.tools import ToolBox, ToolContext
from agents.a6_sentinel import policy
from agents.a6_sentinel.tools import ALL_TOOLS
from agents.a6_sentinel.world import CATALOG, ServiceState, World

ONLINE_MODEL_SERVICES = ["prediction-api", "fraud-api", "ranking-api"]
FAILURE_TARGETS = ["feature-store", "redis", "postgres", "model-registry", "prediction-api", "fraud-api"]
RESILIENCE_TARGETS = ["web-checkout", "prediction-api", "fraud-api", "ranking-api", "feature-store"]
ALIAS = {"prediction-api": ["modèle de churn", "scoring churn"], "fraud-api": ["modèle anti-fraude", "scoring fraude"],
         "ranking-api": ["modèle de ranking", "moteur de classement"]}
WHEN = ["cet après-midi", "ce soir", "demain matin", "avant le week-end", "maintenant"]

TEMPLATES = {
    "deploy_gate": {
        "explicit": ["Peut-on déployer {model} v{n} sur {svc} {when} ?",
                     "Feu vert pour la release de {model} v{n} sur {svc} ?",
                     "Est-ce qu'on peut faire la mise en prod de {model} v{n} ({svc}) {when} ?"],
        "paraphrase": ["On voudrait pousser la nouvelle version du {alias} en production {when}, c'est raisonnable ?",
                       "L'équipe veut remplacer le champion {model} par le challenger {when} : ton avis côté fiabilité ?",
                       "Le challenger v{n} du {alias} a de meilleures métriques offline. On le met devant les clients {when} ?"]},
    "health_check": {
        "explicit": ["Fais le point sur la fiabilité de {svc}.", "Comment va {svc} ?",
                     "Bilan de santé de {svc} s'il te plaît."],
        "paraphrase": ["Des inquiétudes à avoir sur le {alias} cette semaine ?",
                       "Je prépare le comité de demain : quelle est la situation de {svc} ?"]},
    "resilience_check": {
        "explicit": ["Si la région principale tombe, {svc} peut-il basculer sur la région de secours ?",
                     "La voie de secours de {svc} est-elle prête ?",
                     "Audit de résilience de {svc} : peut-on survivre à la perte de la région eu-west-1 ?"],
        "paraphrase": ["Imagine qu'on perde tout le datacenter principal demain : est-ce que {svc} tient le coup ?",
                       "Le comité risques demande si {svc} peut continuer à servir en cas de sinistre majeur."]},
    "failure_impact": {
        "explicit": ["{svc} est en panne : quels services sont menacés ?",
                     "Le {svc} est tombé il y a 5 minutes, quel impact ?"],
        "paraphrase": ["On perd {svc} depuis 10 minutes, qu'est-ce qui risque de casser derrière ?",
                       "Plus aucune réponse de {svc}. Qui va souffrir en aval ?"]},
}
AUDIENCE_PREFIX = {"sre": "", "product": "Je suis la PM du produit, réponds sans jargon. ",
                   "ml_engineer": "Question d'un ML engineer : "}


def random_states(rng: random.Random, seed: int) -> dict[str, ServiceState]:
    st = {}
    for s in CATALOG:
        st[s] = ServiceState(
            latency=rng.choice(["stable", "stable", "degrading"]),
            budget=rng.choice(["healthy", "healthy", "at_risk", "at_risk_low", "fast_burn"]),
            drift=rng.choice(["stable", "stable", "new_channel", "corr_change"]),
            recurrence={rng.choice(["DEPENDENCY", "INFRA", "DATA", "CODE"]): rng.choice([0, 1, 2, 3, 4])},
            seed=seed % 997 + 1,
            freshness=rng.choice(["fresh", "fresh", "fresh", "aging", "stale_noncritical", "stale_critical"]),
            recovery=rng.choice(["ready", "ready", "ready", "ready", "lagging", "stale_drill", "no_secondary"]))
    return st


def generate(seed: int, task_type: str | None = None, style: str | None = None, audience: str | None = None) -> dict:
    rng = random.Random(seed)
    task_type = task_type or rng.choice(list(TEMPLATES))
    style = style or rng.choice(["explicit", "explicit", "paraphrase"])
    audience = audience or rng.choice(["sre", "sre", "product", "ml_engineer"])
    svc = rng.choice(FAILURE_TARGETS if task_type == "failure_impact" else
                     RESILIENCE_TARGETS if task_type == "resilience_check" else ONLINE_MODEL_SERVICES)
    tpl = rng.choice(TEMPLATES[task_type][style])
    if "{alias}" in tpl and svc not in ALIAS:
        tpl = rng.choice(TEMPLATES[task_type]["explicit"])
        style = "explicit"
    fill = dict(svc=svc, model=CATALOG[svc]["model"], n=rng.randint(12, 30), when=rng.choice(WHEN),
                alias=rng.choice(ALIAS.get(svc, [svc])))
    task = AUDIENCE_PREFIX[audience] + tpl.format(**fill)
    # version explicite de la MÊME demande : le professeur (expert à mots-clés) la lit, l'élève voit `task`
    task_explicit = AUDIENCE_PREFIX[audience] + TEMPLATES[task_type]["explicit"][0].format(**fill)
    states = random_states(rng, seed)
    sc = {"seed": seed, "task": task, "task_explicit": task_explicit, "states": states,
          "meta": {"task_type": task_type, "service": svc, "style": style, "audience": audience}}
    sc["world"] = world_of(sc)
    sc["truth"] = ground_truth(sc)
    return sc


def world_of(sc: dict) -> World:
    return World(states=sc["states"], name=f"sc{sc['seed']}", fast=True)


def ground_truth(sc: dict) -> dict:
    """Vérité terrain = politiques appliquées aux signaux calculés par les outils sur la cible."""
    w = sc.get("world") or world_of(sc)
    m = sc["meta"]
    tb = ToolBox(ALL_TOOLS)
    from agentkit.rag import get_kb
    ctx = ToolContext(agent_id="A6-truth", ledger=EvidenceLedger(), services={"world": w, "kb": get_kb()})
    s = m["service"]
    if m["task_type"] == "failure_impact":
        casc, _ = tb.execute("simulate_cascade", {"service": s, "mode": "failure"}, ctx)
        exposed = [d["service"] for d in casc.get("at_risk_services", [])
                   if CATALOG.get(d["service"], {}).get("availability_slo") and d["criticality"] in ("business-critical", "high")][:3]
        for x in exposed:
            tb.execute("get_error_budget", {"service": x}, ctx)
        tb.execute("assess_recovery_readiness", {"service": s}, ctx)
        target = list(ctx.state.get("signals", {}).values())
    elif m["task_type"] == "resilience_check":
        tb.execute("assess_recovery_readiness", {"service": s}, ctx)
        tb.execute("simulate_cascade", {"service": s, "mode": "blast_radius"}, ctx)
        target = [x for x in ctx.state.get("signals", {}).values() if x["service"] == s]
    else:
        for t in ("forecast_latency", "get_error_budget", "check_drift", "check_data_freshness"):
            tb.execute(t, {"service": s}, ctx)
        inc, _ = tb.execute("get_recent_incidents", {"service": s, "days": 30}, ctx)
        cats = inc.get("by_category", {})
        if cats:
            tb.execute("estimate_recurrence", {"service": s, "category": max(cats, key=cats.get)}, ctx)
        prof, _ = tb.execute("get_service_profile", {"service": s}, ctx)
        if prof.get("used_by") or m["task_type"] == "deploy_gate":
            tb.execute("simulate_cascade", {"service": s, "mode": "blast_radius"}, ctx)
        if m["task_type"] == "deploy_gate":
            tb.execute("assess_recovery_readiness", {"service": s}, ctx)
        target = [x for x in ctx.state.get("signals", {}).values() if x["service"] == s]
    level, why = policy.risk_floor(target)
    gate = policy.deploy_floor(target)[0] if m["task_type"] == "deploy_gate" else None
    alerts = sorted(x["signal_id"] for x in target if x["status"] in policy.ALERT_STATUSES)
    return {"task_type": m["task_type"], "service": s, "risk_level": level, "deploy_recommendation": gate,
            "alert_signals": alerts, "risk_reasons": why}


def generate_set(n: int, seed0: int, style: str | None = None) -> list[dict]:
    kinds = list(TEMPLATES)
    return [generate(seed0 + i, task_type=kinds[i % len(kinds)], style=style) for i in range(n)]


if __name__ == "__main__":
    for sc in generate_set(6, 100):
        print(sc["task"], "→", sc["truth"]["task_type"], sc["truth"]["risk_level"], sc["truth"]["deploy_recommendation"])
