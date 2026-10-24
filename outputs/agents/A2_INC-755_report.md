# Rapport d'incident INC-755 — ranking-api
**Sévérité :** SEV2 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** Le service ranking-api en staging présente des redémarrages de pods liés à des erreurs ValueError indiquant la présence de NaN dans la colonne 'income' après ingestion d'un nouvel export CRM (DATA-875, LOG-116, LOG-131, LOG-254). La mémoire est normale (MET-576), ce qui rend une saturation improbable. Un incident similaire (INC-023) a été résolu par un contrat de données et une imputation (RB-DATA-01). Prochaine vérification recommandée : analyser la qualité des données CRM et la gestion des valeurs manquantes.

## Chronologie
- `2026-10-05T12:43:00Z` [data] **DATA-875** — New upstream CRM export ingested into feature-store (61k rows)
- `2026-10-05T12:52:00Z` [log] **LOG-116** — ERROR ValueError: Input X contains NaN in column 'income'
- `2026-10-05T12:53:00Z` [log] **LOG-122** — ERROR request_id=85090 POST /predict status=503 upstream worker unavailable
- `2026-10-05T12:54:00Z` [metric] **MET-576** — node memory usage 68% (normal range 55-70%)
- `2026-10-05T13:00:00Z` [log (fenêtre)] **LOG-131** — ERROR ValueError: Input X contains NaN in column 'income'
- `2026-10-05T13:00:00Z` [log (fenêtre)] **LOG-254** — ERROR ValueError: Input X contains NaN in column 'income'
- `2026-10-05T13:00:00Z` [log (fenêtre)] **LOG-171** — ERROR request_id=85090 POST /predict status=503 upstream worker unavailable
- `2026-10-05T13:00:00Z` [A1] **INC-755-DETECT** — A1 AnomalyEvent: pod_restarts=29 (baseline 0)

## Hypothèses classées
1. **DATA_ISSUE** (soutien 0.78) — Présence de NaN dans la colonne 'income' après ingestion du nouvel export CRM (suspecté)
   - Preuves : DATA-875, LOG-116, LOG-131, LOG-254
   - Vérifications suivantes : feature_schema_diff; config_diff
2. **INFRA_OUTAGE** (soutien 0.15) — Pas de preuve d'une panne d'infrastructure dans les logs (suspecté)
   - Preuves : LOG-122, LOG-171
   - Vérifications suivantes : pod_events
3. **RESOURCE_EXHAUSTION** (soutien 0.07) — Saturation des ressources improbable car la mémoire est dans la plage normale (suspecté)
   - Preuves : MET-576
   - Vérifications suivantes : —

**Incidents similaires (mémoire) :** INC-023

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-755 — 7 faits, 1 donnée(s) manquante(s), 2 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte DATA-875 → H1 → LOG-116 → INC-755-ALERT (force 0.4) · fichier outputs/agents/A2_INC-755_causal_graph.svg
**Procédures à suivre (RAG) :** RB-DATA-01, RB-DATA-03
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)