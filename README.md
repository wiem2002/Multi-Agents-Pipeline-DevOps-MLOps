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

À venir : D1 *Gate + Idempotence* (Phase 2), D2 *Canary / Rollback / Vérification* (Phase 4).

## État

Phase 0 (scaffolding) : squelette du package et test de fumée uniquement. Aucune capacité métier implémentée (statut CONÇU).
