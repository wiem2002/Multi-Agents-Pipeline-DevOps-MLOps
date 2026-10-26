---
id: RB-DATA-03
type: runbook
title: Désalignement du schéma de features entre entraînement et service
categories: [DATA]
services: [prediction-api, fraud-api, ranking-api]
---
## Symptômes
`ValueError: X has 33 features, but model is expecting 34 features`, colonnes renommées ou supprimées
dans le pipeline de features alors que le modèle servi attend l'ancien schéma.
## Diagnostic (lecture seule)
- Comparer la liste de features loggée dans MLflow avec celle produite par le feature store.
- Retrouver le commit ou la mise à jour du pipeline qui a supprimé/renommé la colonne.
- Contrôler le drift des features restantes (A6).
## Remédiation (à planifier par A4, approbation humaine)
Schéma de features partagé et versionné entre entraînement et service. Voir PM-INC-050.
