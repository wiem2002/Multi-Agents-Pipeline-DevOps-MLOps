# Évaluation de fiabilité — web-checkout (resilience_check)
**Niveau de risque :** HIGH
**Plancher calculé par la politique :** MEDIUM

**Synthèse.** La bascule de web-checkout vers la région de secours eu-central-1 n'est pas prête en cas de perte de eu-west-1.

## Constats (signaux calculés par les modèles A6)
- **A6-S07:web-checkout** · `RECOVERY_NOT_READY` — L'audit de préparation de la voie de secours montre que web-checkout ne peut pas basculer correctement en cas de perte de la région eu-west-1. La dépendance critique redis est absente en région de secours, plusieurs faiblesses sont identifiées : exercice de bascule ancien, capacité de secours insuffisante sur prediction-api, et RTO estimé (34.5 min) largement supérieur à l'objectif (15 min). → runbook RB-DR-01
- **A6-S05:web-checkout** · `NO_CASCADE` — La simulation de perte de la région principale (blast_radius) indique qu'aucun service en aval n'est exposé à une cascade de panne, mais web-checkout et plusieurs services critiques amont tombent avec la région eu-west-1. → runbook RB-CASC-01

## Vérifications recommandées (lecture seule)
- Vérifier la présence de redis en région de secours
- Renforcer la capacité de secours de prediction-api
- Planifier un exercice de bascule récent
- Réduire le RTO estimé pour respecter l'objectif

## Limites
- Données de démonstration synthétiques ; prévisions = estimations, pas des certitudes
- A6 n'exécute aucune action : décision par l'orchestrateur, A4 et la politique HITL