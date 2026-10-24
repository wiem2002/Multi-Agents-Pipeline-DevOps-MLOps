# Rapport d'incident INC-909 — fraud-api
**Sévérité :** SEV3 · **Statut :** ⚠️ NEEDS_HUMAN_REVIEW (à confirmer par un humain)

**Résumé.** L'incident INC-909 sur fraud-api présente un taux d'erreur 5xx élevé sans aucune preuve disponible dans la fenêtre d'analyse : pas de logs, pas de changements détectés, pas de métriques de ressources, ni de lignée de modèle MLflow (CTX-INC-909). Il est nécessaire de collecter les logs applicatifs, l'historique des déploiements, les métriques de ressources et la version du modèle pour avancer dans le diagnostic.

## Chronologie
- `2026-10-08T18:00:00Z` [A1] **INC-909-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.26 (baseline 0.002)

## Hypothèses classées

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-909 — 0 faits, 4 donnée(s) manquante(s), 0 point(s) de vigilance, cohérence OK
**Statut agent :** INSUFFICIENT_EVIDENCE · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)