# DSO 3 — API back-end (sans terminal)

## Démarrer
1. **Double-clic sur `start_api.bat`.** Une fenêtre noire s'ouvre (laissez-la ouverte) et le navigateur affiche la page **http://127.0.0.1:8000/docs**.
2. **Clé Gemini** : ouvrez `secret.env` avec le Bloc-notes, collez la clé après `GEMINI_API_KEY=`, enregistrez, puis relancez `start_api.bat`. Sans clé, l'API fonctionne avec un LLM **simulé** (avertissement dans les réponses).
3. Pour arrêter : fermez la fenêtre noire.

Cette API est locale (127.0.0.1) et sans mot de passe : ne l'exposez pas sur Internet.

## Tester dans le navigateur (page /docs)
Cliquez sur une route, puis **Try it out** → **Execute**. Dans l'ordre :

| # | Route | Pour quoi faire | Coût quota |
|---|---|---|---|
| 1 | `GET /status` | Vérifier : `backend` = `gemini` (si `stub`, la clé n'est pas lue), modèle, nombre de commits / alertes / entrées de la base d'erreurs, entrées du cache | 0 |
| 2 | `GET /alerts` | Voir les alertes disponibles | 0 |
| 3 | `GET /alerts/{alert_id}` | Timeline des commits candidats (`include_truth=true` pour voir le vrai coupable) | 0 |
| 4 | `GET /alerts/{alert_id}/context` | **Voir exactement ce que le LLM recevrait** : incidents passés similaires (RAG), entrées de la base d'erreurs, prompt complet | 0 |
| 5 | `GET /kb/search?q=...` | Chercher dans la base d'erreurs | 0 |
| 6 | `POST /diagnose` | **Le résultat final** : commit suspect, score, top 3, `routing_hint` pour l'Agent Décision | 1 appel (3 en `self_consistency`) |
| 7 | `POST /evaluate` puis `GET /jobs/{job_id}` | Évaluation complète (top-1, top-3, MRR, IC 95 %) en tâche de fond | voir `GET /methods` |
| 8 | `POST /config` | Changer de modèle, de prompt, de fenêtre, ou de jeu de données | 0 |

### Exemples de corps de requête
`POST /diagnose` — une alerte du jeu de données :
```json
{"alert_id": "ALR-048", "mode": "single", "use_memory": true, "use_kb": true}
```
`POST /diagnose` — une alerte libre :
```json
{"alert_text": "p95 latency up 3000% on api-prod", "service": "api"}
```
`POST /evaluate` — sans coût (méthodes de base), puis avec LLM :
```json
{"methods": ["A1", "A2", "B"]}
{"methods": ["C", "D3"], "n_eval": 0}
```
`POST /config` — passer au vrai dépôt scikit-learn (après `mine_reverts.py`) :
```json
{"workdir": "ws_real", "window_hours": 72, "max_candidates": 40}
```

## Quota gratuit Gemini (20 requêtes/jour/modèle)
- Les réponses sont mises en **cache** (`ws50/obs/llm_cache_gemini.jsonl`), **partagé avec le programme en ligne de commande** : un diagnostic déjà fait ne consomme rien la deuxième fois.
- Quota atteint : `/diagnose` répond **429** avec le délai de réinitialisation ; une évaluation passe en **`paused_quota`** avec ses résultats provisoires. Relancez la même requête le lendemain : elle reprend sans refaire les appels déjà réussis.
- Ne changez ni le modèle, ni le prompt, ni la base d'erreurs en cours de route (le cache serait perdu).

## Vérifier que tout fonctionne (sans clé, sans réseau)
`python test_api.py` : 23 vérifications automatiques.
