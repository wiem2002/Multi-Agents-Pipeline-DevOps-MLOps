# Rapport d'incident INC-328 — reco-batch
**Sévérité :** SEV2 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** Le déploiement DEP-822 a renommé un paramètre dans la fonction score_batch sans mise à jour complète, causant des erreurs TypeError indiquées dans les logs (LOG-109, LOG-203) et soutenues par la répartition des erreurs par worker (EVT-256). La mémoire node est normale, ce qui affaiblit l'hypothèse de saturation. Prochaines vérifications recommandées : lire le diff du code du déploiement et analyser les logs détaillés des workers.

## Chronologie
- `2026-10-01T13:36:00Z` [deploy] **DEP-822** — Deployment D-761 commit 7e525f: refactor score_batch signature (rename window -> lookback)
- `2026-10-01T13:38:00Z` [log] **LOG-109** — ERROR TypeError: score_batch() got an unexpected keyword argument 'window'
- `2026-10-01T13:40:00Z` [metric] **MET-702** — node memory usage 64% (normal range 55-70%)
- `2026-10-01T13:43:00Z` [log] **LOG-086** — ERROR request_id=51228 POST /predict status=503 upstream worker unavailable
- `2026-10-01T13:44:00Z` [log] **EVT-256** — ERROR TypeError / AttributeError only on the request path, all workers boot normally
- `2026-10-01T13:45:00Z` [log (fenêtre)] **LOG-203** — ERROR TypeError: score_batch() got an unexpected keyword argument 'window'
- `2026-10-01T13:45:00Z` [log (fenêtre)] **LOG-160** — ERROR request_id=51228 POST /predict status=503 upstream worker unavailable
- `2026-10-01T13:45:00Z` [A1] **INC-328-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.35 (baseline 0.002)

## Hypothèses classées
1. **CODE_REGRESSION** (soutien 0.72) — Refactor du déploiement DEP-822 a renommé un paramètre dans score_batch sans mise à jour complète, causant TypeError (suspecté)
   - Preuves : DEP-822, LOG-109, LOG-203, EVT-256
   - Vérifications suivantes : code_diff
2. **RESOURCE_EXHAUSTION** (soutien 0.14) — Erreur 503 et worker indisponible pourraient indiquer saturation ou indisponibilité des ressources, malgré mémoire normale (suspecté)
   - Preuves : LOG-086, LOG-160, MET-702
   - Vérifications suivantes : pod_events

**Incidents similaires (mémoire) :** INC-034

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-328 — 6 faits, 1 donnée(s) manquante(s), 2 point(s) de vigilance, cohérence OK
**Preuves ciblées collectées (B02) :** worker_error_split · verdict TOO_CLOSE (marge 0.26) → CLEAR_LEADER (marge 0.58)
**Procédures à suivre (RAG) :** RB-CODE-03
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)