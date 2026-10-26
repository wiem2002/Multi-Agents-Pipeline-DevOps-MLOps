"""AgentDeploy v5 — agent A2 (Diagnostic & Root Cause Analysis) à cerveau LLM.

    python run_agents.py demo                       # 4 incidents (INC-042, INC-087, INC-101, INC-102) + traces HTML
    python run_agents.py a2 INC-042                 # diagnostic d'un incident
    python run_agents.py a2 INC-042 --audience product
    python run_agents.py chat                       # demandes libres : « Diagnostique INC-102 pour la PM »
    python run_agents.py list                       # incidents disponibles
    python run_agents.py ideas                      # 3 Selected + 3 Backup = 6 épisodes réels (outputs/traces/ideas.html)
    python run_agents.py review                     # mémoire : diagnostics en attente de validation humaine
    python run_agents.py review --validate INC-042 --resolution "image reconstruite avec sklearn épinglé"

Options : --brain auto|expert|llm|llm-json|hf   (auto = LLM si .env / LLM_PROVIDER configuré, sinon expert)
          --adapter outputs/lora_a2 [--base-model Qwen/Qwen2.5-1.5B-Instruct]   (cerveau fine-tuné, --brain hf)
Les traces (raisonnement pas à pas) sont dans outputs/traces/ (ouvrir index.html).
"""
from __future__ import annotations

import argparse
import re
import sys

from common import OUT, banner
from platform_agents import BRAIN_KINDS, Platform


def demo_incidents(p: Platform) -> list[tuple[str, str]]:
    from agents.a2_diagnostic.scenarios import generate
    p.add_incident(generate(11, "DATA_ISSUE", service="prediction-api", incident_id="INC-101"))
    p.add_incident(generate(12, "CONFIG_ERROR", service="fraud-api", incident_id="INC-102"))
    return [("INC-042", "conflit de version scikit-learn après déploiement (fil rouge v3)"),
            ("INC-087", "deux causes plausibles (OOM + pandas) → l'agent va chercher la preuve qui départage"),
            ("INC-101", "features manquantes → A2 consulte A6 (drift) si A6_URL est configurée"),
            ("INC-102", "erreur de CONFIGURATION hors catalogue → l'éclaireur B03 la reconnaît")]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["demo", "a2", "chat", "list", "ideas", "review"])
    ap.add_argument("target", nargs="?", help="incident (ex. INC-042)")
    ap.add_argument("--brain", default="auto", choices=BRAIN_KINDS)
    ap.add_argument("--audience", choices=["sre", "ml_engineer", "product"])
    ap.add_argument("--adapter", default=None)
    ap.add_argument("--base-model", default=None)
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--validate", metavar="INC", help="review : valider ce diagnostic (il rejoint la mémoire)")
    ap.add_argument("--reject", metavar="INC", help="review : rejeter ce diagnostic")
    ap.add_argument("--resolution", help="review : résolution réellement appliquée")
    ap.add_argument("--reason", help="review : motif du rejet")
    ap.add_argument("--reviewer", default="humain")
    args = ap.parse_args()
    if args.command == "review":
        from agentkit.memory import review_cli
        review_cli(args.validate, args.reject, args.resolution, args.reason, args.reviewer)
        return
    if args.command == "ideas":
        from ideas_demo import run
        run(["A2"], args.brain, args.adapter, args.base_model, verbose=not args.quiet)
        return
    p = Platform()
    incidents = demo_incidents(p)
    kw = dict(adapter=args.adapter, base_model=args.base_model)
    if args.command == "list":
        from agents.a2_diagnostic.agent import services
        print("Incidents :", ", ".join(sorted(services()["store"].cases)))
    elif args.command == "demo":
        banner(f"AGENTDEPLOY v5 · AGENT A2 · cerveau demandé : {args.brain}")
        print("Les fonctions v3 sont devenues des OUTILS ; un cerveau (LLM / fine-tuné / expert) choisit lesquels appeler,\n"
              "lit leurs résultats et conclut. Chaque conclusion passe un validateur (preuves, chiffres, cohérence).")
        for iid, label in incidents:
            banner(f"A2 · {iid} — {label}")
            p.diagnose(iid, args.brain, slug=f"A2_{iid}", **kw)
        banner("Messages publiés vers l'orchestrateur")
        for m in p.bus.log:
            print(f"   {m['src']:>3} → {m['dst']:<12} {m['intent']:<22} {m.get('payload', {})}")
        print(f"\n✓ Traces : {OUT / 'traces' / 'index.html'}  ·  rapports : {OUT / 'agents'}")
    elif args.command == "a2":
        if not args.target:
            sys.exit("précisez un incident, ex. : python run_agents.py a2 INC-042")
        r = p.diagnose(args.target, args.brain, audience=args.audience, verbose=not args.quiet,
                       slug=f"A2_{args.target}", **kw)
        if r.final:
            print("\n" + r.final["report_md"])
    else:
        print(f"Chat avec A2 (cerveau {args.brain}). Ex. : « Diagnostique INC-102 pour la PM » — 'q' pour quitter.")
        i = 0
        while True:
            try:
                q = input("\nvous › ").strip()
            except EOFError:
                break
            if q.lower() in ("q", "quit", "exit"):
                break
            m = re.search(r"INC-\d+", q)
            if not m:
                print("   (précisez un identifiant d'incident, ex. INC-042)")
                continue
            i += 1
            aud = "product" if re.search(r"\b(pm|produit|product|manager)\b", q, re.I) else \
                "ml_engineer" if re.search(r"\b(ml|data scientist)\b", q, re.I) else None
            r = p.diagnose(m.group(0), args.brain, audience=aud, slug=f"chat_A2_{i}", **kw)
            if r.final:
                print("\n" + r.final.get("report_md", ""))


if __name__ == "__main__":
    main()
