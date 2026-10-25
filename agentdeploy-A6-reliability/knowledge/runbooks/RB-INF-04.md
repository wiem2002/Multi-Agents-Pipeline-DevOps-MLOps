---
id: RB-INF-04
type: runbook
title: Pods tués par OOMKilled (mémoire du conteneur saturée)
categories: [INFRA]
services: [fraud-api, prediction-api, reco-batch, ranking-api]
---
## Symptômes
`Killed: container exceeded memory limit (OOMKilled)`, redémarrages de pods en boucle, métrique
« container memory usage » proche de 100 % de la limite, erreurs 5xx pendant les redémarrages.
## Diagnostic (lecture seule)
- Lire la courbe mémoire du pod sur la dernière heure : montée progressive (fuite) ou palier (charge) ?
- Comparer batch size / taille de modèle / limites mémoire avant et après le dernier déploiement.
- Vérifier si un scoring batch tourne en même temps que le trafic en ligne.
## Remédiation (à planifier par A4, approbation humaine)
Réduire le batch size, augmenter la limite après revue de capacité, isoler le scoring batch.
