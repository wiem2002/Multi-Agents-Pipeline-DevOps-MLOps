# Rapport d'incident INC-232 — reco-batch
**Sévérité :** SEV2 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** L'incident INC-232 sur le service reco-batch est très probablement dû à un conflit de dépendances causé par la mise à jour de pandas de la version 2.0.3 à 2.2.3, entraînant une ImportError sur 'is_categorical' (DEP-678, LOG-154, LOG-164). Cette hypothèse est soutenue par la différence des versions de paquets dans l'image en service par rapport à l'environnement d'entraînement (PKG-668) et par l'échec de tous les workers dès l'import au démarrage (EVT-851). Des vérifications complémentaires sur la configuration batch_size et la mémoire restent possibles, mais moins probables.

## Chronologie
- `2026-10-16T08:27:00Z` [deploy] **DEP-798** — Deployment D-230 config change: batch_size 256 -> 1024
- `2026-10-16T08:29:00Z` [deploy] **DEP-678** — Deployment D-344 commit dbb0ce: requirements.txt pandas==2.0.3 -> pandas==2.2.3
- `2026-10-16T08:39:00Z` [metric] **MET-320** — container memory usage 98% of limit
- `2026-10-16T08:40:00Z` [log] **LOG-191** — ERROR worker 4 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-16T08:42:00Z` [log] **LOG-154** — ERROR ImportError: cannot import name 'is_categorical' from 'pandas.api.types'
- `2026-10-16T08:44:00Z` [ci] **PKG-668** — image reco-batch pip freeze: library versions differ from the training environment logged in MLflow (pip resolved a newer major version)
- `2026-10-16T08:44:00Z` [log] **EVT-851** — ERROR boot split: all workers fail at import time (cannot import name / ModuleNotFoundError) before serving
- `2026-10-16T08:45:00Z` [log (fenêtre)] **LOG-164** — ERROR ImportError: cannot import name 'is_categorical' from 'pandas.api.types'
- `2026-10-16T08:45:00Z` [log (fenêtre)] **LOG-215** — ERROR worker 4 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-16T08:45:00Z` [A1] **INC-232-DETECT** — A1 AnomalyEvent: pod_restarts=16 (baseline 0)

## Hypothèses classées
1. **DEPENDENCY_CONFLICT** (soutien 0.59) — Conflit de dépendances suite à la mise à jour de pandas 2.0.3 vers 2.2.3, causant l'ImportError sur 'is_categorical' (suspecté)
   - Preuves : DEP-678, LOG-154, LOG-164, PKG-668, EVT-851
   - Vérifications suivantes : config_diff
2. **CONFIG_ERROR** (soutien 0.25) — Changement de configuration batch_size de 256 à 1024 pouvant causer une surcharge mémoire (suspecté)
   - Preuves : DEP-798, LOG-191, MET-320
   - Vérifications suivantes : config_diff
3. **RESOURCE_EXHAUSTION** (soutien 0.16) — Épuisement mémoire du conteneur provoquant des OOMKilled et redémarrages de pods (suspecté)
   - Preuves : LOG-191, LOG-215, MET-320
   - Vérifications suivantes : —

**Incidents similaires (mémoire) :** INC-031

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-232 — 10 faits, 1 donnée(s) manquante(s), 3 point(s) de vigilance, cohérence OK
**Preuves ciblées collectées (B02) :** image_packages, worker_error_split · verdict TOO_CLOSE (marge 0.08) → CLEAR_LEADER (marge 0.34)
**Graphe causal candidat (B01) :** branche la plus forte PKG-668 → H1 → EVT-851 → INC-232-ALERT (force 0.45) · fichier outputs/agents/A2_INC-232_causal_graph.svg
**Procédures à suivre (RAG) :** RB-DEP-03, RB-DEP-01
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)