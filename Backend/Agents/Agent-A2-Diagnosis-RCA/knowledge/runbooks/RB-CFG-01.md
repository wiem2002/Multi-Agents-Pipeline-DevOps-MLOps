---
id: RB-CFG-01
type: runbook
title: Erreur de configuration (variable d'environnement ou chemin manquant)
categories: [CONFIG]
services: [prediction-api, fraud-api, ranking-api, reco-batch]
---
## Symptômes
`KeyError: 'MODEL_URI'` au démarrage, `FileNotFoundError: /models/... not found`, `ValidationError` sur un
fichier de settings, juste après une modification des valeurs Helm, d'un ConfigMap ou d'un secret —
sans changement de code ni de dépendances.
## Diagnostic (lecture seule)
- Comparer les valeurs Helm / ConfigMap entre la révision actuelle et la précédente.
- Lister les variables d'environnement attendues par le service (settings) et celles présentes dans le pod.
- Vérifier que l'URI du modèle pointe vers une version existante du registre.
## Remédiation (à planifier par A4, approbation humaine)
Restaurer la valeur de configuration manquante via le processus de changement ; ajouter une validation
des settings au démarrage (fail fast) et un test de configuration dans la CI.
