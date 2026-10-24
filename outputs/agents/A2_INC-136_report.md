# Rapport d'incident INC-136 — fraud-api
**Sévérité :** SEV2 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** L'incident INC-136 sur fraud-api est très probablement dû à un conflit de dépendance causé par la mise à jour de scikit-learn de la version 1.2.2 à >=1.3 lors du déploiement DEP-293. Ce changement a provoqué des erreurs ModuleNotFoundError sur un module privé sklearn.ensemble._gb_losses (LOG-139, LOG-150, LOG-248) et des warnings d'incohérence de version au dé-pickling (LOG-117), entraînant des redémarrages de pods et des erreurs 503 upstream worker unavailable (LOG-118, LOG-166). La mémoire node normale (MET-649) affaiblit une cause par saturation. Un incident similaire CI-087 et le runbook RB-DEP-02 confirment ce scénario. Prochaine vérification recommandée : comparer les versions de scikit-learn utilisées pour l'entraînement et le déploiement, et envisager un re-entraînement ou un verrouillage de version.

## Chronologie
- `2026-10-07T17:33:00Z` [deploy] **DEP-293** — Deployment D-435 commit bfef43: requirements.txt scikit-learn==1.2.2 -> scikit-learn>=1.3
- `2026-10-07T17:34:00Z` [log] **LOG-139** — ERROR Worker failed to boot: ModuleNotFoundError: No module named 'sklearn.ensemble._gb_losses'
- `2026-10-07T17:37:00Z` [log] **LOG-118** — ERROR request_id=97620 POST /predict status=503 upstream worker unavailable
- `2026-10-07T17:40:00Z` [log] **LOG-117** — WARNING InconsistentVersionWarning: Trying to unpickle estimator from version 1.2.2 when using version 1.4.2
- `2026-10-07T17:45:00Z` [log (fenêtre)] **LOG-150** — ERROR Worker failed to boot: ModuleNotFoundError: No module named 'sklearn.ensemble._gb_losses'
- `2026-10-07T17:45:00Z` [log (fenêtre)] **LOG-166** — ERROR request_id=97620 POST /predict status=503 upstream worker unavailable
- `2026-10-07T17:45:00Z` [log (fenêtre)] **LOG-248** — ERROR Worker failed to boot: ModuleNotFoundError: No module named 'sklearn.ensemble._gb_losses'
- `2026-10-07T17:45:00Z` [A1] **INC-136-DETECT** — A1 AnomalyEvent: pod_restarts=17 (baseline 0)

## Hypothèses classées
1. **DEPENDENCY_CONFLICT** (soutien 0.94) — Conflit de dépendance suspecté suite à la mise à jour de scikit-learn de 1.2.2 à >=1.3, causant des erreurs ModuleNotFoundError et des redémarrages de pods (suspecté)
   - Preuves : DEP-293, LOG-117, LOG-118, LOG-139, LOG-150, LOG-166, LOG-248
   - Vérifications suivantes : image_packages; code_diff
2. **CONFIG_ERROR** (soutien 0.06) — Erreur de configuration possible, par exemple variable d'environnement ou chemin manquant, pouvant causer des erreurs au démarrage (suspecté)
   - Preuves : LOG-118, LOG-139
   - Vérifications suivantes : config_diff

**Incidents similaires (mémoire) :** CI-087

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-136 — 10 faits, 0 donnée(s) manquante(s), 3 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte DEP-293 → H1 → LOG-117 → INC-136-ALERT (force 0.63) · fichier outputs/agents/A2_INC-136_causal_graph.svg
**Procédures à suivre (RAG) :** RB-DEP-02
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)