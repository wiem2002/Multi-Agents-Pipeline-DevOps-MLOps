---
id: RB-DATA-01
type: runbook
title: Valeurs manquantes (NaN) après l'arrivée d'une nouvelle source de données
categories: [DATA]
services: [training-pipeline, prediction-api, fraud-api, ranking-api]
---
## Symptômes
`ValueError: Input X contains NaN`, échec de validation Great Expectations (`expect_column_values_to_not_be_null`),
`SchemaError` sur le type d'une colonne. Souvent après l'intégration d'un nouvel export amont (CRM, partenaire).
## Diagnostic (lecture seule)
- Identifier la colonne et la date d'apparition des valeurs manquantes.
- Comparer la distribution des features avec la référence (demander à A6 un contrôle de drift).
- Vérifier le contrat de données de la source amont.
## Remédiation (à planifier par A4, approbation humaine)
Contrat de données + étape d'imputation ; rejet du lot non conforme.
