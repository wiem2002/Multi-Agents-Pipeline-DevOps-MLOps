---
id: RB-BUDGET-01
type: runbook
title: Burn rate élevé du budget d'erreur
categories: [RELIABILITY]
signals: [ErrorBudgetReport, PAGE, AT_RISK]
services: [prediction-api, fraud-api, ranking-api, web-checkout, feature-store]
---
## Symptômes
Le taux d'erreur 5xx consomme le budget d'erreur plus vite que prévu (burn rate > 1). Au-dessus de 14,4
sur 1 h ET sur 5 min, 2 % du budget mensuel brûle en une heure : c'est une urgence (PAGE).
## Vérifications (lecture seule)
- Identifier les endpoints qui renvoient des 5xx et depuis quand.
- Rapprocher le début de la consommation d'un déploiement ou d'un incident ouvert (mémoire A2).
- Appliquer la politique POL-ERROR-BUDGET (gel des déploiements non urgents si budget restant < 25 %).
## Suite
Ouvrir un incident SEV2 si les fenêtres courte et longue dépassent le seuil ; décision d'action par A4.
