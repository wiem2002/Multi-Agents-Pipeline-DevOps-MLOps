# Rapport d'incident INC-042 — prediction-api
**Sévérité :** SEV2 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** L'incident INC-042 sur prediction-api est très probablement dû à un conflit de version de la bibliothèque scikit-learn suite au déploiement DEP-311 (suspecté). Ce déploiement a changé scikit-learn de 1.2.2 à >=1.3, causant des erreurs ModuleNotFoundError sur un module privé sklearn.ensemble._gb_losses (LOG-122, LOG-124) et un avertissement d'incohérence de version lors du dépickle d'un estimateur (LOG-181). Ces erreurs ont empêché le démarrage des workers, générant des erreurs 503 upstream (LOG-125, LOG-127). La mémoire node est normale (MET-07), ce qui affaiblit l'hypothèse de saturation. Un incident similaire CI-087 et les runbooks RB-DEP-02 et RB-DEP-03 confirment ce scénario. Prochaines vérifications recommandées : comparer les versions scikit-learn dans l'image déployée et celle utilisée pour entraîner le modèle MLflow.

## Chronologie
- `2026-10-15T10:46:00Z` [deploy] **DEP-311** — Deployment D-311 commit abc123: requirements.txt scikit-learn==1.2.2 -> scikit-learn>=1.3
- `2026-10-15T10:49:00Z` [log] **LOG-122** — ERROR Worker failed to boot: ModuleNotFoundError: No module named 'sklearn.ensemble._gb_losses'
- `2026-10-15T10:50:00Z` [log] **LOG-125** — ERROR request_id=55120 POST /predict status=503 upstream worker unavailable
- `2026-10-15T10:51:00Z` [log] **LOG-181** — WARNING InconsistentVersionWarning: Trying to unpickle estimator from version 1.2.2 when using version 1.5.2
- `2026-10-15T11:00:00Z` [log (fenêtre)] **LOG-124** — ERROR Worker failed to boot: ModuleNotFoundError: No module named 'sklearn.ensemble._gb_losses'
- `2026-10-15T11:00:00Z` [log (fenêtre)] **LOG-127** — ERROR request_id=55121 POST /predict status=503 upstream worker unavailable
- `2026-10-15T11:00:00Z` [A1] **INC-042-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.31 (baseline 0.002)

## Hypothèses classées
1. **DEPENDENCY_CONFLICT** (soutien 0.75) — Conflit de version scikit-learn suite au déploiement DEP-311, causant l'erreur ModuleNotFoundError et l'échec des workers (suspecté)
   - Preuves : DEP-311, LOG-122, LOG-124, LOG-125, LOG-181
   - Vérifications suivantes : image_packages; code_diff
2. **CODE_REGRESSION** (soutien 0.19) — Régression de code introduite par le déploiement, provoquant l'erreur de démarrage des workers (suspecté)
   - Preuves : DEP-311, LOG-122, LOG-125
   - Vérifications suivantes : code_diff
3. **RESOURCE_EXHAUSTION** (soutien 0.05) — Saturation mémoire ou CPU causant indisponibilité des workers et erreurs 503 (suspecté)
   - Preuves : LOG-125, LOG-127
   - Vérifications suivantes : memory_history

**Incidents similaires (mémoire) :** CI-087

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-042 — 9 faits, 0 donnée(s) manquante(s), 2 point(s) de vigilance, cohérence OK
**Procédures à suivre (RAG) :** RB-DEP-02, RB-DEP-03
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)