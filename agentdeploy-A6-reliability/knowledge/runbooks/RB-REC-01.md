---
id: RB-REC-01
type: runbook
title: Incidents récurrents du même type — revue de stabilité
categories: [RELIABILITY]
signals: [IncidentRecurrenceRisk, HIGH_RECURRENCE_RISK]
services: [prediction-api, fraud-api, ranking-api]
---
## Symptômes
Plusieurs incidents du même service et de la même catégorie en 30 jours ; probabilité de récurrence à 7 jours
élevée selon le modèle de Poisson.
## Vérifications (lecture seule)
- Retrouver la cause commune dans la mémoire d'incidents (A2) : même librairie, même pipeline, même équipe ?
- Vérifier si les correctifs précédents étaient temporaires.
## Suite
Organiser une revue de stabilité et prioriser une correction durable plutôt que de multiplier les déploiements.
