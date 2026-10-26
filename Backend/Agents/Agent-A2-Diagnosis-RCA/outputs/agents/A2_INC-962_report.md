# Rapport d'incident INC-962 — fraud-api
**Sévérité :** SEV2 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** L'incident INC-962 sur fraud-api est probablement dû à une cause DATA_ISSUE : ingestion d'une nouvelle source CRM contenant des valeurs NaN dans la colonne 'device' (DATA-279, LOG-172, LOG-180). Cette anomalie de données a provoqué des erreurs ValueError et des redémarrages de pods. Les erreurs 503 upstream worker unavailable (LOG-087, LOG-200) sont suspectées mais moins soutenues. La saturation des ressources est peu probable car la métrique mémoire est normale (MET-793). Prochaine vérification recommandée : comparer le schéma et la qualité des données entrantes avec celles attendues par le modèle.

## Chronologie
- `2026-10-10T13:54:00Z` [data] **DATA-279** — New upstream CRM export ingested into feature-store (24k rows)
- `2026-10-10T14:11:00Z` [metric] **MET-793** — node memory usage 65% (normal range 55-70%)
- `2026-10-10T14:12:00Z` [log] **LOG-172** — ERROR ValueError: Input X contains NaN in column 'device'
- `2026-10-10T14:13:00Z` [log] **LOG-087** — ERROR request_id=64160 POST /predict status=503 upstream worker unavailable
- `2026-10-10T14:15:00Z` [log (fenêtre)] **LOG-180** — ERROR ValueError: Input X contains NaN in column 'device'
- `2026-10-10T14:15:00Z` [log (fenêtre)] **LOG-200** — ERROR request_id=64160 POST /predict status=503 upstream worker unavailable
- `2026-10-10T14:15:00Z` [A1] **INC-962-DETECT** — A1 AnomalyEvent: pod_restarts=21 (baseline 0)

## Hypothèses classées
1. **DATA_ISSUE** (soutien 0.73) — NaN dans la colonne 'device' après ingestion d'une nouvelle source CRM (suspecté)
   - Preuves : DATA-279, LOG-172, LOG-180
   - Vérifications suivantes : feature_schema_diff
2. **INFRA_OUTAGE** (soutien 0.18) — Erreur 503 upstream worker unavailable possible cause d'instabilité (suspecté)
   - Preuves : LOG-087, LOG-200
   - Vérifications suivantes : pod_events
3. **RESOURCE_EXHAUSTION** (soutien 0.09) — Saturation des ressources improbable car métriques mémoire normales (suspecté)
   - Preuves : MET-793
   - Vérifications suivantes : —

**Incidents similaires (mémoire) :** INC-023

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-962 — 6 faits, 1 donnée(s) manquante(s), 1 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte DATA-279 → H1 → LOG-172 → INC-962-ALERT (force 0.33) · fichier outputs/agents/A2_INC-962_causal_graph.svg
**Procédures à suivre (RAG) :** RB-DATA-01
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)