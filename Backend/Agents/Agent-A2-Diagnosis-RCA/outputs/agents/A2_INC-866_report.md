# Rapport d'incident INC-866 — fraud-api
**Sévérité :** SEV3 · **Statut :** ⚠️ NEEDS_HUMAN_REVIEW (à confirmer par un humain)

**Résumé.** L'incident fraud-api en staging montre une hausse d'erreurs 5xx liée à deux causes principales proches : un épuisement mémoire probable suite à l'augmentation du batch_size (preuves DEP-769, LOG-112, MET-960, EVT-513, MET-231) et un conflit de dépendance scikit-learn entre la version entraînée 1.1.3 et la version runtime >=1.3 (preuves DEP-278, LOG-098, LOG-182, EVT-338). Les vérifications sur la répartition des erreurs par worker, les événements Kubernetes et l'historique mémoire confirment ces deux pistes sans départager clairement. La cause de configuration est peu probable. Prochaines vérifications recommandées : analyse fine des logs de démarrage des workers et comparaison des versions de scikit-learn dans l'image et MLflow.

## Chronologie
- `2026-10-01T18:28:00Z` [deploy] **DEP-769** — Deployment D-792 config change: batch_size 128 -> 512
- `2026-10-01T18:34:00Z` [log] **LOG-112** — ERROR worker 4 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-01T18:34:00Z` [deploy] **DEP-278** — Deployment D-967 commit 763dc3: requirements.txt scikit-learn==1.1.3 -> scikit-learn>=1.3
- `2026-10-01T18:39:00Z` [log] **LOG-098** — ERROR Worker failed to boot: ModuleNotFoundError: No module named 'sklearn.tree._classes'
- `2026-10-01T18:41:00Z` [log] **LOG-182** — WARNING InconsistentVersionWarning: Trying to unpickle estimator from version 1.1.3 when using version 1.5.2
- `2026-10-01T18:42:00Z` [metric] **MET-960** — container memory usage 97% of limit
- `2026-10-01T18:44:00Z` [log] **EVT-513** — ERROR Pod events fraud-api: worker Killed: container exceeded memory limit (OOMKilled) x5 in 20 min
- `2026-10-01T18:44:00Z` [metric] **MET-231** — jump after the change: memory usage 96% of limit (was 60% the previous week)
- `2026-10-01T18:44:00Z` [log] **EVT-338** — ERROR boot split: all workers fail at import time (cannot import name / ModuleNotFoundError) before serving
- `2026-10-01T18:45:00Z` [A1] **INC-866-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.22 (baseline 0.002)

## Hypothèses classées
1. **RESOURCE_EXHAUSTION** (soutien 0.55) — Épuisement mémoire probable lié à l'augmentation du batch_size (suspecté)
   - Preuves : DEP-769, LOG-112, MET-960, EVT-513, MET-231
   - Vérifications suivantes : worker_error_split; pod_events; memory_history
2. **DEPENDENCY_CONFLICT** (soutien 0.45) — Conflit de dépendance scikit-learn entre version entraînée 1.1.3 et version runtime >=1.3 (suspecté)
   - Preuves : DEP-278, LOG-098, LOG-182, EVT-338
   - Vérifications suivantes : worker_error_split; image_packages

**Incidents similaires (mémoire) :** CI-087

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-866 — 13 faits, 0 donnée(s) manquante(s), 4 point(s) de vigilance, cohérence OK
**Preuves ciblées collectées (B02) :** worker_error_split, pod_events, memory_history · verdict TOO_CLOSE (marge 0.02) → TOO_CLOSE (marge 0.1)
**Procédures à suivre (RAG) :** RB-DEP-02
**Statut agent :** HUMAN_REVIEW · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)