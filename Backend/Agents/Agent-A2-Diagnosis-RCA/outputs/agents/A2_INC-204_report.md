# Rapport d'incident INC-204 — reco-batch
**Sévérité :** SEV3 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** reco-batch : error_rate_5xx à 0.06 (normal 0.002). Hypothèse principale, à confirmer : Un changement de configuration (variable, chemin ou secret) a cassé le démarrage du service (suspecté) (CFG-809, LOG-169). Prochaine vérification : comparer les valeurs Helm / ConfigMap / Secret avant et après le changement de configuration.

## Chronologie
- `2026-10-11T13:19:00Z` [log] **LOG-169** — ERROR pydantic_core.ValidationError: 1 validation error for Settings REDIS_URL Field required
- `2026-10-11T13:21:00Z` [config] **CFG-809** — Secret reco-batch-env r47 rotated: REDIS_URL key renamed to REDIS_DSN
- `2026-10-11T13:30:00Z` [A1] **INC-204-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.06 (baseline 0.002)

## Hypothèses classées
1. **CONFIG_ERROR** (soutien 1.0) — Un changement de configuration (variable, chemin ou secret) a cassé le démarrage du service (suspecté)
   - Preuves : CFG-809, LOG-169
   - Vérifications suivantes : comparer les valeurs Helm / ConfigMap / Secret avant et après le changement de configuration; lire les variables d'environnement attendues par le code de démarrage

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-204 — 7 faits, 1 donnée(s) manquante(s), 3 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte CFG-809 → H1 → LOG-169 → INC-204-ALERT (force 0.69) · fichier outputs/agents/A2_INC-204_causal_graph.svg
**Procédures à suivre (RAG) :** RB-CFG-01
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)