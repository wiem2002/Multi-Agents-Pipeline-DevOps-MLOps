# Rapport d'incident INC-766 — fraud-api
**Sévérité :** SEV2 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** L'incident INC-766 sur fraud-api est très probablement dû à un problème de données avec des valeurs NaN dans la colonne 'country', apparu après l'ingestion d'un nouvel export CRM dans le feature-store (DATA-253, LOG-098, LOG-180, LOG-236). Cette hypothèse est la mieux soutenue par les preuves observées. Deux autres hypothèses, une erreur de configuration du pipeline (CONFIG_ERROR) et une saturation des ressources upstream (RESOURCE_EXHAUSTION), sont moins soutenues. Prochaines vérifications recommandées : comparer le schéma et la qualité des données du nouvel export avec les attentes du modèle.

## Chronologie
- `2026-10-18T19:51:00Z` [data] **DATA-253** — New upstream CRM export ingested into feature-store (32k rows)
- `2026-10-18T20:09:00Z` [log] **LOG-132** — ERROR request_id=48433 POST /predict status=503 upstream worker unavailable
- `2026-10-18T20:10:00Z` [log] **LOG-098** — ERROR ValueError: Input X contains NaN in column 'country'
- `2026-10-18T20:15:00Z` [log (fenêtre)] **LOG-180** — ERROR ValueError: Input X contains NaN in column 'country'
- `2026-10-18T20:15:00Z` [log (fenêtre)] **LOG-236** — ERROR ValueError: Input X contains NaN in column 'country'
- `2026-10-18T20:15:00Z` [log (fenêtre)] **LOG-189** — ERROR request_id=48433 POST /predict status=503 upstream worker unavailable
- `2026-10-18T20:15:00Z` [A1] **INC-766-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.21 (baseline 0.002)

## Hypothèses classées
1. **DATA_ISSUE** (soutien 0.62) — Un problème de données avec des valeurs NaN dans la colonne 'country' suite à l'ingestion du nouvel export CRM est suspecté (suspecté).
   - Preuves : DATA-253, LOG-098, LOG-180, LOG-236
   - Vérifications suivantes : feature_schema_diff
2. **CONFIG_ERROR** (soutien 0.26) — Une erreur de configuration du pipeline ou du modèle causant la présence de NaN ou l'échec du traitement est suspectée (suspecté).
   - Preuves : DATA-253, LOG-098
   - Vérifications suivantes : config_diff
3. **RESOURCE_EXHAUSTION** (soutien 0.12) — Une saturation des ressources upstream provoquant l'indisponibilité des workers et les erreurs 503 est suspectée (suspecté).
   - Preuves : LOG-132, LOG-189
   - Vérifications suivantes : pod_events

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-766 — 6 faits, 2 donnée(s) manquante(s), 0 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte DATA-253 → H1 → LOG-098 → INC-766-ALERT (force 0.25) · fichier outputs/agents/A2_INC-766_causal_graph.svg
**Procédures à suivre (RAG) :** RB-DATA-01, RB-DATA-03
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)