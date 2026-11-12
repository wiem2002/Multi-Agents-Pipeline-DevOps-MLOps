# Rapport d'incident INC-205 — ranking-api
**Sévérité :** SEV2 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** ranking-api : error_rate_5xx à 0.16 (normal 0.002). Hypothèse principale, à confirmer : Saturation mémoire du conteneur / GPU (suspectée) (DEP-426, LOG-145, LOG-157, LOG-201). Incident similaire : INC-019. Prochaine vérification : consulter la courbe mémoire du pod sur 1 h.

## Chronologie
- `2026-10-07T07:57:00Z` [deploy] **DEP-426** — Deployment D-137 config change: model ranking-lambdamart v16 size 180MB -> 1.4GB loaded per worker
- `2026-10-07T08:10:00Z` [log] **LOG-145** — ERROR worker 1 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-07T08:12:00Z` [metric] **MET-150** — container memory usage 99% of limit
- `2026-10-07T08:15:00Z` [log (fenêtre)] **LOG-157** — ERROR worker 1 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-07T08:15:00Z` [log (fenêtre)] **LOG-201** — ERROR worker 1 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-07T08:15:00Z` [A1] **INC-205-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.16 (baseline 0.002)

## Hypothèses classées
1. **RESOURCE_EXHAUSTION** (soutien 1.0) — Saturation mémoire du conteneur / GPU (suspectée)
   - Preuves : DEP-426, LOG-145, LOG-157, LOG-201, MET-150
   - Vérifications suivantes : consulter la courbe mémoire du pod sur 1 h; comparer batch size / limites avant-après

**Incidents similaires (mémoire) :** INC-019

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-205 — 8 faits, 1 donnée(s) manquante(s), 2 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte DEP-426 → H1 → LOG-145 → INC-205-ALERT (force 0.55) · fichier outputs/agents/A2_INC-205_causal_graph.svg
**Procédures à suivre (RAG) :** RB-INF-04, RB-INF-02
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)