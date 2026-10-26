# Évaluation de fiabilité — churn-xgb (deploy_gate)
**Niveau de risque :** HIGH · **Recommandation de déploiement :** PROCEED_WITH_GUARDRAILS
**Plancher calculé par la politique :** HIGH / PROCEED_WITH_GUARDRAILS

**Synthèse.** Le déploiement du modèle churn-xgb présente des risques élevés mais peut être réalisé avec des garde-fous.

## Constats (signaux calculés par les modèles A6)
- **A6-S01:prediction-api** · `SLO_RISK` — La latence p95 actuelle est de 264.7 ms et la prévision à +15 min est proche du seuil SLO à 299.5 ms, indiquant un risque de dépassement du SLO de latence (signal A6-S01).
- **A6-S03:prediction-api** · `AT_RISK` — Le budget d'erreur est à 46.2 % restant avec un burn rate à 4.0 sur 1 h, ce qui est un signal AT_RISK selon la politique POL-ERROR-BUDGET (signal A6-S03). → runbook RB-BUDGET-01
- **A6-S02:prediction-api** · `DRIFT_SUSPECTED` — Un drift suspecté est détecté sur les features 'age' et 'basket_amount' avec PSI élevés et un classifieur RF confirmant le changement, ce qui nécessite une vérification sur les labels récents (signal A6-S02).
- **A6-S06:prediction-api** · `FRESH` — Les données d'entrée sont fraîches, sans flux critique périmé ni valeurs figées, ce qui est positif pour la stabilité du modèle (signal A6-S06).
- **A6-S05:prediction-api** · `BLAST_RADIUS_CRITICAL` — Le blast radius montre que le service web-checkout business-critical est exposé à un risque élevé en cas de panne de prediction-api, ce qui augmente la criticité du déploiement (signal A6-S05).
- **A6-S07:prediction-api** · `RECOVERY_NOT_READY` — La préparation au secours est insuffisante avec des dépendances bloquantes comme 'redis' et un RTO estimé supérieur à l'objectif, ce qui complique la gestion d'incidents majeurs (signal A6-S07).

## Vérifications recommandées (lecture seule)
- Vérifier les logs d'erreurs 5xx récents
- Confirmer la performance sur labels récents
- Surveiller la latence post-déploiement
- Auditer la capacité de secours et les dépendances critiques

## Limites
- Données de démonstration synthétiques ; prévisions = estimations, pas des certitudes
- A6 n'exécute aucune action : décision par l'orchestrateur, A4 et la politique HITL