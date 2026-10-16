# CLAUDE.md — A5 Execution & Recovery (AgentDeploy)

Réponds en français ; code et identifiants en anglais ; docstrings/commentaires en français.

## 1. Mission et frontière
A5 exécute de façon contrôlée une action **déjà approuvée** (`ApprovedAction`), puis **prouve** le rétablissement.
Source de vérité : `notes/architecture.md`. Ne pas s'en écarter sans proposition écrite dans `notes/decisions.md`.

| Qui | Fait | Produit |
|---|---|---|
| A2 | diagnostic | `DiagnosisReport` |
| A4 | choisit le plan, calcule le risque | `ActionProposal` |
| Policy / HITL | autorise / refuse | `ApprovedAction` |
| **A5** | applique, refuse toute déviation, réconcilie, prouve | `ActionResult` + reçus |

A5 **n'approuve rien, ne choisit pas de plan, ne calcule pas de risque, ne diagnostique pas.**

## 2. Règles non négociables
1. **Frontière** : n'agir que sur un `ApprovedAction`.
2. **Fail closed** : autorisation invalide / expirée / hors scope, cible modifiée, Policy injoignable → refus, **zéro mutation**.
3. **Mutation déterministe** : aucun LLM ne déclenche, n'élargit ni ne valide une mutation ; un LLM peut seulement conseiller, expliquer, ou rendre une décision **plus prudente** (ex. mettre un canary en pause), et toute sortie LLM invalide → décision déterministe (D-039) ; playbooks en **allowlist** ; **aucun shell libre** ; aucune commande construite depuis un texte généré.
4. **Mocks d'abord** : `FakePolicyService`, `MockInfrastructureAdapter` (compteur de mutations + injection de pannes), fake Prometheus, outbox JSONL locale. Aucun cluster, aucune clé, aucun réseau, rien hors de `D:\A5`.
5. **Horloge injectable** (`Clock.now()`, `Clock.sleep()`), timestamps ISO 8601 UTC ; jamais de `time.sleep` réel dans les tests.
6. **Honnêteté** : ne jamais dire « fait / ça marche » sans sortie réelle de `pytest`. Statuts CONÇU / SIMULÉ / EXÉCUTÉ / ÉVALUÉ. Un résultat sur mocks n'est jamais une mesure réelle.
7. **Accord préalable** de l'utilisateur avant : `git init`, tout commit, installation globale, suppression de fichier, dépendance hors Python / Pydantic v2 / SQLite / Pytest (FastAPI seulement pour la démo).
8. **Pas de dérive de périmètre** : n'implémenter que la phase en cours ; STOP et attendre l'OK en fin de phase.

## 3. Méthode (ECC)
`ecc:planner` → plan court → `ecc:tdd-guide` (RED → GREEN → REFACTOR, couverture ≥ 80 %) → `ecc:python-reviewer` puis `ecc:code-reviewer` (corriger CRITICAL/HIGH) → `ecc:security-reviewer` (gate, playbooks, idempotence, verrous, secrets) → `ecc:database-reviewer` (SQLite) → `pytest` réel → notes.

## 4. Mémoire (vault Obsidian : `notes/`)
Les notes du projet sont dans `notes/` (vault Obsidian). Utiliser des liens [[wikilinks]] entre les notes.
- **Début de session** : lire `journal.md` (dernière session), `blockers.md` (ouverts), `decisions.md`.
- **Fin de phase / session** :
  - `journal.md` : nouvelle entrée en haut (gabarit), faits seulement, sorties de commandes copiées telles quelles ;
  - `evals.md` : statuts de maturité, journal d'exécutions, tableau par dimension avec les **vrais** résultats ;
  - `decisions.md` : chaque choix structurant (statut « Proposée » tant que non validé) ;
  - `blockers.md` : tout blocage ; 2 occurrences → cause racine + prévention ;
  - `learnings.md` : seulement ce qui change la façon de faire, avec preuve.
- `architecture.md` ne se modifie que pour corriger une incohérence, signalée dans `decisions.md`.

## 5. Commandes utiles (PowerShell, depuis `D:\A5`)
```powershell
py -3.11 -m venv .venv                         # créer le venv (une fois)
.venv\Scripts\python -m pip install -e .[dev]  # installer a5 + pytest
.venv\Scripts\python -m pytest -q              # lancer les tests
```
Démos (à venir) : `.venv\Scripts\python demos\d1_gate_idempotence.py` (Phase 2), `.venv\Scripts\python demos\d2_canary_rollback_verify.py` (Phase 4).
Toujours `python -m pytest` (garantit le pytest du venv). Fichiers en UTF-8 sans BOM ; `encoding="utf-8"` explicite pour JSON/JSONL.
**Édition de fichiers (L-002) :** outil Edit, ou script Python écrit avec l'outil Write dans le scratchpad puis exécuté ; **jamais** de heredoc bash contenant du Python multi-lignes.

Blocage connu non bloquant : `SessionStart hook error` (voir `notes/blockers.md` B-001).
