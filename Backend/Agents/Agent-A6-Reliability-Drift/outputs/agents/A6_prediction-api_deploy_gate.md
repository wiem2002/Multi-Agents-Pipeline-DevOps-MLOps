# Évaluation de fiabilité — prediction-api (deploy_gate)
**Niveau de risque :** CRITICAL · **Recommandation de déploiement :** HOLD
**Plancher calculé par la politique :** CRITICAL / HOLD

**Synthèse.** prediction-api : risque CRITICAL, 6 signal(aux) en alerte (cascade, drift, error_budget, latency, recovery, recurrence) · recommandation de déploiement : HOLD (tendance des évaluations passées : stable)

## Constats (signaux calculés par les modèles A6)
- **A6-S01:prediction-api** · `SLO_BREACH_LIKELY` — p95 actuelle 264.7 ms, prévue 305.7 ms à +15 min pour un SLO de 300 ms (modèle retenu : MLP (DL, repli)) → runbook RB-SLO-01
- **A6-S03:prediction-api** · `AT_RISK` — burn rate 1 h 4.0 et 5 min 3.53, budget restant 46.2 % → runbook RB-BUDGET-01
- **A6-S02:prediction-api** · `DRIFT_SUSPECTED` — modèle churn-xgb : features en dérive age, basket_amount ; AUC du classifieur référence/production 0.74 ; à confirmer sur labels récents → runbook RB-DRIFT-01
- **A6-S04:prediction-api** · `HIGH_RECURRENCE_RISK` — 3 incident(s) DEPENDENCY en 30 j, probabilité de récurrence à 7 j 0.503 → runbook RB-REC-01
- **A6-S07:prediction-api** · `RECOVERY_NOT_READY` — dépendance(s) absente(s) de la région de secours : redis; prediction-api : capacité de secours 2/6 réplicas; model-registry : dernier exercice de bascule il y a 210 jours (> 90) → runbook RB-DR-01
- **A6-S05:prediction-api** · `BLAST_RADIUS_CRITICAL` — si le service tombait, services exposés : web-checkout (business-critical, risque 0.6), reco-batch (low, risque 0.2) → runbook RB-CASC-01
- **A6-S06:prediction-api** · `FRESH` — tous les flux du modèle churn-xgb respectent leur contrat de fraîcheur

## Vérifications recommandées (lecture seule)
- vérifier que timeouts et disjoncteurs sont actifs sur les services critiques en aval
- mesurer la performance du modèle sur des labels récents avant toute décision de réentraînement
- identifier les endpoints en erreur 5xx et rapprocher le début de la consommation d'un déploiement
- consulter la courbe mémoire des pods sur la journée et la corréler avec la latence p95
- redemander un feu vert quand la prévision de latence et le budget d'erreur ne sont plus en alerte

## Limites
- Données de démonstration synthétiques ; prévisions = estimations, pas des certitudes
- A6 n'exécute aucune action : décision par l'orchestrateur, A4 et la politique HITL