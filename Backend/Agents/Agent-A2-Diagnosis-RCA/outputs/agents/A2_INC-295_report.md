# Rapport d'incident INC-295 — ranking-api
**Sévérité :** SEV2 · **Statut :** ⚠️ NEEDS_HUMAN_REVIEW (à confirmer par un humain)

**Résumé.** L'incident INC-295 sur ranking-api présente deux causes racines suspectées proches : un conflit de version scikit-learn entre le modèle entraîné (1.1.3) et l'environnement de production (>=1.3) causant des erreurs ModuleNotFoundError et des échecs au démarrage des workers (preuves CI-793, DEP-423, LOG-116, LOG-144, EVT-390), et un épuisement mémoire du conteneur causant des OOMKilled et indisponibilité des workers (preuves MET-104, LOG-086, EVT-245, MET-726). Un changement de configuration batch_size 128 -> 512 pourrait contribuer à l'épuisement mémoire (preuves DEP-553, LOG-086, MET-104). Les preuves collectées ne permettent pas de départager clairement ces hypothèses. Prochaines vérifications recommandées : analyse détaillée des erreurs par worker, événements Kubernetes des pods, historique mémoire sur 7 jours. Runbook RB-DEP-02 pertinent pour le conflit de dépendance.

## Chronologie
- `2026-10-04T17:32:00Z` [ci] **CI-793** — RUN-629 docker build: Successfully installed scikit-learn-1.4.2 numpy-2.1.1
- `2026-10-04T17:45:00Z` [deploy] **DEP-423** — Deployment D-632 commit 7db73c: requirements.txt scikit-learn==1.1.3 -> scikit-learn>=1.3
- `2026-10-04T17:48:00Z` [deploy] **DEP-553** — Deployment D-877 config change: batch_size 128 -> 512
- `2026-10-04T17:51:00Z` [log] **LOG-116** — ERROR Worker failed to boot: ModuleNotFoundError: No module named 'sklearn.ensemble._hist_gradient_boosting.loss'
- `2026-10-04T17:53:00Z` [log] **LOG-144** — WARNING InconsistentVersionWarning: Trying to unpickle estimator from version 1.1.3 when using version 1.4.2
- `2026-10-04T17:54:00Z` [metric] **MET-104** — container memory usage 96% of limit
- `2026-10-04T17:56:00Z` [log] **LOG-188** — ERROR request_id=88217 POST /predict status=503 upstream worker unavailable
- `2026-10-04T17:57:00Z` [log] **LOG-086** — ERROR worker 1 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-04T17:59:00Z` [log] **EVT-390** — ERROR boot split: all workers fail at import time (cannot import name / ModuleNotFoundError) before serving
- `2026-10-04T17:59:00Z` [log] **EVT-245** — ERROR Pod events ranking-api: worker Killed: container exceeded memory limit (OOMKilled) x4 in 20 min
- `2026-10-04T17:59:00Z` [metric] **MET-726** — jump after the change: memory usage 99% of limit (was 62% the previous week)
- `2026-10-04T18:00:00Z` [A1] **INC-295-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.09 (baseline 0.002)

## Hypothèses classées
1. **DEPENDENCY_CONFLICT** (soutien 0.43) — Conflit de version scikit-learn entre modèle entraîné (1.1.3) et environnement de production (>=1.3) causant ModuleNotFoundError et erreurs de démarrage des workers (suspecté)
   - Preuves : CI-793, DEP-423, LOG-116, LOG-144, LOG-188, EVT-390
   - Vérifications suivantes : worker_error_split; pod_events; memory_history
2. **RESOURCE_EXHAUSTION** (soutien 0.37) — Épuisement mémoire du conteneur causant OOMKilled et indisponibilité des workers (suspecté)
   - Preuves : MET-104, LOG-086, LOG-188, EVT-245, MET-726
   - Vérifications suivantes : worker_error_split; pod_events; memory_history
3. **CONFIG_ERROR** (soutien 0.19) — Changement de configuration batch_size 128 -> 512 pouvant contribuer à l'épuisement mémoire (suspecté)
   - Preuves : DEP-553, MET-104, LOG-086
   - Vérifications suivantes : —

**Incidents similaires (mémoire) :** CI-087

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-295 — 12 faits, 0 donnée(s) manquante(s), 2 point(s) de vigilance, cohérence OK
**Preuves ciblées collectées (B02) :** worker_error_split, pod_events, memory_history · verdict TOO_CLOSE (marge 0.16) → TOO_CLOSE (marge 0.06)
**Graphe causal candidat (B01) :** branche la plus forte H2 → EVT-245 → INC-295-ALERT (force 0.36) · fichier outputs/agents/A2_INC-295_causal_graph.svg
**Procédures à suivre (RAG) :** RB-DEP-02
**Statut agent :** HUMAN_REVIEW · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)