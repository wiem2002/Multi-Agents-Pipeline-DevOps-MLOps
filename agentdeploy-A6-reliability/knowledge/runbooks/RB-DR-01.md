---
id: RB-DR-01
type: runbook
title: Préparation de la voie de secours (reprise après sinistre, région de secours)
categories: [RELIABILITY, INFRA]
services: [web-checkout, prediction-api, fraud-api, feature-store, postgres, redis, model-registry]
---
## Quand l'utiliser
Avant un déploiement risqué, lors d'une panne d'une dépendance partagée, ou pour répondre à « si la région
principale tombe, le service peut-il basculer ? ».
## Audit (lecture seule)
1. Lister le service et TOUTES ses dépendances amont : chacune doit exister dans la région de secours.
2. Services à état (bases, caches, feature store, registre de modèles) : retard de réplication comparé à
   l'objectif de perte de données (RPO).
3. Capacité de secours : au moins 50 % des réplicas de la région primaire.
4. Dernier exercice de bascule : moins de 90 jours.
5. RTO estimé comparé à l'objectif (business-critical 15 min, high 30 min, medium 60 min).
## Statuts
RECOVERY_NOT_READY si une dépendance manque en région de secours ; RECOVERY_DEGRADED si retard de réplication,
capacité, exercice ancien ou RTO hors objectif ; RECOVERY_READY sinon.
## Séparation des rôles
A6 audite et simule. Toute bascule réelle, réplication à activer ou exercice à lancer est planifiée par A4 et
exécutée par A5 après approbation humaine (POL-HITL).
