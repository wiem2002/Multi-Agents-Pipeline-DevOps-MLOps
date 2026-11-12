# Rapport d'incident INC-206 — fraud-api
**Sévérité :** SEV3 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** fraud-api : error_rate_5xx à 0.21 (normal 0.002). Hypothèse principale, à confirmer : Données d'entrée non conformes au contrat (suspecté) (DATA-691, LOG-096, LOG-140). Incident similaire : INC-023. Prochaine vérification : valider le schéma du dernier lot.

## Chronologie
- `2026-10-19T18:24:00Z` [data] **DATA-691** — New upstream CRM export ingested into feature-store (41k rows)
- `2026-10-19T18:56:00Z` [log] **LOG-096** — ERROR ValueError: Input X contains NaN in column 'income'
- `2026-10-19T19:00:00Z` [log (fenêtre)] **LOG-140** — ERROR ValueError: Input X contains NaN in column 'income'
- `2026-10-19T19:00:00Z` [A1] **INC-206-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.21 (baseline 0.002)

## Hypothèses classées
1. **DATA_ISSUE** (soutien 1.0) — Données d'entrée non conformes au contrat (suspecté)
   - Preuves : DATA-691, LOG-096, LOG-140
   - Vérifications suivantes : valider le schéma du dernier lot; comparer les distributions de features avec l'agent A6 (drift)

**Incidents similaires (mémoire) :** INC-023

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-206 — 5 faits, 2 donnée(s) manquante(s), 0 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte DATA-691 → H1 → LOG-096 → INC-206-ALERT (force 0.27) · fichier outputs/agents/A2_INC-206_causal_graph.svg
**Procédures à suivre (RAG) :** RB-DATA-01, RB-DATA-03
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)