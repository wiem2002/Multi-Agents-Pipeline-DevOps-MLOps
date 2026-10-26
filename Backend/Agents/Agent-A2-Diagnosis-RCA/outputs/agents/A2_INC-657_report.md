# Rapport d'incident INC-657 — reco-batch
**Sévérité :** SEV2 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** L'incident INC-657 sur le service reco-batch en staging est probablement dû à une exhaustion des ressources mémoire. Le déploiement DEP-544 a augmenté la taille du modèle reco-als de 180MB à 1.4GB par worker, ce qui a conduit à une saturation mémoire et des erreurs OOMKilled (LOG-101, LOG-108) avec une utilisation mémoire proche de la limite (MET-469). Ces symptômes expliquent les redémarrages de pods et les erreurs 503 observées (LOG-166, LOG-247). Une configuration mémoire insuffisante pour la nouvelle taille du modèle est une hypothèse secondaire à vérifier. Prochaines vérifications recommandées : comparer la configuration mémoire du conteneur avant et après déploiement, analyser la lignée du modèle pour vérifier la taille et usage mémoire.

## Chronologie
- `2026-10-01T10:26:00Z` [deploy] **DEP-544** — Deployment D-365 config change: model reco-als v16 size 180MB -> 1.4GB loaded per worker
- `2026-10-01T10:37:00Z` [log] **LOG-101** — ERROR worker 1 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-01T10:37:00Z` [metric] **MET-469** — container memory usage 98% of limit
- `2026-10-01T10:45:00Z` [log (fenêtre)] **LOG-108** — ERROR worker 1 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-01T10:45:00Z` [A1] **INC-657-DETECT** — A1 AnomalyEvent: pod_restarts=19 (baseline 0)

## Hypothèses classées
1. **RESOURCE_EXHAUSTION** (soutien 0.56) — augmentation de la taille du modèle reco-als (DEP-544) a provoqué une saturation mémoire et des OOMKilled (suspecté)
   - Preuves : DEP-544, LOG-101, LOG-108, MET-469
   - Vérifications suivantes : config_diff; feature_schema_diff
2. **CONFIG_ERROR** (soutien 0.24) — configuration mémoire du conteneur insuffisante pour la nouvelle taille du modèle (DEP-544) causant des redémarrages (suspecté)
   - Preuves : DEP-544, LOG-101, LOG-108
   - Vérifications suivantes : config_diff

**Incidents similaires (mémoire) :** INC-019

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-657 — 6 faits, 1 donnée(s) manquante(s), 0 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte DEP-544 → H1 → LOG-101 → INC-657-ALERT (force 0.3) · fichier outputs/agents/A2_INC-657_causal_graph.svg
**Procédures à suivre (RAG) :** RB-INF-04, RB-INF-02
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)