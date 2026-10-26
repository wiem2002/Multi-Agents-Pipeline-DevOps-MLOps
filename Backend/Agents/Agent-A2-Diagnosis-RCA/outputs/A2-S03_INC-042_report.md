# Rapport d'incident INC-042 — prediction-api
**Sévérité :** SEV2 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** Le service prediction-api présente une hausse anormale du taux d'erreur 5xx à 0.31, suspectée liée à une incompatibilité entre la version scikit-learn utilisée pour entraîner le modèle et celle déployée (suspecté). Le déploiement récent modifiant scikit-learn vers une version >=1.3 pourrait provoquer une erreur de chargement du modèle (suspecté) (DEP-311, LOG-122, LOG-181, MLF-12). Prochaine vérification : contrôle des versions scikit-learn en entraînement et déploiement en lecture seule.

## Chronologie
- `2026-10-13T11:00:00Z` [mlflow] **MLF-12** — MLflow run 12 model churn-xgb v14 trained with scikit-learn==1.2.2
- `2026-10-15T10:38:00Z` [ci] **CI-084** — RUN-084 docker build: Successfully installed scikit-learn-1.5.2 numpy-2.1.1
- `2026-10-15T10:46:00Z` [deploy] **DEP-311** — Deployment D-311 commit abc123: requirements.txt scikit-learn==1.2.2 -> scikit-learn>=1.3
- `2026-10-15T10:49:00Z` [log] **LOG-122** — ERROR Worker failed to boot: ModuleNotFoundError: No module named 'sklearn.ensemble._gb_losses'
- `2026-10-15T10:50:00Z` [log] **LOG-125** — ERROR request_id=55120 POST /predict status=503 upstream worker unavailable
- `2026-10-15T10:51:00Z` [log] **LOG-181** — WARNING InconsistentVersionWarning: Trying to unpickle estimator from version 1.2.2 when using version 1.5.2
- `2026-10-15T11:00:00Z` [A1] **INC-042-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.31 (baseline 0.002)

## Hypothèses classées
1. **DEPENDENCY_CONFLICT** (soutien 0.64) — La mise à jour de scikit-learn à une version incompatible avec celle utilisée pour entraîner le modèle provoque une erreur de chargement du modèle (suspecté)
   - Preuves : CI-084, DEP-311, LOG-122, LOG-181, MLF-12
   - Vérifications suivantes : vérifier la version scikit-learn utilisée pour entraîner le modèle dans MLflow; contrôler la compatibilité des versions scikit-learn entre entraînement et déploiement
2. **CODE_REGRESSION** (soutien 0.36) — Le déploiement D-311 introduit une incompatibilité dans le code liée à la gestion des dépendances scikit-learn (suspecté)
   - Preuves : DEP-311, LOG-122, LOG-125
   - Vérifications suivantes : examiner les changements dans requirements.txt du commit abc123; analyser les logs d'erreur au démarrage du worker

**Incidents similaires (mémoire) :** CI-087

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques