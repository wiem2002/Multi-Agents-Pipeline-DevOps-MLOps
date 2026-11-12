# Évaluation de fiabilité — feature-store (failure_impact)
**Niveau de risque :** HIGH
**Plancher calculé par la politique :** HIGH

**Synthèse.** Panne du feature-store impacte plusieurs services critiques, reprise non prête, risque de cascade élevé

## Constats (signaux calculés par les modèles A6)
- **A6-S05:feature-store** · `CASCADE_SUSPECTED` — La panne du feature-store expose 6 services en aval, dont web-checkout business-critical, avec un risque élevé de panne en cascade (risques 0.7 à 0.85).
- **A6-S07:feature-store** · `RECOVERY_NOT_READY` — La bascule de secours du feature-store est bloquée par redis, avec un RTO estimé à 8.5 minutes contre un objectif de 30 minutes, la reprise n'est pas assurée.

## Vérifications recommandées (lecture seule)
- Vérifier les logs et la saturation de Redis
- Surveiller la latence et les erreurs du feature-store
- Contrôler l'état des dépendances amont (postgres, redis)
- Auditer la préparation de la voie de secours
- Consulter les runbooks RB-INF-07 et RB-CASC-01 pour gestion de la cascade

## Limites
- Données de démonstration synthétiques ; prévisions = estimations, pas des certitudes
- A6 n'exécute aucune action : décision par l'orchestrateur, A4 et la politique HITL