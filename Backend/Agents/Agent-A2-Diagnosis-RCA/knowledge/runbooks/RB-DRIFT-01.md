---
id: RB-DRIFT-01
type: runbook
title: Data drift sur les features d'entrée d'un modèle
categories: [DRIFT, DATA]
signals: [DriftReport, DRIFT_SUSPECTED]
services: [prediction-api, fraud-api, ranking-api]
---
## Symptômes
Le PSI d'une ou plusieurs features dépasse 0,2 (ou Wasserstein normalisé > 0,25) : la population servie ne
ressemble plus à celle de l'entraînement (nouveau canal d'acquisition, nouveau pays, saisonnalité).
## Vérifications (lecture seule)
- Identifier la source du changement (campagne marketing, nouveau partenaire, bug d'ingestion).
- Comparer les cohortes : la performance du modèle a-t-elle baissé sur des labels récents ?
- Un data drift n'est PAS une baisse de performance prouvée : attendre les labels avant tout réentraînement.
## Suite
Si la performance baisse : proposer à A4 un réentraînement (champion/challenger) avec validation humaine.
