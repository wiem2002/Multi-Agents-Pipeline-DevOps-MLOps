# Rapport d'incident INC-709 — prediction-api
**Sévérité :** SEV3 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** Une régression de code est suspectée suite au déploiement DEP-764 qui a modifié la fonction build_features, causant des erreurs AttributeError 'NoneType' object has no attribute 'predict_proba' (LOG-113, LOG-189, LOG-221). Le diff du déploiement montre un changement de signature non mis à jour (GIT-330) et les erreurs sont concentrées sur le chemin de requête sans affecter le démarrage des workers (EVT-186). Les hypothèses de problème de données ou de conflit de dépendances sont moins soutenues.

## Chronologie
- `2026-10-09T11:15:00Z` [deploy] **DEP-764** — Deployment D-548 commit 943dcd: lazy model loading in build_features
- `2026-10-09T11:22:00Z` [log] **LOG-113** — ERROR AttributeError: 'NoneType' object has no attribute 'predict_proba' in build_features()
- `2026-10-09T11:29:00Z` [log] **EVT-186** — ERROR TypeError / AttributeError only on the request path, all workers boot normally
- `2026-10-09T11:29:00Z` [deploy] **GIT-330** — git show of the last deployment: refactor changed a function signature; callers not updated
- `2026-10-09T11:30:00Z` [log (fenêtre)] **LOG-189** — ERROR AttributeError: 'NoneType' object has no attribute 'predict_proba' in build_features()
- `2026-10-09T11:30:00Z` [log (fenêtre)] **LOG-221** — ERROR AttributeError: 'NoneType' object has no attribute 'predict_proba' in build_features()
- `2026-10-09T11:30:00Z` [A1] **INC-709-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.25 (baseline 0.002)

## Hypothèses classées
1. **CODE_REGRESSION** (soutien 0.84) — Régression de code suspectée suite au déploiement DEP-764 modifiant build_features (suspecté)
   - Preuves : DEP-764, LOG-113, LOG-189, LOG-221, EVT-186, GIT-330
   - Vérifications suivantes : memory_history; feature_schema_diff
2. **DATA_ISSUE** (soutien 0.08) — Problème de données ou désalignement du schéma de features suspecté (suspecté)
   - Preuves : LOG-113, LOG-189, LOG-221
   - Vérifications suivantes : memory_history; feature_schema_diff
3. **DEPENDENCY_CONFLICT** (soutien 0.08) — Conflit de dépendances pip possible lors du build (suspecté)
   - Preuves : DEP-764
   - Vérifications suivantes : —

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-709 — 6 faits, 2 donnée(s) manquante(s), 1 point(s) de vigilance, cohérence OK
**Preuves ciblées collectées (B02) :** worker_error_split, code_diff · verdict TOO_CLOSE (marge 0.22) → CLEAR_LEADER (marge 0.76)
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)