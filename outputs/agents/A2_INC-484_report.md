# Rapport d'incident INC-484 — prediction-api
**Sévérité :** SEV2 · **Statut :** ⚠️ NEEDS_HUMAN_REVIEW (à confirmer par un humain)

**Résumé.** L'incident INC-484 sur prediction-api présente deux hypothèses proches : saturation mémoire due à l'augmentation de la taille du modèle (DEP-961, EVT-118, MET-879) et conflit de dépendance lié à la montée de version pydantic provoquant ImportError (DEP-893, EVT-943). Les preuves soutiennent les deux causes sans départage clair. Prochaines vérifications recommandées : analyse des erreurs par worker, événements Kubernetes des pods, et historique mémoire.

## Chronologie
- `2026-10-15T17:03:00Z` [deploy] **DEP-961** — Deployment D-470 config change: model churn-xgb v16 size 180MB -> 1.4GB loaded per worker
- `2026-10-15T17:03:00Z` [deploy] **DEP-893** — Deployment D-296 commit 439149: requirements.txt pydantic==1.10.13 -> pydantic>=2.0
- `2026-10-15T17:05:00Z` [log] **LOG-095** — ERROR Worker failed to boot: ImportError: cannot import name 'BaseSettings' from 'pydantic'
- `2026-10-15T17:08:00Z` [log] **LOG-129** — ERROR worker 1 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-15T17:11:00Z` [metric] **MET-947** — container memory usage 98% of limit
- `2026-10-15T17:14:00Z` [log] **EVT-118** — ERROR Pod events prediction-api: worker Killed: container exceeded memory limit (OOMKilled) x7 in 20 min
- `2026-10-15T17:14:00Z` [metric] **MET-879** — jump after the change: memory usage 96% of limit (was 64% the previous week)
- `2026-10-15T17:14:00Z` [log] **EVT-943** — ERROR boot split: all workers fail at import time (cannot import name / ModuleNotFoundError) before serving
- `2026-10-15T17:15:00Z` [log (fenêtre)] **LOG-198** — ERROR worker 1 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-15T17:15:00Z` [log (fenêtre)] **LOG-210** — ERROR Worker failed to boot: ImportError: cannot import name 'BaseSettings' from 'pydantic'
- `2026-10-15T17:15:00Z` [A1] **INC-484-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.06 (baseline 0.002)

## Hypothèses classées
1. **RESOURCE_EXHAUSTION** (soutien 0.62) — Augmentation de la taille du modèle (180MB -> 1.4GB) causant saturation mémoire et OOMKilled (suspecté)
   - Preuves : DEP-961, LOG-129, LOG-198, MET-947, EVT-118, MET-879
   - Vérifications suivantes : worker_error_split; pod_events; memory_history
2. **DEPENDENCY_CONFLICT** (soutien 0.38) — Montée de version pydantic 1.10.13 -> >=2.0 provoquant ImportError sur BaseSettings (suspecté)
   - Preuves : DEP-893, LOG-095, LOG-210, EVT-943
   - Vérifications suivantes : worker_error_split

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-484 — 10 faits, 1 donnée(s) manquante(s), 3 point(s) de vigilance, cohérence OK
**Preuves ciblées collectées (B02) :** worker_error_split, pod_events, memory_history · verdict TOO_CLOSE (marge 0.19) → TOO_CLOSE (marge 0.24)
**Graphe causal candidat (B01) :** branche la plus forte DEP-961 → H1 → EVT-118 → INC-484-ALERT (force 0.42) · fichier outputs/agents/A2_INC-484_causal_graph.svg
**Procédures à suivre (RAG) :** RB-DEP-03, RB-CFG-01, RB-BUDGET-01
**Statut agent :** HUMAN_REVIEW · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)