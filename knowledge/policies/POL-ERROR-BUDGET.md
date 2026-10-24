---
id: POL-ERROR-BUDGET
type: policy
title: Politique de budget d'erreur (SLO de disponibilité)
categories: [RELIABILITY]
---
## Définitions
Budget d'erreur sur 30 jours = (1 − SLO) × nombre de requêtes. Burn rate = taux d'erreur observé / taux autorisé.
## Seuils
- Burn rate 1 h > 14,4 ET burn rate 5 min > 14,4 → PAGE (astreinte immédiate).
- Burn rate 1 h > 1 → AT_RISK : au rythme actuel le budget sera épuisé avant la fin de la fenêtre.
- Budget restant < 25 % → gel des déploiements non urgents jusqu'au retour sous le seuil.
## Rappel
Le SLO de disponibilité (requêtes en erreur) est distinct du SLO de latence p95 : ne pas mélanger les dénominateurs.
