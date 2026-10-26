# Rapport d'incident INC-886 — ranking-api
**Sévérité :** SEV3 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** Le déploiement DEP-830 a introduit une régression de code suspectée dans la fonction build_features, causant des erreurs AttributeError 'NoneType' object has no attribute 'predict_proba' (LOG-099, LOG-148, LOG-194) et des redémarrages de pods (alerte INC-886). La mémoire node normale (MET-533) affaiblit l'hypothèse d'un problème de données ou de saturation. La cause la plus probable est donc une régression de code liée au déploiement récent. Prochaine vérification : analyser le diff de code du déploiement DEP-830 pour identifier la source du NoneType.

## Chronologie
- `2026-10-14T09:30:00Z` [deploy] **DEP-830** — Deployment D-161 commit 2cfa9f: lazy model loading in build_features
- `2026-10-14T09:38:00Z` [log] **LOG-099** — ERROR AttributeError: 'NoneType' object has no attribute 'predict_proba' in build_features()
- `2026-10-14T09:45:00Z` [log (fenêtre)] **LOG-148** — ERROR AttributeError: 'NoneType' object has no attribute 'predict_proba' in build_features()
- `2026-10-14T09:45:00Z` [log (fenêtre)] **LOG-194** — ERROR AttributeError: 'NoneType' object has no attribute 'predict_proba' in build_features()
- `2026-10-14T09:45:00Z` [A1] **INC-886-DETECT** — A1 AnomalyEvent: pod_restarts=27 (baseline 0)

## Hypothèses classées
1. **CODE_REGRESSION** (soutien 0.68) — Régression de code suspectée suite au déploiement DEP-830, causant l'erreur AttributeError dans build_features (suspecté)
   - Preuves : DEP-830, LOG-099, LOG-148, LOG-194
   - Vérifications suivantes : code_diff
2. **DATA_ISSUE** (soutien 0.21) — Problème de données ou désalignement de schéma possible, causant l'erreur AttributeError (suspecté)
   - Preuves : LOG-099, LOG-148, LOG-194
   - Vérifications suivantes : feature_schema_diff
3. **DEPENDENCY_CONFLICT** (soutien 0.11) — Conflit de dépendances pip possible affectant le service après déploiement (suspecté)
   - Preuves : DEP-830
   - Vérifications suivantes : image_packages

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-886 — 7 faits, 1 donnée(s) manquante(s), 2 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte DEP-830 → H1 → LOG-099 → INC-886-ALERT (force 0.41) · fichier outputs/agents/A2_INC-886_causal_graph.svg
**Procédures à suivre (RAG) :** RB-CODE-03, RB-DATA-03, RB-DEP-01
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)