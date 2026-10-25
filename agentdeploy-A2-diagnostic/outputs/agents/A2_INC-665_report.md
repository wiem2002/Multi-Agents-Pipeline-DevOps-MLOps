# Rapport d'incident INC-665 — reco-batch
**Sévérité :** SEV2 · **Statut :** ⚠️ UNCONFIRMED (à confirmer par un humain)

**Résumé.** L'incident INC-665 est très probablement dû à une erreur de configuration (CONFIG_ERROR) suite à une modification récente du ConfigMap (CFG-555) qui a introduit un chemin incorrect ou manquant vers le modèle v15, causant des erreurs FileNotFoundError (LOG-183, LOG-206, LOG-253). La preuve clé DIFF-829 montre qu'une clé utilisée au démarrage a été supprimée ou renommée juste avant l'incident, renforçant cette hypothèse. Les erreurs 503 et redémarrages de pods sont des symptômes secondaires liés à cette configuration erronée. La saturation mémoire est peu probable car la métrique mémoire est normale (MET-767). Prochaine vérification recommandée : comparer les valeurs Helm et ConfigMap avant et après la modification pour confirmer le chemin du modèle.

## Chronologie
- `2026-10-04T15:15:00Z` [config] **CFG-555** — ConfigMap reco-batch-config r90: MODEL_VERSION 14 -> 15
- `2026-10-04T15:23:00Z` [log] **LOG-226** — ERROR request_id=82914 POST /predict status=503 upstream worker unavailable
- `2026-10-04T15:24:00Z` [metric] **MET-767** — node memory usage 58% (normal range 55-70%)
- `2026-10-04T15:25:00Z` [log] **LOG-183** — ERROR FileNotFoundError: [Errno 2] No such file or directory: '/models/reco-als/v15/model.pkl'
- `2026-10-04T15:29:00Z` [config] **DIFF-829** — Helm values / ConfigMap / Secret diff: a key used at startup was removed or renamed (rotated) just before the incident
- `2026-10-04T15:30:00Z` [log (fenêtre)] **LOG-206** — ERROR FileNotFoundError: [Errno 2] No such file or directory: '/models/reco-als/v15/model.pkl'
- `2026-10-04T15:30:00Z` [log (fenêtre)] **LOG-253** — ERROR FileNotFoundError: [Errno 2] No such file or directory: '/models/reco-als/v15/model.pkl'
- `2026-10-04T15:30:00Z` [log (fenêtre)] **LOG-252** — ERROR request_id=82914 POST /predict status=503 upstream worker unavailable
- `2026-10-04T15:30:00Z` [A1] **INC-665-DETECT** — A1 AnomalyEvent: pod_restarts=14 (baseline 0)

## Hypothèses classées
1. **CONFIG_ERROR** (soutien 0.57) — Modification du ConfigMap a introduit un chemin de modèle incorrect ou manquant (suspecté)
   - Preuves : CFG-555, DIFF-829, LOG-183, LOG-206, LOG-253
   - Vérifications suivantes : config_diff
2. **DATA_ISSUE** (soutien 0.25) — Le modèle v15 attendu est absent ou mal déployé, causant une erreur de fichier manquant (suspecté)
   - Preuves : CFG-555, LOG-183, LOG-206, LOG-253
   - Vérifications suivantes : feature_schema_diff
3. **RESOURCE_EXHAUSTION** (soutien 0.18) — Redémarrages dus à une saturation mémoire ou ressource, bien que la métrique mémoire soit normale (suspecté)
   - Preuves : MET-767, LOG-226, LOG-252
   - Vérifications suivantes : —

## Limites
- Corrélation temporelle ≠ causalité prouvée
- support_share n'est pas une probabilité calibrée
- Données de démonstration synthétiques

**Dossier d'enquête (S03) :** CTX-INC-665 — 7 faits, 1 donnée(s) manquante(s), 2 point(s) de vigilance, cohérence OK
**Preuves ciblées collectées (B02) :** config_diff · verdict TOO_CLOSE (marge 0.21) → CLEAR_LEADER (marge 0.32)
**Graphe causal candidat (B01) :** branche la plus forte DIFF-829 → H1 → LOG-183 → INC-665-ALERT (force 0.48) · fichier outputs/agents/A2_INC-665_causal_graph.svg
**Statut agent :** DIAGNOSIS_PROPOSED · **audience :** sre · **prochain destinataire :** orchestrateur → A3/A4 (aucune action exécutée par A2)