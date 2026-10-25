---
id: RB-FRESH-01
type: runbook
title: Données périmées ou figées en entrée d'un modèle (staleness)
categories: [RELIABILITY, DATA]
services: [prediction-api, fraud-api, ranking-api, reco-batch]
---
## Symptômes
Le service répond normalement (latence et budget d'erreur verts) mais un flux de features dépasse son contrat de
fraîcheur (âge maximal), ou les mêmes valeurs sont servies en boucle (features figées). Le contrôle de drift peut
paraître STABLE précisément parce que les valeurs ne bougent plus : stabilité trompeuse.
## Diagnostic (lecture seule)
1. Lire l'horodatage de la dernière exécution réussie du job amont (ordonnanceur) et ses logs, sans le relancer.
2. Comparer l'âge du flux à son contrat ; distinguer flux critique (le modèle en dépend) et non critique.
3. Vérifier si les valeurs servies sont constantes (plus longue série de valeurs identiques).
4. Mesurer l'effet sur les prédictions récentes (distribution des scores) avant toute conclusion.
## Escalade
Flux critique périmé (STALE_INPUT_RISK) : prévenir l'équipe data-platform propriétaire du flux et l'orchestrateur ;
la relance du job ou le basculement sur une valeur par défaut sont des actions d'A4/A5 après approbation humaine.
