---
id: RB-INF-09
type: runbook
title: Plus d'espace disque sur un runner CI
categories: [INFRA]
services: [ci]
---
## Symptômes
`Error response from daemon: no space left on device`, pods évincés (ephemeral-storage).
## Diagnostic (lecture seule)
- Taille du cache Docker et des artefacts sur le runner auto-hébergé.
## Remédiation (à planifier par A4, approbation humaine)
Nettoyage planifié du cache Docker, quotas d'artefacts.
