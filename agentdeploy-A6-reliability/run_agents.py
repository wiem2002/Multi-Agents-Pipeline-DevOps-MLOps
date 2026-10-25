"""AgentDeploy v5 — agent A6 (Reliability & Drift Sentinel) à cerveau LLM.

    python run_agents.py demo                       # 6 demandes (deploy gate, panne, PM, données figées, secours, paraphrase)
    python run_agents.py ideas                      # 3 Selected + 3 Backup = 6 épisodes réels (outputs/traces/ideas.html)
    python run_agents.py history prediction-api     # mémoire : évaluations passées d'un service
    python run_agents.py a6 "Peut-on déployer churn-xgb v15 sur prediction-api cet après-midi ?"
    python run_agents.py chat                       # questions libres à l'agent (idéal pour la soutenance)
    python run_agents.py list                       # services de la plateforme simulée
    python serve_a6.py --host 0.0.0.0               # exposer A6 à l'agent A2 (autre ordinateur)

Options : --brain auto|expert|llm|llm-json|hf   (auto = LLM si .env / LLM_PROVIDER configuré, sinon expert)
          --adapter outputs/lora_a6 [--base-model Qwen/Qwen2.5-1.5B-Instruct]   (cerveau fine-tuné, --brain hf)
Les traces (raisonnement pas à pas) sont dans outputs/traces/ (ouvrir index.html).
"""
from __future__ import annotations

import argparse
import sys

from common import OUT, banner
from platform_agents import BRAIN_KINDS, Platform

DEMO_A6 = [
    ("Peut-on déployer churn-xgb v15 sur prediction-api cet après-midi ?", "A6_deploy-gate_prediction-api"),
    ("Le feature-store est en panne depuis 5 minutes : quels services sont menacés ?", "A6_failure_feature-store"),
    ("Je suis la PM du produit : est-ce que fraud-api va bien ? Réponds sans jargon.", "A6_health_fraud-api_PM"),
    ("Le tableau de bord de ranking-api est tout vert. Tout va vraiment bien ?", "A6_staleness_ranking-api"),
    ("Si la région eu-west-1 tombe, web-checkout peut-il basculer sur la région de secours ?", "A6_resilience_web-checkout"),
    ("On voudrait pousser la nouvelle version du modèle de churn en production ce soir, c'est raisonnable ?",
     "A6_paraphrase_deploy"),
]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["demo", "a6", "chat", "list", "ideas", "history"])
    ap.add_argument("target", nargs="?", help="question pour A6")
    ap.add_argument("--brain", default="auto", choices=BRAIN_KINDS)
    ap.add_argument("--adapter", default=None)
    ap.add_argument("--base-model", default=None)
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    kw = dict(adapter=args.adapter, base_model=args.base_model)
    if args.command == "ideas":
        from ideas_demo import run
        run(["A6"], args.brain, args.adapter, args.base_model, verbose=not args.quiet)
        return
    if args.command == "history":
        from agentkit import memory as ltm
        rows = ltm.assessments(args.target)
        print(f"Mémoire : {ltm.memory_dir()} · {len(rows)} évaluation(s)" + (f" de {args.target}" if args.target else ""))
        for r in rows[-20:]:
            print(f"   {r['date']}  {r['service']:<16} {r['task_type']:<17} {r['risk_level']:<9} "
                  f"{r.get('deploy_recommendation') or '':<24} {', '.join(r.get('alert_signals', []))}")
        print(f"Incidents validés reçus de A2 : {len(ltm.validated())}")
        return
    if args.command == "list":
        from agents.a6_sentinel.world import CATALOG
        for s, c in CATALOG.items():
            print(f"   {s:<18} {c['criticality']:<18} {c['tier']:<9} modèle : {c['model'] or '-'}")
        return
    p = Platform()
    if args.command == "demo":
        banner(f"AGENTDEPLOY v5 · AGENT A6 · cerveau demandé : {args.brain}")
        print("Les fonctions v3 sont devenues des OUTILS ; un cerveau (LLM / fine-tuné / expert) choisit lesquels appeler,\n"
              "lit leurs résultats et conclut. Chaque avis passe un validateur (signaux, politiques, chiffres).")
        for task, slug in DEMO_A6:
            banner(f"A6 · {task}")
            p.assess(task, args.brain, slug=slug, **kw)
        banner("Messages publiés vers l'orchestrateur")
        for m in p.bus.log:
            print(f"   {m['src']:>3} → {m['dst']:<12} {m['intent']:<22} {m.get('payload', {})}")
        print(f"\n✓ Traces : {OUT / 'traces' / 'index.html'}  ·  rapports : {OUT / 'agents'}")
    elif args.command == "a6":
        if not args.target:
            sys.exit('précisez une question, ex. : python run_agents.py a6 "Comment va fraud-api ?"')
        r = p.assess(args.target, args.brain, verbose=not args.quiet, slug="A6_cli", **kw)
        if r.final:
            print("\n" + r.final["report_md"])
    else:
        print(f"Chat avec A6 (cerveau {args.brain}). Ex. : « Peut-on déployer fraud-lgbm v9 ce soir ? » — 'q' pour quitter.")
        i = 0
        while True:
            try:
                q = input("\nvous › ").strip()
            except EOFError:
                break
            if q.lower() in ("q", "quit", "exit"):
                break
            if not q:
                continue
            i += 1
            r = p.assess(q, args.brain, slug=f"chat_A6_{i}", **kw)
            if r.final:
                print("\n" + r.final.get("report_md", ""))


if __name__ == "__main__":
    main()
