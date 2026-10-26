# Rapport d'incident INC-126 — reco-batch
**Sévérité :** SEV3 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** L'incident INC-126 sur le service reco-batch est très probablement dû à une saturation mémoire du container suite à l'augmentation du batch_size lors du déploiement DEP-124. Cette hypothèse est soutenue par les erreurs OOMKilled sur les workers (LOG-138, LOG-189), la mémoire container proche de sa limite (MET-414) et les erreurs 503 upstream worker unavailable (LOG-086, LOG-163). Une erreur de configuration liée au batch_size est aussi suspectée mais moins soutenue. Une incompatibilité de dépendances est peu probable compte tenu des métriques normales du nœud (MET-700). Prochaines vérifications recommandées : comparer la configuration mémoire avant/après déploiement, analyser la consommation mémoire des workers en détail.

## Chronologie
- `2026-10-15T11:41:00Z` [deploy] **DEP-124** — Deployment D-948 config change: batch_size 256 -> 1024
- `2026-10-15T11:51:00Z` [log] **LOG-138** — ERROR worker 3 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-15T11:52:00Z` [log] **LOG-086** — ERROR request_id=23598 POST /predict status=503 upstream worker unavailable
- `2026-10-15T11:57:00Z` [metric] **MET-414** — container memory usage 97% of limit
- `2026-10-15T12:00:00Z` [log (fenêtre)] **LOG-163** — ERROR request_id=23598 POST /predict status=503 upstream worker unavailable
- `2026-10-15T12:00:00Z` [log (fenêtre)] **LOG-189** — ERROR worker 3 Killed: container exceeded memory limit (OOMKilled)
- `2026-10-15T12:00:00Z` [A1] **INC-126-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.08 (baseline 0.002)

## Hypothèses classées
1. **RESOURCE_EXHAUSTION** (soutien 0.71) — Saturation mémoire container causée par l'augmentation du batch_size lors du déploiement (suspecté)
   - Preuves : DEP-124, LOG-086, LOG-138, LOG-163, LOG-189, MET-414
   - Vérifications suivantes : memory_history; config_diff
2. **CONFIG_ERROR** (soutien 0.25) — Erreur de configuration liée au changement batch_size trop élevé (suspecté)
   - Preuves : DEP-124, LOG-138, LOG-189
   - Vérifications suivantes : config_diff
3. **DEPENDENCY_CONFLICT** (soutien 0.04) — Conflit de dépendances ou incompatibilité de version provoquant l'indisponibilité des workers (suspecté)
   - Preuves : LOG-086, LOG-163
   - Vérifications suivantes : image_packages

**Incidents similaires (mémoire) :** INC-019

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-126 — 7 faits, 1 donnée(s) manquante(s), 2 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte DEP-124 → H1 → LOG-138 → INC-126-ALERT (force 0.38) · fichier outputs/agents/A2_INC-126_causal_graph.svg
**Procédures à suivre (RAG) :** RB-INF-04, RB-DEP-02, RB-INF-02
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)