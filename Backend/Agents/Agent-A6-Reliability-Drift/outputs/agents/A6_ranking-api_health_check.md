# Évaluation de fiabilité — ranking-api (health_check)
**Niveau de risque :** MEDIUM
**Plancher calculé par la politique :** MEDIUM

**Synthèse.** ranking-api est globalement stable mais présente un risque moyen lié à des données critiques périmées et figées impactant la fraîcheur des entrées du modèle.

## Constats (signaux calculés par les modèles A6)
- **A6-S01:ranking-api** · `OK` — La latence p95 actuelle (175 ms) et prévue à 15 min (165 ms) sont bien en dessous du SLO fixé à 300 ms, indiquant une bonne performance de réponse.
- **A6-S03:ranking-api** · `OK` — Le budget d'erreur de disponibilité est sain avec 65 % restant et un burn rate faible, sans risque immédiat d'épuisement.
- **A6-S02:ranking-api** · `STABLE` — Le drift des features d'entrée du modèle ranking-lambdamart est stable sans dérive détectée, mais cela ne garantit pas l'absence de problème de qualité.
- **A6-S06:ranking-api** · `STALE_INPUT_RISK` — Le flux critique 'item_popularity_1h' est périmé à plus de 6 fois son contrat d'âge maximal, avec des features figées ('popularity_1h', 'ctr_24h'), ce qui peut fausser la stabilité apparente du drift et impacter la qualité des prédictions. Voir runbook RB-FRESH-01 pour la gestion des données périmées.
- **A6-S04:ranking-api** · `LOW_EVIDENCE` — Un incident DATA récent a été enregistré, avec une faible probabilité de récurrence à court terme (21 % sur 7 jours), ce qui justifie une vigilance continue.

## Vérifications recommandées (lecture seule)
- Vérifier les logs des flux critiques pour détecter d'autres anomalies de fraîcheur
- Surveiller les métriques de qualité des prédictions
- Confirmer la stabilité des labels récents pour valider l'impact du drift
- Préparer un plan d'action avec l'équipe data-platform en cas de persistance du problème

## Limites
- Données de démonstration synthétiques ; prévisions = estimations, pas des certitudes
- A6 n'exécute aucune action : décision par l'orchestrateur, A4 et la politique HITL