---
id: RB-DEP-02
type: runbook
title: Modèle illisible après reconstruction d'image (version de scikit-learn différente de l'entraînement)
categories: [DEPENDENCY]
services: [prediction-api, fraud-api, reco-batch]
---
## Symptômes
Les workers ne démarrent plus : `ModuleNotFoundError: No module named 'sklearn.ensemble._gb_losses'`
(module privé renommé), `InconsistentVersionWarning: Trying to unpickle estimator from version X when using
version Y`, puis des 503 « upstream worker unavailable ». Apparaît juste après un déploiement qui modifie
requirements.txt (ex. `scikit-learn==1.2.2 -> scikit-learn>=1.3`).
## Diagnostic (lecture seule)
- Lire dans MLflow la version de scikit-learn utilisée à l'entraînement du modèle servi.
- Comparer avec `pip freeze` de l'image déployée (journal du build CI : « Successfully installed … »).
- Rejouer le chargement du modèle hors production avec la version d'entraînement épinglée.
## Remédiation (à planifier par A4, approbation humaine)
Épingler scikit-learn sur la version d'entraînement lue dans MLflow, ou ré-exporter le modèle (ONNX / skops)
avec la nouvelle version après ré-évaluation. Ajouter un test « le modèle se charge » dans la CI.
## Références
Postmortem PM-CI-087.
