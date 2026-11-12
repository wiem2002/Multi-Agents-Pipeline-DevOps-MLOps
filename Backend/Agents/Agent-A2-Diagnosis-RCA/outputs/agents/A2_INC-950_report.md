# Rapport d'incident INC-950 — ranking-api
**Sévérité :** SEV3 · **Statut :** ⚠️ NEEDS_HUMAN_REVIEW (à confirmer par un humain)

**Résumé.** ranking-api : error_rate_5xx à 0.2. Deux causes plausibles au soutien proche (RESOURCE_EXHAUSTION 0.58 contre DEPENDENCY_CONFLICT 0.36) : revue humaine nécessaire. Pour départager : consulter la courbe mémoire du pod sur 1 h ; comparer `pip freeze` de l'image avec les versions loggées dans MLflow.

## Chronologie
- `2026-10-19T09:45:00Z` [deploy] **DEP-660** — Deployment D-591 commit 5b472a: requirements.txt pandas==2.0.3 -> pandas==2.2.3
- `2026-10-19T09:48:00Z` [deploy] **DEP-257** — Deployment D-218 config change: model ranking-lambdamart v19 size 180MB -> 1.4GB loaded per worker
- `2026-10-19T09:54:00Z` [metric] **MET-298** — container memory usage 99% of limit
- `2026-10-19T09:54:00Z` [log] **LOG-168** — ERROR ImportError: cannot import name 'is_categorical' from 'pandas.api.types'
- `2026-10-19T09:56:00Z` [log] **LOG-118** — ERROR worker 1 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-19T09:59:00Z` [log] **EVT-849** — ERROR Pod events ranking-api: worker Killed: container exceeded memory limit (OOMKilled) x4 in 20 min
- `2026-10-19T09:59:00Z` [metric] **MET-855** — jump after the change: memory usage 98% of limit (was 58% the previous week)
- `2026-10-19T09:59:00Z` [log] **EVT-805** — ERROR boot split: all workers fail at import time (cannot import name / ModuleNotFoundError) before serving
- `2026-10-19T10:00:00Z` [log (fenêtre)] **LOG-156** — ERROR worker 1 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-19T10:00:00Z` [log (fenêtre)] **LOG-187** — ERROR ImportError: cannot import name 'is_categorical' from 'pandas.api.types'
- `2026-10-19T10:00:00Z` [A1] **INC-950-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.2 (baseline 0.002)

## Hypothèses classées
1. **RESOURCE_EXHAUSTION** (soutien 0.58) — Saturation mémoire du conteneur / GPU (suspectée)
   - Preuves : DEP-257, EVT-849, LOG-118, LOG-156, MET-298, MET-855
   - Vérifications suivantes : consulter la courbe mémoire du pod sur 1 h; comparer batch size / limites avant-après
2. **DEPENDENCY_CONFLICT** (soutien 0.36) — Conflit de version entre l'environnement d'entraînement et l'image de service (suspecté)
   - Preuves : DEP-660, EVT-805, LOG-168, LOG-187
   - Vérifications suivantes : comparer `pip freeze` de l'image avec les versions loggées dans MLflow; rejouer le chargement du modèle avec la version d'entraînement épinglée (hors prod)
3. **CODE_REGRESSION** (soutien 0.06) — Régression de code introduite par le dernier déploiement (suspectée)
   - Preuves : DEP-660
   - Vérifications suivantes : examiner le diff du commit; lancer les tests de contrat sur la version précédente

**Incidents similaires (mémoire) :** INC-019

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-950 — 10 faits, 1 donnée(s) manquante(s), 2 point(s) de vigilance, cohérence OK
**Preuves ciblées collectées (B02) :** worker_error_split, pod_events, memory_history · verdict TOO_CLOSE (marge 0.19) → TOO_CLOSE (marge 0.22)
**Graphe causal candidat (B01) :** branche la plus forte DEP-257 → H1 → EVT-849 → INC-950-ALERT (force 0.39) · fichier outputs/agents/A2_INC-950_causal_graph.svg
**Procédures à suivre (RAG) :** RB-INF-04, RB-INF-02
**Statut agent :** HUMAN_REVIEW · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)