---
id: POL-RISK-SCORING
type: policy
title: Grille de niveau de risque fiabilité (A6)
categories: [RELIABILITY, GOVERNANCE]
---
## Points par signal
- PAGE (budget d'erreur) : 4
- SLO_BREACH_LIKELY (latence) : 3
- CASCADE_SUSPECTED lors d'une panne réelle : 3 si un service business-critical est exposé à plus de 0,5, sinon 2
- AT_RISK (budget), DRIFT_SUSPECTED, HIGH_RECURRENCE_RISK : 2
- STALE_INPUT_RISK (un flux de features CRITIQUE dépasse son contrat de fraîcheur) : 2
- RECOVERY_NOT_READY (une dépendance du service manque dans la région de secours) : 2
- SLO_RISK, MODERATE_RECURRENCE_RISK, BLAST_RADIUS_CRITICAL (rayon d'impact hypothétique : un service
  business-critical serait exposé à plus de 0,5 si le service tombait) : 1
- STALENESS_RISK (flux non critique périmé ou flux critique proche de sa limite), RECOVERY_DEGRADED : 1
## Niveau
Niveau = maximum des points : 4 → CRITICAL, 3 → HIGH, 2 → MEDIUM, 0-1 → LOW.
Escalade : si au moins trois signaux valent 2 points ou plus, le niveau monte d'un cran (plafond CRITICAL).
## Garde-fou
Le niveau calculé est un plancher : l'agent peut l'augmenter en le justifiant, jamais le diminuer.
