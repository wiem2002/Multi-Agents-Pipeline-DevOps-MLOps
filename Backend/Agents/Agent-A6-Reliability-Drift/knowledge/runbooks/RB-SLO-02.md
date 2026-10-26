---
id: RB-SLO-02
type: runbook
title: Pic de latence ponctuel lié au trafic
categories: [RELIABILITY]
signals: [EarlyWarning, SLO_RISK]
services: [prediction-api, fraud-api, ranking-api, web-checkout]
---
## Symptômes
Latence qui monte en même temps que le volume de requêtes, sans motif de fuite.
## Vérifications (lecture seule)
- Volume de requêtes par minute et état de l'autoscaling (A7 FinOps / performance).
- Saturation CPU des pods.
## Suite
Recommandation d'autoscaling transmise à A7.
