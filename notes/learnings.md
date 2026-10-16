---
title: A5 — Apprentissages
projet: AgentDeploy
composant: A5
tags: [agentdeploy, a5, learnings]
---

# Apprentissages

> **Rôle :** ce que j'ai **appris** et qui **change ma façon de faire**. Pas un journal (→ [[journal]]), pas un choix d'architecture (→ [[decisions]]).
> **Critère d'entrée :** si ça ne change rien à ma prochaine action, ça n'a pas sa place ici.
> **Format :** une règle actionnable, la preuve qui l'a déclenchée, et où elle s'applique désormais.

Notes liées : [[architecture]] · [[decisions]] · [[blockers]] · [[journal]] · [[evals]]

## Comment utiliser cette note

1. En fin de session, relire [[journal]] et [[blockers]] : qu'est-ce qui m'a surpris ?
2. Reformuler en **règle** (« Avant X, toujours Y » / « Ne jamais Z sans W »).
3. Si l'apprentissage est confirmé **≥ 2 fois**, le promouvoir : l'ajouter à `CLAUDE.md` (pour que Claude Code l'applique) ou en faire une décision.
4. Chaque entrée garde son `Statut` : `Hypothèse` → `Confirmé` → `Promu` (dans `CLAUDE.md`/[[decisions]]) → `Obsolète`.

## Index

| ID | Règle | Statut | Domaine |
|---|---|---|---|
| L-001 | Avant un lot de créations/éditions de fichiers : Glob de vérification + faits GateGuard groupés | Confirmé | Outillage (ECC) |
| L-002 | Modifier des fichiers via l'outil Edit ou un script Python écrit dans le scratchpad, jamais via heredoc imbriqué | Promu (`Claude.md`) | Outillage (shell) |
| L-003 | Vérifier qu'un fichier de spécification existe sur disque (`ls`) avant de lancer l'agent qui doit le lire | Confirmé | Orchestration d'agents |

## Entrées

*(Les entrées s'ajoutent ici, la plus récente en haut. Aucune n'est pré-remplie : cette note ne contient que ce qui a réellement été appris en pratique.)*

### L-003 — Vérifier qu'un fichier existe avant de lancer l'agent qui doit le lire
- **Statut :** Confirmé · **Date :** 2026-10-16 · **Session :** [[journal]] Sessions 5-6
- **Ce que j'ai appris :** en Phase 4, l'écriture de la spec a été refusée par GateGuard dans le même lot que le lancement de `tdd-guide` ; l'agent a démarré sur un fichier absent (il s'est arrêté sans deviner, mais un cycle a été perdu). En Phase 5, le contrôle `ls` avant lancement a de nouveau détecté un refus d'écriture → aucun agent lancé à vide.
- **Ce que je fais désormais :** écrire la spec, **vérifier sa présence**, puis seulement lancer l'agent (jamais dans le même lot parallèle).
- **Où ça s'applique :** toute délégation à un sous-agent qui dépend d'un fichier produit juste avant.
- **Promu vers :** —

### L-002 — Modifier des fichiers via Edit ou un script Python du scratchpad, jamais via heredoc imbriqué
- **Statut :** Confirmé
- **Date :** 2026-10-16 · **Session :** [[journal]] Session 2
- **Contexte :** patch des tests après revues Phase 1.
- **Ce que j'ai appris :** deux échecs dans la même session : (1) heredoc bash contenant du Python avec `'''` → `unexpected EOF while looking for matching '` (rien exécuté) ; (2) séquence `"abc\n"` dans un heredoc Python non brut → vrai saut de ligne écrit dans `tests/test_schemas.py` → `SyntaxError: unterminated string literal`.
- **Ce que je fais désormais :** petites modifications → outil Edit ; modifications multiples → script Python **écrit avec l'outil Write** dans le scratchpad, chaînes brutes `r'''...'''`, `assert s.count(old) == 1` avant chaque remplacement ; puis relancer `pytest`.
- **Où ça s'applique :** toute édition de code ou de notes.
- **Récidive :** 3ᵉ occurrence en Session 3 (heredoc bash + Python multi-lignes → `unexpected EOF`), rien exécuté.
- **Récidive (sous-agent) :** Session 8, `ecc:tdd-guide` a corrigé ses propres tests via un heredoc bash contenant du Python (sans dégât constaté). → Rappeler L-002 explicitement dans le prompt de tout sous-agent qui écrit des fichiers.
- **Promu vers :** `Claude.md` §5 (2026-10-16)

### L-001 — Avant un lot de créations/éditions de fichiers : Glob de vérification + faits GateGuard groupés
- **Statut :** Confirmé
- **Date :** 2026-10-16 · **Session :** [[journal]] Session 1
- **Contexte :** scaffolding Phase 0.
- **Ce que j'ai appris :** le hook ECC GateGuard refuse la 1ʳᵉ écriture (et la 1ʳᵉ édition) de chaque fichier tant que les faits (appelant, absence de doublon, instruction verbatim) ne sont pas énoncés ; un `Read` ne vaut pas recherche, seul Glob/Grep compte. Dans un lot parallèle, seule la 1ʳᵉ édition d'un fichier est refusée, les suivantes passent → index et corps peuvent se désynchroniser. Preuve : 12 refus consignés dans [[blockers]] B-003.
- **Ce que je fais désormais :** Glob sur les chemins visés, faits énoncés pour tout le lot, puis écritures ; après un refus, vérifier quelles éditions du lot sont réellement appliquées.
- **Où ça s'applique :** toute phase qui crée ou édite des fichiers.
- **Promu vers :** —

---

## Hypothèses à confirmer en pratique

> Ce ne sont **pas** des apprentissages. Ce sont des affirmations du dossier A5 à **vérifier par l'expérience** ; chacune devient un apprentissage seulement quand le code/les tests l'ont confirmée (ou infirmée).

| # | Hypothèse (issue du dossier) | Comment la vérifier | Résultat |
|---|---|---|---|
| H-1 | Un compteur de mutations dans le mock suffit à prouver « zéro mutation » sur tous les refus | tests de refus asserting `mock.mutations == 0` | — |
| H-2 | Un verrou + une clé unique ne suffisent pas pour l'exactly-once : la réconciliation est indispensable | test crash après réservation / perte d'ACK | — |
| H-3 | Une horloge injectable rend les tests d'expiration/TTL/backoff déterministes | tests S01, S06, S07 sans `sleep` réel | — |
| H-4 | Un TTL de verrou seul est dangereux sans fencing token | test lock expiré + worker lent | — |
| H-5 | Une readiness « OK » peut masquer un SLO violé | test S05 : pod prêt, p95 900 ms vs SLO 500 ms → `PARTIAL` | — |
| H-6 | Un seul `enum` de statuts devient incohérent entre composants | relire le code après la phase 3 ; comparer avec D-016 | — |

---

## Gabarit — nouvelle entrée

```markdown
### L-0XX — Règle en une phrase actionnable
- **Statut :** Hypothèse | Confirmé | Promu | Obsolète
- **Date :** AAAA-MM-JJ · **Session :** [[journal]] AAAA-MM-JJ
- **Contexte :** ce que je faisais.
- **Ce que j'ai appris :** le fait, avec la preuve (test, erreur, mesure, relecture).
- **Ce que je fais désormais :** la nouvelle pratique concrète.
- **Où ça s'applique :** composant / type de tâche / prompt.
- **Promu vers :** `CLAUDE.md` | [[decisions]] D-0XX | —
```
