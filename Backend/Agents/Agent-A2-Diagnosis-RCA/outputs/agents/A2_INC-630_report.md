# Rapport d'incident INC-630 — prediction-api
**Sévérité :** SEV2 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** Le service prediction-api en staging présente des redémarrages de pods liés à une erreur de configuration suspectée : la clé REDIS_URL a été renommée en REDIS_DSN dans un secret (CFG-361), causant une ValidationError Pydantic indiquant que REDIS_URL est requis (LOG-164, LOG-169). Cette erreur de configuration est la cause la plus probable des erreurs 503 et des redémarrages. Les hypothèses alternatives de conflit de dépendance ou de saturation Redis sont moins soutenues par les preuves. Prochaine vérification recommandée : comparer la configuration attendue par le service avec le secret actuel.

## Chronologie
- `2026-10-01T15:31:00Z` [config] **CFG-361** — Secret prediction-api-env r98 rotated: REDIS_URL key renamed to REDIS_DSN
- `2026-10-01T15:36:00Z` [log] **LOG-164** — ERROR pydantic_core.ValidationError: 1 validation error for Settings REDIS_URL Field required
- `2026-10-01T15:40:00Z` [log] **LOG-096** — ERROR request_id=52443 POST /predict status=503 upstream worker unavailable
- `2026-10-01T15:45:00Z` [log (fenêtre)] **LOG-169** — ERROR pydantic_core.ValidationError: 1 validation error for Settings REDIS_URL Field required
- `2026-10-01T15:45:00Z` [log (fenêtre)] **LOG-213** — ERROR request_id=52443 POST /predict status=503 upstream worker unavailable
- `2026-10-01T15:45:00Z` [A1] **INC-630-DETECT** — A1 AnomalyEvent: pod_restarts=11 (baseline 0)

## Hypothèses classées
1. **CONFIG_ERROR** (soutien 0.81) — Renommage de la clé REDIS_URL en REDIS_DSN dans le secret, causant une ValidationError sur le champ REDIS_URL requis (suspecté)
   - Preuves : CFG-361, LOG-164, LOG-169
   - Vérifications suivantes : config_diff
2. **DEPENDENCY_CONFLICT** (soutien 0.09) — Conflit de dépendance ou version causant l'erreur de démarrage et les erreurs 503 (suspecté)
   - Preuves : LOG-096, LOG-213
   - Vérifications suivantes : code_diff
3. **INFRA_OUTAGE** (soutien 0.09) — Saturation ou problème d'accès à Redis causant les erreurs 503 upstream worker unavailable (suspecté)
   - Preuves : LOG-096, LOG-213
   - Vérifications suivantes : pod_events

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-630 — 5 faits, 2 donnée(s) manquante(s), 0 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte CFG-361 → H1 → LOG-164 → INC-630-ALERT (force 0.51) · fichier outputs/agents/A2_INC-630_causal_graph.svg
**Procédures à suivre (RAG) :** RB-CFG-01
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)