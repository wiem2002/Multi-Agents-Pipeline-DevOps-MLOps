---
id: RB-DEP-03
type: runbook
title: ImportError après montée de version d'une librairie (API supprimée)
categories: [DEPENDENCY]
services: [fraud-api, ranking-api, prediction-api, training-pipeline]
---
## Symptômes
`ImportError: cannot import name 'is_categorical' from 'pandas.api.types'` ou équivalent (pydantic v1 → v2,
numpy 2 qui retire des alias). Le service échoue au démarrage ou au premier appel du code concerné.
## Diagnostic (lecture seule)
- Identifier dans le diff du déploiement la librairie dont la version majeure/mineure a changé.
- Chercher dans les notes de version la suppression ou le renommage de l'API citée par l'erreur.
- Vérifier si l'erreur apparaît sur tous les pods (déterministe) ou seulement certains.
## Remédiation (à planifier par A4, approbation humaine)
Adapter l'import vers la nouvelle API ou épingler l'ancienne version le temps de la migration.
