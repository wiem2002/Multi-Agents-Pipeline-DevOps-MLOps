# Rapport d'incident INC-853 — reco-batch
**Sévérité :** SEV3 · **Statut :** ⚠️ NEEDS_HUMAN_REVIEW (à confirmer par un humain)

**Résumé.** L'incident INC-853 sur reco-batch présente un taux d'erreur 5xx élevé lié à deux causes proches : une augmentation mémoire du modèle reco-als v17 (180MB à 1.4GB) provoquant dépassement mémoire et OOMKilled, et un conflit de version scikit-learn entre modèle entraîné (1.1.3) et image déployée (1.4.2) causant ModuleNotFoundError au démarrage des workers. Les preuves soutiennent légèrement plus la cause RESOURCE_EXHAUSTION (DEP-118, EVT-159, LOG-082, MET-604) mais DEPENDENCY_CONFLICT reste plausible (CI-584, DEP-842, EVT-958). Prochaines vérifications recommandées : analyse détaillée des erreurs par worker, événements Kubernetes des pods, historique mémoire.

## Chronologie
- `2026-10-18T18:28:00Z` [ci] **CI-584** — RUN-440 docker build: Successfully installed scikit-learn-1.4.2 numpy-2.1.1
- `2026-10-18T18:42:00Z` [deploy] **DEP-118** — Deployment D-838 config change: model reco-als v17 size 180MB -> 1.4GB loaded per worker
- `2026-10-18T18:44:00Z` [deploy] **DEP-842** — Deployment D-443 commit 525b9e: requirements.txt scikit-learn==1.1.3 -> scikit-learn>=1.3
- `2026-10-18T18:52:00Z` [log] **LOG-143** — ERROR Worker failed to boot: ModuleNotFoundError: No module named 'sklearn.ensemble._hist_gradient_boosting.loss'
- `2026-10-18T18:53:00Z` [log] **LOG-146** — WARNING InconsistentVersionWarning: Trying to unpickle estimator from version 1.1.3 when using version 1.4.2
- `2026-10-18T18:54:00Z` [metric] **MET-474** — container memory usage 98% of limit
- `2026-10-18T18:55:00Z` [log] **LOG-125** — ERROR request_id=69011 POST /predict status=503 upstream worker unavailable
- `2026-10-18T18:57:00Z` [log] **LOG-082** — ERROR worker 3 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-18T18:59:00Z` [log] **EVT-159** — ERROR Pod events reco-batch: worker Killed: container exceeded memory limit (OOMKilled) x8 in 20 min
- `2026-10-18T18:59:00Z` [metric] **MET-604** — jump after the change: memory usage 96% of limit (was 64% the previous week)
- `2026-10-18T18:59:00Z` [log] **EVT-958** — ERROR boot split: all workers fail at import time (cannot import name / ModuleNotFoundError) before serving
- `2026-10-18T19:00:00Z` [log (fenêtre)] **LOG-086** — ERROR worker 3 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-18T19:00:00Z` [log (fenêtre)] **LOG-101** — ERROR worker 3 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-18T19:00:00Z` [log (fenêtre)] **LOG-139** — ERROR request_id=69011 POST /predict status=503 upstream worker unavailable
- `2026-10-18T19:00:00Z` [A1] **INC-853-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.24 (baseline 0.002)

## Hypothèses classées
1. **RESOURCE_EXHAUSTION** (soutien 0.56) — Augmentation mémoire du modèle reco-als v17 (180MB -> 1.4GB) provoque dépassement mémoire conteneur et OOMKilled, entraînant indisponibilité des workers et erreurs 503 (suspecté)
   - Preuves : DEP-118, MET-474, LOG-082, LOG-086, LOG-101, LOG-125, LOG-139, EVT-159, MET-604
   - Vérifications suivantes : worker_error_split; pod_events; memory_history
2. **DEPENDENCY_CONFLICT** (soutien 0.44) — Conflit de version scikit-learn entre modèle entraîné (1.1.3) et image déployée (1.4.2) causant ModuleNotFoundError et échec de démarrage des workers (suspecté)
   - Preuves : CI-584, DEP-842, LOG-125, LOG-139, LOG-143, LOG-146, EVT-958
   - Vérifications suivantes : worker_error_split; pod_events; memory_history

**Incidents similaires (mémoire) :** CI-087

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-853 — 12 faits, 0 donnée(s) manquante(s), 2 point(s) de vigilance, cohérence OK
**Preuves ciblées collectées (B02) :** worker_error_split, pod_events, memory_history · verdict TOO_CLOSE (marge 0.08) → TOO_CLOSE (marge 0.12)
**Procédures à suivre (RAG) :** RB-DEP-02, RB-DEP-01
**Statut agent :** HUMAN_REVIEW · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)