---
id: RB-DEP-01
type: runbook
title: Conflit de résolution de dépendances pip pendant le build
categories: [DEPENDENCY]
services: [prediction-api, fraud-api, ranking-api, training-pipeline, ci]
---
## Symptômes
Le build Docker ou le job CI échoue avec `ResolutionImpossible`, `No matching distribution found` ou
« pip's dependency resolver … has requirement ». Exemple typique : numpy 2 installé alors que pandas 1.5
est épinglé, ou une contrainte `>=` trop large dans requirements.txt.
## Diagnostic (lecture seule)
- Comparer le requirements.txt du commit fautif avec celui de la dernière image saine.
- Lire le journal pip complet du job CI : quelle contrainte est en conflit avec laquelle.
- Vérifier si une nouvelle version d'une librairie a été publiée le jour même (dépendance non épinglée).
## Remédiation (à planifier par A4, approbation humaine)
Épingler les versions compatibles dans un fichier de contraintes (`constraints.txt`) ou monter la librairie
dépendante. Ajouter un test de build dans la CI avant fusion.
