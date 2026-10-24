# Évaluation de fiabilité — fraud-api (health_check)
**Niveau de risque :** HIGH
**Plancher calculé par la politique :** HIGH

**Synthèse.** fraud-api est stable mais présente plusieurs risques importants à surveiller

## Constats (signaux calculés par les modèles A6)
- **A6-S01:fraud-api** · `OK` — La latence est bien en dessous du seuil fixé par le SLO, avec une prévision stable à 15 minutes.
- **A6-S03:fraud-api** · `OK` — Le budget d'erreur est suffisant avec 65 % restant, indiquant une bonne disponibilité récente.
- **A6-S02:fraud-api** · `DRIFT_SUSPECTED` — Un drift des données d'entrée du modèle fraud-lgbm est suspecté par un détecteur ML, sans baisse de performance prouvée. Ce signal nécessite une vérification sur les labels récents pour confirmer un impact potentiel. → runbook RB-DRIFT-01
- **A6-S06:fraud-api** · `FRESH` — Les données alimentant le modèle sont fraîches et respectent les contrats de fraîcheur, sans valeurs figées.
- **A6-S04:fraud-api** · `LOW_EVIDENCE` — Aucun incident récent lié aux données n'a été détecté, avec une faible probabilité de récurrence.
- **A6-S05:fraud-api** · `CASCADE_SUSPECTED` — En cas de panne de fraud-api, le service web-checkout en aval est exposé à un risque modéré de dégradation. → runbook PM-INC-040
- **A6-S07:fraud-api** · `RECOVERY_NOT_READY` — La préparation à la reprise après sinistre est insuffisante, notamment à cause d'une dépendance critique (redis) non prête et d'un RTO légèrement supérieur à l'objectif. → runbook RB-DR-01

## Vérifications recommandées (lecture seule)
- Vérifier les labels récents pour confirmer l'impact du drift suspecté
- Surveiller la latence et le budget d'erreur
- Auditer la préparation de la reprise après sinistre
- Contrôler les dépendances critiques en région de secours

## Limites
- Données de démonstration synthétiques ; prévisions = estimations, pas des certitudes
- A6 n'exécute aucune action : décision par l'orchestrateur, A4 et la politique HITL