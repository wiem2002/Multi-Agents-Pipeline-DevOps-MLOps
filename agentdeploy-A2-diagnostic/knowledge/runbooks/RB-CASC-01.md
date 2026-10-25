---
id: RB-CASC-01
type: runbook
title: Panne d'un service partagé (risque de cascade)
categories: [RELIABILITY]
signals: [CascadeRiskReport, CASCADE_SUSPECTED]
services: [feature-store, postgres, redis, model-registry]
---
## Symptômes
Un service partagé (feature-store, base, registre de modèles) est dégradé ; les services qui en dépendent
risquent de tomber à leur tour, jusqu'aux services business-critical (web-checkout).
## Vérifications (lecture seule)
- Lister les services en aval et leur criticité (graphe de dépendances).
- Vérifier que les timeouts et disjoncteurs (circuit breakers) sont actifs sur les services critiques.
- Informer les équipes dépendantes.
## Suite
Plan de protection des services critiques (mode dégradé, cache) à valider par A4 et l'humain. Voir PM-INC-040.
