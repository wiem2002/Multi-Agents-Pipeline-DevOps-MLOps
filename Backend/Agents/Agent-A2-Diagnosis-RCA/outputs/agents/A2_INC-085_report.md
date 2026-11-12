# Rapport d'incident INC-085 — ranking-api
**Sévérité :** SEV3 · **Statut :** ⚠️ NEEDS_HUMAN_REVIEW (à confirmer par un humain)

**Résumé.** ranking-api : latency_p95 à 410 (normal 180), mais aucune preuve horodatée ni aucun log n'est disponible dans la fenêtre (4 donnée(s) manquante(s) listée(s) dans le dossier d'enquête). Impossible de proposer une cause : collecter les logs applicatifs et l'historique de déploiement, puis relancer le diagnostic.

## Chronologie
- `2026-10-15T12:00:00Z` [A1] **INC-085-DETECT** — A1 AnomalyEvent: latency_p95=410 (baseline 180)

## Hypothèses classées

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-085 — 0 faits, 4 donnée(s) manquante(s), 0 point(s) de vigilance, cohérence OK
**Procédures à suivre (RAG) :** RB-GEN-01
**Statut agent :** INSUFFICIENT_EVIDENCE · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)