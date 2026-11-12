---
id: POL-DEPLOY-GATE
type: policy
title: Politique de feu vert de déploiement (deploy gate)
categories: [RELIABILITY, GOVERNANCE]
---
## Objet
Avant un déploiement (nouvelle version de modèle ou de code), A6 évalue la fiabilité du service cible et
transmet une recommandation à l'orchestrateur. La décision finale reste à la politique HITL et à l'humain.
## Règles (appliquées dans cet ordre)
1. HOLD (déploiement déconseillé) si : budget d'erreur en PAGE, OU budget AT_RISK avec moins de 25 % de budget
   restant, OU violation de SLO de latence probable (SLO_BREACH_LIKELY).
2. PROCEED_WITH_GUARDRAILS (déploiement canary 5 %, plan de rollback prêt, surveillance renforcée) si : budget
   AT_RISK, OU SLO_RISK, OU drift suspecté sur le modèle servi, OU risque de récurrence élevé, OU un service
   business-critical exposé à plus de 0,5 de risque en cas de panne du service (rayon d'impact), OU données
   d'entrée critiques périmées (STALE_INPUT_RISK : le canary serait évalué sur des données figées), OU voie de
   secours non prête (RECOVERY_NOT_READY).
3. PROCEED sinon.
## Garde-fou
Un agent peut proposer une recommandation PLUS prudente que ces règles, jamais MOINS prudente.
