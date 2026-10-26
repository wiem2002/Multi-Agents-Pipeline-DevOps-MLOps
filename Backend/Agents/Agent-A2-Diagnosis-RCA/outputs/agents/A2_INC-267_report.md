# Rapport d'incident INC-267 — reco-batch
**Sévérité :** SEV3 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** L'incident INC-267 sur le service reco-batch est très probablement dû à un conflit de dépendance causé par la montée de version de scikit-learn dans le déploiement DEP-900, incompatible avec le modèle picklé avec une version antérieure (MLflow run 37). Cette incompatibilité provoque des erreurs de démarrage des workers (ModuleNotFoundError LOG-111, LOG-210) et des warnings d'incohérence de version (LOG-094), conduisant à des erreurs 503 upstream worker unavailable (LOG-165). La mémoire node est normale (MET-967), ce qui affaiblit l'hypothèse de saturation. Prochaine vérification recommandée : comparer la version de scikit-learn utilisée pour entraîner le modèle et celle dans l'image déployée.

## Chronologie
- `2026-10-08T14:44:00Z` [deploy] **DEP-900** — Deployment D-562 commit 4dc893: requirements.txt scikit-learn==1.1.3 -> scikit-learn>=1.3
- `2026-10-08T14:53:00Z` [log] **LOG-111** — ERROR Worker failed to boot: ModuleNotFoundError: No module named 'sklearn.ensemble._gb_losses'
- `2026-10-08T14:53:00Z` [log] **LOG-165** — ERROR request_id=35639 POST /predict status=503 upstream worker unavailable
- `2026-10-08T14:54:00Z` [log] **LOG-094** — WARNING InconsistentVersionWarning: Trying to unpickle estimator from version 1.1.3 when using version 1.4.2
- `2026-10-08T15:00:00Z` [log (fenêtre)] **LOG-210** — ERROR Worker failed to boot: ModuleNotFoundError: No module named 'sklearn.ensemble._gb_losses'
- `2026-10-08T15:00:00Z` [A1] **INC-267-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.27 (baseline 0.002)

## Hypothèses classées
1. **DEPENDENCY_CONFLICT** (soutien 0.82) — Montée de version de scikit-learn dans le déploiement (DEP-900) incompatible avec le modèle picklé avec une version antérieure, causant des erreurs de démarrage de worker et 503 (suspecté)
   - Preuves : DEP-900, LOG-094, LOG-111, LOG-165, LOG-210
   - Vérifications suivantes : mlflow
2. **CONFIG_ERROR** (soutien 0.15) — Erreur de configuration possible non détectée (ex. variable d'environnement ou chemin manquant) causant l'échec du démarrage des workers (suspecté)
   - Preuves : LOG-111, LOG-165
   - Vérifications suivantes : config_diff
3. **RESOURCE_EXHAUSTION** (soutien 0.04) — Saturation mémoire ou CPU causant indisponibilité des workers et erreurs 503 (suspecté)
   - Preuves : LOG-165
   - Vérifications suivantes : memory_history

**Incidents similaires (mémoire) :** CI-087

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-267 — 9 faits, 0 donnée(s) manquante(s), 3 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte DEP-900 → H1 → LOG-094 → INC-267-ALERT (force 0.48) · fichier outputs/agents/A2_INC-267_causal_graph.svg
**Procédures à suivre (RAG) :** RB-DEP-02, PM-CI-087
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)