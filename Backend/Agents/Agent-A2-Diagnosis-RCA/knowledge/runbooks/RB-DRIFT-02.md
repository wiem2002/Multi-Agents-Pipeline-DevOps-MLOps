---
id: RB-DRIFT-02
type: runbook
title: Drift de corrélation entre variables (invisible au PSI)
categories: [DRIFT, DATA]
signals: [DriftReport, DRIFT_SUSPECTED]
services: [fraud-api, prediction-api]
---
## Symptômes
Chaque variable garde sa distribution (PSI faible) mais leur relation change : le détecteur par classifieur
(référence vs production) obtient une AUC > 0,6. Exemple fraude : les gros paniers viennent désormais de
comptes très récents.
## Vérifications (lecture seule)
- Contrôler les jointures et le pipeline de features (une jointure cassée crée de fausses corrélations).
- Lire l'importance par permutation pour savoir quelles variables trahissent le changement.
- Impliquer l'équipe data et l'équipe métier (changement de comportement réel ou bug ?).
