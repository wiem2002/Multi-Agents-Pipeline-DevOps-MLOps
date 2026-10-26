---
id: PM-INC-050
type: postmortem
title: Postmortem INC-050 — 33 features au lieu de 34
categories: [DATA]
services: [prediction-api]
---
## Résumé
Une feature a été retirée du pipeline de service sans réentraîner le modèle : « X has 33 features, but model
is expecting 34 features ».
## Cause racine
Liste de features dupliquée entre entraînement et service.
## Actions
Schéma de features partagé et versionné ; contrôle de schéma avant déploiement ; runbook RB-DATA-03.
