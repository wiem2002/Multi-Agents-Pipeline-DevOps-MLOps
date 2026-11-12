---
id: RB-SLO-01
type: runbook
title: Latence p95 en hausse continue (fuite mémoire suspectée)
categories: [RELIABILITY]
signals: [EarlyWarning, SLO_BREACH_LIKELY, SLO_RISK]
services: [prediction-api, fraud-api, ranking-api]
---
## Symptômes
La latence p95 monte régulièrement (quelques ms par minute) puis retombe brutalement au redémarrage des
workers : motif « en dents de scie » typique d'une fuite mémoire. La prévision à 15 minutes dépasse le SLO.
## Vérifications (lecture seule)
- Consulter la mémoire des pods sur 24 h et la corréler avec la latence.
- Comparer la version déployée avec celle d'avant l'apparition du motif.
- Vérifier le nombre de requêtes : une hausse de trafic expliquerait une montée sans fuite (voir RB-SLO-02).
## Suite
Préparer pour A4 un plan de redémarrage contrôlé ou de retour de version, avec approbation humaine.
