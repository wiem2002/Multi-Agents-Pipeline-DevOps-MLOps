# Rapport d'incident INC-101 — prediction-api
**Sévérité :** SEV3 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** prediction-api : error_rate_5xx à 0.23 (normal 0.002). Hypothèse principale, à confirmer : Données d'entrée non conformes au contrat (suspecté) (DATA-728, LOG-104, LOG-123, LOG-206). Incident similaire : INC-050. Prochaine vérification : valider le schéma du dernier lot.

## Chronologie
- `2026-10-15T16:15:00Z` [data] **DATA-728** — feature-store schema v30 published: column 'tenure_days' removed from churn-xgb feature view
- `2026-10-15T16:40:00Z` [log] **LOG-104** — ERROR ValueError: X has 57 features, but model is expecting 58 features
- `2026-10-15T16:45:00Z` [log (fenêtre)] **LOG-123** — ERROR ValueError: X has 57 features, but model is expecting 58 features
- `2026-10-15T16:45:00Z` [log (fenêtre)] **LOG-206** — ERROR ValueError: X has 57 features, but model is expecting 58 features
- `2026-10-15T16:45:00Z` [A1] **INC-101-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.23 (baseline 0.002)

## Hypothèses classées
1. **DATA_ISSUE** (soutien 1.0) — Données d'entrée non conformes au contrat (suspecté)
   - Preuves : DATA-728, LOG-104, LOG-123, LOG-206
   - Vérifications suivantes : valider le schéma du dernier lot; comparer les distributions de features avec l'agent A6 (drift)

**Incidents similaires (mémoire) :** INC-050

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-101 — 6 faits, 2 donnée(s) manquante(s), 1 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte DATA-728 → H1 → LOG-104 → INC-101-ALERT (force 0.33) · fichier outputs/agents/A2_INC-101_causal_graph.svg
**Procédures à suivre (RAG) :** RB-DATA-03
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)