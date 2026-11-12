# Rapport d'incident INC-105 — ranking-api
**Sévérité :** SEV2 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** L'incident INC-105 sur ranking-api est très probablement dû à une erreur de configuration suite à la rotation du secret ranking-api-env qui a renommé la clé REDIS_URL en REDIS_DSN (CFG-220). Cette modification a causé une validation pydantic échouée sur le champ REDIS_URL requis (LOG-171, LOG-221), entraînant des redémarrages de pods et erreurs 503. Une saturation Redis est suspectée mais moins soutenue (LOG-163, LOG-243, MET-448). La prochaine vérification recommandée est de comparer la configuration attendue avec la configuration effective en production.

## Chronologie
- `2026-10-13T12:36:00Z` [config] **CFG-220** — Secret ranking-api-env r66 rotated: REDIS_URL key renamed to REDIS_DSN
- `2026-10-13T12:38:00Z` [metric] **MET-448** — node memory usage 58% (normal range 55-70%)
- `2026-10-13T12:41:00Z` [log] **LOG-171** — ERROR pydantic_core.ValidationError: 1 validation error for Settings REDIS_URL Field required
- `2026-10-13T12:41:00Z` [log] **LOG-163** — ERROR request_id=13814 POST /predict status=503 upstream worker unavailable
- `2026-10-13T12:45:00Z` [log (fenêtre)] **LOG-221** — ERROR pydantic_core.ValidationError: 1 validation error for Settings REDIS_URL Field required
- `2026-10-13T12:45:00Z` [log (fenêtre)] **LOG-243** — ERROR request_id=13814 POST /predict status=503 upstream worker unavailable
- `2026-10-13T12:45:00Z` [A1] **INC-105-DETECT** — A1 AnomalyEvent: pod_restarts=14 (baseline 0)

## Hypothèses classées
1. **CONFIG_ERROR** (soutien 0.59) — La rotation du secret a renommé la clé REDIS_URL en REDIS_DSN, causant une erreur de configuration et validation échouée (suspecté)
   - Preuves : CFG-220, LOG-171, LOG-221
   - Vérifications suivantes : config_diff
2. **INFRA_OUTAGE** (soutien 0.29) — Une saturation ou indisponibilité de Redis cause des erreurs 503 upstream worker unavailable (suspecté)
   - Preuves : LOG-163, LOG-243, MET-448
   - Vérifications suivantes : pod_events
3. **DEPENDENCY_CONFLICT** (soutien 0.12) — Un conflit de dépendance ou mise à jour de librairie a provoqué une erreur de validation pydantic (suspecté)
   - Preuves : LOG-171, LOG-221
   - Vérifications suivantes : —

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-105 — 6 faits, 1 donnée(s) manquante(s), 1 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte CFG-220 → H1 → LOG-171 → INC-105-ALERT (force 0.44) · fichier outputs/agents/A2_INC-105_causal_graph.svg
**Procédures à suivre (RAG) :** RB-CFG-01
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)