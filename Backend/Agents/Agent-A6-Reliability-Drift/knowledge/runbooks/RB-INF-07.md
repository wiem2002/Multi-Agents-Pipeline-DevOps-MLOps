---
id: RB-INF-07
type: runbook
title: Saturation Redis / feature store (timeouts en cascade)
categories: [INFRA]
services: [feature-store, redis, prediction-api, fraud-api]
---
## Symptômes
Timeouts vers Redis ou le feature store, `maxclients reached`, latence p95 qui explose sur les API
d'inférence qui lisent les features, erreurs 5xx en cascade.
## Diagnostic (lecture seule)
- Nombre de connexions ouvertes vs maxclients, taux de hit du cache.
- Vérifier que les clients utilisent un pool de connexions.
## Remédiation (à planifier par A4, approbation humaine)
Pool de connexions, augmentation contrôlée de maxclients, disjoncteur côté API. Voir PM-INC-040.
