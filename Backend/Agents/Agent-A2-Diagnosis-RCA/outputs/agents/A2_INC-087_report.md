# Rapport d'incident INC-087 — fraud-api
**Sévérité :** SEV2 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** fraud-api : error_rate_5xx à 0.12 (normal 0.003). Hypothèse principale, à confirmer : Conflit de version entre l'environnement d'entraînement et l'image de service (suspecté) (DEP-402, EVT-874, LOG-305). RESOURCE_EXHAUSTION affaibli par EVT-873, MET-871. Prochaine vérification : comparer `pip freeze` de l'image avec les versions loggées dans MLflow.

## Chronologie
- `2026-10-15T12:45:00Z` [deploy] **DEP-402** — Deployment D-402 commit f00d42: requirements.txt pandas==2.0.3 -> pandas==2.2.3
- `2026-10-15T12:50:00Z` [log] **LOG-301** — ERROR worker 2 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-15T12:52:00Z` [metric] **MET-31** — container memory usage 98% of limit
- `2026-10-15T12:54:00Z` [log] **LOG-305** — ERROR ImportError: cannot import name 'is_categorical' from 'pandas.api.types'
- `2026-10-15T12:59:00Z` [log] **EVT-874** — ERROR boot split: 6/6 workers raise ImportError: cannot import name 'is_categorical' from 'pandas.api.types' at startup since 12:47
- `2026-10-15T13:00:00Z` [A1] **INC-087-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.12 (baseline 0.003)

## Hypothèses classées
1. **DEPENDENCY_CONFLICT** (soutien 0.73) — Conflit de version entre l'environnement d'entraînement et l'image de service (suspecté)
   - Preuves : DEP-402, EVT-874, LOG-305
   - Vérifications suivantes : comparer `pip freeze` de l'image avec les versions loggées dans MLflow; rejouer le chargement du modèle avec la version d'entraînement épinglée (hors prod)
2. **CODE_REGRESSION** (soutien 0.15) — Régression de code introduite par le dernier déploiement (suspectée)
   - Preuves : DEP-402
   - Vérifications suivantes : examiner le diff du commit; lancer les tests de contrat sur la version précédente
3. **RESOURCE_EXHAUSTION** (soutien 0.12) — Saturation mémoire du conteneur / GPU (suspectée)
   - Preuves : LOG-301, MET-31
   - Vérifications suivantes : consulter la courbe mémoire du pod sur 1 h; comparer batch size / limites avant-après

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-087 — 4 faits, 2 donnée(s) manquante(s), 1 point(s) de vigilance, cohérence OK
**Preuves ciblées collectées (B02) :** worker_error_split, pod_events, memory_history · verdict TOO_CLOSE (marge 0.02) → CLEAR_LEADER (marge 0.58)
**Graphe causal candidat (B01) :** branche la plus forte DEP-402 → H1 → EVT-874 → INC-087-ALERT (force 0.45) · fichier outputs/agents/A2_INC-087_causal_graph.svg
**Procédures à suivre (RAG) :** RB-DEP-02
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)