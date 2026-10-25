# Rapport d'incident INC-146 — fraud-api
**Sévérité :** SEV2 · **Statut :** ⚠️ NEEDS_HUMAN_REVIEW (à confirmer par un humain)

**Résumé.** L'incident INC-146 sur fraud-api en staging présente un taux d'erreur 5xx élevé sans aucune preuve collectée (logs, métriques, déploiements). Le dossier d'enquête montre plusieurs manques critiques empêchant toute hypothèse fiable. Il est recommandé de collecter les logs applicatifs, les métriques de ressources et l'historique des déploiements pour poursuivre l'investigation.

## Chronologie
- `2026-10-08T18:30:00Z` [A1] **INC-146-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.29 (baseline 0.002)

## Hypothèses classées

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-146 — 0 faits, 4 donnée(s) manquante(s), 0 point(s) de vigilance, cohérence OK
**Statut agent :** INSUFFICIENT_EVIDENCE · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)