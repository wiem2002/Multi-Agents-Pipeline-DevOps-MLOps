# A5 — Execution & Recovery (AgentDeploy)

Agent qui exécute de façon contrôlée une remédiation MLOps **déjà approuvée** (`ApprovedAction`), puis **prouve** le rétablissement. Le chemin d'exécution est **déterministe** ; un petit LLM local sert uniquement de **conseiller borné** (il peut mettre un canary en pause et rédiger le rapport, jamais déclencher ni valider une mutation — D-039). MVP entièrement sur mocks (aucun cluster, aucune clé, aucun réseau).

Architecture détaillée : [`notes/architecture.md`](notes/architecture.md) · décisions : [`notes/decisions.md`](notes/decisions.md) · résultats : [`notes/evals.md`](notes/evals.md).

## Pipeline

![Pipeline A5](docs/pipeline.svg)

Version image pour les slides : [`docs/pipeline.png`](docs/pipeline.png).

| | A5 |
|---|---|
| **LLM** | Qwen3-0.6B, exécuté en local (Hugging Face, `local_files_only`) : aucune clé ni réseau, tourne sur CPU ou GPU, suffisant pour une décision binaire bornée. |
| **Mémoire** | Mémoire d'exécution durable en SQLite : clés d'idempotence (clé → résultat), opérations, étapes et checkpoints de saga (reprise après crash), verrous + fencing token, demandes d'arrêt, coupe-circuit, outbox d'audit. Pas de mémoire conversationnelle ni vectorielle (choix volontaire). |
| **Actions** | Rollback vers une révision/digest épinglés (S04), canary progressif (S03), déploiement d'image (S08), restauration de config en saga (S09), relance CI (B01), aperçu sans écriture (B02), coupe-circuit (B03), restauration depuis snapshot (B04), arrêt d'urgence (B05), reprise après crash (B08) ; puis vérification du rétablissement (S05) et reçu d'audit (S10). Playbooks en allowlist, aucun shell libre. |
| **Outils** | `FakePolicyService`, `MockInfrastructureAdapter` (compteur de mutations, pannes injectées), faux Prometheus, adaptateur CI simulé, faux BO05 (JSONL append-only), horloge injectable ; `transformers` + `peft` pour le LLM. |
| **Techniques d'IA** | Fine-tuning **LoRA** (PEFT) sur un jeu synthétique étiqueté par une politique prudente ; **prompt engineering** (consigne fixe, entrées numériques seulement, ratios précalculés, sortie JSON stricte) ; **garde-fous de sortie** (validation Pydantic, clés dupliquées refusées, délai maximal, un appel à la fois, repli déterministe). Pas de RAG : aucune base documentaire n'est nécessaire à ces deux tâches. |

## Installation (Windows / PowerShell, Python ≥ 3.11)

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -e .[dev]
```

Le LLM (facultatif, seulement pour `--real` et `-m llm`) demande en plus `torch`, `transformers`, `peft` et `accelerate` dans `.venv`, puis le modèle local :

```powershell
.venv\Scripts\python scripts\llm\download_model.py     # Qwen3-0.6B → models\
.venv\Scripts\python scripts\llm\build_dataset.py      # jeu synthétique → data\llm\
.venv\Scripts\python scripts\llm\train_lora.py         # adaptateur LoRA → models\a5-advisor-lora
.venv\Scripts\python scripts\llm\evaluate.py --lora    # accord avec la politique prudente
```

## Tests

```powershell
.venv\Scripts\python -m pytest -q          # suite complète, sans le vrai modèle
.venv\Scripts\python -m pytest -q -m llm   # 2 tests sur le vrai modèle local
```

Dernière exécution (2026-10-23) : `2472 passed, 2 deselected`, couverture 97,85 %.

## Démos

**D1 — Porte d'autorisation + idempotence** (SIMULÉ : mocks, horloge figée, aucun réseau) :

```powershell
.venv\Scripts\python demos\d1_gate_idempotence.py
```

9 scénarios (autorisation valide, doublon, expirée, hors scope, cible périmée, Policy injoignable, conflit de clé, révision absente, audit en panne) ; code de sortie 0 si tous sont conformes. Fichiers de travail sous `data\runtime\` (non versionné).

**D2 — Canary progressif, rollback et vérification** (SIMULÉ) :

```powershell
.venv\Scripts\python demos\d2_canary_rollback_verify.py
```

6 scénarios : canary sain promu puis vérifié (RECOVERED), canary dégradé arrêté sans rollback (ESCALATED), canary dégradé compensé (compensation préautorisée, puis vérifiée), volume insuffisant (PAUSED), rollback vérifié, rollback partiel (p95).

**D3 — LLM conseiller du canary et rapport d'incident** (SIMULÉ ; `--real` : vrai modèle local) :

```powershell
.venv\Scripts\python demos\d3_llm_advisor.py          # 6 scénarios avec un faux LLM
.venv\Scripts\python demos\d3_llm_advisor.py --real   # 2 cas avec Qwen3-0.6B (+ LoRA si présente)
```

Invariant vérifié à chaque scénario : le LLM ne fait jamais faire **plus** de mutations que l'exécution sans LLM (panne, sortie invalide, lenteur → décision déterministe). Code de sortie 2 si `--real` est lancé sans modèle local utilisable.

## État

- Phases 1 à 4 : contrats Pydantic v2, horloge injectable, 9 fixtures ; porte S01, idempotence S02, préflight S06, exécuteur, reçu S10, rollback S04, vérification S05, canary S03 ; démos D1 et D2.
- Phase 5 : retries bornés S07, déploiement S08, reprise B08, saga S09.
- Phase 6 : extensions B05 (arrêt d'urgence), B03 (coupe-circuit), B02 (aperçu), B04 (snapshot), B01 (relance CI).
- Phases 7-8 : LLM conseiller (D-039), démo D3 ; rapport généré sans LoRA (D-041).
- Non prototypés : B06 (Blue-Green), B07 (sandbox), B09 (revert MLflow), B10 (failover multi-cluster).
- `RECOVERED` exige révision + digest (si épinglé) + replicas prêts + 3 fenêtres de télémétrie saines (échantillons et trafic suffisants). La démo D1 n'utilise pas la télémétrie : ses cas valides restent `HUMAN_REVIEW` / `INCONCLUSIVE`.

## Résultats (honnêteté des statuts)

- Toute la chaîne d'exécution est **SIMULÉE** sur mocks : aucun résultat n'est une mesure sur une infrastructure réelle.
- Conseiller canary, 100 cas synthétiques (JSON valide / accord avec la politique prudente) : modèle de base 100 % / 42 % (répond toujours PAUSE) ; LoRA entraînée sur GPU 100 % / **97 %**, 3 PAUSE manquées, 1,55 s par réponse (EV-039).
- Rapport d'incident, 2 cas réels : faits repris sans écart avec la LoRA désactivée (EV-040). **Évalué sur 2 cas, pas une mesure.**
