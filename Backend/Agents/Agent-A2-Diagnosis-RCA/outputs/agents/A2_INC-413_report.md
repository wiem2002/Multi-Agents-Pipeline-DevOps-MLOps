# Rapport d'incident INC-413 — fraud-api
**Sévérité :** SEV2 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** L'incident INC-413 sur fraud-api est probablement dû à une saturation mémoire du container, avec une utilisation à 96% de la limite et plusieurs erreurs OOMKilled (LOG-143, LOG-189, LOG-208) observées avant l'alerte. Un changement de configuration batch_size (DEP-586) est suspecté d'avoir contribué à cette charge accrue, mais son impact reste à vérifier. Prochaines vérifications recommandées : analyser l'historique mémoire du container et comparer la charge avant/après déploiement.

## Chronologie
- `2026-10-06T16:43:00Z` [deploy] **DEP-586** — Deployment D-911 config change: batch_size 256 -> 1024
- `2026-10-06T16:53:00Z` [metric] **MET-168** — container memory usage 96% of limit
- `2026-10-06T16:55:00Z` [log] **LOG-143** — ERROR worker 2 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-06T16:57:00Z` [log] **LOG-084** — ERROR request_id=50523 POST /predict status=503 upstream worker unavailable
- `2026-10-06T17:00:00Z` [log (fenêtre)] **LOG-189** — ERROR worker 2 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-06T17:00:00Z` [log (fenêtre)] **LOG-208** — ERROR worker 2 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-06T17:00:00Z` [log (fenêtre)] **LOG-169** — ERROR request_id=50523 POST /predict status=503 upstream worker unavailable
- `2026-10-06T17:00:00Z` [A1] **INC-413-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.2 (baseline 0.002)

## Hypothèses classées
1. **RESOURCE_EXHAUSTION** (soutien 0.66) — La mémoire container proche de la limite (96%) et les erreurs OOMKilled (LOG-143, LOG-189, LOG-208) suggèrent une saturation mémoire causant les erreurs 503 (suspecté).
   - Preuves : MET-168, LOG-143, LOG-189, LOG-208
   - Vérifications suivantes : memory_history
2. **CONFIG_ERROR** (soutien 0.34) — Le changement de configuration batch_size de 256 à 1024 (DEP-586) pourrait avoir augmenté la charge mémoire ou CPU, provoquant les erreurs 503 (suspecté).
   - Preuves : DEP-586, LOG-084, LOG-169
   - Vérifications suivantes : config_diff

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-413 — 8 faits, 1 donnée(s) manquante(s), 2 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte H1 → LOG-143 → INC-413-ALERT (force 0.56) · fichier outputs/agents/A2_INC-413_causal_graph.svg
**Procédures à suivre (RAG) :** RB-DEP-02, RB-INF-09, RB-BUDGET-01
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)