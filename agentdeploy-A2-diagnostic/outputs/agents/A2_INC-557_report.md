# Rapport d'incident INC-557 — fraud-api
**Sévérité :** SEV2 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** Le diagnostic principal suspecte un conflit de version de la bibliothèque scikit-learn suite au déploiement DEP-613, causant des erreurs ModuleNotFoundError sur un module privé sklearn (LOG-123) et des warnings d'incohérence de version (LOG-084). Ces erreurs empêchent le démarrage des workers et provoquent les erreurs 503 observées. Ce scénario est similaire à l'incident CI-087 et documenté dans le runbook RB-DEP-02. Les vérifications recommandées sont de comparer les versions de scikit-learn dans l'image déployée et celle utilisée pour entraîner le modèle.

## Chronologie
- `2026-10-13T18:48:00Z` [deploy] **DEP-613** — Deployment D-222 commit 746614: requirements.txt scikit-learn==1.2.2 -> scikit-learn>=1.3
- `2026-10-13T18:50:00Z` [log] **LOG-084** — WARNING InconsistentVersionWarning: Trying to unpickle estimator from version 1.2.2 when using version 1.4.2
- `2026-10-13T18:55:00Z` [metric] **MET-111** — node memory usage 63% (normal range 55-70%)
- `2026-10-13T18:57:00Z` [log] **LOG-123** — ERROR Worker failed to boot: ModuleNotFoundError: No module named 'sklearn.ensemble._hist_gradient_boosting.loss'
- `2026-10-13T18:58:00Z` [log] **LOG-081** — ERROR request_id=59153 POST /predict status=503 upstream worker unavailable
- `2026-10-13T19:00:00Z` [A1] **INC-557-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.18 (baseline 0.002)

## Hypothèses classées
1. **DEPENDENCY_CONFLICT** (soutien 0.81) — Conflit de version scikit-learn entre entraînement et production causant des erreurs de module manquant et échec de démarrage des workers (suspecté)
   - Preuves : DEP-613, LOG-084, LOG-123
   - Vérifications suivantes : image_packages
2. **CODE_REGRESSION** (soutien 0.11) — Régression dans le code applicatif provoquant des erreurs 503 (à vérifier)
   - Preuves : LOG-081
   - Vérifications suivantes : code_diff
3. **RESOURCE_EXHAUSTION** (soutien 0.08) — Saturation mémoire ou ressource insuffisante provoquant indisponibilité des workers (à vérifier)
   - Preuves : MET-111
   - Vérifications suivantes : memory_history

**Incidents similaires (mémoire) :** CI-087

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Graphe causal candidat (B01) :** branche la plus forte DEP-613 → H1 → LOG-123 → INC-557-ALERT (force 0.54) · fichier outputs/agents/A2_INC-557_causal_graph.svg
**Procédures à suivre (RAG) :** RB-DEP-02
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)