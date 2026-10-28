---
title: A5 — Blocages
projet: AgentDeploy
composant: A5
tags: [agentdeploy, a5, blockers]
---

# Blocages

> **Rôle :** tout ce qui m'a **bloqué** ou qui s'est **répété plusieurs fois**. Objectif : transformer un blocage récurrent en règle durable.
> **Règle de récurrence :** dès qu'un même blocage apparaît **2 fois**, il reçoit une cause racine et une action de prévention. À **3 fois**, il devient obligatoirement une règle dans `CLAUDE.md` ou une décision.
> **Un blocage non résolu n'est jamais supprimé** : il passe `Résolu`, `Contourné` ou `Accepté`, avec la date.

Notes liées : [[architecture]] · [[decisions]] · [[learnings]] · [[journal]] · [[evals]]

## Index

| ID | Symptôme (court) | Occurrences | Gravité | Statut |
|---|---|---|---|---|
| B-001 | `SessionStart:startup hook error` au lancement de Claude Code | 2 | Faible (non bloquant) | Ouvert |
| B-002 | Pas de champ « Claude API Key » dans Smart Connections | 1 | Faible | Résolu (sans objet) |
| B-003 | Hook ECC GateGuard (« Fact-Forcing Gate ») refuse la 1ʳᵉ commande / 1ʳᵉ écriture de chaque fichier | 69 refus (sessions 1-10) + 15 (session 16) | Faible | Contourné |
| B-004 | Le vrai A2 ne démarre pas sous Python 3.11 (`SyntaxError: f-string: unmatched '('`) | 1 | Majeur | Résolu (Python 3.13) |

**Gravité :** `Bloquant` (impossible d'avancer) · `Majeur` (ralentit nettement) · `Faible` (gêne, contournable).

---

## B-001 — `SessionStart:startup hook error` au lancement de Claude Code
- **Statut :** Ouvert · **Gravité :** Faible (message « non-blocking ») · **Occurrences :** 2
- **Première vue :** 2026-10-15 (projet `D:\PIDS5BO6`) · **Revue :** 2026-10-16 (projet `D:\A5`)
- **Symptôme :** au démarrage de `claude`, message : `SessionStart:startup hook error — Failed with non-blocking status code: node:internal/modules/cjs/loader:1404`.
- **Contexte :** observé depuis l'installation du plugin ECC (lien probable avec ses hooks de session, **non prouvé**). Présent dans deux dossiers de projet différents → la cause n'est probablement pas liée au projet.
- **Cause racine :** *non déterminée.* Hypothèse : un hook `SessionStart` du plugin lance un script Node qui ne se charge pas (erreur de chargement de module CommonJS : module introuvable ou version de Node). **À vérifier**, non confirmé.
- **Pistes à tester (dans l'ordre) :**
  1. `node --version` (vérifier la version de Node.js utilisée par les hooks) ;
  2. relancer avec `claude --debug` pour voir le chemin exact du script qui échoue ;
  3. vérifier que le plugin est à jour / réinstaller ECC ;
  4. chercher le message dans les issues du dépôt du plugin.
- **Impact sur A5 :** aucun tant que le message reste non bloquant ; **mais** si le hook de mémoire/session d'ECC est ce qui échoue, la mémoire automatique pourrait ne pas se charger → raison de plus de tout passer par `CLAUDE.md` + `notes/`.
- **Résolution :** —

## B-002 — Pas de champ « Claude API Key » dans Smart Connections
- **Statut :** Résolu (sans objet) · **Gravité :** Faible · **Occurrences :** 1
- **Date :** 2026-10-15
- **Symptôme :** le tutoriel Instagram demandait d'ajouter une clé API Claude dans les réglages de Smart Connections ; le champ n'existe pas.
- **Cause racine :** le tutoriel est inexact/obsolète. Smart Connections calcule des *embeddings* en local et affiche les notes connectées ; il n'utilise ni abonnement Claude ni clé API Claude.
- **Résolution :** pas besoin de clé. Claude Code se connecte avec l'abonnement Pro (`/login`) et travaille directement sur les `.md` du vault. Smart Connections reste utile pour repérer les notes proches.
- **Leçon candidate :** vérifier un tutoriel contre les réglages réels avant de chercher un champ. → à promouvoir en [[learnings]] si le cas se reproduit.

## B-003 — Hook ECC GateGuard refuse la 1ʳᵉ commande / 1ʳᵉ écriture de chaque fichier
- **Statut :** Contourné · **Gravité :** Faible · **Occurrences :** 17 refus (sessions 1-2 ; inclut les 1ʳᵉs écritures après renommage `notes A5`→`notes`, vues comme nouveaux chemins)
- **Première vue :** 2026-10-16 · **Dernière :** 2026-10-16
- **Symptôme :** `PreToolUse:Bash hook error: [Fact-Forcing Gate] Before the first Bash command this session, present these facts…` ; idem `PreToolUse:Write hook error: [Fact-Forcing Gate] … (denial #7 this session) First creation of D:\A5\README.md…`.
- **Contexte :** Phase 0, création des fichiers de scaffolding.
- **Cause racine :** confirmée — hook `pre:bash:gateguard-fact-force` / `pre:edit-write:gateguard-fact-force` du plugin ECC : exige d'énoncer des faits (appelant, absence de doublon via Glob/Grep, instruction verbatim) avant la première commande et la première écriture de chaque fichier. Un `Read` ne compte pas comme recherche ; il faut un Glob/Grep.
- **Contournement :** énoncer les faits demandés puis relancer l'opération (aucune désactivation du hook).
- **Prévention :** avant un lot de créations, faire un Glob de vérification et énoncer les faits pour **tous** les fichiers du lot en une fois. Désactivation possible (`ECC_GATEGUARD=off`, `GATEGUARD_EXEMPT_GLOBS`) **seulement** sur décision de l'utilisateur.
- **Promu vers :** [[learnings]] L-001
- **Liens :** [[journal]] Session 1

---

## B-004 — Le vrai A2 ne démarre pas sous Python 3.11
- **Statut :** Résolu · **Gravité :** Majeur (bloquait l'exécution réelle de la boucle) · **Occurrences :** 1
- **Symptôme :** `api_a2.py` → `a2/s02_incident_memory_rag.py`, ligne 126 : `SyntaxError: f-string: unmatched '('` (guillemets identiques imbriqués dans une f-string, valide seulement en Python ≥ 3.12). Un seul fichier de A2 concerné (vérifié avec `ast.parse` sur tous ses `.py`).
- **Cause :** seul Python 3.11 était installé ; A2 est testé par son autrice sous Python 3.13 (README de l'équipe).
- **Résolution :** Python 3.13.15 installé pour l'utilisateur (`winget`, accord de l'utilisateur, empreinte vérifiée par winget) ; venv de A2 en 3.13 dans `Backend/Agents/.venv` (ignoré par git). Le code de A2 n'a pas été modifié.
- **Prévention :** tout poste qui lance la plateforme intégrée doit avoir Python ≥ 3.12 pour A2 ; A5 et l'orchestrateur restent en 3.11.

---

## Tableau de récurrence (à tenir à jour)

| Motif | Nb de fois | Dernière date | Action de prévention | Promu vers |
|---|---|---|---|---|
| Hook SessionStart en erreur | 2 | 2026-10-16 | diagnostiquer (B-001) | — |
| Hook GateGuard (faits avant 1ʳᵉ action) | 69 | 2026-10-16 | Glob + faits groupés avant chaque lot | L-001 |

---

## Gabarit — nouveau blocage

```markdown
## B-0XX — Symptôme en une ligne
- **Statut :** Ouvert | Contourné | Résolu | Accepté · **Gravité :** Bloquant | Majeur | Faible · **Occurrences :** 1
- **Première vue :** AAAA-MM-JJ · **Dernière :** AAAA-MM-JJ
- **Symptôme :** message d'erreur exact / comportement observé.
- **Contexte :** commande, fichier, phase, composant (S0x/B0x).
- **Reproduction :** étapes minimales.
- **Cause racine :** confirmée | hypothèse (dire laquelle).
- **Ce que j'ai essayé :** pistes + résultat de chacune.
- **Contournement / Résolution :** …
- **Prévention :** règle à appliquer pour ne plus le rencontrer.
- **Promu vers :** `CLAUDE.md` | [[learnings]] L-0XX | [[decisions]] D-0XX | —
- **Liens :** [[journal]] AAAA-MM-JJ · commit
```
