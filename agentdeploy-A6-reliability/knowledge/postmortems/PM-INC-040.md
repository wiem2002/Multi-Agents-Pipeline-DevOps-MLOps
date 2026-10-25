---
id: PM-INC-040
type: postmortem
title: Postmortem INC-040 — cascade Redis → feature-store → API d'inférence
categories: [INFRA]
services: [redis, feature-store, prediction-api, fraud-api, web-checkout]
---
## Résumé
Redis a atteint maxclients ; le feature store a renvoyé des timeouts ; prediction-api et fraud-api ont
produit des 5xx, puis web-checkout a été dégradé.
## Cause racine
Clients sans pool de connexions ; absence de disjoncteur sur les API.
## Actions
Pool de connexions, disjoncteurs, carte de dépendances maintenue (utilisée par A6 pour le risque de cascade).
