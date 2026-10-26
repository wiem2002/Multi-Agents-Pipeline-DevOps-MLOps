# Rapport d'incident INC-794 — reco-batch
**Sévérité :** SEV2 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** L'incident INC-794 sur reco-batch est très probablement dû à un changement de configuration : la clé REDIS_URL a été renommée en REDIS_DSN dans un secret (CFG-668), ce qui a cassé la validation des paramètres attendus par l'application (LOG-104, LOG-174, LOG-246). Cette erreur de configuration a conduit aux erreurs 5xx observées. La saturation ressource est peu probable (MET-177). Prochaine vérification recommandée : comparer la configuration attendue par l'application avec le secret actuel.

## Chronologie
- `2026-10-11T16:19:00Z` [config] **CFG-668** — Secret reco-batch-env r96 rotated: REDIS_URL key renamed to REDIS_DSN
- `2026-10-11T16:23:00Z` [log] **LOG-104** — ERROR pydantic_core.ValidationError: 1 validation error for Settings REDIS_URL Field required
- `2026-10-11T16:27:00Z` [log] **LOG-123** — ERROR request_id=96744 POST /predict status=503 upstream worker unavailable
- `2026-10-11T16:30:00Z` [log (fenêtre)] **LOG-174** — ERROR pydantic_core.ValidationError: 1 validation error for Settings REDIS_URL Field required
- `2026-10-11T16:30:00Z` [log (fenêtre)] **LOG-246** — ERROR pydantic_core.ValidationError: 1 validation error for Settings REDIS_URL Field required
- `2026-10-11T16:30:00Z` [log (fenêtre)] **LOG-156** — ERROR request_id=96744 POST /predict status=503 upstream worker unavailable
- `2026-10-11T16:30:00Z` [A1] **INC-794-DETECT** — A1 AnomalyEvent: error_rate_5xx=0.38 (baseline 0.002)

## Hypothèses classées
1. **CONFIG_ERROR** (soutien 0.76) — Renommage de la clé REDIS_URL en REDIS_DSN dans le secret a cassé la configuration attendue par l'application (suspecté)
   - Preuves : CFG-668, LOG-104, LOG-174, LOG-246
   - Vérifications suivantes : config_diff
2. **OTHER** (soutien 0.17) — Erreur inconnue liée à une régression de code ou dépendance non détectée (suspecté)
   - Preuves : LOG-104, LOG-123
   - Vérifications suivantes : code_diff
3. **INFRA_OUTAGE** (soutien 0.07) — Saturation ou indisponibilité de Redis provoque des erreurs 503 upstream worker unavailable (suspecté)
   - Preuves : LOG-123, LOG-156
   - Vérifications suivantes : pod_events

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-794 — 7 faits, 1 donnée(s) manquante(s), 1 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte CFG-668 → H1 → LOG-104 → INC-794-ALERT (force 0.52) · fichier outputs/agents/A2_INC-794_causal_graph.svg
**Procédures à suivre (RAG) :** RB-CFG-01
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)