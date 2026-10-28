---
title: A5 — Journal de sessions
projet: AgentDeploy
composant: A5
tags: [agentdeploy, a5, journal]
---

# Journal de sessions

> **Rôle :** la **trace factuelle** de chaque session de travail. Ce qui s'est passé, pas ce que j'en pense.
> **Règles :**
> - **Append-only** : on ajoute des entrées, on ne réécrit pas l'histoire. Une erreur se corrige par une entrée de correction.
> - **Factuel** : commandes lancées, fichiers touchés, résultats de tests **copiés tels quels** (pas résumés de mémoire). Si ce n'a pas été exécuté, ne pas écrire que c'est fait.
> - **Les interprétations vont ailleurs** : leçons → [[learnings]] ; choix → [[decisions]] ; problèmes → [[blockers]] ; mesures → [[evals]].
> - La plus récente session est **en haut**.

Notes liées : [[architecture]] · [[decisions]] · [[learnings]] · [[blockers]] · [[evals]]

## Index des sessions

| # | Date | Phase | Résumé (une ligne) | Tests (pass/total) |
|---|---|---|---|---|
| 17 | 2026-10-28 | I2 commité + I3 — entrée Git/zip, console A5 (D-045) | `230cd65` (I2) ; `orchestrator.sources`, CORS console, page `/a5/remediation`, `start_all.ps1`, correctifs A7 ; 2 revues (4 HIGH corrigés) ; HTTP réel + navigateur | A5 2626/2626 ; orchestrateur 243/243 ; A7 safe_ingest 26/26 |
| 16 | 2026-10-28 | I1 — Intégration AgentDeploy (D-043) | branche `integration-a5` ; service HTTP A5 + Policy signé + orchestrateur LangGraph ; 2 revues (5 HIGH corrigés) ; boucle exécutée en HTTP réel avec le vrai A2, infra simulée | A5 2550/2550 ; orchestrateur 144/144 |
| 15 | 2026-10-23 | Préparation de la présentation (schéma + README) | `docs/pipeline.svg` + `docs/pipeline.png` ; README à jour (LLM, mémoire, actions, outils, techniques, D3) ; aucun code modifié | 2472/2472 |
| 14 | 2026-10-19 | Notes à jour + point ouvert de D-040 (D-041, D-042) | rapport rédigé sans LoRA + verrou interne ; evals/checklist à jour ; décisions acceptées par l'utilisateur ; 2 revues (0 HIGH, 1 MEDIUM corrigé) | 2472/2472 (+2 tests réels) |
| 13 | 2026-10-16 | 8 — Démo D3 du LLM conseiller (D-040) | 6 scénarios simulés + `--real` (2 cas, Qwen3 + LoRA) ; 2 revues (2 HIGH corrigés) ; adaptateur hors ligne + en-tête safetensors | 2467/2467 (+2 tests réels) |
| 12 | 2026-10-16 | 7 — revue de code du commit `5a6d149` | `GuardedAdvisor` (un seul appel LLM à la fois, délai, jamais d'exception), `LLM-UNAVAILABLE` une fois, `explain()` borné, faux LLM aligné | 2434/2434 |
| 11 | 2026-10-16 | 7 — LLM conseiller (D-039) | Qwen3-0.6B local + LoRA : pause canary bornée, rapport ; 1ᵉʳ entraînement CPU effondré, 2ᵉ sur GPU : accord 97 % | 2426/2426 (+1 test réel) |
| 10 | 2026-10-16 | 6c — B02 aperçu, B04 snapshot, B01 relance CI (mock) | aperçu sans écriture, snapshot vérifié par SHA-256, relance CI bornée ; 2 revues + contre-revue (2 HIGH corrigés) | 2315/2315 |
| 9 | 2026-10-16 | 6a/6b — B05 Emergency Stop + B03 coupe-circuit | arrêt coopératif (droit distinct), coupe-circuit opt-in ; 3 revues (5 HIGH corrigés) + contre-revue (1 HIGH corrigé) | 2153/2153 |
| 8 | 2026-10-16 | 5d — Saga S09 RESTORE_CONFIG | 2 étapes journalisées, compensation `config_revert`, reprise B08 à l'étape 2 ; architecte + 3 revues + contre-revue | 2018/2018 |
| 7 | 2026-10-16 | 5c — Reprise B08 (`reconcile`) | réconciliation UNKNOWN, revalidation Policy, MAX_RESUMES=1 ; 3 revues, 2 MEDIUM corrigés | 1757/1757 |
| 6 | 2026-10-16 | 5a/5b — Retries S07 + deploy S08 (mock) | retrier borné, `deploy_image`, 3 revues + contre-revue, 1 HIGH corrigé | 1698/1698 |
| 5 | 2026-10-16 | Option (a) + 4 — Canary + D2 | rollback_digest obligatoire ; S03 canary, compensation préautorisée, démo D2 ; 3 revues | 1414/1414 |
| 4 | 2026-10-16 | 3 — Rollback + vérification | S04 digest épinglé, S05 HealthVerifier + FakePrometheus ; 3 revues | 1114/1114 |
| 3 | 2026-10-16 | 2 — Démo D1 | porte S01, idempotence S02, préflight S06, exécuteur, audit S10, démo D1 ; 4 revues | 823/823 + 1 xfail |
| 2 | 2026-10-16 | 1 — Contrats | `schemas.py`, `clock.py`, `fixtures.py`, 9 fixtures ; 3 revues + contre-revue ; renommage `notes`, pytest-cov, git init | 429/429 |
| 1 | 2026-10-16 | 0 — Scaffolding | venv, pyproject figé, package `a5` vide, test de fumée, `Claude.md` | 3/3 |
| 0 | 2026-10-15 → 16 | Cadrage | Mise en place des outils et réécriture de l'architecture A5 | — (aucun code) |

---

## Session 17 — I2 commité, puis I3 : entrée du workflow Git/zip et console A5 (2026-10-28)

- **Demande :** « on a fixé la récupération auto des fichiers depuis un lien git et aussi déposer un dépôt zip pour l'entrée du workflow, tu as déjà intégré ? Orchestration avec langgraph ? Et le site dynamique est présent ? » ; puis « fait tout et ne me pose plus de questions décide par toi-même mais reviens moi quand le travail est terminé ».
- **Constat de départ :** l'entrée Git/zip existait seulement dans A7 (`api_a7.py`, avec zip slip et URL git non validée) ; l'orchestrateur LangGraph (I1) ne la recevait pas ; la console React n'avait ni A5 ni l'orchestrateur.
- **I2 :** suites relancées puis commit `230cd65` sur `integration-a5` (`2618 passed, 2 deselected` ; `158 passed`).
- **I3 (D-045) :** `orchestrator/sources.py` (+ routes `/api/sources/*`, `source_id` au démarrage, contrôle `MATCH/MISMATCH/NO_MANIFEST/UNKNOWN`) ; CORS console (orchestrateur avec jeton, A5 en GET seulement) ; `frontend/src/lib/orchestrator.ts` + `pages/a5/Remediation.tsx` + menu + Paramètres ; `start_all.ps1` ; A7 : `safe_ingest.py` + routes corrigées.
- **Revues :** sécurité (HIGH : config Git/LFS héritée) et Python (HIGH : route A7 async bloquante, erreurs git A7 non gérées, nettoyage qui masque l'erreur) — tous corrigés, ainsi que les MEDIUM (exceptions zip, concurrence → 429, index de workloads tronqué, origines strictes, ordre des middlewares, adresse de l'orchestrateur limitée côté navigateur).
- **Sorties réelles :**
```
A5 :            2626 passed, 2 deselected in 50.58s — Total coverage: 97.71%
Orchestrateur : 243 passed in 15.41s — Total coverage: 97.62%
A7 safe_ingest : 26 passed in 1.08s
frontend :      npm run build → ✓ built (tsc --noEmit sans erreur)
```
- **Essai HTTP réel (vrai A2 8711, A5 8714, orchestrateur 8715) :** `sans jeton : HTTP 401` · `git file:// : HTTP 422` · `git réel : src-b6df61e67725 https://github.com/octocat/Hello-World.git fichiers=1` · `zip slip : HTTP 422 … chemin invalide ('../evil.txt') ; evil.txt hors dossier : False` · `flux : … AWAITING_HUMAN source_check=MATCH cible=mlops/prediction-api infra=SIMULATED` · `après décision : DONE A5=HUMAN_REVIEW verdict=INCONCLUSIVE rev18 -> rev17` · `CORS console : 200` · `CORS autre origine : HTTP 400`.
- **Essai navigateur (console `vite preview` 5173, Chrome DevTools) :** jeton saisi → clone `techiescamp/mlops-for-devops` (107 fichiers, 4 Dockerfiles, 8 workloads) → `INC-042` → `AWAITING_HUMAN`, source `MISMATCH` affichée (le dépôt ne déclare pas `mlops/prediction-api`) → « Approuver » → `AUTH-036B8D…`, A5 `HUMAN_REVIEW / INCONCLUSIVE`, rev18 → rev17, `infra SIMULÉE`. Capture : `docs/remediation_a5.png`.
- **Non fait :** routes A7 non exécutées dans leur environnement (`ModuleNotFoundError: No module named 'httpx'` puis `'dotenv'` dans le venv partagé ; aucune dépendance installée) ; cluster Kubernetes réel toujours non utilisé (I2).

---

## Session 16 — Phase I1 : intégration dans AgentDeploy et orchestration LangGraph (2026-10-28)

- **Demande :** « push sur github mon travail et nomme la branche Agent 5 » ; puis « integre mon travail (ma branche ) a la branche integration et orchestration avec langraph juste de cette partie » ; « j'espere que tu vas rellement brancher mon agent au reste du projet et ne pas continuer avec les données simulées ».
- **Choix de l'utilisateur :** cible Kubernetes local Docker (I2), nœud A4 provisoire, branche `integration-a5`, dépendances (langgraph, fastapi, uvicorn, httpx) et réseau localhost acceptés ; installation de Python 3.13 acceptée (B-004).
- **Git :** `master` poussé en `origin/Agent-5` (espace interdit dans un nom de branche) ; worktree `D:\A5\integration` (exclu via `.git/info/exclude`) sur `integration-a5` créée depuis `origin/integration-a1`, suivi amont retiré ; `git subtree add` → commit `764d961` (A5 et son historique sous `Backend/Agents/Agent-A5-Execution-Recovery/`).
- **Code ajouté :** `src/a5/http_policy.py`, `src/a5/policy_signing.py`, `src/a5/service.py`, `api_a5.py`, `lancer_a5.ps1` ; `Backend/Orchestrator-LangGraph/` (`orchestrator/{planner,policy,clients,graph,app}.py`, `api_orchestrator.py`, `lancer_orchestrateur.ps1`, tests). Aucun fichier d'un autre agent modifié.
- **Revues :** `ecc:python-reviewer` et `ecc:security-reviewer` : 0 CRITICAL ; HIGH (canal Policy non authentifié, CSRF/DNS rebinding sur la décision HITL, verrou global, autorisation liée à l'incident au lieu du flux) tous corrigés, + MEDIUM listés dans [[decisions]] D-043.
- **Tests (sorties réelles, après corrections) :**
```
A5 :            2550 passed, 2 deselected in 51.72s — Total coverage: 97.96%
Orchestrateur : 144 passed in 12.34s — Total coverage: 98.32%
```
- **Exécution réelle (HTTP localhost ; vrai A2 sous Python 3.13, A5 port 8604, orchestrateur port 8605) :** sans jeton → `HTTP 401` ; `INC-102` / `INC-086` → `UNKNOWN_SERVICE` ; `INC-101` (prod) → `TARGET_UNAVAILABLE` ; `INC-042` → `AWAITING_HUMAN` (0 exécution A5 avant décision), puis approbation `rachid` → `AUTH-22770FF38354CCCEB5242DE251644273`, A5 `HUMAN_REVIEW / INCONCLUSIVE`, rev18 → rev17, audit `DELIVERED`, preuves `MUT-1, RB-ACT-flow-INC-042-091b9063-1, VERIF-PENDING-S05` ; 2ᵉ flux `INC-042` → proposition rev17 → rev16 (limite, voir D-043) → rejet → `REJECTED`.
- **Statut honnête :** liaisons HTTP, HITL et Policy **EXÉCUTÉS** ; mutation **SIMULÉE** (MockInfrastructureAdapter) ; aucune télémétrie réelle (jamais `RECOVERED`) ; les incidents de A2 viennent de ses fixtures de démonstration.
- **Rien commité depuis `764d961`** ; commit et push en attente de l'accord de l'utilisateur.
- **Suite (même session) :** l'utilisateur répond « continue » → commit `79be293` poussé sur `origin/integration-a5`. Phase **I2** (D-044) : registre des actions par incident (corrige le 2ᵉ rollback observé), `a5.adapters.kubernetes`, `api_a5.py` (`A5_INFRA=kubernetes`), catalogue de l'orchestrateur, `deploy/k8s/demo.yaml` + `installer_demo.ps1` ; revues : sécurité (2 HIGH : RBAC trop large, ReplicaSet forgée) et Python (2 HIGH : lecture ratée après PUT classée « non appliqué », fin de rollout trop faible) — corrigés. Sorties réelles :
```
A5 :            2618 passed, 2 deselected in 52.52s — Total coverage: 97.71%
Orchestrateur : 158 passed in 24.52s — Total coverage: 98.40%
```
- **Non fait :** exécution sur le cluster réel — Docker Desktop arrêté, aucun contexte `kubectl` (vérifié) ; l'utilisateur doit activer Kubernetes. I2 reste non commité.

---

## Correction — Sessions 14 et 15 (2026-10-23)

- **Objet :** les entrées « Session 15 » et « Session 14 » ci-dessous indiquent « Rien commité dans cette session », « Commit de cette session : en attente d'accord » et « Commits des sessions 14 et 15 : en attente d'accord ».
- **Fait :** commits réalisés avec l'accord de l'utilisateur (« oui, commit »), parent `4842128`. Sortie de `git log --oneline -3` copiée :
```
b3170b5 docs(a5): pipeline diagram and README for the prototype presentation
2fad7dc fix(a5): incident report generated without LoRA + internal generation lock (D-041)
4842128 docs(notes): journal correction - phase 8 committed in 7c06340
```
- `2fad7dc` : `src/a5/adapters/hf_llm.py`, `tests/test_llm_review_fixes.py`, `notes/decisions.md`, `notes/evals.md`, `notes/architecture.md` (session 14). `b3170b5` : `README.md`, `docs/pipeline.svg`, `docs/pipeline.png`, `notes/journal.md` (sessions 14 et 15).
- Aucun code modifié depuis ; aucune nouvelle exécution de `pytest` (dernier résultat : 2472 passed, 2 deselected).

---

## Session 15 — Schéma du pipeline et README pour la présentation (2026-10-23)

- **Demande :** vérifier A5 face aux 6 points de la présentation (LLM, mémoire, actions, outils, pipeline, techniques d'IA) ; puis « oui fais le schéma du pipeline et mets à jour le README ».
- **Commit de départ :** `4842128` ; le travail de la session 14 reste non commité. Rien commité dans cette session.

### Fait (faits constatés)
- `docs/pipeline.svg` (nouveau) : les 10 étapes de [[architecture]] §6, les refus fail closed, la mémoire SQLite et les outils simulés, le LLM conseiller (conseil canary à l'étape 6, rapport via `explain(result)`, `GuardedAdvisor`). Rendu vérifié en PNG avec Edge headless ; `docs/pipeline.png` exporté en ×2 pour les slides.
- Correction constatée en relisant le code : l'outbox d'audit est une table SQLite (`audit_outbox`) ; seul le faux BO05 écrit en JSONL (`bo05_audit.jsonl`).
- `README.md` réécrit : schéma, tableau LLM / mémoire / actions / outils / techniques, installation du LLM (`scripts/llm/*`), `pytest -m llm`, démo D3, état par phase, extensions non prototypées (B06, B07, B09, B10), résultats EV-039/EV-040.
- `pytest` (sortie copiée) :
```
TOTAL                          3105     56    714     24    98%
Required test coverage of 80.0% reached. Total coverage: 97.85%
2472 passed, 2 deselected in 40.41s
```

### Reste
- Commits des sessions 14 et 15 : en attente d'accord.
- [[architecture]] §13 (arborescence) ne liste ni `llm.py`, ni `adapters/hf_llm.py`, ni `scripts/llm/`, ni `docs/`.

---

## Session 14 — Notes à jour, décisions validées, rapport sans LoRA (2026-10-19)

- **Demande :** « oui, ajoute l'entrée de correction maintenant » ; « oui, commit » ; « oui, mets à jour evals et la checklist et fait aussi valider les decisions , fait aussi le point ouvert de la session 13 » ; choix « Tout accepter » pour les décisions.
- **Commits :** `4842128` (correction du journal, accord utilisateur). Le reste ci-dessous est **non commité**, sur `4842128`.

### Fait (faits constatés)
- Point ouvert de D-040 → D-041. Tests RED d'abord (`tests/test_llm_review_fixes.py`) : `2 failed, 1 passed`. GREEN : `LocalHfAdvisor.write_report` génère dans `disable_adapter()` quand une LoRA est chargée (`src/a5/adapters/hf_llm.py`).
- Revues `ecc:python-reviewer` et `ecc:security-reviewer` : 0 CRITICAL/HIGH ; MEDIUM commun : `disable_adapter()` modifie le modèle partagé, sûr seulement grâce à `GuardedAdvisor`. Correctif en TDD (RED : `1 failed, 7 passed`) : `threading.Lock` interne autour de chaque génération, test de concurrence et test d'exception ; `nullcontext` (LOW). LOW non traités : texte non échappé pour HTML, faux PEFT dans les tests (notés dans D-041).
- `pytest` (sortie copiée) :
```
TOTAL                          3105     56    714     24    98%
Required test coverage of 80.0% reached. Total coverage: 97.85%
2472 passed, 2 deselected in 40.67s
```
- `pytest -m llm` : `2 passed, 2472 deselected in 36.74s`.
- D3 `--real` (Qwen3-0.6B + LoRA, sortie copiée, extraits) :
```
REAL_HEALTHY | CONTINUE (déduit) | CONTINUE | 3 | 3 | respecté | LLM
    rapport (LLM) : Rapport d'opération : Action : ACT-009 Statut : RECOVERED Motif : aucun Verdict : RECOVERED Révision avant : rev18 Révision après : rev19 Preuves : MUT-1-5, CANARY-5, ...
REAL_NEAR_SLO | PAUSE | PAUSE | 1 | 3 | respecté | LLM
    rapport (LLM) : Rapport d'opération : **ACT-009** Statut : HUMAN_REVIEW Motif : PAUSED Verdict : INCONCLUSIVE Révision avant : rev18 Révision après : rev18 Preuves : MUT-1-5, CANARY-5, LLM-PAUSE, CANARY-PAUSED.
exit=0
```
- Notes (script `update_notes.py` du scratchpad, L-002) : [[evals]] §1 (S07, S08, S09, B01-B05, B08, L1, D3), §2, §3 (26 EV `CONÇU` → `SIMULÉ`, EV-040 ajouté), §5, §6 ; [[decisions]] : D-001 `Remplacée par D-039`, 37 autres `Acceptée (utilisateur, 2026-10-19)`, D-041 (Proposée), D-042 ; [[architecture]] §20 cochée avec preuves (signalé dans D-042).
- Hook GateGuard (B-003) : 5 refus de 1ʳᵉ commande / 1ʳᵉ écriture, levés en énonçant les faits demandés.

### Reste
- Commit de cette session : en attente d'accord.
- [[architecture]] §18.5 encore marqué « Ouvert » alors que D-026 (point 4) l'a tranché : un refus n'est jamais stocké sous la clé.
- Validation par l'équipe / l'enseignante non consignée (D-042).

---

## Correction — Session 13 (2026-10-19)

- **Objet :** l'entrée « Session 13 » ci-dessous indique « Rien commité dans cette session » et « Commit de la phase 8 : en attente d'accord » ; la ligne correspondante de [[evals]] §5 indique « — (non commité, sur `b28d476`) ».
- **Fait :** phase 8 commitée en `7c06340` (`feat(a5): phase 8 - demo D3 for the LLM advisor (D-040)`), parent `b28d476`. Sortie de `git log --oneline -2` copiée :
```
7c06340 feat(a5): phase 8 - demo D3 for the LLM advisor (D-040)
b28d476 docs(notes): journal correction - review fixes committed in a4e8028
```
- Aucun code modifié depuis ; aucune nouvelle exécution de `pytest` (dernier résultat : 2467 passed, 2 deselected ; `-m llm` : 2 passed).

---

## Session 13 — Phase 8 : démo D3 du LLM conseiller (2026-10-16)

- **Demande :** « passe à la phase suivante » ; choix proposé et retenu : « Démo D3 du conseiller » ; puis « ok, corrige les points des revues ».
- **Commit de départ :** `b28d476`. Rien commité dans cette session.

### Fait (faits constatés)
- Tests RED d'abord : `tests/test_demo_d3.py` → `1 deselected, 18 errors` (démo absente).
- `demos/d3_llm_advisor.py` (6 scénarios simulés, invariant `safe()`, `--real`) → `18 passed`.
- Démo simulée (sortie copiée) : `Résultat simulé : 6/6 scénarios conformes.` / `exit=0`.
- Revues : `ecc:security-reviewer` (0 CRITICAL/HIGH ; MEDIUM : `local_files_only`, en-tête safetensors ; LOW : caractères de contrôle) ; `ecc:python-reviewer` (HIGH : `--real` sans réponse du modèle compté conforme ; `return 2` masquait un écart simulé ; MEDIUM : thread du scénario lent non attendu, typage, démo relancée par chaque test paramétré, tests `--real` manquants ; LOW : contrôle d'écriture faible, CONTINUE déduit, docstring périmée, message affiché avant `argparse`).
- Correctifs (tests RED d'abord : `11 failed, 35 passed`) : `local_files_only=True` ×3 et vérification de l'en-tête safetensors (`a5/adapters/hf_llm.py`) ; démo : modèle muet → code 2, écart simulé prioritaire (code 1), `wait_idle` après chaque scénario et chaque cas réel, Protocol `_CountingAdvisor`, `_excerpt` sans caractères de contrôle, « CONTINUE (déduit) », `argparse` avant le message ; tests : exécution unique par module, faux module `a5.adapters.hf_llm` pour `--real` (chargement impossible, modèle muet, modèle qui répond), aucun thread `a5-llm` vivant, aucun nouveau dossier dans `data/runtime`.
- Points non corrigés : accumulation de `data/runtime/d3-*` (ignoré par git, comme D1/D2) ; avertissements masqués en script (accepté, preuves `LLM-*` affichées).
- `pytest` (sortie copiée) :
```
TOTAL                          3097     60    714     24    98%
Required test coverage of 80.0% reached. Total coverage: 97.69%
2467 passed, 2 deselected in 44.20s
```
- `--real` (Qwen3-0.6B + LoRA, sortie copiée) :
```
REAL_HEALTHY | CONTINUE (déduit) | CONTINUE | 3 | 3 | respecté | LLM
REAL_NEAR_SLO | PAUSE | PAUSE | 1 | 3 | respecté | LLM
exit=0
```
  et `pytest -m llm` : `2 passed, 2467 deselected in 35.42s`.
- Hook GateGuard (B-003) : 9 refus de 1ʳᵉ écriture/commande dans les sessions 12-13, levés en énonçant les faits demandés.

### Reste
- Rapports du modèle avec LoRA pauvres (« Prudence : OK » répété) : piste `disable_adapter()` pour le rapport, à décider (D-040).
- Commit de la phase 8 : en attente d'accord.

---

## Correction — Session 12 (2026-10-16)

- **Objet :** l'entrée « Session 12 » ci-dessous indique « correctifs ci-dessous **non commités** » et « Commit des correctifs : en attente d'accord » ; la ligne correspondante de [[evals]] §5 indique « — (non commité, sur `5a6d149`) ».
- **Fait :** accord utilisateur (« oui, commit ») ; correctifs commités en `a4e8028` (`fix(a5): phase 7 review - guarded LLM advisor, single LLM-UNAVAILABLE proof, bounded explain`), parent `5a6d149`. Sortie de `git log --oneline -2` copiée :
```
a4e8028 fix(a5): phase 7 review - guarded LLM advisor, single LLM-UNAVAILABLE proof, bounded explain
5a6d149 feat(a5): phase 7 - bounded LLM advisor (D-039): canary PAUSE-only advice + incident report
```
- Aucun code modifié depuis ; aucune nouvelle exécution de `pytest` (dernier résultat : 2434 passed, 1 deselected).

---

## Session 12 — Phase 7 : revue de code du commit `5a6d149` (2026-10-16)

- **Demande :** « commit et fais la revue de code » puis « oui, corrige les points 1 à 5 ».
- **Commit :** `5a6d149` (Phase 7, accord utilisateur) ; correctifs ci-dessous **non commités**.

### Fait (faits constatés)
- Revue (5 points) : (1) thread LLM abandonné après le délai mais toujours actif, générations empilées sur le même modèle ; (2) `LLM-UNAVAILABLE` ajouté à chaque palier (budget de 64 preuves) ; (3) `explain()` sans délai ; (4) `FakeLlmAdvisor(raw=…)` renvoyait `None` au lieu de lever comme l'adaptateur réel ; (5) docstrings de `PlaybookContext` décalées, imports non triés.
- Tests RED d'abord (`tests/test_llm_review_fixes.py`, 8 nouveaux) : `ImportError: cannot import name 'GuardedAdvisor' from 'a5.llm'`.
- Correctifs : `a5.llm.GuardedAdvisor` (thread `daemon` unique, refus si un appel tourne encore, délai `LLM_TIMEOUT_S` ∈ ]0, 30], ne lève jamais, `wait_idle()`) ; `LLM_TIMEOUT_S` déplacé dans `a5.llm` (réexporté par `a5.playbooks`) ; l'`Executor` enveloppe l'advisor **une fois** et l'utilise pour le canary et `explain()` ; `LLM-UNAVAILABLE` une fois par exécution ; `FakeLlmAdvisor` lève `ValueError` sur sortie invalide ; docstrings et imports remis en ordre.
- `pytest` (sortie copiée) :
```
TOTAL                          3079     75    704     23    97%
Required test coverage of 80.0% reached. Total coverage: 97.25%
2434 passed, 1 deselected in 42.57s
```

### Reste
- Commit des correctifs : en attente d'accord.
- `hf_llm.py` couvert à 36 % (tests du vrai modèle `-m llm` exclus par défaut).

---

## Session 11 — Phase 7 : LLM conseiller (D-039) (2026-10-16)

- **Demande :** « je dois me baser sur un llm (eviter que l'agent soit entierement determinist …) » ; choix : choix borné canary + rapport ; « trouve un llm en ligne sur hugging face ou github pour les entrainer et les utiliser » ; accords : installation torch/transformers/peft/accelerate, Qwen3-0.6B, règle n° 3 reformulée (`Claude.md`).
- **Commit de départ :** `e4906e6` (Phase 6, accord utilisateur).

### Fait (faits constatés)
- Machine : RTX 3050 Laptop 4 Go, 32 Go RAM, i7-11800H. Installés dans `.venv` : transformers 4.51.3, peft 0.15.2, accelerate 1.6.0, torch 2.14.1 **CPU** (le torch CUDA 2.4 Go a expiré à 0,3 Go à ~1 Mo/s ; nouvel essai avec délai long en cours).
- Modèle `Qwen/Qwen3-0.6B` téléchargé dans `models/` (1,5 Go, licence **Apache-2.0** vérifiée dans `LICENSE`) ; téléchargement désormais épinglé au commit `c1899de289a04d12100db370d81485cdf75e47ca`, safetensors seulement.
- RED (`ecc:tdd-guide`) : `tests/test_llm.py` → `ModuleNotFoundError: a5.llm` ; GREEN : `src/a5/llm.py`, `src/a5/adapters/hf_llm.py`, `PlaybookContext.advisor` + pause bornée dans `canary_rollout`, `Executor(advisor=…)` + `Executor.explain` ; `scripts/llm/` (download, build_dataset, train_lora, evaluate).
- Revue sécurité : 0 CRITICAL/HIGH, 3 MEDIUM corrigés en TDD (`tests/test_llm_review_fixes.py`, RED 4 échecs) : contexte invalide → déterministe, délai `LLM_TIMEOUT_S = 20 s`, poids pickle refusés + révision épinglée.
- **Mesures réelles (ÉVALUÉ, CPU, 100 exemples de test synthétiques)** :
  - modèle de base : JSON valide 100 %, accord 42 %, PAUSE manquées 0, latence 9,4 s ;
  - LoRA (2 époques, 400 exemples, 61 min CPU, perte 0,195 → 0,023) : JSON valide 100 %, accord 43 %, PAUSE manquées 0, latence 5,1 s.
  - Diagnostic : **effondrement sur PAUSE** (sûr mais inutile) ; la perte basse était trompeuse (un seul jeton porte la décision). Correctif : ratios précalculés dans le prompt (toujours des nombres) + justifications courtes ; réentraînement à faire.

### Commandes / sorties
- `.venv\\Scripts\\python -m pytest -q` : `2426 passed, 1 deselected` (couverture 97 %) ; test réel `-m llm` : `1 passed`.

- Passage GPU à la demande de l'utilisateur (« avec le cpu c'est trop lent … passe sur gpu ») : 2ᵉ essai CUDA via pip refusé (empreinte SHA-256 du fichier téléchargé incorrecte), puis `uv pip install torch==2.7.1 --index-url …/cu128` → `2.7.1+cu128 True 12.8 NVIDIA GeForce RTX 3050 Laptop GPU`. Entraînement CPU interrompu (TaskStop).
- **LoRA 2 sur GPU** (bf16, gradient checkpointing, ratios dans le prompt, justifications courtes) : 249 s (contre 3 643 s sur CPU), perte 0,129 → 0,029 ; **accord 97 %**, JSON valide 100 %, 3 PAUSE manquées (CONTINUE = décision déterministe : pas un risque, une prudence en moins), latence 1,55 s. Base avec le même prompt : 42 % (toujours PAUSE) → le gain vient de l'affinage.

### Reste à faire
- Revue de code de la phase ; accord de commit ; démo du conseiller sur un canary.

---

## Session 10 — Phase 6c : B02 aperçu, B04 restauration depuis snapshot, B01 relance CI (2026-10-16)

- **Phase :** 6, lot 6c, sur « continue » (interprété : Q3, Q4, Q5 de D-037 appliqués tels que proposés, « Proposée » ; aucun commit sans accord — 6a/6b non commités non plus).
- **Environnement :** Windows 11 · Python 3.11.9 · base : commit `23a857d` + 6a/6b non commités.

### Fait (faits constatés)
- Spec `phase6c_spec.md` : 1ʳᵉ écriture refusée par GateGuard, détectée par le contrôle `ls` (L-003), réécrite et vérifiée avant `ecc:tdd-guide`.
- RED (`ecc:tdd-guide`, rappels L-002 et verrou non réentrant du mock dans le prompt) : `tests/test_preview.py`, `tests/test_snapshot_restore.py`, `tests/test_ci_rerun.py` → `3 errors` (collecte) ; suite sans eux : `4 failed, 2149 passed` (énumérations figées, ajustements prévus).
- GREEN : `Executor.preview` + `planned_changes` + `server_dry_run` (B02) ; `snapshot_ref` + `verify_snapshot` + `read_snapshot` (B04) ; `RerunCiJobAction`, `CiRun`, `src/a5/adapters/ci.py`, playbook `rerun_ci_job`, `Executor(ci=…)` (B01). 1 test de tdd-guide corrigé (retrait d'un champ avant application des overrides → `KeyError`) → `2306 passed`.
- Revues : code (0 HIGH, 5 MEDIUM), sécurité (1 HIGH : `is_prod_deploy` auto-déclaré ; 3 MEDIUM). Correctifs en TDD (`tests/test_phase6c_review_fixes.py`, RED 8 échecs) ; contre-revue : 1 HIGH (succès périmé à l'échéance → faux RECOVERED) corrigé en TDD → [[decisions]] D-038.

### Commandes lancées / sorties notables
- `.venv\Scripts\python -m pytest -q -p no:cacheprovider` (PowerShell) :
  ```
  TOTAL                          2841     46    656     19    98%
  Required test coverage of 80.0% reached. Total coverage: 98.08%
  2315 passed in 38.39s
  ```
- Démo D1 : `Résultat : 9/9 scénarios conformes.` · Démo D2 : `Résultat : 6/6 scénarios conformes.`

### Décisions prises
- [[decisions]] D-038 (Proposée).

### Blocages rencontrés
- [[blockers]] B-003 : 69 refus GateGuard cumulés.

### Reste à faire / prochaine session
- Accord de commit 6a+6b+6c ; validation de D-037 (Q1, Q2, Q6) et D-038 (Q3, Q4, Q5). Phase 6 terminée côté périmètre (B05, B03, B02, B04, B01) ; B06-B10 hors périmètre.

### Commit(s)
- aucun (en attente d'accord)

---

## Session 9 — Phase 6a/6b : B05 Emergency Stop + B03 coupe-circuit (2026-10-16)

- **Phase :** 6 (« OK commit 5d, puis go phase 6 »), lots 6a + 6b ; 6c (B02, B04, B01) en attente de validation Q3-Q5.
- **Environnement :** Windows 11 · Python 3.11.9 · départ commit `23a857d` (5d, accord utilisateur).

### Fait (faits constatés)
- Commit `23a857d feat(a5): phase 5d - RESTORE_CONFIG saga (S09) with step journal and resume`.
- `ecc:planner` → plan Phase 6 (lots 6a/6b/6c, questions Q1-Q6) ; Q1, Q2, Q6 appliquées en « Proposée » (D-037).
- Spec `phase6ab_spec.md` : 1ʳᵉ écriture refusée par GateGuard, **détectée par le contrôle `ls`** (L-003) avant tout lancement d'agent ; réécrite puis vérifiée.
- RED (`ecc:tdd-guide`, rappel L-002 dans le prompt) : `tests/test_stop.py`, `tests/test_circuit.py` → `74 failed, 1 passed, 47 errors` ; suite sans eux : `1 failed, 2017 passed` (`test_gate_check_names`).
- GREEN : `src/a5/circuit.py`, contrats `StopRequest`/`CancelReceipt`/`StopStatus`/`CircuitState`, `Policy.verify_stop`, tables `stop_requests`/`circuits`/`circuit_events`, `Executor.request_stop`, points sûrs (avant RUNNING, paliers canary, entre étapes de saga), `Executor(circuit=…)` → `2140 passed`.
- Incident : la suite complète a dépassé 600 s (interblocage) ; cause : un test de `test_circuit.py` lançait une exécution imbriquée depuis un crochet placé **sous** le verrou non réentrant du mock ; crochet déplacé hors du verrou (intention du test inchangée).
- Revues : code (2 HIGH), sécurité (2 HIGH), base de données (2 HIGH) — recoupés : stop non lié à son action, essai HALF_OPEN sans issue, horodatages non normalisés UTC. Correctifs en TDD (`tests/test_phase6_review_fixes.py`, RED 12 échecs) ; contre-revue : 1 HIGH (essai lent > cooldown → 2ᵉ essai) corrigé (bail ≥ 930 s) → [[decisions]] D-037.

### Commandes lancées / sorties notables
- `.venv\Scripts\python -m pytest -q -p no:cacheprovider` (PowerShell) :
  ```
  TOTAL                          2578     39    588     16    98%
  Required test coverage of 80.0% reached. Total coverage: 98.20%
  2153 passed in 35.55s
  ```
- Démo D1 : `Résultat : 9/9 scénarios conformes.` · Démo D2 : `Résultat : 6/6 scénarios conformes.`

### Décisions prises
- [[decisions]] D-037 (Proposée).

### Blocages rencontrés
- [[blockers]] B-003 : 62 refus GateGuard cumulés.
- Interblocage de test (voir ci-dessus) : résolu, cause racine identifiée.

### Reste à faire / prochaine session
- Validation Q3 (forme du dry-run), Q4 (B04 = extension de RESTORE_CONFIG), Q5 (B01 : nouvel `ActionType` RERUN_CI_JOB + mock CI) avant 6c ; accord de commit 6a/6b.

### Commit(s)
- aucun pour 6a/6b (en attente d'accord)

---

## Session 8 — Phase 5d : saga S09 RESTORE_CONFIG + journal + reprise (2026-10-16)

- **Phase :** 5, lot 5d (« OK commit 5a+5b+5c, V2 et V4 OK, puis 5d »).
- **Environnement :** Windows 11 · Python 3.11.9 · départ commit `db7bdd2` (5a-5c, accord utilisateur).

### Fait (faits constatés)
- Commit `db7bdd2 feat(a5): phase 5a-5c - bounded retries (S07), verified deploy (S08 mock), crash recovery (B08)` ; D-033 : V2 et V4 **Acceptées**.
- Spec `phase5d_spec.md` (scratchpad) relue par `ecc:architect` : 3 P0 corrigés avant les tests (porte qui refusait toujours la reprise à l'étape 2 → `resume_step` ; transition DONE → COMPENSATED absente ; reprise trop permissive → RV journalisée exigée) ; v2 vérifiée sur disque avant `ecc:tdd-guide` ([[learnings]] L-003).
- RED (`ecc:tdd-guide`) : `tests/test_saga.py`, `tests/test_reconcile_saga.py` → `189 failed, 7 passed, 47 errors` ; suite sans eux : `4 failed, 1753 passed` (ajustements de contrat autorisés).
- GREEN : `src/a5/saga.py` (journal `StoreStepJournal`, `observe_restore_config`), table SQLite `steps`, `apply_config`/`restart_rollout` (port + mock), playbook `restore_config`, compensation `config_revert`, porte `resume_step` + `CONFIG_CHANGED` + contrôle de compensation commun, exécuteur (`_after_saga_failure`, `_compensate_saga`, reprise B08 depuis l'étape 2) → `2000 passed` (2 tests existants ajustés : `test_gate_check_names`, registre des compensations).
- Revues : code (0 HIGH, 3 MEDIUM), sécurité (0 HIGH, 3 MEDIUM), base de données (0 HIGH, 3 MEDIUM). Correctifs en TDD (`tests/test_saga_review_fixes.py`, RED `15 failed, 3 passed`) → GREEN ; contre-revue sécurité : rien à signaler → [[decisions]] D-036.

### Commandes lancées / sorties notables
- `.venv\Scripts\python -m pytest -q -p no:cacheprovider` (PowerShell) :
  ```
  TOTAL                          2331     27    522     14    98%
  Required test coverage of 80.0% reached. Total coverage: 98.49%
  2018 passed in 27.39s
  ```
- Démo D1 : `Résultat : 9/9 scénarios conformes.` · Démo D2 : `Résultat : 6/6 scénarios conformes.`

### Décisions prises
- [[decisions]] D-033 (V2, V4 Acceptées), D-036 (Proposée).

### Blocages rencontrés
- [[blockers]] B-003 : 6 refus GateGuard de plus (56 cumulés).
- `ecc:tdd-guide` a utilisé un heredoc bash contenant du Python pour corriger ses propres tests (contraire à L-002) ; sans dégât constaté → [[learnings]] L-002.

### Reste à faire / prochaine session
- Accord de commit du lot 5d ; Phase 6 (Backups) seulement sur « go ».

### Commit(s)
- aucun pour 5d (en attente d'accord)

---

## Session 7 — Phase 5c : reprise après effet incertain (B08) (2026-10-16)

- **Phase :** 5, lot 5c, sur « continue » de l'utilisateur (interprété : V1, V3, V5 de D-033 appliqués tels que proposés, toujours « Proposée » ; aucun commit sans accord).
- **Environnement :** Windows 11 · Python 3.11.9 · base : Session 6 non commitée.

### Fait (faits constatés)
- Spec `phase5c_spec.md` (scratchpad), présence vérifiée avant lancement de `ecc:tdd-guide` ([[learnings]] L-003).
- `ecc:tdd-guide` interrompu par une limite d'API (HTTP 429), repris après la levée de la limite ; RED : `tests/test_reconcile.py` → `ImportError: cannot import name 'MAX_RESUMES'` ; suite sans ce fichier : `1698 passed`.
- GREEN : `Executor.reconcile(action)`, `MAX_RESUMES`, `NothingToReconcileError`, `_observe` (APPLIED / NOT_APPLIED / DIVERGED / UNSUPPORTED), `store.settle_unknown` / `resume_count`, reçu `RCPT-<op>-R<n>` → `1752 passed`.
- `tests/test_reconcile_edges.py` : 3 tests de branches (interruption pendant la reprise, réconciliation interrompue, Policy révoquée au recheck) écrits **après** le code (caractérisation, verts d'emblée).
- Revues : code (0 HIGH, 2 MEDIUM), sécurité (0 HIGH, 2 MEDIUM), base de données SQLite (0 HIGH, 3 MEDIUM). Corrigés en TDD (RED `2 failed, 3 passed`) : NOT_APPLIED exige la resourceVersion attendue (sinon DIVERGED) ; clé jamais bloquée si la finalisation échoue après un statut terminal → [[decisions]] D-035.

### Commandes lancées / sorties notables
- `.venv\Scripts\python -m pytest -q -p no:cacheprovider` (PowerShell) :
  ```
  TOTAL                          2028     14    434      9    99%
  Required test coverage of 80.0% reached. Total coverage: 98.98%
  1757 passed in 19.09s
  ```
- Démo D1 : `Résultat : 9/9 scénarios conformes.` · Démo D2 : `Résultat : 6/6 scénarios conformes.`

### Décisions prises
- [[decisions]] D-035 (Proposée).

### Blocages rencontrés
- [[blockers]] B-003 : 4 refus GateGuard de plus (50 cumulés). Limite d'API du sous-agent (reprise sans perte).

### Reste à faire / prochaine session
- Validation de V2/V4 avant 5d (saga S09) ; accord de commit 5a/5b/5c.

### Commit(s)
- aucun (en attente d'accord)

---

## Session 6 — Phase 5a/5b : retries bornés (S07) et déploiement vérifié (S08, mock) (2026-10-16)

- **Phase :** 5 (« go » utilisateur), lots 5a + 5b seulement ; 5c (B08) et 5d (S09) en attente de validation V1-V5.
- **Environnement :** Windows 11 · Python 3.11.9 · départ commit `be202a6` (option (a) + Phase 4, accord utilisateur).

### Fait (faits constatés)
- `ecc:planner` → découpage 5a-5d ([[decisions]] D-033) ; spec `phase5ab_spec.md` (scratchpad) vérifiée sur disque avant lancement de `ecc:tdd-guide` ([[learnings]] L-003).
- RED (`ecc:tdd-guide`) : `tests/test_retry.py`, `tests/test_executor_phase5_retry.py`, `tests/test_deploy_image.py` ; collecte en échec (`ImportError AccessDeniedError`).
- GREEN : `src/a5/retry.py` (Retrier, RetryPolicy, RetryReport), erreurs `InfraTransientError` / `AccessDeniedError` / `ImageNotFoundError`, `deploy_image` (port + mock + playbook + `DeploymentReceipt`), Retrier branché dans les playbooks et l'exécuteur → `1670 passed`.
- Revues : python (1 HIGH), code (0 HIGH, 3 MEDIUM), sécurité (1 HIGH = même point, 5 MEDIUM). HIGH : au palier ≥ 2 du canary, un arrêt du retrier (épuisement, garde, 403) était avalé en `PAUSED` sans raison ni preuve.
- Correctifs en TDD : `tests/test_phase5_review_fixes.py` RED `26 failed, 2 passed` → GREEN ; 1 test Phase 1 ajusté (`deploy_payload` : `expected_resource_version` désormais obligatoire) → [[decisions]] D-034.
- Contre-revue sécurité des correctifs : aucun CRITICAL/HIGH/MEDIUM.

### Commandes lancées / sorties notables
- `.venv\Scripts\python -m pytest -q -p no:cacheprovider` (PowerShell) :
  ```
  TOTAL                          1917      8    388      7    99%
  Required test coverage of 80.0% reached. Total coverage: 99.35%
  1698 passed in 22.53s
  ```
- Démo D1 : `Résultat : 9/9 scénarios conformes.` · Démo D2 : `Résultat : 6/6 scénarios conformes.`

### Décisions prises
- [[decisions]] D-033 (Proposée, points V1-V5 à valider), D-034 (Proposée, durcissements après revues).

### Blocages rencontrés
- [[blockers]] B-003 : 6 refus GateGuard de plus (46 cumulés) ; un refus du script de patch dans le même lot que son exécution → rien appliqué, relancé après énoncé des faits.

### Reste à faire / prochaine session
- Validation utilisateur de V1-V5 avant 5c (B08) / 5d (S09) ; commit 5a/5b en attente d'accord.

### Commit(s)
- aucun (en attente d'accord)

---

## Session 5 — Option (a) + Phase 4 : canary progressif (S03) et démo D2 (2026-10-16)

- **Phase :** 4 (+ décision D-030) · **Composants :** S03, compensation `canary_abort`, D2
- **Environnement :** Windows 11 · Python 3.11.9 · départ commit `4009eaa` (Phase 3, accord utilisateur).

### Fait (faits constatés)
- Commit `4009eaa feat(a5): phase 3 - pinned rollback (S04) + recovery verification (S05)` (accord : « OK commit phase 3, option (a), puis phase 4 »).
- **Option (a) / D-030 (Acceptée)** : `rollback_digest` obligatoire. `ecc:tdd-guide` RED : `31 failed, 1109 passed` ; GREEN après schéma + fixtures régénérées + 2 aides de test corrigées (état servi après rollback, conversion RESTORE_CONFIG) : `1140 passed`.
- **Phase 4** : `ecc:planner` → spec (D-031). `ecc:tdd-guide` lancé avant que la spec soit écrite sur disque (refus GateGuard) : il s'est arrêté sans deviner ; relancé → RED `110 failed, 1143 passed, 18 errors` (+ 3 erreurs de collecte).
- GREEN : contrats canary, `set_traffic` (mock), `canary_rollout`/`canary_abort`/`COMPENSATIONS`, `StateVerifier.verify_state`, porte canary, exécuteur (PROMOTED/PAUSED/ABORTED ± compensation), démo D2 → `1405 passed`.
- Revues : sécurité (1 HIGH : palier écrit après expiration de l'approbation), Python (1 HIGH : typage), code (0 HIGH, 4 MEDIUM) → corrigés en TDD (RED : `7 failed, 2 passed`) → [[decisions]] D-032.

### Commandes lancées / sorties notables
- `.venv\Scripts\python -m pytest -q` (PowerShell) :
  ```
  TOTAL                          1608      6    320      5    99%
  Required test coverage of 80.0% reached. Total coverage: 99.43%
  1414 passed in 15.46s
  ```
- Démo D1 : `Résultat : 9/9 scénarios conformes.` · Démo D2 : `Résultat : 6/6 scénarios conformes.` (exit 0 pour les deux).

### Décisions prises
- [[decisions]] D-030 (**Acceptée**), D-031, D-032 (Proposées).

### Blocages rencontrés
- [[blockers]] B-003 : 40 refus GateGuard cumulés ; dont un refus de la spec écrite **après** le lancement de l'agent qui devait la lire (course) → règle : écrire le fichier et vérifier sa présence avant de lancer l'agent.

### Reste à faire / prochaine session
- Valider D-031/D-032 ; commit (en attente d'accord). Phases 5 et 6 seulement sur « go ».

### Commit(s)
- aucun pour l'option (a) + Phase 4 (en attente d'accord)

---

## Session 4 — Phase 3 : rollback épinglé (S04) + vérification (S05) (2026-10-16)

- **Phase :** 3 · **Composants :** S04, S05, fake Prometheus
- **Objectif :** prouver le rétablissement par la télémétrie, jamais sur un simple statut d'outil.
- **Environnement :** Windows 11 · Python 3.11.9 · départ commit `edaa93c` (Phase 2, accord utilisateur).

### Fait (faits constatés)
- Commit `edaa93c feat(a5): phase 2 - D1 gate + idempotence demo` (accord : « OK commit phase 2, puis phase 3 »).
- `ecc:planner` : spécification Phase 3 (contrats additifs) → arbitrages [[decisions]] D-028 (digest épinglé contrôlé **par la porte**).
- `ecc:tdd-guide` : tests RED (+268) ; sortie réelle `155 failed, 852 passed, 84 errors` (module `a5.health` absent, nouveaux champs absents).
- GREEN : `health.py` (nouveau), `schemas.py`, `verifier.py`, `gate.py`, `playbooks.py`, `adapters/mock.py` ; 4 fixtures enrichies (replicas, digests) ; xfail strict EV-001 devenu un test vert → `1091 passed`.
- Ajustement de test (outillage) : `make_action` exclut les valeurs par défaut (sinon `rollback_digest: None` suivait un changement d'`action_type`).
- Revues : `security-reviewer` (1 HIGH : `min_samples=nan` → faux RECOVERED), `python-reviewer` (2 HIGH : `getattr`, `verify` trop long), `code-reviewer` (APPROVE, 1 MEDIUM : verrou expirant pendant la vérification). Corrigés en TDD (RED : collecte en échec sur `LOCK_GRACE_S`) → [[decisions]] D-029.

### Commandes lancées / sorties notables
- `.venv\Scripts\python -m pytest -q` (PowerShell) :
  ```
  TOTAL                          1339      2    234      3    99%
  Required test coverage of 80.0% reached. Total coverage: 99.68%
  1114 passed in 12.48s
  ```
- `.venv\Scripts\python demos\d1_gate_idempotence.py` → `Résultat : 9/9 scénarios conformes.` (exit 0).

### Tests
- Avant : 823 + 1 xfail · Après : 1114 (0 xfail) · Couverture 99,68 % (branches).

### Décisions prises
- [[decisions]] D-028, D-029 (Proposées) ; **question ouverte** : digest non épinglé (D-029).

### Blocages rencontrés
- [[blockers]] B-003 (GateGuard : 33 refus cumulés). Un Edit refusé a laissé un script à moitié modifié (sed passé, Edit refusé) → `NameError`, aucune fixture écrite ; corrigé.

### Ce qui m'a surpris (→ candidat pour [[learnings]])
- `nan < 1` est faux : une validation par comparaison laisse passer NaN ; la revue sécurité l'a trouvé, pas les tests RED.

### Reste à faire / prochaine session
- Trancher la question du digest non épinglé ; valider D-028/D-029.
- Commit Phase 3 (en attente d'accord). Phase 4 — S03 canary → démo D2 (après OK).

### Commit(s)
- aucun pour la Phase 3 (en attente d'accord)

---

## Session 3 — Phase 2 : démo D1 porte + idempotence (2026-10-16)

- **Phase :** 2 · **Composants :** S01, S02, S06, S10 (minimal), exécuteur + machine à états, mocks
- **Objectif :** zéro mutation sur tout refus, un seul effet sur doublon, démo D1 lançable.
- **Environnement :** Windows 11 · Python 3.11.9 · départ commit `2347003` (Phase 0+1, accord utilisateur).

### Fait (faits constatés)
- Commit `2347003 feat(a5): phase 0 scaffolding + phase 1 contracts` (accord : « commit phase 0+1 d'abord »).
- `ecc:planner` : spécification d'API Phase 2 → arbitrages [[decisions]] D-026 ; spec consolidée (scratchpad).
- `ecc:tdd-guide` : tests RED (10 fichiers + conftest) ; collecte en échec `ModuleNotFoundError: No module named 'a5.store'` (etc.).
- GREEN : 10 modules (`policy_client`, `adapters/base`, `adapters/mock`, `store`, `gate`, `preflight`, `playbooks`, `verifier`, `audit`, `executor`) + `demos/d1_gate_idempotence.py` → `790 passed, 1 xfailed` ; branches défensives testées ensuite (`798 passed`, 100 %).
- Revues : `security-reviewer` (0 CRITICAL, 1 HIGH : reçu acquitté à tort), `python-reviewer` (2 HIGH), `code-reviewer` (1 HIGH : clé RESERVED orpheline après exception), `database-reviewer` (2 HIGH : `close()` multi-threads, fuite de connexions). Corrigés en TDD (tests d'abord, RED : collecte en échec sur `AuditConflictError`/`StoreClosedError`) → [[decisions]] D-027.
- Sécurité : aucun chemin de mutation sans permis valide ni double mutation trouvé (constat de la revue, sur mocks).

### Fichiers touchés
- `src/a5/` : `policy_client.py`, `gate.py`, `preflight.py`, `store.py`, `playbooks.py`, `verifier.py`, `audit.py`, `executor.py`, `adapters/base.py`, `adapters/mock.py` (créés) ; `schemas.py` (READY→STALE_TARGET, `ActionReceipt.params_redacted`/`evidence_ids`)
- `tests/` : `conftest.py` + 10 fichiers Phase 2 (tdd-guide), `test_executor_defensive.py`, `test_phase2_hardening.py` ; `test_schemas.py`, `test_fixtures.py` (màj)
- `demos/d1_gate_idempotence.py` (créé)
- `notes/` : decisions (D-026, D-027), evals, journal, blockers, learnings ; `Claude.md` (L-002 promu)

### Commandes lancées / sorties notables
- `.venv\Scripts\python -m pytest -q` (PowerShell) :
  ```
  TOTAL                          1100      1    172      2    99%
  Required test coverage of 80.0% reached. Total coverage: 99.76%
  XFAIL tests/test_executor.py::test_auth_valid_matches_fixture_expected - S05 Phase 3 : RECOVERED exige la télémétrie
  823 passed, 1 xfailed in 10.87s
  ```
- `.venv\Scripts\python demos\d1_gate_idempotence.py` → `Résultat : 9/9 scénarios conformes.` (exit 0) ; `Incident résolu : NON PROUVÉ pour tous les scénarios`.

### Tests
- Avant : 429 · Après : 823 + 1 xfail strict · Couverture : 99,76 % (branches).

### Décisions prises
- [[decisions]] D-026, D-027 (Proposées).

### Blocages rencontrés
- [[blockers]] B-003 (GateGuard : 26 refus cumulés).
- 3ᵉ heredoc bash cassé (`unexpected EOF`) malgré L-002 → règle promue dans `Claude.md`.

### Ce qui m'a surpris (→ candidat pour [[learnings]])
- La revue sécurité a trouvé un « faux DELIVERED » (reçu perdu) qu'aucun test RED n'avait anticipé : l'idempotence par clé seule doit vérifier le **contenu**.

### Reste à faire / prochaine session
- Valider D-026 / D-027 (notamment limites assumées : recul d'horloge, usage unique de l'approbation).
- Commit Phase 2 (en attente d'accord). Phase 3 — S04 + S05 + fake Prometheus (après OK).

### Commit(s)
- aucun pour la Phase 2 (en attente d'accord)

---

## Session 2 — Phase 1 : contrats (2026-10-16)

- **Phase :** 1 (voir [[architecture]] §14.2) · **Composants :** contrats transverses (S01–S10 consommateurs futurs)
- **Objectif :** contrats Pydantic v2, horloge injectable, 9 fixtures chargeables, revue d'architecture.
- **Environnement :** Windows 11 · Python 3.11.9 · pydantic 2.14.1 · pytest 8.4.2 · pytest-cov 7.1.0 · dépôt git initialisé, **aucun commit**.

### Fait (faits constatés)
- Accord utilisateur (« OK phase 1, renomme notes, ajoute pytest-cov, git init ») : `notes A5/` renommé `notes/` (D-022 Acceptée) ; `pytest-cov==7.1.0` ajouté (seuil 80 %, branches) ; `git init` → `Initialized empty Git repository in D:/A5/.git/`.
- `ecc:planner` : plan Phase 1 (9 points à trancher) → [[decisions]] D-024.
- `ecc:tdd-guide` : tests RED écrits seuls (3 fichiers), collecte en échec sur `ModuleNotFoundError: No module named 'a5.fixtures'` / `ImportError: cannot import name 'schemas'`.
- 9 fixtures générées (script jetable du scratchpad, données fictives, `now = 2026-10-16T17:30:00Z`).
- GREEN v1 : `304 passed`, couverture 100 %.
- Revues : `ecc:architect` (0 CRITICAL, 4 HIGH : KEY_CONFLICT/BUSY sans état, audit mélangé au `reason_code`, compensation sans paramètres, COMPENSATING sans HUMAN_REVIEW), `ecc:python-reviewer` (2 HIGH : coercitions lax bool/int), `ecc:code-reviewer` (2 HIGH : `IdStr` acceptant `--all`/`..`, `params` non bornés). Tous corrigés en TDD (tests d'abord, RED constaté : `ImportError: cannot import name 'AuditStatus'`) → [[decisions]] D-025.
- Contre-revue `ecc:code-reviewer` : 11/13 points corrigés, 0 CRITICAL/HIGH ; MEDIUM M1 (epoch en chaîne), M3 (`RecursionError`), M4 (`READY` sans sortie de refus) + L4 (horloge) corrigés en TDD (RED : `16 failed, 412 passed`).
- `ecc:security-reviewer` et `ecc:database-reviewer` **non lancés** : pas de porte, playbook, verrou ni SQLite en Phase 1 (prévus Phase 2).

### Fichiers touchés
- `src/a5/schemas.py`, `src/a5/clock.py`, `src/a5/fixtures.py` (créés)
- `tests/test_schemas.py`, `tests/test_clock.py`, `tests/test_fixtures.py` (créés par `tdd-guide`, complétés après revues)
- `data/fixtures/*.json` (9 créés)
- `pyproject.toml`, `requirements-lock.txt`, `Claude.md`, `README.md`, `.gitignore` (modifiés : pytest-cov, chemins `notes/`)
- `notes/decisions.md` (D-022 acceptée, D-023 màj, D-024, D-025), `notes/evals.md`, `notes/blockers.md`, `notes/learnings.md` (L-002), `notes/journal.md`

### Commandes lancées / sorties notables
- GREEN v1 : `304 passed in 1.39s` · TOTAL 289 stmts, 100 %
- après corrections de revue : `411 passed in 1.61s` · TOTAL 360 stmts, 100 %
- après contre-revue (`.venv/Scripts/python.exe -m pytest -q`) :
  ```
  src\a5\schemas.py               294      0     38      0   100%
  TOTAL                           372      0     46      0   100%
  Required test coverage of 80.0% reached. Total coverage: 100.00%
  429 passed in 2.28s
  ```

### Tests
- Avant : 3/3 · Après : 429/429 · Nouveaux : `test_schemas.py`, `test_clock.py`, `test_fixtures.py` (tests de **forme** ; aucun cas EV-xxx exécuté).

### Décisions prises
- [[decisions]] D-022 (Acceptée), D-024, D-025 (Proposées).

### Blocages rencontrés
- [[blockers]] B-003 (GateGuard, 17 refus cumulés, contourné).
- Deux erreurs d'édition par heredoc (parse bash ; `\n` transformé en vrai saut de ligne → `SyntaxError`) → [[learnings]] L-002.

### Ce qui m'a surpris (→ candidat pour [[learnings]])
- La 1ʳᵉ version « 100 % couverte » laissait passer `compensation_pre_authorized="yes"` → `True` : la couverture ne mesure pas la rigueur des types (confirme l'intérêt des revues).

### Reste à faire / prochaine session
- Valider D-024 / D-025 (notamment retrait de `health_status`, `AuditStatus`, ajouts de transitions).
- Phase 2 — D1 (après OK).

### Commit(s)
- aucun (en attente d'accord)

---

## Session 1 — Phase 0 : scaffolding (2026-10-16)

- **Phase :** 0 (voir [[architecture]] §14.2) · **Composants :** aucun (structure seulement)
- **Objectif :** environnement Python reproductible + `pytest` qui s'exécute.
- **Environnement :** Windows 11 · `py --version` → `Python 3.11.9` · Node `v22.16.0` · pas de dépôt git (pas de `git init`, en attente d'accord).

### Fait (faits constatés)
- Les 6 notes lues en entier. Constat : le vault est `D:\A5\notes A5\` et non `notes\` → [[decisions]] D-022 (renommage à valider).
- `ecc:planner` consulté pour le plan Phase 0 ; plan retenu : pas de modules vides, versions figées, pytest strict → [[decisions]] D-023.
- `.venv` créé (`py -3.11 -m venv .venv`) ; installation **dans le venv uniquement** : `pydantic==2.14.1`, `pytest==8.4.2` ; `pip install -e .[dev]` OK.
- `ecc:python-reviewer` sur le scaffolding : **0 CRITICAL, 0 HIGH**, 3 MEDIUM, 7 LOW. Appliqués : version dynamique (`attr = a5.__version__`), test tautologique simplifié, comparaison `int`, marqueur `sys_platform == "win32"` sur `colorama` dans le lock, entrées `.gitignore` (`.env*`, caches). Non appliqués : hashes dans le lock (exige `pip-tools`, dépendance hors liste), retrait de `pythonpath` (gardé volontairement : pytest fonctionne même sans install éditable).
- `Claude.md` réécrit (mission, frontière, règles, méthode ECC, protocole mémoire, commandes) ; ses 5 lignes d'origine sont reprises en pointant `notes A5/`.

### Fichiers touchés
- `pyproject.toml` (créé) — package, pins, config pytest
- `requirements-lock.txt` (créé) — sous-dépendances figées
- `src/a5/__init__.py`, `src/a5/adapters/__init__.py` (créés) — packages vides
- `tests/test_smoke.py` (créé) — test de fumée
- `data/fixtures/.gitkeep`, `demos/.gitkeep` (créés)
- `.gitignore`, `README.md` (créés) · `Claude.md` (réécrit)
- `notes A5/decisions.md`, `blockers.md`, `learnings.md`, `journal.md`, `evals.md` (modifiés)

### Commandes lancées / sorties notables
- `.venv\Scripts\python -m pytest -q` (PowerShell) →
  ```
  ...                                                                      [100%]
  3 passed in 0.08s
  ```
- Après corrections de revue (`.venv/Scripts/python.exe -m pytest -q`) →
  ```
  ...                                                                      [100%]
  3 passed in 0.09s
  ```
- `importlib.metadata.version('a5')` → `a5 version (metadata): 0.0.0`

### Tests
- Avant : 0/0 · Après : 3/3 · Nouveaux tests : `test_package_exposes_version`, `test_adapters_subpackage_importable`, `test_pydantic_major_version_is_2` (fumée, aucune logique métier).

### Décisions prises
- [[decisions]] D-022, D-023 (Proposées).

### Blocages rencontrés
- [[blockers]] B-003 (GateGuard, contourné). B-001 non observé dans cette session (pas visible depuis l'agent).

### Ce qui m'a surpris (→ candidat pour [[learnings]])
- GateGuard refuse seulement la 1ʳᵉ édition d'un fichier dans un lot parallèle → index/corps désynchronisés (→ L-001).

### Reste à faire / prochaine session
- Valider D-022 (renommer `notes A5` → `notes` ?) et D-023 (autoriser `pytest-cov` pour la couverture ≥ 80 %).
- Phase 1 — Contrats (après OK).

### Commit(s)
- aucun (pas de dépôt git)

---

## Session 0 — Cadrage et mise en place (2026-10-15 soir → 2026-10-16)

- **Phase :** 0 — cadrage (aucun code A5 écrit)
- **Durée :** non consignée
- **Objectif :** installer l'outillage mémoire et préparer le développement d'A5.
- **Environnement :** Windows · Obsidian 1.14.4 · plugin Smart Connections (v3.1.1 affiché) · Claude Code v2.1.301 (abonnement Claude Pro, modèle Opus 5.5) · plugin ECC installé · dossier de travail `D:\A5`.

### Fait (faits constatés)
- Smart Connections ouvert dans Obsidian : pas de champ « Claude API Key » (voir [[blockers]] B-002).
- Claude Code lancé dans `D:\PIDS5BO6` puis dans `D:\A5` ; connexion via le compte Claude Pro.
- Message `SessionStart:startup hook error` constaté dans les deux dossiers (voir [[blockers]] B-001).
- `/reload-plugins` dans `D:\PIDS5BO6` : « Reloaded: 2 plugins · 410 skills · 77 agents · 27 hooks · 1 plugin MCP server · 0 plugin LSP servers ».
- Dossier A5 (`.docx`) lu en entier ; architecture réécrite dans [[architecture]].
- Gabarits créés : [[decisions]] (21 décisions pré-remplies, **Proposées**), [[learnings]], [[blockers]], [[journal]], [[evals]].

### Fichiers touchés
- `notes/architecture.md`, `notes/decisions.md`, `notes/learnings.md`, `notes/blockers.md`, `notes/journal.md`, `notes/evals.md` (créés).

### Commandes lancées / sorties notables
- `cd D:\A5` puis `claude` (sortie : voir ci-dessus).

### Tests
- Aucun (aucun code).

### Décisions prises
- Aucune validée. 21 décisions **proposées** dans [[decisions]] (D-001 → D-021), dont 6 ajoutées par la réécriture pour lever des ambiguïtés du dossier (D-013, D-016 à D-020).

### Blocages rencontrés
- [[blockers]] B-001 (ouvert), B-002 (résolu, sans objet).

### Reste à faire / prochaine session
- Placer les 6 notes dans `D:\A5\notes\` et ouvrir ce dossier comme coffre Obsidian.
- Créer `CLAUDE.md` à la racine (règles de mémoire).
- Phase 0 : scaffolding (`pyproject.toml`, structure `src/a5`, pytest vert à vide).
- Valider avec l'équipe/l'enseignante les points listés dans [[architecture]] §18.

---

## Gabarit — nouvelle session

```markdown
## Session N — Titre (AAAA-MM-JJ, HH:MM → HH:MM)

- **Phase :** 0..7 (voir [[architecture]] §14.2) · **Composants :** S0x / B0x
- **Objectif :** une phrase.
- **Environnement :** OS, Python, branche/commit de départ.

### Fait (faits constatés)
- …

### Fichiers touchés
- `src/a5/...` (créé | modifié) — raison en 5 mots

### Commandes lancées / sorties notables
- `pytest -q` → coller la sortie réelle (ex. `12 passed, 1 failed`)

### Tests
- Avant : x/y · Après : x/y · Nouveaux tests : …

### Décisions prises
- [[decisions]] D-0XX (ou « aucune »)

### Blocages rencontrés
- [[blockers]] B-0XX (ou « aucun »)

### Ce qui m'a surpris (→ candidat pour [[learnings]])
- …

### Reste à faire / prochaine session
- …

### Commit(s)
- hash — message
```
