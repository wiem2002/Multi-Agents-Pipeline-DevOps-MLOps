# Rapport d'incident INC-768 — prediction-api
**Sévérité :** SEV2 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** Le redémarrage massif des pods du service prediction-api (INC-768) est suspecté d'être causé par une saturation mémoire du container suite au déploiement d'un modèle beaucoup plus volumineux (DEP-463). Les erreurs OOMKilled sur le worker 5 (LOG-165, LOG-191) et l'utilisation mémoire élevée du container (MET-332) soutiennent cette hypothèse. Une incompatibilité de dépendances provoquant des erreurs 503 est moins probable, car la mémoire du nœud reste normale (MET-577). La piste d'un problème d'infrastructure (espace disque) est également moins soutenue. Prochaines vérifications recommandées : comparer la consommation mémoire avant/après déploiement, vérifier la configuration des limites mémoire des containers.

## Chronologie
- `2026-10-16T10:44:00Z` [deploy] **DEP-463** — Deployment D-277 config change: model churn-xgb v15 size 180MB -> 1.4GB loaded per worker
- `2026-10-16T10:53:00Z` [log] **LOG-165** — ERROR worker 5 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-16T10:53:00Z` [metric] **MET-332** — container memory usage 96% of limit
- `2026-10-16T10:53:00Z` [log] **LOG-086** — ERROR request_id=81045 POST /predict status=503 upstream worker unavailable
- `2026-10-16T11:00:00Z` [log (fenêtre)] **LOG-191** — ERROR worker 5 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-16T11:00:00Z` [log (fenêtre)] **LOG-129** — ERROR request_id=81045 POST /predict status=503 upstream worker unavailable
- `2026-10-16T11:00:00Z` [A1] **INC-768-DETECT** — A1 AnomalyEvent: pod_restarts=20 (baseline 0)

## Hypothèses classées
1. **RESOURCE_EXHAUSTION** (soutien 0.78) — Le déploiement du modèle plus volumineux (DEP-463) a provoqué une saturation mémoire du container, causant des OOMKilled et redémarrages (suspecté)
   - Preuves : DEP-463, LOG-165, LOG-191, MET-332
   - Vérifications suivantes : memory_history; config_diff
2. **DEPENDENCY_CONFLICT** (soutien 0.16) — Un conflit de dépendances ou incompatibilité de version du modèle déployé (DEP-463) provoque des erreurs 503 upstream worker unavailable (suspecté)
   - Preuves : DEP-463, LOG-086, LOG-129
   - Vérifications suivantes : code_diff
3. **INFRA_OUTAGE** (soutien 0.06) — Un problème d'infrastructure comme un manque d'espace disque sur un runner CI pourrait causer des évictions ou redémarrages (suspecté)
   - Preuves : LOG-165, LOG-191
   - Vérifications suivantes : pod_events

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-768 — 7 faits, 1 donnée(s) manquante(s), 2 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte DEP-463 → H1 → LOG-165 → INC-768-ALERT (force 0.46) · fichier outputs/agents/A2_INC-768_causal_graph.svg
**Procédures à suivre (RAG) :** RB-DEP-02, RB-INF-09, RB-BUDGET-01
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)