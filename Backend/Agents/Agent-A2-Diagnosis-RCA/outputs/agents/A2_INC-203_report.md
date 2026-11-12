# Rapport d'incident INC-203 — prediction-api
**Sévérité :** SEV3 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** prediction-api : pod_restarts à 24 (normal 0). Hypothèse principale, à confirmer : Régression de code introduite par le dernier déploiement (suspectée) (DEP-486, LOG-087, LOG-136, LOG-211). Prochaine vérification : examiner le diff du commit.

## Chronologie
- `2026-10-12T08:06:00Z` [deploy] **DEP-486** — Deployment D-422 commit 440be6: lazy model loading in postprocess
- `2026-10-12T08:11:00Z` [log] **LOG-087** — ERROR AttributeError: 'NoneType' object has no attribute 'predict_proba' in postprocess()
- `2026-10-12T08:15:00Z` [log (fenêtre)] **LOG-136** — ERROR AttributeError: 'NoneType' object has no attribute 'predict_proba' in postprocess()
- `2026-10-12T08:15:00Z` [log (fenêtre)] **LOG-211** — ERROR AttributeError: 'NoneType' object has no attribute 'predict_proba' in postprocess()
- `2026-10-12T08:15:00Z` [A1] **INC-203-DETECT** — A1 AnomalyEvent: pod_restarts=24 (baseline 0)

## Hypothèses classées
1. **CODE_REGRESSION** (soutien 1.0) — Régression de code introduite par le dernier déploiement (suspectée)
   - Preuves : DEP-486, LOG-087, LOG-136, LOG-211
   - Vérifications suivantes : examiner le diff du commit; lancer les tests de contrat sur la version précédente

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-203 — 6 faits, 2 donnée(s) manquante(s), 1 point(s) de vigilance, cohérence OK
**Graphe causal candidat (B01) :** branche la plus forte DEP-486 → H1 → LOG-087 → INC-203-ALERT (force 0.74) · fichier outputs/agents/A2_INC-203_causal_graph.svg
**Procédures à suivre (RAG) :** RB-CODE-03
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)