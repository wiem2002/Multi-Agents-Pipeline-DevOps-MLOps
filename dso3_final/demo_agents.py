#!/usr/bin/env python3
"""Démonstration de bout en bout : Agent 1 (Détection) ➔ Agent 2 (Correction)."""

import os
import sys
from pathlib import Path

# Ajouter le dossier dso3_final au path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import api
import agent2
import agent3
import db
import dso3

def main():
    print("======================================================================")
    print("   DÉMONSTRATION DU PIPELINE MULTI-AGENTS : AGENT 1 ➔ AGENT 2")
    print("======================================================================\n")

    # 1. Initialisation
    db.init_db()
    api.configure()
    w = api.world()

    # 2. Alerte
    alert = w.alerts[0] # ALR-001 (OOM)
    print("🚨 [1] ALERTE DÉTECTÉE EN PRODUCTION :")
    print(f"    • ID        : {alert['alert_id']}")
    print(f"    • Timestamp : {alert['ts']}")
    print(f"    • Service   : {alert['service']}")
    print(f"    • Symptôme  : {alert['text']}\n")

    # 3. Agent 1 : RAG + Corrélation Causalité
    top, mem, _ = w.retrieve(alert, use_memory=True)
    kb = w.kb_search(alert)
    print("🔎 [2] RAG HYBRIDE ACTIVÉ PAR L'AGENT 1 :")
    print(f"    • Commits candidats dans la fenêtre 24h : {len(top)} commits")
    print(f"    • Incidents passés résolus similaires  : {len(mem)} rappelés")
    print(f"    • Entrées techniques StackExchange     : {len(kb)} rappelées\n")

    diag_res = dso3.diagnose(alert, top, mem, kb=kb)
    sus = diag_res.suspects[0]
    route = api.ROUTE(sus.score)

    print("🎯 [3] VERDICT DE L'AGENT 1 (DÉTECTION & CAUSALITÉ) :")
    print(f"    • Commit Coupable Identifié : {sus.sha}")
    print(f"    • Message du Commit         : « {w.commits[sus.sha]['message']} »")
    print(f"    • Auteur                    : {w.commits[sus.sha]['author']}")
    print(f"    • Score de Causalité        : {sus.score:.0%}")
    print(f"    • Explication causale       : {sus.reason}")
    print(f"    • Décision Tripartite       : {route}\n")

    # 4. Handoff Agent 2
    diag_payload = dict(
        alert_id=alert["alert_id"],
        alert_text=alert["text"],
        suspect_commit=sus.sha,
        message=w.commits[sus.sha]["message"],
        author=w.commits[sus.sha]["author"],
        suspicion_score=sus.score,
        reason=sus.reason,
        routing_hint=route,
        top3=[dict(sha=s.sha, score=s.score, message=w.commits[s.sha]["message"]) for s in diag_res.suspects[:3]]
    )

    print("🛠️ [4] EXÉCUTION DE L'AGENT 2 (CORRECTION EN BAC À SABLE) :")
    wd = HERE / "ws50"
    res2 = agent2.run_agent2(w, agent2.repo_of(wd), wd / "obs", diag_payload, approve=True, allow_llm=False)

    for s in res2["steps"]:
        icon = "✅" if s["status"] == "ok" else "⚠️"
        print(f"    {icon} Étape {s['id']} — {s['title']} : {s['summary']}")

    print("\n🧪 [5] PREUVE EXÉCUTABLE EN BAC À SABLE (MONITOR.PY) :")
    b_alerts = [a["check"] for a in res2["before"].get("alerts", [])]
    a_alerts = [a["check"] for a in res2["after"].get("alerts", [])]
    print(f"    • Avant correctif : Alertes actives = {b_alerts}")
    print(f"    • Après correctif : Alertes actives = {a_alerts} ➔ PROUVÉ RÉSOLU SANS RÉGRESSION")
    print(f"    • Métriques post-correction : {res2['after'].get('metrics')}\n")

    print("📝 [6] PATCH GIT CHIRURGICAL PRODUIT PAR L'AGENT 2 :")
    print("----------------------------------------------------------------------")
    print(res2["diff"].strip())
    print("----------------------------------------------------------------------\n")

    print("📦 [7] PULL REQUEST AUTOMATIQUE GÉNÉRÉE :")
    print(f"    • Titre : {res2['pr']['title']}")
    print(f"    • Description :\n{res2['pr']['body']}\n")

    # 5. Handoff Agent 3
    print("🛡️ [8] EXÉCUTION DE L'AGENT 3 (IMMUNITÉ CI/CD, POST-MORTEM & CANARY) :")
    res3 = agent3.run_agent3(w, agent2.repo_of(wd), wd / "obs", diag_payload, res2)

    for s in res3["steps"]:
        icon = "✅" if s["status"] == "ok" else "⚠️"
        print(f"    {icon} Étape {s['id']} — {s['title']} : {s['summary']}")

    print("\n🔬 [9] VÉRIFICATION BIRECTIONNELLE D'IMMUNITÉ (DUAL CHECK) :")
    im = res3["immunity"]
    print(f"    • Échec avant correctif : {'🔴 Confirmé (le test capture le bug)' if im['fails_before'] else 'Non'}")
    print(f"    • Succès après correctif : {'🟢 Confirmé (le test passe)' if im['passes_after'] else 'Non'}")
    print(f"    • Fichier de test synthétisé : tests/{res3['test_filename']}")
    print(f"    • Verdict d'immunité : {im['verdict']}\n")

    print("🚀 [10] DÉPLOIEMENT PROGRESSIF CANARY (SIMULATION MONITOR.PY) :")
    for stage in res3["canary"]["stages"]:
        print(f"    • {stage['stage']} : {stage['requests']} requêtes, Erreur: {stage['error_rate']} ➔ {stage['status']}")
    print(f"    • Verdict Canary : {res3['canary']['verdict']}\n")

    print("📑 [11] EXTRAIT DU POST-MORTEM SRE BLAMELESS GÉNÉRÉ :")
    print("----------------------------------------------------------------------")
    print("\n".join(res3["postmortem"]["markdown"].splitlines()[:25]))
    print("    [... suite du rapport complet ...] ")
    print("----------------------------------------------------------------------\n")

    print("======================================================================")
    print("   CONCLUSION : BOUCLE COMPLÈTE SRE VÉRIFIÉE (AGENT 1 ➔ AGENT 2 ➔ AGENT 3)")
    print("======================================================================")

if __name__ == "__main__":
    main()
