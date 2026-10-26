# Rapport d'incident INC-412 — ranking-api
**Sévérité :** SEV2 · **Statut :** ⚠️ NEEDS_HUMAN_REVIEW (à confirmer par un humain)

**Résumé.** L'incident INC-412 signale 11 redémarrages de pods du service ranking-api sans preuve disponible (logs, métriques, déploiements, configurations). Aucune hypothèse formelle ne peut être proposée sans preuves. Il est nécessaire de collecter les logs applicatifs, métriques mémoire, historique des déploiements et configurations pour avancer dans le diagnostic.

## Chronologie
- `2026-10-12T13:30:00Z` [A1] **INC-412-DETECT** — A1 AnomalyEvent: pod_restarts=11 (baseline 0)

## Hypothèses classées

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-412 — 0 faits, 4 donnée(s) manquante(s), 0 point(s) de vigilance, cohérence OK
**Procédures à suivre (RAG) :** RB-DEP-03, RB-INF-04, RB-CFG-01
**Statut agent :** INSUFFICIENT_EVIDENCE · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)