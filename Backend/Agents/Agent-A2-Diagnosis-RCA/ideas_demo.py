"""Démonstration « une idée = un épisode d'agent réel » (validation du prototype).

    python ideas_demo.py                 # toutes les idées des agents présents dans ce dossier
    python ideas_demo.py --agent a2      # 3 Selected + 3 Backup de l'agent A2
    python ideas_demo.py --brain llm     # même chose avec le cerveau LLM (clé dans .env)

Pour chaque idée : une demande d'entrée → l'agent choisit et appelle réellement ses outils → observations →
validateur → rapport. Chaque épisode produit une trace HTML (outputs/traces/IDEA_*.html) et la page
outputs/traces/ideas.html récapitule : idée, outils effectivement appelés, outil propre à l'idée, statut, lien.
"""
from __future__ import annotations

import argparse
import html
import os
from importlib.util import find_spec

from common import OUT, banner

HAS_A2 = find_spec("agents.a2_diagnostic") is not None
HAS_A6 = find_spec("agents.a6_sentinel") is not None

# (code, nom, sélection, état, entrée, outil(s) caractéristique(s), ce que l'épisode montre)
IDEAS = {
    "A2": [
        ("S01", "Autonomous Root-Cause Analysis", "Selected", "v4", "INC-042", ["scan_logs", "classify_error", "rank_hypotheses"],
         "alerte → logs (Drain3 + LSTM) → classifieur → hypothèses scorées → diagnostic sourcé"),
        ("S02", "Incident Memory & RAG", "Selected", "v4 + mémoire persistante v5", "INC-086",
         ["search_incident_memory", "search_knowledge"],
         "retrouve l'incident validé INC-044 (CUDA OOM) et les runbooks mémoire GPU"),
        ("S03", "Contextual Incident Generation", "Selected", "v5", "INC-085", ["build_incident_context"],
         "dossier d'enquête AVANT verdict : aucune preuve → liste précise des données manquantes → abstention"),
        ("B01", "Causal Evidence Graph Reconstruction", "Backup", "v5", "INC-101", ["build_causal_graph"],
         "graphe candidat changement de schéma → DATA_ISSUE → erreurs ; validateur DAG + ordre temporel"),
        ("B02", "Next-Best-Evidence Investigator", "Backup", "v5", "INC-087",
         ["recommend_next_evidence", "collect_evidence"],
         "TOO_CLOSE (OOM vs pandas) → l'agent va chercher les preuves qui départagent → CLEAR_LEADER"),
        ("B03", "Unknown Root-Cause Scout", "Backup", "v5", "INC-102", ["scout_unknown_cause"],
         "erreur hors catalogue, classifieur trompé → famille CONFIG_ERROR proposée comme hypothèse"),
    ],
    "A6": [
        ("S01", "Predictive SLO Guardian", "Selected", "v4", "Peut-on déployer churn-xgb v15 sur prediction-api cet après-midi ?",
         ["forecast_latency", "get_error_budget"], "prévision p95 (LSTM vs OLS) + budget d'erreur → HOLD"),
        ("S02", "Drift & Degradation Early Warning", "Selected", "v4",
         "Je suis la PM du produit : est-ce que fraud-api va bien ? Réponds sans jargon.", ["check_drift"],
         "drift de corrélation invisible au PSI, vu par le détecteur RandomForest"),
        ("S03", "Cascade Impact Guardian", "Selected", "v4",
         "Le feature-store est en panne depuis 5 minutes : quels services sont menacés ?", ["simulate_cascade"],
         "propagation noisy-OR → web-checkout exposé ; voie de secours du feature-store auditée"),
        ("B01", "Incident Recurrence Radar", "Backup", "v4",
         "Les incidents DEPENDENCY se répètent sur prediction-api : fais le point sur sa fiabilité.",
         ["get_recent_incidents", "estimate_recurrence"], "Poisson sur 30 jours (dont INC-042 diagnostiqué par A2)"),
        ("B02", "Silent Data Staleness Sentinel", "Backup", "v5",
         "Le tableau de bord de ranking-api est tout vert. Tout va vraiment bien ?", ["check_data_freshness"],
         "tout est vert… sauf un flux de features figé depuis des heures (le drift paraît stable à tort)"),
        ("B03", "Recovery Readiness Auditor", "Backup", "v5",
         "Si la région eu-west-1 tombe, web-checkout peut-il basculer sur la région de secours ?",
         ["assess_recovery_readiness"], "audit lecture seule : redis non répliqué → bascule impossible en l'état"),
    ],
}


def run(agents: list[str], brain: str, adapter=None, base_model=None, verbose=True) -> list[dict]:
    from platform_agents import Platform
    p = Platform()
    if "A2" in agents:
        from run_agents import demo_incidents
        demo_incidents(p)
    rows = []
    for agent in agents:
        for code, name, sel, state, inp, tools, shows in IDEAS[agent]:
            slug = f"IDEA_{agent}-{code}"
            banner(f"{agent} · {code} {name} ({sel})")
            kw = dict(adapter=adapter, base_model=base_model, slug=slug, verbose=verbose)
            r = p.diagnose(inp, brain, **kw) if agent == "A2" else p.assess(inp, brain, **kw)
            used = r.tools_used()
            rows.append({"agent": agent, "code": code, "name": name, "selection": sel, "state": state, "input": inp,
                         "shows": shows, "tools": used, "key_tools": tools,
                         "key_called": all(t in used for t in tools), "status": r.status, "accepted": r.accepted,
                         "brain": r.brain, "trace": f"{slug}.html"})
            print(f"   → {r.status} · outil(s) de l'idée appelé(s) : {'oui' if rows[-1]['key_called'] else 'NON'}")
    write_page(rows)
    return rows


def write_page(rows: list[dict]) -> None:
    from agentkit.trace import CSS
    trs = []
    for r in rows:
        bold = " style='font-weight:700;border-color:currentColor'"
        chips = " ".join(f'<span class="chip"{bold if t in r["key_tools"] else ""}>'
                         f'{i + 1}. {html.escape(t)}</span>' for i, t in enumerate(r["tools"]))
        ok = "ok" if r["accepted"] and r["key_called"] else "bad"
        trs.append(f"<tr><td><b>{r['agent']}-{r['code']}</b><br><span class='sub'>{r['selection']} · {r['state']}</span></td>"
                   f"<td><b>{html.escape(r['name'])}</b><br><span class='sub'>{html.escape(r['shows'])}</span>"
                   f"<div class='sub' style='margin-top:4px'>entrée : {html.escape(r['input'])}</div></td>"
                   f"<td><div class='chips'>{chips}</div></td>"
                   f"<td><span class='pill {ok}'>{html.escape(r['status'])}</span></td>"
                   f"<td><a href='{r['trace']}'>trace</a></td></tr>")
    brains = sorted({r["brain"] for r in rows})
    page = f"""<!doctype html><html lang="fr"><head><meta charset="utf-8"><meta name="viewport"
content="width=device-width,initial-scale=1"><title>Idées en action</title><style>{CSS}
td{{vertical-align:top}}</style></head><body><main>
<div class="sub">AgentDeploy · validation du prototype</div><h1>Chaque idée, exécutée par l'agent</h1>
<div class="sub">Cerveau : {html.escape(', '.join(brains))} · en gras : l'outil propre à l'idée · chaque ligne = un épisode
réel (demande → outils appelés → validateur → rapport)</div>
<div class="card" style="overflow:auto"><table><tr><th>idée</th><th>ce que montre l'épisode</th>
<th>outils réellement appelés (dans l'ordre)</th><th>statut</th><th></th></tr>{''.join(trs)}</table></div>
</main></body></html>"""
    out = OUT / "traces" / "ideas.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page, encoding="utf-8")
    print(f"\n✓ Récapitulatif : {out}")


def main() -> None:
    from platform_agents import BRAIN_KINDS
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--agent", choices=["a2", "a6", "both", "auto"], default="auto")
    ap.add_argument("--brain", default="auto", choices=BRAIN_KINDS)
    ap.add_argument("--adapter", default=None)
    ap.add_argument("--base-model", default=None)
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()
    if a.agent == "auto":
        agents = [x for x, ok in (("A2", HAS_A2), ("A6", HAS_A6)) if ok]
    else:
        agents = ["A2", "A6"] if a.agent == "both" else [a.agent.upper()]
    os.environ.setdefault("AGENTDEPLOY_FAST", "0")
    run(agents, a.brain, a.adapter, a.base_model, verbose=not a.quiet)


if __name__ == "__main__":
    main()
