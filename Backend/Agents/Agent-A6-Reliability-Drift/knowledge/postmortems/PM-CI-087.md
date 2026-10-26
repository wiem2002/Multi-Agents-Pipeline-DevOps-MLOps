---
id: PM-CI-087
type: postmortem
title: Postmortem CI-087 — modèle illisible après reconstruction de l'image
categories: [DEPENDENCY]
services: [prediction-api]
---
## Résumé
Après une reconstruction d'image, prediction-api ne chargeait plus le modèle : ModuleNotFoundError sur un
module privé de scikit-learn. Le modèle avait été picklé avec scikit-learn 1.0 et chargé avec 1.3.
## Cause racine
Contrainte `scikit-learn>=` non épinglée dans requirements.txt ; aucun test de chargement du modèle en CI.
## Ce qui a aidé
La version d'entraînement était lisible dans MLflow.
## Actions
Épingler la version d'entraînement ; test « le modèle se charge » en CI ; runbook RB-DEP-02.
