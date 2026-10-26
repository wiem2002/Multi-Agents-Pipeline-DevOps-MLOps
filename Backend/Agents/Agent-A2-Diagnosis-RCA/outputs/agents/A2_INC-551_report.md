# Rapport d'incident INC-551 — reco-batch
**Sévérité :** SEV2 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** L'incident INC-551 sur le service reco-batch est très probablement dû à une régression de code suite au déploiement DEP-536 qui a modifié la signature de la fonction postprocess (renommage de l'argument window en lookback). Cette modification non propagée a causé des erreurs TypeError indiquant un argument inattendu 'window' (LOG-166, LOG-209). Les erreurs 503 et la saturation des ressources sont moins soutenues, la métrique mémoire normale (MET-426) affaiblit cette hypothèse. Prochaine vérification recommandée : comparer le diff de code entre la version déployée et la version précédente pour confirmer la non-propagation du changement de signature.

## Chronologie
- `2026-10-10T09:33:00Z` [deploy] **DEP-536** — Deployment D-493 commit d1485b: refactor postprocess signature (rename window -> lookback)
- `2026-10-10T09:40:00Z` [log] **LOG-166** — ERROR TypeError: postprocess() got an unexpected keyword argument 'window'
- `2026-10-10T09:41:00Z` [log] **LOG-152** — ERROR request_id=87592 POST /predict status=503 upstream worker unavailable
- `2026-10-10T09:45:00Z` [log (fenêtre)] **LOG-209** — ERROR TypeError: postprocess() got an unexpected keyword argument 'window'
- `2026-10-10T09:45:00Z` [log (fenêtre)] **LOG-154** — ERROR request_id=87592 POST /predict status=503 upstream worker unavailable
- `2026-10-10T09:45:00Z` [A1] **INC-551-DETECT** — A1 AnomalyEvent: pod_restarts=25 (baseline 0)

## Hypothèses classées
1. **CODE_REGRESSION** (soutien 0.82) — Refactor de la fonction postprocess non propagé, causant une TypeError (suspecté)
   - Preuves : DEP-536, LOG-166, LOG-209
   - Vérifications suivantes : code_diff
2. **RESOURCE_EXHAUSTION** (soutien 0.09) — Saturation des ressources causant indisponibilité des workers (suspecté)
   - Preuves : LOG-152, LOG-154
   - Vérifications suivantes : memory_history
3. **CONFIG_ERROR** (soutien 0.09) — Erreur de configuration possible affectant la fonction postprocess (suspecté)
   - Preuves : LOG-166, LOG-209
   - Vérifications suivantes : config_diff

**Incidents similaires (mémoire) :** INC-034

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-551 — 6 faits, 1 donnée(s) manquante(s), 2 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte DEP-536 → H1 → LOG-166 → INC-551-ALERT (force 0.55) · fichier outputs/agents/A2_INC-551_causal_graph.svg
**Procédures à suivre (RAG) :** RB-CODE-03
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)