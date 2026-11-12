# Rapport d'incident INC-486 — ranking-api
**Sévérité :** SEV3 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** L'incident INC-486 sur ranking-api est très probablement dû à une erreur de configuration suite au renommage de la clé REDIS_URL en REDIS_DSN dans le secret ranking-api-env (CFG-218). Cette modification n'a pas été propagée dans la configuration du service, provoquant des erreurs de validation pydantic_core indiquant l'absence du champ REDIS_URL (LOG-121, LOG-168, LOG-226) et des erreurs 503 upstream worker unavailable (LOG-171, LOG-207). La métrique mémoire normale (MET-298) affaiblit une saturation. Prochaine vérification recommandée : comparer la configuration effective du service avec le secret actuel pour valider la propagation du renommage.

## Chronologie
- `2026-10-19T09:45:00Z` [config] **CFG-218** — Secret ranking-api-env r29 rotated: REDIS_URL key renamed to REDIS_DSN
- `2026-10-19T09:53:00Z` [log] **LOG-121** — ERROR pydantic_core.ValidationError: 1 validation error for Settings REDIS_URL Field required
- `2026-10-19T09:53:00Z` [log] **LOG-171** — ERROR request_id=33745 POST /predict status=503 upstream worker unavailable
- `2026-10-19T10:00:00Z` [log (fenêtre)] **LOG-168** — ERROR pydantic_core.ValidationError: 1 validation error for Settings REDIS_URL Field required
- `2026-10-19T10:00:00Z` [log (fenêtre)] **LOG-226** — ERROR pydantic_core.ValidationError: 1 validation error for Settings REDIS_URL Field required
- `2026-10-19T10:00:00Z` [log (fenêtre)] **LOG-207** — ERROR request_id=33745 POST /predict status=503 upstream worker unavailable
- `2026-10-19T10:00:00Z` [A1] **INC-486-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.14 (baseline 0.002)

## Hypothèses classées
1. **CONFIG_ERROR** (soutien 0.75) — Renommage de la clé REDIS_URL en REDIS_DSN dans le secret non propagé dans la configuration du service (suspecté)
   - Preuves : CFG-218, LOG-121, LOG-168, LOG-226
   - Vérifications suivantes : config_diff
2. **DEPENDENCY_CONFLICT** (soutien 0.19) — Conflit ou régression dans les dépendances Python provoquant une erreur de validation pydantic_core (suspecté)
   - Preuves : LOG-121, LOG-168, LOG-226
   - Vérifications suivantes : code_diff
3. **INFRA_OUTAGE** (soutien 0.07) — Saturation ou indisponibilité de Redis provoquant des erreurs 503 upstream worker unavailable (suspecté)
   - Preuves : LOG-171, LOG-207
   - Vérifications suivantes : pod_events

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-486 — 7 faits, 1 donnée(s) manquante(s), 1 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte CFG-218 → H1 → LOG-121 → INC-486-ALERT (force 0.46) · fichier outputs/agents/A2_INC-486_causal_graph.svg
**Procédures à suivre (RAG) :** RB-CFG-01, RB-DEP-03, RB-INF-07
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)