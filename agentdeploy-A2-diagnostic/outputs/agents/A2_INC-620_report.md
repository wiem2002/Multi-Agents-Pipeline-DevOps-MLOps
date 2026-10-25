# Rapport d'incident INC-620 — fraud-api
**Sévérité :** SEV3 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** L'incident INC-620 sur fraud-api est probablement causé par des valeurs NaN dans la nouvelle source CRM ingérée (DATA-585), provoquant des erreurs ValueError en entrée du modèle (LOG-094, LOG-182, LOG-191). Les erreurs 503 upstream sont présentes mais moins soutenues et la mémoire est normale (MET-160). Un incident similaire (INC-023) a été résolu par un contrat de données et une imputation (RB-DATA-01). Prochaines vérifications recommandées : comparer le schéma et les valeurs de la nouvelle source CRM avec les attentes du modèle, vérifier la gestion des NaN dans le pipeline de données.

## Chronologie
- `2026-10-09T19:42:00Z` [data] **DATA-585** — New upstream CRM export ingested into feature-store (65k rows)
- `2026-10-09T20:09:00Z` [log] **LOG-142** — ERROR request_id=65922 POST /predict status=503 upstream worker unavailable
- `2026-10-09T20:11:00Z` [log] **LOG-094** — ERROR ValueError: Input X contains NaN in column 'income'
- `2026-10-09T20:15:00Z` [log (fenêtre)] **LOG-182** — ERROR ValueError: Input X contains NaN in column 'income'
- `2026-10-09T20:15:00Z` [log (fenêtre)] **LOG-191** — ERROR ValueError: Input X contains NaN in column 'income'
- `2026-10-09T20:15:00Z` [log (fenêtre)] **LOG-237** — ERROR request_id=65922 POST /predict status=503 upstream worker unavailable
- `2026-10-09T20:15:00Z` [A1] **INC-620-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.06 (baseline 0.002)

## Hypothèses classées
1. **DATA_ISSUE** (soutien 0.73) — Valeurs NaN dans la nouvelle source CRM ingérée causant des erreurs en entrée du modèle (suspecté)
   - Preuves : DATA-585, LOG-094, LOG-182, LOG-191
   - Vérifications suivantes : feature_schema_diff; config_diff
2. **CONFIG_ERROR** (soutien 0.2) — Mauvaise gestion des valeurs NaN dans le code ou la configuration du service fraud-api (suspecté)
   - Preuves : LOG-094, LOG-182, LOG-191
   - Vérifications suivantes : code_diff; config_diff
3. **RESOURCE_EXHAUSTION** (soutien 0.07) — Indisponibilité des workers upstream causant des erreurs 503 (suspecté)
   - Preuves : LOG-142, LOG-237
   - Vérifications suivantes : pod_events

**Incidents similaires (mémoire) :** INC-023

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-620 — 7 faits, 1 donnée(s) manquante(s), 2 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte DATA-585 → H1 → LOG-094 → INC-620-ALERT (force 0.22) · fichier outputs/agents/A2_INC-620_causal_graph.svg
**Procédures à suivre (RAG) :** RB-DATA-01, RB-DATA-03, RB-FRESH-01
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)