---
id: RB-INF-02
type: runbook
title: CUDA out of memory sur un runner GPU
categories: [INFRA]
services: [training-pipeline]
---
## Symptômes
`torch.cuda.OutOfMemoryError: CUDA out of memory. Tried to allocate N MiB` pendant l'entraînement,
souvent après un changement de configuration (taille d'image, batch size, modèle plus gros).
## Diagnostic (lecture seule)
- Comparer la configuration d'entraînement avant/après (batch size, résolution, précision).
- Consulter la mémoire GPU du runner (nvidia-smi exporté dans les métriques).
## Remédiation (à planifier par A4, approbation humaine)
Réduire le batch size, utiliser l'accumulation de gradient ou la précision mixte.
