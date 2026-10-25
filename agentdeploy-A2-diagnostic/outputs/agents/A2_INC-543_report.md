# Rapport d'incident INC-543 — prediction-api
**Sévérité :** SEV2 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** L'incident INC-543 sur prediction-api est très probablement dû à une saturation mémoire du conteneur provoquée par l'augmentation récente du batch_size de 256 à 1024 (DEP-643). Cette hypothèse est soutenue par les logs d'erreur OOMKilled (LOG-090, LOG-174, LOG-199) et la métrique mémoire élevée du conteneur (MET-765). Une configuration mémoire insuffisante pour ce nouveau batch_size est une hypothèse secondaire à vérifier. Le runbook RB-INF-04 décrit ce type de problème. Prochaines vérifications recommandées : comparer les limites mémoire du conteneur avant et après déploiement, et analyser la consommation mémoire détaillée des workers.

## Chronologie
- `2026-10-06T16:12:00Z` [deploy] **DEP-643** — Deployment D-977 config change: batch_size 256 -> 1024
- `2026-10-06T16:20:00Z` [log] **LOG-090** — ERROR worker 6 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-06T16:24:00Z` [log] **LOG-140** — ERROR request_id=67955 POST /predict status=503 upstream worker unavailable
- `2026-10-06T16:27:00Z` [metric] **MET-765** — container memory usage 96% of limit
- `2026-10-06T16:30:00Z` [log (fenêtre)] **LOG-174** — ERROR worker 6 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-06T16:30:00Z` [log (fenêtre)] **LOG-199** — ERROR worker 6 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-06T16:30:00Z` [A1] **INC-543-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.23 (baseline 0.002)

## Hypothèses classées
1. **RESOURCE_EXHAUSTION** (soutien 0.68) — Batch size augmenté (DEP-643) a provoqué saturation mémoire conteneur (MET-765) et OOMKilled (LOG-090, LOG-174, LOG-199) (suspecté)
   - Preuves : DEP-643, LOG-090, LOG-174, LOG-199, MET-765
   - Vérifications suivantes : config_diff; memory_history
2. **CONFIG_ERROR** (soutien 0.21) — Limites mémoire du conteneur non adaptées au nouveau batch size (DEP-643) causant OOMKilled (LOG-090) (suspecté)
   - Preuves : DEP-643, LOG-090
   - Vérifications suivantes : config_diff
3. **INFRA_OUTAGE** (soutien 0.11) — Problème d'infrastructure non lié au déploiement, causant OOMKilled et erreurs 503 (LOG-090, LOG-140) (suspecté)
   - Preuves : LOG-090, LOG-140
   - Vérifications suivantes : —

**Incidents similaires (mémoire) :** INC-019

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-543 — 8 faits, 1 donnée(s) manquante(s), 1 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte DEP-643 → H1 → LOG-090 → INC-543-ALERT (force 0.37) · fichier outputs/agents/A2_INC-543_causal_graph.svg
**Procédures à suivre (RAG) :** RB-INF-04
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)