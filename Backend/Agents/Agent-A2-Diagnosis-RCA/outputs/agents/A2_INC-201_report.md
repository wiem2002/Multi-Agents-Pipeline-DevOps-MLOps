# Rapport d'incident INC-201 — reco-batch
**Sévérité :** SEV3 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** reco-batch : error_rate_5xx à 0.34 (normal 0.002). Hypothèse principale, à confirmer : Saturation mémoire du conteneur / GPU (suspectée) (DEP-558, LOG-085, LOG-131, MET-907). Incident similaire : INC-019. Prochaine vérification : consulter la courbe mémoire du pod sur 1 h.

## Chronologie
- `2026-10-08T08:02:00Z` [deploy] **DEP-558** — Deployment D-723 config change: model reco-als v17 size 180MB -> 1.4GB loaded per worker
- `2026-10-08T08:11:00Z` [metric] **MET-907** — container memory usage 98% of limit
- `2026-10-08T08:12:00Z` [log] **LOG-085** — ERROR worker 4 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-08T08:15:00Z` [log (fenêtre)] **LOG-131** — ERROR worker 4 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-08T08:15:00Z` [A1] **INC-201-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.34 (baseline 0.002)

## Hypothèses classées
1. **RESOURCE_EXHAUSTION** (soutien 1.0) — Saturation mémoire du conteneur / GPU (suspectée)
   - Preuves : DEP-558, LOG-085, LOG-131, MET-907
   - Vérifications suivantes : consulter la courbe mémoire du pod sur 1 h; comparer batch size / limites avant-après

**Incidents similaires (mémoire) :** INC-019

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-201 — 6 faits, 1 donnée(s) manquante(s), 1 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte DEP-558 → H1 → LOG-085 → INC-201-ALERT (force 0.65) · fichier outputs/agents/A2_INC-201_causal_graph.svg
**Procédures à suivre (RAG) :** RB-INF-04, RB-INF-02
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)