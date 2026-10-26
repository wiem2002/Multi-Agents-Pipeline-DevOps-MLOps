# Rapport d'incident INC-888 — prediction-api
**Sévérité :** SEV2 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** L'incident INC-888 sur prediction-api est très probablement dû à une régression de code introduite par un refactor du déploiement DEP-919 qui a modifié la signature de la fonction postprocess (renommage de l'argument window en lookback) sans mise à jour complète, causant un TypeError (LOG-096, LOG-167, EVT-222). Les erreurs 503 observées (LOG-130, LOG-191) sont secondaires et liées à l'indisponibilité des workers, mais ne sont pas la cause principale. Prochaine vérification recommandée : lire le diff complet du déploiement pour confirmer la modification de signature.

## Chronologie
- `2026-10-10T18:20:00Z` [log] **LOG-096** — ERROR TypeError: postprocess() got an unexpected keyword argument 'window'
- `2026-10-10T18:22:00Z` [deploy] **DEP-919** — Deployment D-950 commit 9c36b0: refactor postprocess signature (rename window -> lookback)
- `2026-10-10T18:28:00Z` [log] **LOG-130** — ERROR request_id=27944 POST /predict status=503 upstream worker unavailable
- `2026-10-10T18:29:00Z` [log] **EVT-222** — ERROR TypeError / AttributeError only on the request path, all workers boot normally
- `2026-10-10T18:30:00Z` [log (fenêtre)] **LOG-167** — ERROR TypeError: postprocess() got an unexpected keyword argument 'window'
- `2026-10-10T18:30:00Z` [log (fenêtre)] **LOG-191** — ERROR request_id=27944 POST /predict status=503 upstream worker unavailable
- `2026-10-10T18:30:00Z` [A1] **INC-888-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.39 (baseline 0.002)

## Hypothèses classées
1. **CODE_REGRESSION** (soutien 0.8) — Un refactor du code a modifié la signature de la fonction postprocess sans mise à jour complète, causant un TypeError (suspecté)
   - Preuves : DEP-919, LOG-096, LOG-167, EVT-222
   - Vérifications suivantes : code_diff
2. **CONFIG_ERROR** (soutien 0.13) — Une erreur de configuration pourrait causer l'échec des workers et les erreurs 503 (suspecté)
   - Preuves : LOG-130, LOG-191
   - Vérifications suivantes : pod_events
3. **RESOURCE_EXHAUSTION** (soutien 0.07) — Les erreurs 503 sont causées par une indisponibilité des workers liée à une saturation des ressources (suspecté)
   - Preuves : LOG-130, LOG-191
   - Vérifications suivantes : pod_events

**Incidents similaires (mémoire) :** INC-034

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-888 — 5 faits, 2 donnée(s) manquante(s), 1 point(s) de vigilance, cohérence OK
**Preuves ciblées collectées (B02) :** worker_error_split · verdict CLEAR_LEADER (marge 0.52) → CLEAR_LEADER (marge 0.67)
**Graphe causal candidat (B01) :** branche la plus forte DEP-919 → H1 → LOG-096 → INC-888-ALERT (force 0.49) · fichier outputs/agents/A2_INC-888_causal_graph.svg
**Procédures à suivre (RAG) :** RB-CODE-03
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)