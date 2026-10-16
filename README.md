# A5 — Execution & Recovery (AgentDeploy)

Agent déterministe qui exécute de façon contrôlée une remédiation MLOps **déjà approuvée** (`ApprovedAction`), puis **prouve** le rétablissement. Aucun LLM dans le chemin d'exécution ; MVP entièrement sur mocks (aucun cluster, aucun réseau).

Architecture : [`notes/architecture.md`](notes/architecture.md).

## Installation (Windows / PowerShell, Python ≥ 3.11)

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -e .[dev]
```

## Tests

```powershell
.venv\Scripts\python -m pytest -q
```

## Démos

**D1 — Porte d'autorisation + idempotence** (SIMULÉ : mocks, horloge figée, aucun réseau) :

```powershell
.venv\Scripts\python demos\d1_gate_idempotence.py
```

9 scénarios (autorisation valide, doublon, expirée, hors scope, cible périmée, Policy injoignable, conflit de clé, révision absente, audit en panne) ; code de sortie 0 si tous sont conformes. Fichiers de travail sous `data\runtime\` (non versionné).

À venir : D2 *Canary / Rollback / Vérification* (Phase 4).

## État

- Phase 1 : contrats Pydantic v2, horloge injectable, 9 fixtures.
- Phase 2 : porte S01, idempotence S02 (SQLite), préflight S06 (verrou + fencing), exécuteur, reçu S10 minimal, démo D1 — **évalués sur mocks uniquement**.
- Phase 3 : rollback S04 vers révision/digest épinglés, vérification S05 (`HealthVerifier` + faux Prometheus) — **évalués sur mocks**.
- `RECOVERED` exige révision + digest (si épinglé) + replicas prêts + 3 fenêtres de télémétrie saines (échantillons et trafic suffisants). La démo D1 n'utilise pas la télémétrie : ses cas valides restent `HUMAN_REVIEW` / `INCONCLUSIVE`.
