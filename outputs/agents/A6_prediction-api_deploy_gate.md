# Évaluation de fiabilité — prediction-api (deploy_gate)
**Niveau de risque :** HIGH · **Recommandation de déploiement :** PROCEED_WITH_GUARDRAILS
**Plancher calculé par la politique :** HIGH / PROCEED_WITH_GUARDRAILS

**Synthèse.** Déploiement de churn-xgb v15 sur prediction-api : risque élevé mais possible avec garde-fous.

## Constats (signaux calculés par les modèles A6)
- **A6-S01:prediction-api** · `SLO_RISK` — La latence p95 prévue à 299.5 ms est proche du SLO fixé à 300 ms, indiquant un risque de dépassement du SLO à court terme. (signal A6-S01:prediction-api) → runbook POL-RISK-SCORING
- **A6-S03:prediction-api** · `AT_RISK` — Le budget d'erreur est à 46.2 % restant avec un burn rate élevé (4.0 sur 1h), ce qui place le service en situation AT_RISK selon la politique POL-DEPLOY-GATE. (signal A6-S03:prediction-api) → runbook RB-BUDGET-01
- **A6-S02:prediction-api** · `DRIFT_SUSPECTED` — Un drift est suspecté sur les features 'age' et 'basket_amount' du modèle churn-xgb, ce qui nécessite une vigilance accrue sur la qualité des prédictions. (signal A6-S02:prediction-api) → runbook POL-RISK-SCORING
- **A6-S06:prediction-api** · `FRESH` — Les données d'entrée du modèle churn-xgb sont fraîches, sans flux critique en retard ni figé, ce qui est un point positif. (signal A6-S06:prediction-api)
- **A6-S05:prediction-api** · `BLAST_RADIUS_CRITICAL` — La simulation de cascade en cas de déploiement montre que le service business-critical 'web-checkout' est exposé à un risque élevé (0.6), ce qui augmente le niveau de risque global. (signal A6-S05:prediction-api) → runbook POL-RISK-SCORING
- **A6-S07:prediction-api** · `RECOVERY_NOT_READY` — L'audit de reprise révèle que la préparation à la bascule est insuffisante, notamment à cause d'une dépendance critique 'redis' non prête et un RTO estimé supérieur à l'objectif. (signal A6-S07:prediction-api) → runbook POL-DEPLOY-GATE

## Vérifications recommandées (lecture seule)
- Vérifier les endpoints renvoyant des erreurs 5xx
- Surveiller la latence p95 en temps réel
- Contrôler les prédictions sur labels récents pour confirmer le drift
- Auditer la capacité de secours et plan de reprise
- Valider la disponibilité des dépendances critiques

## Limites
- Données de démonstration synthétiques ; prévisions = estimations, pas des certitudes
- A6 n'exécute aucune action : décision par l'orchestrateur, A4 et la politique HITL