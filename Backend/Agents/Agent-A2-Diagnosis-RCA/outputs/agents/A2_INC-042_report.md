# Rapport d'incident INC-042 — prediction-api
**Sévérité :** SEV2 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** prediction-api : error_rate_5xx à 0.31 (normal 0.002). Hypothèse principale, à confirmer : Conflit de version entre l'environnement d'entraînement et l'image de service (suspecté) (CI-084, DEP-311, LOG-122, LOG-124). Incident similaire : CI-087. Prochaine vérification : comparer `pip freeze` de l'image avec les versions loggées dans MLflow.

## Chronologie
- `2026-10-13T11:00:00Z` [mlflow] **MLF-12** — MLflow run 12 model churn-xgb v14 trained with scikit-learn==1.2.2
- `2026-10-15T10:38:00Z` [ci] **CI-084** — RUN-084 docker build: Successfully installed scikit-learn-1.5.2 numpy-2.1.1
- `2026-10-15T10:46:00Z` [deploy] **DEP-311** — Deployment D-311 commit abc123: requirements.txt scikit-learn==1.2.2 -> scikit-learn>=1.3
- `2026-10-15T10:49:00Z` [log] **LOG-122** — ERROR Worker failed to boot: ModuleNotFoundError: No module named 'sklearn.ensemble._gb_losses'
- `2026-10-15T10:51:00Z` [log] **LOG-181** — WARNING InconsistentVersionWarning: Trying to unpickle estimator from version 1.2.2 when using version 1.5.2
- `2026-10-15T11:00:00Z` [log (fenêtre)] **LOG-124** — ERROR Worker failed to boot: ModuleNotFoundError: No module named 'sklearn.ensemble._gb_losses'
- `2026-10-15T11:00:00Z` [A1] **INC-042-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.31 (baseline 0.002)

## Hypothèses classées
1. **DEPENDENCY_CONFLICT** (soutien 0.89) — Conflit de version entre l'environnement d'entraînement et l'image de service (suspecté)
   - Preuves : CI-084, DEP-311, LOG-122, LOG-124, LOG-181, MLF-12
   - Vérifications suivantes : comparer `pip freeze` de l'image avec les versions loggées dans MLflow; rejouer le chargement du modèle avec la version d'entraînement épinglée (hors prod)
2. **CODE_REGRESSION** (soutien 0.11) — Régression de code introduite par le dernier déploiement (suspectée)
   - Preuves : DEP-311
   - Vérifications suivantes : examiner le diff du commit; lancer les tests de contrat sur la version précédente

**Incidents similaires (mémoire) :** CI-087

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-042 — 9 faits, 0 donnée(s) manquante(s), 2 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte DEP-311 → H1 → LOG-181 → INC-042-ALERT (force 0.56) · fichier outputs/agents/A2_INC-042_causal_graph.svg
**Procédures à suivre (RAG) :** RB-DEP-02
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)