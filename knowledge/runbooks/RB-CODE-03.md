---
id: RB-CODE-03
type: runbook
title: Régression de code introduite par un déploiement
categories: [CODE]
services: [prediction-api, fraud-api, ranking-api, reco-batch]
---
## Symptômes
`TypeError: … got an unexpected keyword argument`, `AttributeError: 'NoneType' object has no attribute`,
`KeyError` dans une fonction applicative, juste après un déploiement de code (refactor, changement de signature).
## Diagnostic (lecture seule)
- Lire le diff du commit déployé autour de la fonction citée par la trace d'erreur.
- Vérifier si les tests de contrat ont tourné dans la CI pour ce commit.
- Comparer le comportement de la version précédente sur la même requête (environnement hors production).
## Remédiation (à planifier par A4 / A3, approbation humaine)
Correctif guidé par les tests (A3) ou retour à la version précédente décidé par A4.
