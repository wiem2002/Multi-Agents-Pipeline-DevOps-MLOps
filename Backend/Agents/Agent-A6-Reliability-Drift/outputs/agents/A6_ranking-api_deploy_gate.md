# Évaluation de fiabilité — ranking-api (deploy_gate)
**Niveau de risque :** MEDIUM · **Recommandation de déploiement :** PROCEED_WITH_GUARDRAILS
**Plancher calculé par la politique :** MEDIUM / PROCEED_WITH_GUARDRAILS

**Synthèse.** ranking-api : risque MEDIUM, 2 signal(aux) en alerte (freshness, recovery) · recommandation de déploiement : PROCEED_WITH_GUARDRAILS

## Constats (signaux calculés par les modèles A6)
- **A6-S06:ranking-api** · `STALE_INPUT_RISK` — modèle ranking-lambdamart : flux item_popularity_1h à 6.31 fois son âge maximal, features figées popularity_1h, ctr_24h; le drift paraît stable parce que les valeurs sont figées → runbook RB-FRESH-01
- **A6-S07:ranking-api** · `RECOVERY_NOT_READY` — dépendance(s) absente(s) de la région de secours : redis → runbook RB-DR-01
- **A6-S01:ranking-api** · `OK` — p95 actuelle 175.1 ms, prévue 165.2 ms à +15 min pour un SLO de 300 ms (modèle retenu : OLS)
- **A6-S03:ranking-api** · `OK` — burn rate 1 h 0.5 et 5 min 0.33, budget restant 65.4 %
- **A6-S02:ranking-api** · `STABLE` — modèle ranking-lambdamart : aucune feature au-dessus des seuils PSI ; AUC du classifieur référence/production 0.506
- **A6-S04:ranking-api** · `LOW_EVIDENCE` — 1 incident(s) DATA en 30 j, probabilité de récurrence à 7 j 0.208
- **A6-S05:ranking-api** · `NO_CASCADE` — si le service tombait, services exposés : aucun service

## Vérifications recommandées (lecture seule)
- lire l'horodatage de la dernière exécution du job amont et ses logs, sans le relancer
- lire l'état de réplication des dépendances bloquantes et le compte rendu du dernier exercice de bascule

## Limites
- Données de démonstration synthétiques ; prévisions = estimations, pas des certitudes
- A6 n'exécute aucune action : décision par l'orchestrateur, A4 et la politique HITL