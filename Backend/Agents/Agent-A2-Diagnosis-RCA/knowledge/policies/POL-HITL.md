---
id: POL-HITL
type: policy
title: Politique human-in-the-loop et séparation des rôles
categories: [GOVERNANCE]
---
## Séparation des rôles
- A1 détecte, A2 diagnostique, A6 anticipe : ces agents sont en LECTURE SEULE. Ils ne redémarrent, ne
  suppriment, ne déploient et ne corrigent rien.
- A3 propose des correctifs testés, A4 planifie l'action et évalue le risque, A5 exécute après approbation.
## Approbation humaine obligatoire
Toute action en production, tout rollback, tout réentraînement de modèle, tout changement de configuration.
## Traçabilité
Chaque appel d'outil d'un agent est journalisé (agent, outil, horodatage, empreinte des arguments).
Chaque conclusion cite ses preuves ; une conclusion sans preuve est refusée par le validateur.
