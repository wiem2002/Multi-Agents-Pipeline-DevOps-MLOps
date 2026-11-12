# Rapport d'incident INC-661 — ranking-api
**Sévérité :** SEV3 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** L'incident INC-661 sur ranking-api est très probablement causé par une nouvelle source CRM ingérée contenant des valeurs NaN dans la colonne 'device', ce qui a provoqué l'erreur ValueError et un taux élevé de 5xx (preuves DATA-243, LOG-179, LOG-193, SCH-442). La métrique mémoire normale affaiblit l'hypothèse de saturation des ressources. Une comparaison du schéma des features a apporté un soutien fort à la présence de NaN nouveaux. Prochaine vérification recommandée : analyser les événements Kubernetes des pods pour exclure une saturation mémoire ou CPU.

## Chronologie
- `2026-10-14T14:37:00Z` [data] **DATA-243** — New upstream CRM export ingested into feature-store (52k rows)
- `2026-10-14T15:07:00Z` [metric] **MET-876** — node memory usage 63% (normal range 55-70%)
- `2026-10-14T15:09:00Z` [log] **LOG-240** — ERROR request_id=83842 POST /predict status=503 upstream worker unavailable
- `2026-10-14T15:11:00Z` [log] **LOG-179** — ERROR ValueError: Input X contains NaN in column 'device'
- `2026-10-14T15:14:00Z` [data] **SCH-442** — served feature view differs from training schema: column removed or NaN in a feature since the last ingestion
- `2026-10-14T15:15:00Z` [log (fenêtre)] **LOG-193** — ERROR ValueError: Input X contains NaN in column 'device'
- `2026-10-14T15:15:00Z` [log (fenêtre)] **LOG-243** — ERROR request_id=83842 POST /predict status=503 upstream worker unavailable
- `2026-10-14T15:15:00Z` [A1] **INC-661-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.27 (baseline 0.002)

## Hypothèses classées
1. **DATA_ISSUE** (soutien 0.54) — Nouvelle source CRM ingérée contenant des valeurs NaN dans la colonne 'device', causant l'erreur ValueError et les 5xx (suspecté)
   - Preuves : DATA-243, LOG-179, LOG-193, SCH-442
   - Vérifications suivantes : pod_events
2. **RESOURCE_EXHAUSTION** (soutien 0.23) — Saturation mémoire ou CPU provoquant indisponibilité des workers et erreurs 503 (suspecté)
   - Preuves : LOG-240, LOG-243, MET-876
   - Vérifications suivantes : pod_events
3. **CONFIG_ERROR** (soutien 0.23) — Désalignement du schéma de features entre le modèle servi et les données d'entrée causant erreurs (suspecté)
   - Preuves : DATA-243, LOG-179, LOG-193
   - Vérifications suivantes : —

**Incidents similaires (mémoire) :** INC-023

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-661 — 6 faits, 1 donnée(s) manquante(s), 1 point(s) de vigilance, cohérence OK
**Preuves ciblées collectées (B02) :** feature_schema_diff · verdict TOO_CLOSE (marge 0.19) → CLEAR_LEADER (marge 0.31)
**Graphe causal candidat (B01) :** branche la plus forte SCH-442 → H1 → LOG-179 → INC-661-ALERT (force 0.47) · fichier outputs/agents/A2_INC-661_causal_graph.svg
**Procédures à suivre (RAG) :** RB-DATA-01
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)