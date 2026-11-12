# Évaluation de fiabilité — prediction-api (health_check)
**Niveau de risque :** CRITICAL
**Plancher calculé par la politique :** CRITICAL

**Synthèse.** prediction-api présente un risque critique avec incidents DEPENDENCY récurrents, latence proche du SLO, budget d'erreur consommé, drift suspecté, et préparation au secours insuffisante.

## Constats (signaux calculés par les modèles A6)
- **A6-S01:prediction-api** · `SLO_RISK` — La latence p95 actuelle est à 264.7 ms, proche du SLO à 300 ms, et la prévision à +15 min est à 299.5 ms, indiquant un risque de dépassement du SLO.
- **A6-S03:prediction-api** · `AT_RISK` — Le budget d'erreur est consommé à 53.8 %, avec un burn rate élevé sur 1h (4.0), exposant le service à un risque accru d'incident.
- **A6-S02:prediction-api** · `DRIFT_SUSPECTED` — Deux features critiques ('age', 'basket_amount') montrent un drift significatif détecté par PSI, Wasserstein et un classifieur RF, pouvant impacter la qualité des prédictions.
- **A6-S06:prediction-api** · `FRESH` — Les données d'entrée sont fraîches et sans valeurs figées, ce qui est positif pour la qualité des prédictions.
- **A6-S04:prediction-api** · `HIGH_RECURRENCE_RISK` — Trois incidents DEPENDENCY en 30 jours, avec une probabilité de récidive à 50.3 % sous 7 jours, indiquant un risque élevé de répétition.
- **A6-S05:prediction-api** · `CASCADE_SUSPECTED` — En cas de panne, deux services en aval sont exposés, dont 'web-checkout' business-critical, augmentant l'impact potentiel.
- **A6-S07:prediction-api** · `RECOVERY_NOT_READY` — La préparation au secours est insuffisante, avec dépendances bloquantes ('redis'), capacité limitée et RTO estimé supérieur à l'objectif.

## Vérifications recommandées (lecture seule)
- Identifier les endpoints qui renvoient des 5xx et depuis quand
- Rapprocher le début de la consommation d'un déploiement ou d'un incident ouvert
- Appliquer la politique POL-ERROR-BUDGET
- Vérifier la préparation de la voie de secours selon RB-DR-01
- Consulter les postmortems PM-CI-087 et PM-INC-040
- Surveiller le drift des features critiques

## Limites
- Données de démonstration synthétiques ; prévisions = estimations, pas des certitudes
- A6 n'exécute aucune action : décision par l'orchestrateur, A4 et la politique HITL