---
title: A5 — Décisions structurantes
projet: AgentDeploy
composant: A5
tags: [agentdeploy, a5, decisions, adr]
---

# Décisions structurantes (ADR)

> **Rôle :** consigner chaque choix qui structure le projet **et son pourquoi**, pour ne jamais avoir à le redécouvrir.
> **Règle :** une décision = un choix qu'il serait coûteux de défaire (architecture, contrat, sécurité, stack, périmètre). Pas les détails de code.
> **Règle 2 :** on ne supprime jamais une décision ; on la marque `Remplacée par D-xxx`.

Notes liées : [[architecture]] · [[learnings]] · [[blockers]] · [[journal]] · [[evals]]

**Statuts :** `Proposée` (issue du dossier ou de la réécriture, pas encore validée par l'équipe/enseignante) → `Acceptée` → `Remplacée` / `Abandonnée`.
**Origine :** `Dossier` (déjà dans le dossier A5) ou `Réécriture` (ajoutée pour lever une ambiguïté, à valider).

## Index

| ID | Titre | Statut | Origine |
|---|---|---|---|
| D-001 | A5 est déterministe : pas de LLM dans le chemin d'exécution | Remplacée par D-039 (utilisateur, 2026-10-19) | Dossier |
| D-002 | Fail closed partout | Acceptée (utilisateur, 2026-10-19) | Dossier |
| D-003 | Frontière A4 / Policy-HITL / A5 | Acceptée (utilisateur, 2026-10-19) | Dossier |
| D-004 | Playbooks en allowlist, jamais de shell libre | Acceptée (utilisateur, 2026-10-19) | Dossier |
| D-005 | Idempotence par état durable + hash de payload | Acceptée (utilisateur, 2026-10-19) | Dossier |
| D-006 | État `UNKNOWN` + réconciliation, pas de retry aveugle | Acceptée (utilisateur, 2026-10-19) | Dossier |
| D-007 | `RECOVERED` seulement après vérification multi-critères | Acceptée (utilisateur, 2026-10-19) | Dossier |
| D-008 | Rollback vers une révision épinglée, jamais « la dernière » | Acceptée (utilisateur, 2026-10-19) | Dossier |
| D-009 | Rollback/compensation uniquement si préautorisé | Acceptée (utilisateur, 2026-10-19) | Dossier + Réécriture |
| D-010 | MVP sur mocks ; pas de K8s réel / MCP / frontend d'abord | Acceptée (utilisateur, 2026-10-19) | Dossier |
| D-011 | Stack MVP : Python 3.11+, Pydantic v2, SQLite, Pytest (FastAPI optionnel) | Acceptée (utilisateur, 2026-10-19) | Dossier |
| D-012 | D1 (Gate + Idempotence) avant D2 (Canary/Rollback/Vérif) | Acceptée (utilisateur, 2026-10-19) | Dossier |
| D-013 | Horloge et `sleep` injectables ; timestamps ISO 8601 UTC | Acceptée (utilisateur, 2026-10-19) | Réécriture |
| D-014 | Verrou par cible avec TTL **et** fencing token | Acceptée (utilisateur, 2026-10-19) | Dossier |
| D-015 | A5 émet l'audit via outbox ; BO05 le conserve | Acceptée (utilisateur, 2026-10-19) | Dossier |
| D-016 | Catalogue de statuts à deux niveaux | Acceptée (utilisateur, 2026-10-19) | Réécriture |
| D-017 | Noms de champs du contrat = ceux du JSON `ApprovedAction` | Acceptée (utilisateur, 2026-10-19) | Réécriture |
| D-018 | Ordre du pipeline : lookup → gate → préflight → réservation | Acceptée (utilisateur, 2026-10-19) | Réécriture |
| D-019 | Les ports (Protocols) isolent Policy, infra, métriques, audit, état | Acceptée (utilisateur, 2026-10-19) | Réécriture |
| D-020 | Vault Obsidian = `D:\A5\notes`, mémoire pilotée par `CLAUDE.md` | Acceptée (utilisateur, 2026-10-19) | Réécriture |
| D-021 | Vocabulaire de statut de travail : CONÇU / SIMULÉ / EXÉCUTÉ / ÉVALUÉ | Acceptée (utilisateur, 2026-10-19) | Dossier |
| D-022 | Vault renommé `notes A5/` → `notes/` (conforme à D-020) | Acceptée | Moi (Claude) + Utilisateur |
| D-023 | Phase 0 : dépendances figées + lockfile, pas de modules vides, pytest-cov | Acceptée (utilisateur, 2026-10-19 ; pytest-cov et git init acceptés) | Moi (Claude) |
| D-024 | Contrats Phase 1 : choix de modélisation (9 points) | Acceptée (utilisateur, 2026-10-19 ; points 6-7 amendés par D-025) | Moi (Claude), plan `ecc:planner` |
| D-025 | Contrats Phase 1 durcis après revues (types stricts, bornes, AuditStatus, CompensationStep, transitions) | Acceptée (utilisateur, 2026-10-19) | Revues `ecc:architect`, `ecc:python-reviewer`, `ecc:code-reviewer` |
| D-026 | Phase 2 (D1) : cas valide = HUMAN_REVIEW/INCONCLUSIVE tant que S05 manque ; audit par receipt_id ; outbox SQLite | Acceptée (utilisateur, 2026-10-19) | Plan `ecc:planner` + Moi (Claude) |
| D-027 | Phase 2 durcie après 4 revues (clé jamais orpheline, reçu jamais acquitté à tort, store multi-threads, Policy redemandée) | Acceptée (utilisateur, 2026-10-19) | Revues `ecc:*-reviewer` |
| D-028 | Phase 3 : digest épinglé vérifié par la porte, verdict S05 multi-critères, readiness inconnue = INCONCLUSIVE | Acceptée (utilisateur, 2026-10-19) | Plan `ecc:planner` + Moi (Claude) |
| D-029 | Phase 3 durcie (paramètres stricts, trafic minimal, digest revérifié à l'écriture, verrou avec marge) | Acceptée (utilisateur, 2026-10-19) | Revues `ecc:*-reviewer` |
| D-030 | `rollback_digest` obligatoire pour tout rollback (option a de D-029) | **Acceptée** (utilisateur, 2026-10-16) | Utilisateur |
| D-031 | Phase 4 : canary S03 (garde-fous prioritaires, 1 fenêtre/palier, compensation `canary_abort` préautorisée seulement) | Acceptée (utilisateur, 2026-10-19) | Plan `ecc:planner` + Moi (Claude) |
| D-032 | Phase 4 durcie (aucun palier après expiration de l'approbation, budget S05 réservé, typage) | Acceptée (utilisateur, 2026-10-19) | Revues `ecc:*-reviewer` |
| D-033 | Phase 5a/5b : retries bornés (transitoire seulement, jamais sur effet incertain) + déploiement vérifié ; découpage 5a-5d | Acceptée (utilisateur, 2026-10-19 ; **V2 et V4 Acceptées** (utilisateur, 2026-10-16)) | Plan `ecc:planner` + Moi (Claude) |
| D-042 | Validation des décisions D-001..D-040 par l'utilisateur ; checklist §20 de l'architecture cochée | Acceptée (utilisateur, 2026-10-19) | Utilisateur + Moi (Claude) |
| D-041 | Rapport d'incident rédigé avec la LoRA désactivée ; verrou interne de `LocalHfAdvisor` | Proposée | Utilisateur (« fait aussi le point ouvert de la session 13 ») + revues `ecc:*-reviewer` |
| D-040 | Phase 8 : démo D3 du conseiller (6 scénarios simulés + `--real` sur 2 cas), invariant « mutations ≤ sans LLM », adaptateur réel hors ligne et en-tête safetensors vérifié | Acceptée (utilisateur, 2026-10-19) | Utilisateur (choix de phase) + Moi (Claude) + revues `ecc:*-reviewer` |
| D-039 | Introduire un LLM dans A5 (port `LlmAdvisor`) hors du chemin de mutation : conseiller, expliquer, prioriser, dégrader — jamais déclencher ni valider | Acceptée (utilisateur, 2026-10-19) | Utilisateur + Moi (Claude) |
| D-038 | Phase 6c : B02 aperçu séparé sans écriture, B04 snapshot vérifié (SHA-256, contenu jamais exposé), B01 relance CI bornée (mock) | Acceptée (utilisateur, 2026-10-19) | Plan + revues `ecc:*-reviewer` |
| D-037 | Phase 6a/6b : B05 arrêt coopératif (droit Policy distinct, points sûrs, jamais d'annulation rétroactive) + B03 coupe-circuit opt-in | Acceptée (utilisateur, 2026-10-19) | Plan `ecc:planner` + revues |
| D-036 | Phase 5d : saga S09 RESTORE_CONFIG (2 étapes journalisées, `config_revert` préautorisée, reprise depuis l'étape 2) | Acceptée (utilisateur, 2026-10-19) | Plan + `ecc:architect` + revues |
| D-035 | Phase 5c : reprise B08 (`reconcile(action)`, observation déterministe, Policy redemandée avant reprise, MAX_RESUMES=1) | Acceptée (utilisateur, 2026-10-19) | Plan + revues `ecc:*-reviewer` |
| D-034 | Phase 5a/5b durcie (arrêt du retrier au palier ≥ 2 conservé, budget de compensation, entrées du retrier revalidées, RV obligatoire au déploiement) | Acceptée (utilisateur, 2026-10-19) | Revues `ecc:*-reviewer` |

---

## D-001 — A5 est déterministe : pas de LLM dans le chemin d'exécution
- **Statut :** Remplacée par D-039 (utilisateur, 2026-10-19 : « Tout accepter ») · **Origine :** Dossier
- **Contexte :** A5 est le seul agent qui modifie réellement l'infrastructure.
- **Décision :** le chemin d'exécution (vérification, mutation, vérification de rétablissement) est du code déterministe : fonctions, if/else, machines à états. Un LLM peut au plus *expliquer* ; il ne décide ni n'exécute.
- **Pourquoi :** une action à effet réel doit être bornée, reproductible et vérifiable. Un LLM peut inventer une commande ou une autorisation.
- **Alternatives écartées :** LLM avec shell libre (trop de pouvoir, pas de garantie de portée) ; LLM qui choisit la remédiation (c'est le rôle de A2/A4).
- **Conséquences :** pas de dépendance à une API de modèle pour A5 ; tests entièrement déterministes ; l'explicabilité vient des reçus, pas d'un texte généré.
- **Source :** dossier §04 (« Une nuance »), §07, §11.

## D-002 — Fail closed partout
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Origine :** Dossier
- **Décision :** Policy indisponible, approbation invalide, expirée ou ambiguë → `DENIED`/attente. Jamais de mode permissif ni de contournement.
- **Pourquoi :** une panne du service d'approbation ne doit jamais devenir une autorisation implicite.
- **Alternatives écartées :** « désactiver Policy si le service est en panne ».
- **Conséquences :** test dédié « Policy injoignable → zéro mutation » ; le `FakePolicyService` doit savoir être injoignable.
- **Source :** dossier §03 (invariants), §07.

## D-003 — Frontière A4 / Policy-HITL / A5
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Origine :** Dossier
- **Décision :** A5 ne choisit pas le plan, ne calcule pas le risque, ne produit pas d'approbation, ne stocke pas l'historique de conformité. Il applique, refuse toute déviation, réconcilie, prouve.
- **Pourquoi :** éviter la duplication de A4/BO05 et les failles où l'exécuteur s'auto-autorise.
- **Conséquences :** si une fonctionnalité demande de « décider » ou « scorer », elle n'appartient pas à A5. Toute action entrante exige un `ApprovedAction`.
- **Source :** dossier §02, §07.

## D-004 — Playbooks en allowlist, jamais de shell libre
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Origine :** Dossier
- **Décision :** registre fermé de playbooks (fonctions Python typées). Un `playbook_id` inconnu → `DENIED`. Aucune commande construite à partir d'une sortie de LLM.
- **Pourquoi :** privilèges minimaux, surface d'attaque réduite, comportement auditable.
- **Alternatives écartées :** `kubectl` arbitraire ; commande générée dynamiquement.
- **Source :** dossier §03, S02, S08.

## D-005 — Idempotence par état durable + hash de payload
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Origine :** Dossier
- **Décision :** table de clés avec contrainte `UNIQUE(key)` + hash du payload. Même clé + même hash → résultat stocké ; même clé + hash différent → `KEY_CONFLICT`.
- **Pourquoi :** une retransmission ou un timeout ne doit pas produire un double effet.
- **Limite assumée :** un verrou/une clé ne garantissent pas l'exactly-once physique → réconciliation avec l'état réel (D-006).
- **Source :** dossier S02.

## D-006 — État `UNKNOWN` + réconciliation, pas de retry aveugle
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Origine :** Dossier
- **Décision :** après un timeout/crash, l'opération passe en `UNKNOWN`, puis `RECONCILING` (lecture de l'état réel). Reprise seulement des étapes non exécutées, sinon `HUMAN_REVIEW`.
- **Pourquoi :** l'appel a pu être exécuté malgré l'absence de réponse.
- **Source :** dossier §03, S07, B08.

## D-007 — `RECOVERED` seulement après vérification multi-critères
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Origine :** Dossier
- **Décision :** « action exécutée » ≠ « incident résolu ». `RECOVERED` exige readiness, 5xx, p95, replicas (et test métier si possible) **sur des fenêtres consécutives**. Télémétrie absente → `INCONCLUSIVE`, jamais `RECOVERED` par défaut.
- **Pourquoi :** HTTP 200 / job `completed` n'implique pas le respect du SLO.
- **Conséquences :** deux badges distincts dans l'UI ; fixture `METRICS_MISSING`.
- **Source :** dossier §03, S05.

## D-008 — Rollback vers une révision épinglée, jamais « la dernière »
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Origine :** Dossier
- **Décision :** le rollback vise `rollback_revision`/digest explicitement approuvé et vérifié ; jamais « l'avant-dernière version ».
- **Pourquoi :** « dernière » ne veut pas dire « saine ».
- **Source :** dossier S04, §07.

## D-009 — Rollback/compensation uniquement si préautorisé
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Origine :** Dossier + Réécriture
- **Contexte :** le schéma global d'AgentDeploy mentionne « Rollback automatique » ; le dossier exige une autorisation préexistante.
- **Décision :** « automatique » = exécuté sans intervention humaine **mais seulement** si l'`ApprovedAction` contient une autorisation explicite de compensation (`compensation_pre_authorized`). Sinon : arrêt + escalade.
- **Pourquoi :** une compensation est elle-même une mutation ; elle doit être autorisée.
- **Conséquences :** test « canary dégradé sans permission de compensation → pas de rollback ».
- **Source :** dossier S03, S09, §03 ; schéma d'architecture globale.

## D-010 — MVP sur mocks ; pas de K8s réel / MCP / frontend d'abord
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Origine :** Dossier
- **Décision :** `MockInfrastructureAdapter`, fake Prometheus, fake Policy. Kubernetes réel (kind), MCP et UI complète viennent **après** D1 et D2, et seulement si justifiés.
- **Pourquoi :** maîtriser la logique avant l'intégration ; aucune dépendance bloquante sur les autres membres ; aucune clé cloud personnelle.
- **Source :** dossier §08, §09.

## D-011 — Stack MVP : Python 3.11+, Pydantic v2, SQLite, Pytest (FastAPI optionnel)
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Origine :** Dossier
- **Décision :** voir [[architecture]] §16. SQLite mono-processus en démo ; PostgreSQL + verrou distribué seulement si multi-workers.
- **Pourquoi :** installation simple, reproductible sous Windows, suffisante pour prouver la logique.
- **À réévaluer si :** plusieurs workers concurrents, ou intégration réelle demandée.

## D-012 — D1 avant D2
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Origine :** Dossier
- **Décision :** livrer D1 (Gate + Idempotence) complète avec journaux et tests, puis D2 (Canary / Rollback / Vérification).
- **Pourquoi :** D1 contient le cœur de sécurité ; D2 en dépend.
- **Source :** dossier §08.

## D-013 — Horloge et `sleep` injectables ; timestamps ISO 8601 UTC
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Origine :** Réécriture
- **Décision :** aucune lecture directe de l'heure système dans la logique ; un port `Clock` (`now()`, `sleep()`).
- **Pourquoi :** tester expiration, TTL de verrou, backoff et fenêtres de stabilisation de façon déterministe et rapide.
- **Conséquences :** toutes les fixtures datées sont relatives à l'horloge de test.

## D-014 — Verrou par cible avec TTL et fencing token
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Origine :** Dossier
- **Décision :** verrou atomique par cible, TTL, **et** jeton de fencing monotone vérifié à l'écriture.
- **Pourquoi :** un TTL seul ne garantit pas la sûreté (un worker lent peut écrire après expiration).
- **Source :** dossier S06 (limite).

## D-015 — A5 émet l'audit via outbox ; BO05 le conserve
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Origine :** Dossier
- **Décision :** reçu canonique + hash, secrets masqués, publication idempotente, **outbox durable** si BO05 est indisponible (`AUDIT_PENDING`).
- **Pourquoi :** ne jamais perdre la trace d'une mutation ; ne pas empiéter sur la gouvernance BO05.
- **Source :** dossier S10, §09.

## D-016 — Catalogue de statuts à deux niveaux
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Origine :** Réécriture
- **Contexte :** les fiches emploient des valeurs de retour variées (`STALE` / `STALE_TARGET`, `ESCALATE` / `ESCALATED`…).
- **Décision :** (a) statut de cycle de vie d'opération (machine à états) ; (b) verdict de rétablissement (S05) ; (c) `reason_code` pour les refus/résultats spécialisés. Voir [[architecture]] §4.4.
- **Pourquoi :** éviter un seul `enum` fourre-tout et des états incohérents entre composants.
- **À valider :** avec l'équipe (impact sur le contrat `ActionResult`).

## D-017 — Noms de champs du contrat = ceux du JSON `ApprovedAction`
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Origine :** Réécriture
- **Contexte :** JSON : `approval_ref`, `approval_expires_at`, `expected_current_revision` ; pseudocodes : `authorization_ref`, `expires_at`, `expected_revision`.
- **Décision :** retenir les noms du JSON de contrat ; les pseudocodes sont adaptés.
- **Pourquoi :** le JSON est le contrat partagé avec Policy/orchestrateur ; les pseudocodes sont illustratifs.
- **À valider :** avec l'équipe avant de figer `schema_version = "1.0"`.

## D-018 — Ordre du pipeline : lookup → gate → préflight → réservation
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Origine :** Réécriture
- **Décision :** (1) schéma ; (2) lookup d'idempotence en lecture seule (renvoie un résultat déjà `COMPLETED`) ; (3) porte S01 ; (4) préflight S06 + verrou ; (5) réservation atomique de la clé ; (6) exécution.
- **Pourquoi :** un doublon tardif doit renvoyer le résultat précédent sans mutation, même si l'approbation a expiré entre-temps ; la réservation atomique reste le garde-fou contre la concurrence.
- **Question ouverte :** un refus est-il stocké sous la clé ? Position actuelle : non (seules les opérations arrivées à `READY` réservent la clé).
- **À valider :** voir [[architecture]] §18.

## D-019 — Les ports isolent Policy, infra, métriques, audit, état
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Origine :** Réécriture
- **Décision :** `PolicyService`, `InfraAdapter`, `MetricsSource`, `AuditSink`, `StateStore`, `Clock` sont des `Protocol` Python ; le MVP fournit des implémentations fake/mock.
- **Pourquoi :** autonomie vis-à-vis des autres agents ; passage à l'API réelle = changer l'implémentation, pas la logique.
- **Conséquence clé :** le mock expose un **compteur de mutations** → preuve « zéro mutation » sur les refus.

## D-020 — Vault Obsidian = `D:\A5\notes`, mémoire pilotée par `CLAUDE.md`
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Origine :** Réécriture
- **Décision :** les 6 notes (`architecture`, `decisions`, `learnings`, `blockers`, `journal`, `evals`) vivent dans `notes/` du projet ; `CLAUDE.md` impose de les lire en début de session et de les mettre à jour en fin de phase.
- **Pourquoi :** Obsidian et Claude Code partagent le même dossier ; la mémoire persiste entre sessions.
- **Alternatives :** vault externe + `--add-dir` ; projet entier comme vault (pollue les index Smart Connections).

## D-021 — Vocabulaire de statut de travail : CONÇU / SIMULÉ / EXÉCUTÉ / ÉVALUÉ
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Origine :** Dossier
- **Décision :** toute capacité porte l'un de ces statuts, suivi dans [[evals]]. Un résultat SIMULÉ n'est jamais présenté comme mesure réelle.
- **Pourquoi :** honnêteté académique et technique ; éviter de revendiquer des KPI non mesurés.

## D-022 — Vault renommé `notes A5/` → `notes/` (conforme à D-020)
- **Statut :** Acceptée (2026-10-16, utilisateur : « renomme notes »)
- **Résultat :** dossier renommé `notes/` (`.obsidian` inclus) ; `Claude.md`, `README.md`, `.gitignore` remis sur `notes/`. Rouvrir le coffre depuis `D:\A5
otes` dans Obsidian.
- **Date :** 2026-10-16 · **Origine :** Moi (Claude)
- **Contexte :** D-020, [[architecture]] §13 et l'ancien `Claude.md` parlent de `D:\A5\notes\` ; le vault réel est `D:\A5\notes A5\` (avec espace).
- **Décision (provisoire) :** ne rien renommer sans accord ; `Claude.md` pointe vers `notes A5/`. **Option recommandée à valider :** renommer en `notes/` (depuis Obsidian, coffre fermé), puis remettre `Claude.md` et `.gitignore` sur `notes/`.
- **Pourquoi :** un espace dans un chemin impose des guillemets partout (PowerShell, scripts) — source d'erreurs ; renommer un coffre Obsidian ouvert peut casser son état.
- **Alternatives écartées :** renommer d'autorité (interdit sans accord) ; corriger `architecture.md` §13 (inutile si le renommage est accepté).
- **À réévaluer si :** l'utilisateur décide de garder `notes A5/` → alors corriger D-020 et §13.
- **Liens :** [[journal]] Session 1 · D-020

## D-023 — Phase 0 : dépendances figées + lockfile, pas de modules vides
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter »)
- **Date :** 2026-10-16 · **Origine :** Moi (Claude), plan `ecc:planner`
- **Contexte :** Phase 0 = scaffolding ; l'arborescence §13 liste ~15 modules.
- **Décision :** `pyproject.toml` fige `pydantic==2.14.1` (runtime) et `pytest==8.4.2` (extra `dev`) ; sous-dépendances figées dans `requirements-lock.txt` (`pip freeze --exclude-editable`). On ne crée que `src/a5/__init__.py` et `src/a5/adapters/__init__.py` ; chaque module métier naît dans sa phase avec ses tests. Pytest strict : `--strict-markers --strict-config`, `xfail_strict`, `filterwarnings=error`.
- **Pourquoi :** des fichiers vides donneraient une fausse impression d'avancement (contraire à D-021) ; versions figées = reproductibilité.
- **Alternatives écartées :** créer tous les modules vides de §13 ; `pytest-cov` dès maintenant (dépendance hors liste → accord requis, voir question ouverte ci-dessous).
- **Conséquences :** `pytest-cov==7.1.0` ajouté à l'extra `dev` (accord utilisateur 2026-10-16) ; `--cov=a5`, couverture de branches, `fail_under = 80`. `git init` fait (accord utilisateur) ; **aucun commit sans accord**. Un avertissement d'une dépendance fera échouer la suite : on l'ignorera ponctuellement, jamais globalement.
- **Liens :** [[architecture]] §13, §16 · D-011 · [[journal]] Session 1

## D-024 — Contrats Phase 1 : choix de modélisation
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter »)
- **Date :** 2026-10-16 · **Origine :** Moi (Claude), plan `ecc:planner`
- **Contexte :** [[architecture]] §4 donne des contrats « illustratifs, à stabiliser » ; il faut des choix précis pour coder `schemas.py`.
- **Principe directeur :** **le schéma valide la forme, jamais la décision.** `AUTH_WRONG`, `AUTH_EXPIRED`, `STALE_TARGET` passent le schéma ; c'est la porte (Phase 2) qui les refuse → les tests « zéro mutation » portent bien sur la porte.
- **Décisions :**
  1. `ActionType` limité à 4 valeurs (`ROLLBACK_DEPLOYMENT`, `DEPLOY_IMAGE`, `CANARY_ROLLOUT`, `RESTORE_CONFIG`) ; `RERUN_CI_JOB`/`MODEL_ROLLBACK`/`FAILOVER` ajoutés avec B01/B09/B10. Discriminant inconnu → rejet (fail closed).
  2. Bornes : `max_duration_s` ∈ [1, 900] ; `scope.max_targets` ∈ [1, 10].
  3. Datetime naïf → rejet ; offset non UTC → **normalisé** en UTC (hash stable).
  4. `scope` obligatoire et contient **`envs`** (ajout) + `namespaces` + `max_targets` — sans `envs`, `AUTH_WRONG` (staging vs production) n'est pas exprimable.
  5. `rollback_revision` doit être égal à `target.revision` et différent de `expected_current_revision`.
  6. `ActionResult` : `health_status` (§4.2) remplacé par `verdict: RecoveryVerdict` + `reason_code` séparés (D-016) ; `RECOVERED` ⇒ verdict `RECOVERED` ; `DENIED/EXPIRED/STALE_TARGET` ⇒ `reason_code` obligatoire. `NOT_FOUND` fusionné dans `NO_TARGET`. `STALE` (préflight) et `STALE_TARGET` (reason_code) coexistent.
  7. Machine à états §5 appliquée à l'identique **+ `VERIFYING → HUMAN_REVIEW`** (correction d'incohérence : §15 exige `INCONCLUSIVE / HUMAN_REVIEW` quand les métriques manquent, le diagramme ne le permettait pas). `RECONCILING→VERIFYING` et `VALIDATING→CANCELLED` **non** ajoutés.
  8. `params` : dict de scalaires (str/int/bool) ; gel Pydantic superficiel accepté, intégrité protégée par `payload_hash` (sha256 du JSON canonique, clés triées).
  9. `FakeClock` et le loader de fixtures vivent dans `src/` (les démos en ont besoin) ; le loader n'accepte que les 9 noms connus (pas de chemin arbitraire).
- **Question ouverte (Phase 2) :** `expected_uid`/`expected_resource_version` optionnels dans le schéma ; le préflight doit-il refuser (fail closed) s'ils sont absents ? Proposition : oui pour `DEPLOY_IMAGE`/`CANARY_ROLLOUT` (déjà obligatoire pour `DEPLOY_IMAGE`), à trancher pour les autres.
- **Conséquences :** contrat `ActionResult` à faire valider par l'équipe (retrait de `health_status`).
- **Liens :** [[architecture]] §4, §5, §15, §18 · D-007, D-016, D-017 · [[journal]] Session 2

## D-025 — Contrats Phase 1 durcis après revues
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter »)
- **Date :** 2026-10-16 · **Origine :** revues `ecc:architect` (4 HIGH), `ecc:python-reviewer` (2 HIGH), `ecc:code-reviewer` (2 HIGH)
- **Contexte :** la 1ʳᵉ version des contrats (304 tests verts) laissait passer des coercitions silencieuses, des identifiants dangereux, des entrées non bornées, et quatre trous de contrat qui auraient imposé une rupture en Phase 2.
- **Décisions — sécurité de la forme :**
  1. **Types stricts** : `StrictInt`/`StrictBool` pour tous les entiers/booléens de contrat (`"yes"`, `1`, `True`, `"120"`, `120.0` refusés là où ils changeraient le sens) ; datetime ISO 8601 seulement (epoch refusé) ; dépassement de plage → `ValidationError` (jamais `OverflowError`) ; floats finis, `-0.0` normalisé.
  2. **Identifiants** : `IdStr` commence par un alphanumérique (`--all`, `-`, `.`, `..` refusés) ; `env`/`namespace`/`deployment` = DNS-1123.
  3. **Bornes** : `params` ≤ 32 entrées, clés `^[a-z][a-z0-9_]{0,63}$`, chaînes ASCII imprimables ≤ 256, entiers ±1e9 ; tailles max sur toutes les collections ; doublons refusés dans `scope` ; `monitor_sec` ≤ 900 et Σ`monitor_sec` ≤ `max_duration_s`. *La liste blanche des clés par playbook reste en Phase 2.*
  4. **JSON** : clés dupliquées refusées (`DuplicateKeyError`), pour l'action comme pour les fixtures.
  5. **Erreurs** : `hide_input_in_errors=True` — les valeurs reçues ne sont pas recopiées dans les messages (logs).
  6. **`payload_hash`** revalide l'objet (un `model_construct` non conforme lève) et exclut les valeurs par défaut (ajout futur d'un champ optionnel ⇒ hash inchangé, pas de faux `KEY_CONFLICT`). *Limite assumée :* `params` reste un dict mutable ; la porte S01 calcule le hash une fois et le fige dans `ExecutionPermit` (Phase 2 : revérifier avant mutation).
- **Décisions — contrat (amendent D-024 points 6-7) :**
  7. **`AuditStatus`** (`DELIVERED`/`PENDING`/`INCOMPLETE`) séparé de `reason_code` ; `AUDIT_PENDING`/`AUDIT_INCOMPLETE` retirés de `ReasonCode` (15 valeurs) ; `audit_ref` présent ⇔ `DELIVERED`. EV-030 devient : reçu impossible à construire ⇒ `audit_status=INCOMPLETE`.
  8. **`ActionResult`** gagne `idempotency_key` (obligatoire), `correlation_id`, `audit_status` (obligatoire) ; RECOVERED ⇔ verdict RECOVERED (dans les deux sens) ; un refus a un `reason_code` et **pas** de verdict. `ActionReceipt` : refus ⇒ `reason_code`.
  9. **`ExecutionPermit`** gagne `incident_id` et `approval_expires_at` (revérifier l'expiration juste avant RUNNING).
  10. **`CompensationStep(playbook_id, params)`** remplace les chaînes (ex. rollback vers `rev18` en compensation d'un canary).
  11. **`MetricsSample`** déplacé dans `schemas.py` (type de retour du port `MetricsSource`).
  12. **Machine à états** : `VALIDATING` couvre §6 étapes 3-5 → `BUSY`/`KEY_CONFLICT` sortent en `DENIED` + `reason_code` ; ajout `RECONCILING → VERIFYING` (effet constaté appliqué : vérifier sans re-muter) ; ajout `COMPENSATING → HUMAN_REVIEW` (la vérification post-compensation reste dans `COMPENSATING`).
  13. **Contre-revue `ecc:code-reviewer`** (11/13 corrigés, 0 CRITICAL/HIGH ; MEDIUM traités) : datetime = **chaîne ISO 8601 complète avec fuseau** ou `datetime` aware (l'epoch en chaîne `"1760000000"` est refusé) ; `loads_strict_json` borne la taille (1 Mo) et convertit `RecursionError` en `ValueError` ; **`READY → {EXPIRED, DENIED, CANCELLED}`** ajoutés (revérification juste avant RUNNING) ; `FakeClock` refuse booléen et dépassement de plage sans muter. *Non traités (LOW, assumés)* : `e.errors()`/`e.json()` exposent encore l'entrée → les appelants utiliseront `include_input=False` ; `DnsLabel` refuse les points dans `deployment` (sous-domaine DNS-1123 autorisé par K8s) — suffisant pour la démo.
- **À trancher plus tard (non codé) :** table verdict → statut en Phase 3 (proposition : `PARTIAL`→`HUMAN_REVIEW`, `WATCH`→`HUMAN_REVIEW` à l'échéance de `max_duration_s`, `INCONCLUSIVE`→`HUMAN_REVIEW`, `FAILED`→`FAILED`) ; `expected_uid`/`expected_resource_version` obligatoires au préflight (fail closed) pour quels types ; dernier palier canary forcé à 100 % (règle conservée, à confirmer avec Policy).
- **Écart avec [[architecture]] §4.2/§4.4 :** `health_status` et `AUDIT_*` en `reason_code` sont remplacés — non reporté dans `architecture.md` (choix de conception, pas incohérence) ; à valider avec l'équipe.
- **Liens :** D-002, D-009, D-016, D-024 · [[evals]] EV-009, EV-014, EV-023, EV-027, EV-029, EV-030 · [[journal]] Session 2

## D-026 — Phase 2 (D1) : choix d'implémentation de la porte et de l'idempotence
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter »)
- **Date :** 2026-10-16 · **Origine :** plan `ecc:planner` + arbitrages Moi (Claude)
- **Contexte :** D1 doit prouver « zéro mutation sur refus » et « un seul effet sur doublon » avant que S05 (vérification) n'existe (Phase 3).
- **Décisions :**
  1. **Cas valide en Phase 2 → `HUMAN_REVIEW` + verdict `INCONCLUSIVE`** via `NoTelemetryVerifier` (port `Verifier`). Jamais `RECOVERED` sans télémétrie (D-007). Les attendus `RECOVERED` des fixtures restent la cible Phase 3, documentée par un test `xfail(strict=True)`. La démo affiche « action exécutée : OUI / incident résolu : NON PROUVÉ ».
  2. Table verdict → statut : `RECOVERED→RECOVERED` ; `INCONCLUSIVE/PARTIAL/WATCH→HUMAN_REVIEW` ; `FAILED→FAILED→ESCALATED` (aucune compensation en Phase 2).
  3. Transition ajoutée **`READY → STALE_TARGET`** (revérification TOCTOU juste avant RUNNING).
  4. Ordre §6 conservé (D-018) ; **un refus n'est jamais stocké sous la clé** ; un refus après réservation libère la clé (`abandon`).
  5. Exceptions d'infra classées : `InfraPermanentError` (rien appliqué, certain) → `FAILED→ESCALATED` ; `InfraUncertainError`/inattendue → `UNKNOWN` + `RECONCILE_FIRST`, rappel = résultat stocké, **aucune** nouvelle mutation (réconciliation en Phase 5).
  6. Fencing : la méthode mutante de l'adaptateur reçoit le `fencing_token` ; l'adaptateur refuse un jeton inférieur au plus haut vu (EV-015). Verrou SQLite : ligne jamais supprimée → jeton monotone.
  7. Audit : clé de publication = **`receipt_id`** (par opération, pas `action_id`) ; outbox durable = table SQLite `audit_outbox` (écrite **avant** publication) ; `JsonlAuditSink` = faux BO05 ; `ActionReceipt.params_redacted` (secrets → `***`).
  8. Policy injoignable = **exception** (pas une valeur) → toute exception de `verify` ⇒ `DENIED` (fail closed).
  9. Dossiers de test sous `D:\A5\data\runtime\pytest\` (règle « rien hors de `D:\A5` ») ; **jamais supprimés automatiquement** (suppression = accord utilisateur).
- **Limites assumées :** un vrai crash du processus laisse la clé `RESERVED` (rappel → `BUSY`) jusqu'à la reprise B08 (Phase 5) ; `expected_uid`/`expected_resource_version` absents ⇒ contrôles sautés (D-024 ouverte).
- **Liens :** [[architecture]] §6, §7 S01/S02/S06/S10 · D-007, D-014, D-015, D-018 · [[journal]] Session 3

## D-027 — Phase 2 durcie après 4 revues (sécurité, Python, code, base de données)
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter »)
- **Date :** 2026-10-16 · **Origine :** revues `ecc:security-reviewer`, `ecc:python-reviewer`, `ecc:code-reviewer`, `ecc:database-reviewer` (0 CRITICAL ; 6 HIGH distincts)
- **Constat central (sécurité) :** aucun chemin trouvé vers `restore_revision` sans permis valide, après expiration, hors scope, sur cible modifiée, Policy en panne, ni deux fois pour la même clé (sondes dans le scratchpad).
- **Décisions (HIGH corrigés, tests écrits avant le code) :**
  1. **Jamais de clé `RESERVED` orpheline** : toute exception entre réservation et RUNNING → `abandon` ; toute exception après RUNNING → clé `UNKNOWN`/`RECONCILE_FIRST` (résultat minimal sans I/O), opération → `UNKNOWN` si encore `RUNNING`, puis l'erreur **remonte** (aucun succès inventé).
  2. **Reçu jamais acquitté à tort** : le faux BO05 stocke une empreinte du reçu ; même clé + contenu différent → `AuditConflictError` → `audit_status=PENDING` (visible), au lieu d'un faux `DELIVERED`.
  3. **Store** : `close()` ferme tout et toute utilisation ultérieure lève `StoreClosedError` dans **tous** les threads ; connexions des threads terminés fermées (`weakref.finalize`) ; `COMMIT` dans le `try` (rollback si échec) ; datetime naïf refusé ; identifiant `OP-n` calculé sur l'identifiant (plus sur `rowid`).
  4. **Typage** : `ApprovedAction` au lieu de `Any` ; variantes dérivées de l'union (`get_args`), plus de liste dupliquée.
- **Décisions (MEDIUM retenus) :** détail du refus tracé (`evidence_ids` = `GATE-<contrôle>`, aussi dans le reçu via `ActionReceipt.evidence_ids`) ; **Policy redemandée à la revérification** (révocation tardive vue avant RUNNING) ; masquage élargi (noms : auth, credential, passwd, cookie, session, private… ; valeurs : `Bearer`, clé AWS, PEM, JWT) ; ligne JSONL corrompue ignorée ; journalisation `logging` dans chaque `except`.
- **Limites assumées (non corrigées en Phase 2, à revoir) :**
  - recul d'horloge (`SystemClock` non monotone) : une approbation expirée redevient valide si l'horloge recule → garde-fou monotone à prévoir (Phase 5 / B08) ; un test existant simule volontairement ce recul ;
  - réutilisation d'un `approval_ref` avec une autre clé : contrôle d'usage unique = responsabilité de Policy (frontière D-003) ;
  - `params` reste un dict mutable : protégé par `payload_hash` + revérification avant RUNNING ;
  - faux BO05 : verrou intra-processus seulement ; intégrité de la base SQLite non signée (HMAC à envisager hors MVP) ;
  - pas de migrations de schéma (`user_version`) ; index secondaires absents (volumes de démo).
- **Liens :** D-002, D-005, D-006, D-014, D-015, D-026 · [[journal]] Session 3 · [[evals]]

## D-028 — Phase 3 : rollback épinglé (S04) et verdict de rétablissement (S05)
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter »)
- **Date :** 2026-10-16 · **Origine :** plan `ecc:planner` + arbitrages Moi (Claude)
- **Contexte :** prouver le rétablissement sans jamais déclarer `RECOVERED` sur un simple statut d'outil (D-007), et refuser un rollback vers une révision dont le contenu ne correspond plus à ce qui a été approuvé (D-008).
- **Décisions :**
  1. **Digest épinglé** (`RollbackDeploymentAction.rollback_digest`, optionnel) : s'il diffère du digest live de la révision cible → **refus par la porte S01** (`STALE_TARGET`, `GateCheck.PINNED_DIGEST_MISMATCH`), zéro mutation, aussi revérifié avant RUNNING ; le playbook garde le contrôle en défense en profondeur. Absent → pas de contrôle (`DIGEST-UNPINNED`), compatibilité ; à rendre obligatoire plus tard (D-008).
  2. **S05 = `HealthVerifier`** branché sur le port `Verifier` : contrôles sans métrique d'abord (SLO absents, budget de temps, révision, digest, replicas), puis stabilisation + N fenêtres via `Clock.sleep` (aucune attente réelle). Constantes : `MIN_SAMPLES=30`, `REQUIRED_WINDOWS=3`, `WINDOW_S=30`, `STABILIZATION_S=30`.
  3. **Agrégation prudente** : `FAILED` (5xx) > `INCONCLUSIVE` (télémétrie insuffisante) > `PARTIAL` (p95 hors SLO) > `WATCH` (fenêtres saines non consécutives) > `RECOVERED`. Égalité au seuil = sain. Readiness inconnue = `INCONCLUSIVE` (fail closed). Readiness « OK » + mauvais digest = `FAILED` (EV-021).
  4. Port `InfraAdapter` inchangé (pas de `wait_ready` en Phase 3 : mock synchrone ; polling réel = S08).
  5. `RecoveryReport` et `RollbackReceipt` restent en mémoire ; seuls leurs identifiants (`RR-…`, `RB-…`) entrent dans `ActionResult` et le reçu (persistance complète : Phase 5).
- **Conséquences :** la vérification consomme le budget de 120 s des fixtures (30 + 3×30) ; un `max_duration_s` plus court donne `INCONCLUSIVE/BUDGET_EXCEEDED`. Le xfail strict `RECOVERED` (D-026) devient un test vert avec `HealthVerifier`.
- **Liens :** [[architecture]] §7 S04/S05 · D-007, D-008, D-026 · [[evals]] EV-001, EV-016..021 · [[journal]] Session 4

## D-029 — Phase 3 durcie après 3 revues (S05 non trompable, digest revérifié à l'écriture)
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter »)
- **Date :** 2026-10-16 · **Origine :** revues `ecc:security-reviewer` (1 HIGH), `ecc:python-reviewer` (2 HIGH), `ecc:code-reviewer` (APPROVE, 1 MEDIUM) — 0 CRITICAL
- **Décisions (tests écrits avant le code) :**
  1. **Paramètres de `HealthVerifier` = entiers stricts** (ni bool, ni float, ni NaN) : `min_samples=nan` désactivait le contrôle d'échantillons → faux RECOVERED (HIGH sécurité).
  2. **Trafic minimal** : `MIN_REQUESTS = 30` par fenêtre ; sans trafic, l'absence d'erreur ne prouve rien → `LOW_SAMPLES` → INCONCLUSIVE.
  3. **Échantillon revalidé** : une source défectueuse (NaN via `model_construct`) = panne de métriques (`METRICS_ERROR`), jamais une mesure saine.
  4. **Digest revérifié par l'adaptateur au moment d'écrire** : le port `InfraAdapter.restore_revision` gagne `expected_digest` (défaut `None`, rétro-compatible) ; une écriture épinglée dont le contenu a changé est refusée (`PreconditionFailedError`, 0 mutation).
  5. **Verrou** : TTL = `max_duration_s + LOCK_GRACE_S` (30 s) — la vérification S05 consomme tout le budget ; le jeton est revérifié après la vérification : verrou perdu ⇒ `RECOVERED` rétrogradé en `INCONCLUSIVE` (`LOCK-LOST-DURING-VERIFY`). Deux tests Phase 2 ajustés à ce TTL (spécification changée, pas affaiblie).
  6. `action_id` ≤ 100 caractères (`ActionIdStr`) : les identifiants dérivés `RR-…`/`RB-…-<jeton>` restent valides.
  7. Typage : `isinstance(action, RollbackDeploymentAction)` au lieu de `getattr` (gate, health) ; `HealthVerifier.verify` découpé (`_precheck`, `_observe`, `_classify`, `_aggregate`, `_report`) ; `rollout_override` du mock validé (champs autorisés, types).
- **Écart assumé au pseudocode §7 S05 :** `[saine, p95, saine]` → `WATCH` (+ P95, INTERMITTENT) et non `PARTIAL` ; `PARTIAL` seulement si aucune fenêtre saine (plus prudent, cohérent EV-016/018).
- **Question ouverte (à trancher par l'utilisateur) :** sans `rollback_digest`, le digest servi n'est pas contrôlé (`DIGEST-UNPINNED`) et un rollback peut finir `RECOVERED` ; Policy ne lie pas le payload (seulement `approval_ref`). Options : (a) rendre `rollback_digest` obligatoire pour un rollback ; (b) plafonner à `WATCH` sans digest épinglé ; (c) garder (compatibilité). Les fixtures actuelles sont non épinglées.
- **Limites restantes :** l'état `after` est lu avant les fenêtres (non relu à la fin) ; `RecoveryReport`/`RollbackReceipt` non persistés (identifiants seulement) ; paramètres du vérificateur absents du rapport.
- **Liens :** D-007, D-008, D-014, D-028 · [[journal]] Session 4 · [[evals]]

## D-030 — `rollback_digest` obligatoire pour tout rollback
- **Statut :** Acceptée · **Date :** 2026-10-16 · **Origine :** Utilisateur (« option (a) »), sur proposition D-029
- **Décision :** `RollbackDeploymentAction.rollback_digest: Sha256Ref` sans défaut. Un rollback sans digest épinglé est un payload invalide (refusé avant toute opération). Le contenu servi après rollback est toujours comparé au digest approuvé (`DIGEST-OK` / `DIGEST-MISMATCH` → FAILED) ; `DIGEST-UNPINNED` ne subsiste que pour les types non-rollback.
- **Pourquoi :** sans épinglage, un rollback pouvait finir `RECOVERED` en servant un contenu non approuvé (D-008) ; Policy ne lie que `approval_ref`, pas le payload.
- **Conséquences :** les 8 fixtures de rollback épinglent le digest de rev17 et décrivent un état de rollout complet ; tests mis à jour en RED par `ecc:tdd-guide` (31 échecs attendus), puis GREEN : `1140 passed`. Contrat partagé à communiquer à Policy/A4 (nouveau champ obligatoire).
- **Liens :** D-008, D-028, D-029 · [[journal]] Session 5

## D-031 — Phase 4 : canary progressif (S03) et compensation préautorisée
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Date :** 2026-10-16 · **Origine :** plan `ecc:planner` + arbitrages Moi (Claude)
- **Décisions :**
  1. Port `InfraAdapter.set_traffic(target, percent, *, image_digest, fencing_token, expected_resource_version)` : 1 mutation par palier ; 100 % = promotion (nouvelle version stable), 0 % = retrait du canary.
  2. Playbook `canary_rollout` (allowlist) : par palier, écrire → `Clock.sleep(monitor_sec)` → **une** fenêtre → juger. **Garde-fou violé (5xx, p95) → ABORTED, prioritaire** sur volume insuffisant → PAUSED ; arrêt à la 1ʳᵉ fenêtre non saine ; source en panne → PAUSED. Le playbook ne compense jamais.
  3. Compensation = registre séparé `COMPENSATIONS` (`canary_abort`, une mutation), non exécutable comme action principale ; exige `compensation_pre_authorized=True` **et** exactement une étape allowlistée (porte : `COMPENSATION_NOT_ALLOWED`), approbation non expirée et verrou tenu. Vérifiée par S05 (retour au stable) : `COMPENSATED` seulement si RECOVERED + digest stable connu + plus de canary ; sinon `HUMAN_REVIEW/PARTIAL`. Aucun retry.
  4. PROMOTED → S05 via `StateVerifier.verify_state(expected_revision, expected_digest)` (un vérificateur sans `verify_state` ne prouve rien → INCONCLUSIVE). PAUSED → `HUMAN_REVIEW/PAUSED/INCONCLUSIVE`, S05 non appelé. S05 en échec après promotion → ESCALATED, sans compensation en Phase 4.
  5. Porte : canary sans SLO → `CANARY_NO_SLO`. Aucune nouvelle fixture JSON (scénarios construits depuis CANARY_BAD). Tests existants ajustés (spécification étendue, pas affaiblie) : `test_registry_*`, listes exactes de `GateCheck` et `HealthDeviation`.
- **Liens :** D-009, D-028, D-029 · [[evals]] EV-022..025 · [[journal]] Session 5

## D-032 — Phase 4 durcie après 3 revues (expiration pendant le canary, budget S05)
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Date :** 2026-10-16 · **Origine :** revues `ecc:security-reviewer` (1 HIGH), `ecc:python-reviewer` (1 HIGH), `ecc:code-reviewer` (0 HIGH, 4 MEDIUM) — 0 CRITICAL
- **Décisions (tests écrits avant le code) :**
  1. **Échéance des paliers = min(RUNNING + max_duration_s − budget S05 (120 s), approval_expires_at)** : aucun palier n'est écrit si son observation finit après l'expiration de l'approbation (HIGH sécurité : un canary pouvait être promu à 100 % après expiration alors que sa compensation était refusée) ; S05 garde son budget avant la fin du verrou. Le test `test_ev022_expired_approval_blocks_the_compensation` encodait le scénario vulnérable : son échéance passe de 17:31:40 à 17:32:00.
  2. Typage : routage canary seulement si `isinstance(action, CanaryRolloutAction)` ; `_after_canary`/`_compensate` typés.
  3. `last_percent` = dernier palier **appliqué** ; verrou revérifié après la vérification de compensation (perdu ⇒ pas de `COMPENSATED`) ; compensation à effet incertain tracée `COMP-UNCERTAIN` (revue humaine, aucun retry).
  4. Cible du canary : `target.revision == expected_current_revision` invalide (schéma) ; révision déjà connue avec un autre digest → `STALE_TARGET/PINNED_DIGEST_MISMATCH` (porte).
- **Limites restantes :** canary préexistant du même digest non détecté à la porte ; compensation préautorisée sans digest stable connu non refusée en amont (fail closed : jamais `COMPENSATED`) ; plan réduit au seul palier 100 accepté (à valider côté Policy).
- **Liens :** D-029, D-031 · [[journal]] Session 5

## D-033 — Phase 5 : retries bornés (S07), déploiement vérifié (S08) et découpage en lots
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Date :** 2026-10-16 · **Origine :** plan `ecc:planner` + Moi (Claude)
- **Découpage :** 5a S07 retries, 5b S08 `deploy_image` (mock), 5c B08 reprise (`reconcile`), 5d S09 saga (table `steps`). 5a+5b livrés d'abord ; 5c/5d attendent la validation des points V1-V5 (ci-dessous).
- **Décisions 5a :** classification TRANSIENT (`InfraTransientError` 429/503, certain non appliqué) / PERMANENT (401/403 `AccessDeniedError`, préconditions) / UNKNOWN (timeout, inattendu) ; **seul TRANSIENT est retenté** ; UNKNOWN → RECONCILE_FIRST immédiat (aucun sleep, aucune 2ᵉ tentative) ; `MAX_ATTEMPTS=3`, backoff exponentiel plafonné 8 s + jitter **déterministe** (RNG injecté), Retry-After respecté (plafond 60 s) ; budget = échéance des paliers (D-032) ; avant chaque nouvelle tentative : jeton toujours courant et approbation non expirée (Policy non redemandée entre tentatives) ; même fencing token ; `RetryReport` sans message d'erreur (nom de classe seulement).
- **Décisions 5b :** port `deploy_image(target, digest, *, fencing_token, expected_resource_version, expected_uid)` ; `DeploymentReceipt` ; vérification S05 par `verify_state(target.revision, image_digest)` ; digest inconnu → NO_TARGET 0 mutation ; 403 → 1 tentative ; crashloop → FAILED → ESCALATED.
- **À valider avant 5c/5d :** V1 `reconcile(action)` (payload non persisté, secrets) plutôt que `reconcile(key)` ; V2 saga MVP = RESTORE_CONFIG en 2 étapes (config puis redémarrage) ; V3 Policy redemandée avant toute reprise B08 mais pas entre deux retries ; V4 PARTIAL sans compensation passe par FAILED→COMPENSATING→HUMAN_REVIEW (ou ajouter FAILED→HUMAN_REVIEW) ; V5 `MAX_RESUMES=1`.
- **Validation utilisateur (2026-10-16) :** « OK commit 5a+5b+5c, V2 et V4 OK, puis 5d » → V2 et V4 **Acceptées** ; V1, V3, V5 implémentés en 5c (D-035), commités avec accord.
- **Liens :** D-006, D-014, D-032 · [[evals]] EV-011..013 · [[journal]] Session 6

---

## D-034 — Phase 5a/5b durcie après revues
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Date :** 2026-10-16 · **Origine :** revues `ecc:python-reviewer`, `ecc:code-reviewer`, `ecc:security-reviewer` (+ contre-revue sécurité : rien à signaler)
- **Contexte :** HIGH (2 revues) : au palier ≥ 2 d'un canary, `RetryExhaustedError` / `RetryAbortedError` / `AccessDeniedError` (sous-classes d'`InfraPermanentError`) étaient avalés en `PAUSED` ; raison (EXPIRED/DENIED/RETRY_EXHAUSTED) et rapport `RTY-…` perdus.
- **Décision :**
  1. Palier ≥ 2 arrêté par le retrier → `PAUSED` (aucune nouvelle écriture), `HUMAN_REVIEW` avec la **raison précise** (`RETRY_EXHAUSTED` / `DENIED` / `EXPIRED`), preuves `CANARY-WRITE-STOPPED-<pct>` (+ `INFRA-ACCESS-DENIED`) et rapport `RTY-…`. Pas de compensation automatique (verrou ou approbation invalides, ou décision humaine).
  2. Preuves `RTY-…` : rapports à ≥ 2 tentatives **ou** arrêtés (RETRY_EXHAUSTED / GUARD_STOPPED).
  3. Compensation : retrier propre (`RTY-COMP-…`), échéance = expiration de l'approbation (l'échéance des paliers est consommée par le monitoring), même garde jeton + expiration ; jamais de retry sur effet incertain.
  4. Retrier : `status_code` conservé seulement si entier 100-599 ; `error_type` ramené au format `IdStr` (≤ 64) ; Retry-After revalidé à l'usage (`INVALID_RETRY_AFTER`) ; jitter invalide → arrêt sans sleep (`INVALID_JITTER`) ; garde en exception → `DENIED` ; `max_attempts` ≤ 50 ; interruptions (`KeyboardInterrupt`) propagées sans être enregistrées.
  5. `DeployImageAction.expected_resource_version` **obligatoire** ; porte + mock refusent une révision listée dont le digest est inconnu (fail closed).
- **Conséquences :** 28 tests (`tests/test_phase5_review_fixes.py`) ; `tests/test_schemas.py::deploy_payload` reçoit `expected_resource_version`.
- **Limites acceptées (à réévaluer) :** Policy non redemandée entre deux tentatives (fenêtre ≤ 3 tentatives, Retry-After ≤ 60 s, expiration vérifiée) ; « 503 = certainement non appliqué » est une **condition de contrat** pour tout adaptateur réel ; un timeout unique (sans retry) ne produit pas de preuve `RTY-…` ; jitter par défaut non graine (`random.Random()`), les tests injectent une source.
- **Liens :** D-032, D-033 · [[journal]] Session 6

---

## D-035 — Phase 5c : reprise après effet incertain (B08)
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Date :** 2026-10-16 · **Origine :** plan `ecc:planner` (D-033 V1/V3/V5) + revues code, sécurité, base de données
- **Décision :** `Executor.reconcile(action)` (V1 : action complète, payload non persisté). Sous verrou fencé : `UNKNOWN → RECONCILING` persisté, lecture de la cible, observation déterministe :
  - APPLIED (révision + digest cibles, UID pour un déploiement) → vérification S05 **sans mutation**, Policy non appelée ;
  - NOT_APPLIED (révision attendue **et** resourceVersion attendue identique, UID) → `authorize` + `recheck` (Policy redemandée, V3) puis **une** reprise (`MAX_RESUMES=1`, V5) avec un nouveau jeton ;
  - DIVERGED / UNSUPPORTED (canary, RESTORE_CONFIG) / lecture impossible / limite de reprise / revalidation refusée → `HUMAN_REVIEW`, zéro mutation.
  - Reçu distinct `RCPT-<op>-R<n>` ; clé `UNKNOWN → COMPLETED` (ou reste `UNKNOWN` si la reprise est à nouveau incertaine).
- **Durcissements après revues :** NOT_APPLIED exige `expected_resource_version` (la révision seule peut être lue en retard → risque de 2ᵉ mutation, constaté en RED) ; si la finalisation échoue après un statut terminal, la clé est soldée en `HUMAN_REVIEW` (`RECON-FINALIZE-FAILED`) au lieu de rester bloquée.
- **Limites acceptées :** un crash du processus en `RUNNING`/`VERIFYING` pendant une reprise laisse l'opération non réconciliable automatiquement (refus `BUSY`) → procédure humaine à prévoir ; un reçu `-R<n>` peut être réutilisé si la réconciliation précédente a été interrompue après publication (non testé) ; comptages `rounds` (Python) et `resume_count` (SQL) sur deux chemins.
- **Liens :** D-006, D-033, D-034 · [[evals]] EV-010 · [[journal]] Session 7

---

## D-036 — Phase 5d : saga S09 RESTORE_CONFIG
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Date :** 2026-10-16 · **Origine :** V2/V4 (Acceptées) + relecture `ecc:architect` + revues code, sécurité, base de données (+ contre-revue)
- **Décision :**
  - `RestoreConfigAction` : `config_digest` / `expected_config_digest` épinglés, `expected_resource_version` obligatoire, révision inchangée. Deux étapes codées en dur : `apply_config` puis `restart_rollout` (le redémarrage revérifie la config).
  - Journal SQLite `steps` : `STARTED` persisté **avant** chaque mutation ; transitions explicites `SAGA_STEP_TRANSITIONS` (DONE → COMPENSATED | COMPENSATION_FAILED), gardées aussi côté SQL (`AND status = ?`).
  - Échec certain de l'étape 2 → `FAILED → COMPENSATING` (V4) ; compensation `config_revert` seulement si préautorisée, partant de la RV journalisée après l'étape 1 ; invariant relu (config d'origine **et** aucune génération de redémarrage en plus) → `ESCALATED/COMPENSATED`, sinon `HUMAN_REVIEW/PARTIAL`. Toute erreur pendant la compensation → revue humaine (jamais bloquée en COMPENSATING). Un redémarrage n'est jamais compensé.
  - Reprise B08 : observation stricte journal + live ; reprise depuis l'étape 2 seulement si l'étape 1 est DONE et la RV live = RV journalisée ; APPLIED seulement à **+1** génération ; porte avec `resume_step ∈ {1, 2}` (autre valeur = erreur d'appel).
- **Arbitrages :** compensation incertaine → étape 1 laissée DONE (inconnu) ; compensation appliquée mais invariant faux → étape 1 COMPENSATED (ce qu'A5 a fait) + issue PARTIAL (la preuve) ; cause d'échec = code (`RETRY_EXHAUSTED`, `ACCESS_DENIED`, motif de garde) ou nom de type d'erreur.
- **Écart avec architecture.md :** la table `steps` n'a pas les colonnes `proof` / `compensation_approved` : la preuve est `rv_after` + `generation_before`, l'autorisation de compenser vit dans l'action (D-009).
- **Limites acceptées :** crash entre la mutation de l'étape 1 et son checkpoint DONE → DIVERGED (revue humaine) ; un redémarrage par un tiers d'exactement +1 génération est indiscernable de celui d'A5 ; la compensation ne redemande pas Policy (préautorisation de l'action, D-009) ; pas de versionnement du schéma SQLite (`user_version`) ; 2 branches défensives de `_compensate_saga` non couvertes (jugées inatteignables par la revue de code).
- **Liens :** D-009, D-033, D-035 · [[evals]] EV-026, EV-027 · [[journal]] Session 8

---

## D-037 — Phase 6a/6b : B05 Emergency Stop et B03 coupe-circuit
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Date :** 2026-10-16 · **Origine :** plan `ecc:planner` (Q1, Q2, Q6) + revues code, sécurité, base de données (+ contre-revue)
- **B05 :** `Executor.request_stop(StopRequest)` ; droit d'arrêt vérifié par `Policy.verify_stop` (**distinct** de l'`approval_ref`, Q1) ; la demande doit viser **l'action de la clé** (sinon `DENIED/ACTION_MISMATCH`) ; aucun appel à l'infrastructure. Arrêt coopératif aux points sûrs : avant RUNNING (clé abandonnée, `READY → CANCELLED`, 0 mutation), entre deux paliers canary, entre les étapes de la saga → `RUNNING → CANCELLED` + `STOP-HONORED` (+ `STOP-PARTIAL-STATE-LEFT` si des écritures ont eu lieu) ; **aucun** rollback ni compensation (Q6). Sans point sûr : statut réel conservé + `STOP-NOT-HONORED`. Une demande est toujours soldée (HONORED / NOT_HONORED), y compris après un refus ou une réconciliation.
- **B03 :** `CircuitBreaker` opt-in (`Executor(circuit=…)`), famille = `action_type` + cible ; 3 échecs (FAILED, ESCALATED, HUMAN_REVIEW, UNKNOWN) en 600 s → `OPEN` (Q2) ; refus `DENIED/CIRCUIT_OPEN` **après** la porte (Policy consultée) et **avant** préflight/verrou ; après 600 s, **un** essai HALF_OPEN (bail ≥ 930 s : jamais deux essais) ; succès → CLOSED, échec → OPEN, essai sans issue comptée → libéré. Une opération compte une fois par issue ; événements hors fenêtre purgés ; panne du coupe-circuit → refus (fail closed).
- **Store :** horodatages normalisés UTC au format fixe (comparaisons textuelles sûres, revue base de données).
- **Limites acceptées :** pas de migration de schéma (tables nouvelles, pas de `user_version`) ; une base créée avant ce lot n'a pas `trial_at` ni la contrainte UNIQUE ; un acteur disposant d'approbations valides peut provoquer 3 échecs et suspendre une famille 600 s (déni de service borné, à surveiller) ; la Policy réelle devra lier le `stop_ref` à l'action ; pas de point sûr pendant une compensation, une vérification ou une réconciliation.
- **À valider avant 6c :** Q3 dry-run = `Executor.preview()` séparé (sans verrou ni clé) ; Q4 B04 = extension de RESTORE_CONFIG (hash de snapshot, masquage des secrets) ; Q5 B01 = nouvel `ActionType` RERUN_CI_JOB + `ReasonCode.ALREADY_RUNNING` + mock CI.
- **Liens :** D-002, D-009, D-036 · [[evals]] EV-033, EV-034 · [[journal]] Session 9

---

## D-038 — Phase 6c : B02 aperçu, B04 restauration depuis snapshot, B01 relance CI
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Date :** 2026-10-16 · **Origine :** plan `ecc:planner` (Q3, Q4, Q5) + revues code et sécurité (+ contre-revue)
- **B02 (Q3) :** `Executor.preview(action)` **séparé** d'`execute` : porte complète (Policy comprise) puis `server_dry_run` ; aucune opération, clé, verrou, reçu ni mutation ; pas de cache. Refus si le dry-run touche une autre cible (`DENIED/PREVIEW_OUT_OF_SCOPE`) ; dry-run non supporté ou refusé → `INVALID`. Le diff rendu est **limité aux champs prévus** (`planned_changes`).
- **B04 (Q4) :** extension de RESTORE_CONFIG : `snapshot_ref` optionnel ; avant toute écriture, SHA-256 du snapshot = `config_digest` ; sinon `ESCALATED/DENIED` + `SNAPSHOT-CORRUPT` / `SNAPSHOT-NOT-FOUND` / `SNAPSHOT-READ-ERROR`, 0 mutation, journal vide. Le contenu n'apparaît jamais (résultat, reçu, outbox, logs, aperçu, exceptions). Contrat du port : `apply_config` applique le contenu **adressé par son digest** (TOCTOU).
- **B01 (Q5) :** `RerunCiJobAction` (repo/workflow/ref/run_id/approved_sha validés par motifs, aucune commande construite), port `CiAdapter` + `MockCiAdapter` (sans réseau ni token), `ReasonCode.ALREADY_RUNNING`. Refus : `is_prod_deploy` (porte, avant Policy) **et** run marqué `deploys_to_prod` **par le service CI** (source de vérité) ; run absent, SHA/workflow/ref différents, run en cours → 0 relance. Relance via le retrier S07 ; suivi toutes les 30 s jusqu'à l'échéance ; une lecture d'une tentative antérieure ne termine jamais le suivi et, à l'échéance, aucun verdict n'est tiré d'une lecture (→ `HUMAN_REVIEW/INCONCLUSIVE`). Sans adaptateur CI → refus avant verrou (`CI_UNAVAILABLE`). Point sûr B05 pendant le suivi.
- **Coupe-circuit :** les issues **sans effet** (préconditions refusées : ALREADY_RUNNING, IMAGE-NOT-FOUND, snapshot refusé…) ne sont pas comptées comme échecs.
- **Limites acceptées :** l'aperçu expose des détails de refus (oracle) sans limitation de débit ; un adaptateur CI réel devra valider le jeton de fencing ; un RERUN_CI_JOB en `UNKNOWN` part en revue humaine (pas de reprise automatique) ; le mock ne peut pas prouver l'absence de TOCTOU d'un adaptateur réel.
- **Liens :** D-033, D-036, D-037 · [[evals]] EV-035, EV-036, EV-037 · [[journal]] Session 10

---

## D-039 — Introduire un LLM dans A5 sans le mettre dans le chemin de mutation
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Date :** 2026-10-16 · **Origine :** Utilisateur (« je dois me baser sur un llm (eviter que l'agent soit entierement determinist puisque c'est un systeme multi agent qu'on construit) ») + Moi (Claude)
- **Contexte :** la règle non négociable n° 3 (« aucun LLM dans le chemin d'exécution ») protège le seul agent qui **mute** l'infrastructure : une hallucination ou une injection de prompt ne doit jamais pouvoir déclencher, élargir ou valider une mutation. Le système multi-agent exige pourtant qu'A5 raisonne en langage naturel.
- **Proposition :** un **port `LlmAdvisor`** (sorties Pydantic strictes, jamais de texte libre exécuté) placé **à côté** du noyau déterministe, avec un faux LLM déterministe pour les tests et un adaptateur Claude ensuite (dépendance + clé = accord utilisateur). Le LLM peut **conseiller, expliquer, prioriser ou dégrader**, jamais **déclencher, choisir une cible, élargir un périmètre ni promouvoir un verdict**. Toute sortie invalide, absente ou hors délai → comportement déterministe actuel (fail closed).
- **Rôles candidats :** (a) rapport d'incident et explication des reçus pour l'humain et les autres agents ; (b) triage des `HUMAN_REVIEW` / `UNKNOWN` : hypothèses et prochaines vérifications proposées à l'humain ; (c) second avis sur la vérification S05 qui ne peut que **dégrader** (RECOVERED → INCONCLUSIVE), jamais promouvoir ; (d) choix borné parmi des options déjà sûres (ex. canary : continuer / pause), la porte et les garde-fous restant déterministes.
- **Ce qui ne change pas :** porte S01, allowlist, idempotence, verrous, fencing, compensation préautorisée, aucune commande construite depuis un texte généré.
- **Choix de l'utilisateur (2026-10-16) :** rôles (d) **choix borné canary** et (a) **rapport / explication** ; fournisseur : « trouve un llm en ligne sur hugging face ou github pour les entrainer et les utiliser » → modèle ouvert local affiné par LoRA ; **accords explicites** : installation de `torch` (CUDA), `transformers`, `peft`, `accelerate` dans `.venv` et téléchargement du modèle (« Oui, tout installer ») ; modèle **Qwen3-0.6B** ; règle n° 3 reformulée (« Oui, reformuler »).
- **Cadre technique :** machine = RTX 3050 Laptop 4 Go, 32 Go RAM → modèle ≤ 1 B paramètres ; poids et cache dans `D:\A5\models` (hors git) ; jeu d'entraînement **synthétique** produit depuis les fixtures et le juge déterministe ; le LLM ne peut que **mettre en pause** un palier jugé sain (jamais promouvoir, abandonner ni compenser) ; sortie JSON validée par Pydantic, toute erreur → décision déterministe ; tests hors ligne avec un faux LLM, tests du vrai modèle marqués et facultatifs.
- **Liens :** D-002, D-003, D-007 · [[architecture]] §2 · [[journal]] (à venir)

---

## D-040 — Phase 8 : démo D3 du LLM conseiller
- **Statut :** Acceptée (utilisateur, 2026-10-19 : « Tout accepter ») · **Date :** 2026-10-16 · **Origine :** Utilisateur (« passe à la phase suivante », choix « Démo D3 du conseiller ») + Moi (Claude) + revues `ecc:python-reviewer` / `ecc:security-reviewer`
- **Contexte :** les phases 0-6 de [[architecture]] §14.2 sont faites ; la phase 7 (D-039) n'avait pas de démo autonome. La phase 7 *optionnelle* de l'architecture (kind/PostgreSQL/FastAPI) reste non faite.
- **Décision :** `demos/d3_llm_advisor.py`, sur le modèle de D2 :
  1. 6 scénarios **simulés** (faux LLM) : CONTINUE, PAUSE, panne, sortie invalide, LLM lent (garde à 0,05 s), garde-fou violé au 1ᵉʳ palier ; chacun est rejoué **sans LLM** et l'invariant `mutations ≤ mutations sans LLM` est vérifié par la démo elle-même ;
  2. `--real` : 2 cas (sain ; sain à 90 % du SLO) sur Qwen3-0.6B + LoRA local, statut **ÉVALUÉ sur 2 cas, pas une mesure** ; code 2 si le modèle est absent, ne se charge pas ou ne répond pas (INDISPONIBLE / rapport par gabarit) ; un écart simulé n'est jamais masqué (code 1 prioritaire) ;
  3. le conseil CONTINUE n'est pas journalisé (aucune preuve `LLM-CONTINUE`, pour ne pas changer la suite des preuves de D-039) : la démo l'affiche « CONTINUE (déduit) » ;
  4. adaptateur réel durci : `local_files_only=True` (tokenizer, modèle, LoRA : jamais de téléchargement implicite), dossier sans `*.safetensors` refusé, en-tête safetensors vérifié (un pickle renommé est refusé) ;
  5. extraits de rapport nettoyés des caractères de contrôle (ANSI) ; avertissements du garde masqués seulement quand la démo est lancée en script.
- **Alternatives écartées :** preuve `LLM-CONTINUE` (change les preuves existantes et le budget de 64) ; tester `--real` par défaut (dépend de torch et des poids).
- **Constat (non corrigé) :** les rapports du modèle **avec LoRA** sont pauvres (« Prudence : OK » répété) : l'adaptateur appris sur des réponses canary courtes déborde sur la rédaction. Piste : rédiger le rapport avec l'adaptateur désactivé (`disable_adapter()` de PEFT) — **retenu le 2026-10-19, voir D-041**.
- **Liens :** D-039 · [[architecture]] §14 · [[journal]] session 13 · [[evals]]

---

## D-041 — Rapport d'incident rédigé par le modèle de base (LoRA désactivée)
- **Statut :** Proposée · **Date :** 2026-10-19 · **Origine :** Utilisateur (« fait aussi le point ouvert de la session 13 ») + Moi (Claude) + revues `ecc:python-reviewer` / `ecc:security-reviewer` (0 CRITICAL/HIGH, 1 MEDIUM commun corrigé)
- **Contexte :** constat de D-040 : avec la LoRA (apprise sur des réponses canary courtes), les rapports du vrai modèle se réduisent à « Prudence : OK » répété.
- **Décision :**
  1. `LocalHfAdvisor.write_report` génère dans `PeftModel.disable_adapter()` (PEFT réactive l'adaptateur dans un `finally`, même sur exception) ; sans LoRA, rien ne change ; `advise_canary` garde la LoRA ;
  2. **verrou interne** (`threading.Lock`) autour de chaque génération : `disable_adapter()` modifie le modèle partagé, donc un conseil canary ne peut jamais tourner sans LoRA, même si l'adaptateur est utilisé sans `GuardedAdvisor` (MEDIUM des deux revues).
- **Résultat :** D3 `--real` (2 cas) : rapports qui reprennent statut, motif, verdict, révisions et preuves (EV-040) — ÉVALUÉ sur 2 cas, pas une mesure.
- **Limites acceptées :** le modèle de base est moins contraint sur le format (texte marqué `source=LLM`, jamais exécuté) ; le texte n'est pas échappé pour un rendu HTML (à faire par tout consommateur HTML) ; les tests utilisent un faux PEFT.
- **Liens :** D-039, D-040 · [[evals]] EV-040 · [[journal]] session 14

---

## D-042 — Validation des décisions et checklist « prêt pour le prototype »
- **Statut :** Acceptée · **Date :** 2026-10-19 · **Origine :** Utilisateur (« fait aussi valider les decisions », choix « Tout accepter »)
- **Décision :** D-001..D-040 passent `Acceptée (utilisateur, 2026-10-19)` ; **D-001 est `Remplacée par D-039`** (un LLM conseille hors du chemin de mutation). Validation **par l'utilisateur** : aucune validation de l'équipe ou de l'enseignante n'est consignée ([[architecture]] §18.6).
- **Modification de [[architecture]] :** §20 (checklist) cochée, chaque case avec sa preuve ([[evals]]) — signalée ici conformément à `CLAUDE.md` §4.
- **Liens :** D-001, D-039 · [[architecture]] §18, §20 · [[journal]] session 14

---

## D-043 — Intégration AgentDeploy : service HTTP A5, Policy/HITL réel et orchestrateur LangGraph (phase I1)
- **Statut :** Proposée · **Date :** 2026-10-28 · **Origine :** Utilisateur (« integre mon travail … a la branche integration et orchestration avec langraph juste de cette partie » ; « brancher mon agent au reste du projet et ne pas continuer avec les données simulées ») ; choix utilisateur : Kubernetes local Docker (I2), nœud A4 provisoire, branche `integration-a5`, dépendances + réseau localhost acceptés
- **Contexte :** le dépôt d'équipe (`integration-a1`) relie A1, A2, A6, A7 en HTTP (`POST /request` + `intent`) ; l'« orchestrateur » y est une suite d'appels figée dans `api_a7.py` ; A3, A4 et Policy n'existent pas ; l'étape « A5 » n'y est qu'une étiquette.
- **Décision :**
  1. branche `integration-a5` créée depuis `origin/integration-a1` ; A5 importé avec son historique (`git subtree`) dans `Backend/Agents/Agent-A5-Execution-Recovery/` ;
  2. **service HTTP A5** (`a5.service`, `api_a5.py`, port 8604) au contrat de l'équipe : `execute` · `preview` · `target_state` ; chaque réponse porte `infra_mode` (`SIMULATED` en I1) ; aucune règle ajoutée (l'`Executor` reste seul juge) ;
  3. **Policy réel en HTTP** (`a5.http_policy.HttpPolicyService`) : A5 demande `VALID` pour `approval_ref` **et** l'empreinte exacte du payload ; toute réponse douteuse (réseau, ≠ 200, redirection, non JSON, > 64 Kio, valeur inconnue) = Policy injoignable → refus sans mutation ;
  4. **orchestrateur LangGraph** (`Backend/Orchestrator-LangGraph`, port 8605) : `diagnose` (vrai A2) → `read_target` (vrai A5) → `plan` (A4 **provisoire**, déterministe) → `hitl` (`interrupt`) → `authorize` (Policy émet l'`ApprovedAction`) → `execute` (vrai A5) ; checkpoints SQLite (une décision en attente survit au redémarrage) ;
  5. **A4 provisoire** : rollback vers la révision précédente (digest épinglé) seulement si la 1ʳᵉ hypothèse A2 est `CODE_REGRESSION` ou `DEPENDENCY_CONFLICT` avec `support_share ≥ 0,5` ; sinon `NO_PLAN` (escalade humaine) ; **aucun calcul de risque** (affiché « non calculé ») ;
  6. exception à `CLAUDE.md` §2.4 limitée à l'intégration : appels HTTP **localhost** entre agents ; les tests restent sans réseau (MockTransport, TestClient).
- **Pourquoi :** respecter la frontière de A5 (il n'approuve rien, ne choisit pas le plan) tout en le branchant réellement ; lier l'autorisation au payload empêche qu'une action modifiée après le clic humain soit exécutée.
- **Alternatives écartées :** modifier `api_a7.py` (code d'une autre personne, pas de LangGraph) ; fusionner directement dans `integration-a1` (branche partagée) ; faire choisir le plan par un LLM (contraire à D-039).
- **Conséquences / limites (I1) :** infrastructure **SIMULÉE** (mock amorcé avec `prediction-api` rev16→rev18, remis à zéro au redémarrage) ; sans télémétrie réelle, A5 répond `HUMAN_REVIEW / INCONCLUSIVE`, jamais `RECOVERED` ; les incidents de A2 sont eux-mêmes synthétiques (`simulated: true`, « Données de démonstration synthétiques ») — la provenance est affichée dans chaque flux ; la décision HITL n'est pas authentifiée (écoute 127.0.0.1 seulement) ; aucun droit d'arrêt B05 émis (`verify_stop` → `UNKNOWN_REF`).
- **Durcissement après revues `ecc:python-reviewer` + `ecc:security-reviewer` (0 CRITICAL, 5 HIGH distincts, tous corrigés) :**
  1. réponses Policy **signées** HMAC-SHA256 (`a5.policy_signing`, secret partagé `AGENTDEPLOY_POLICY_SECRET` ≥ 32 caractères, nonce par requête) : un processus qui écoute sur le port Policy sans le secret ne peut rien faire exécuter ; A5 et l'orchestrateur refusent de démarrer sans secret ;
  2. jeton opérateur `ORCH_OPERATOR_TOKEN` exigé (en-tête `X-AgentDeploy-Token`) sur toutes les routes de flux et `/request` ; en-tête `Host` limité à la boucle locale (DNS rebinding) ; `--host` non local refusé par les deux lanceurs ;
  3. verrou **par flux** (attente bornée → 409) au lieu d'un verrou global ; `/policy/*` en `async` (jamais privées de thread) ;
  4. identifiant de proposition **propre au flux** : un rejet ou une autorisation expirée ne bloque plus l'incident ;
  5. MEDIUM corrigés : `trust_env=False` ; corps limités pendant la lecture ; incident du rapport A2 et cible lue par A5 recoupés ; ex aequo de rang → `NoPlan` ; erreur interne A5 → `A5_UNCERTAIN` rejouable ; relance tracée ; messages d'erreur fixes ; `approval_ref` sur 128 bits ; SQLite WAL.
- **Limite découverte à l'exécution réelle :** relancé après un rollback, le nœud A4 provisoire propose un **second** rollback (rev17 → rev16) car A2 voit toujours l'incident ouvert ; seul le rejet humain l'a arrêté. À corriger en I2 (refuser une nouvelle proposition si une action a déjà été exécutée pour l'incident) et à signaler pour le vrai A4.
- **À réévaluer si :** le vrai A4 ou un vrai Policy d'équipe apparaît (remplacer le nœud `plan` / `PolicyStore` sans toucher A5) ; passage en I2 (adaptateur Kubernetes, `infra_mode: REAL`).
- **Liens :** D-002, D-003, D-019, D-039 · [[architecture]] · [[evals]] EV-041..043 · [[blockers]] B-004 · [[journal]] session 16

---

## D-044 — Phase I2 : adaptateur Kubernetes réel (rollback seulement) et registre des actions par incident
- **Statut :** Proposée · **Date :** 2026-10-28 · **Origine :** Utilisateur (« continue » après I1 ; cible « Kubernetes local Docker ») + revues `ecc:python-reviewer` / `ecc:security-reviewer` (0 CRITICAL ; 4 HIGH corrigés)
- **Décision :**
  1. `a5.adapters.kubernetes.KubernetesInfraAdapter` : API Kubernetes en HTTPS (`httpx`, CA du cluster, `trust_env=False`), jeton d'un ServiceAccount ; **aucun kubectl à l'exécution**. Seul `restore_revision` est pris en charge ; toute autre mutation → `InfraPermanentError` sans appel ;
  2. révision A5 = `rs-<pod-template-hash>` (stable quand Kubernetes renumérote la ReplicaSet réadoptée) ; seules les ReplicaSets **contrôlées** par le Deployment comptent ; digest connu seulement si l'unique conteneur est `image@sha256:` ;
  3. rollback = `PUT` du Deployment avec le modèle de la ReplicaSet cible ; refus avant écriture si : digest attendu absent ou différent, `resourceVersion` attendue absente ou différente, fencing périmé ou annotation invalide, **modèle cible différent du modèle courant autrement que par l'image** ;
  4. erreurs : connexion impossible / 429 → non appliqué ; délai, 5xx, 2xx inattendu ou corps illisible pendant l'écriture → incertain ; **toute erreur de lecture après un PUT réussi → incertain** ; fin de rollout selon les critères de `kubectl rollout status` (sortie anticipée sur `ProgressDeadlineExceeded`), échéance sur l'horloge injectable ; un rollout inachevé n'est jamais présenté comme prêt ;
  5. cluster de démo (`deploy/k8s/`) : Role limité à `get/update` sur le seul Deployment `prediction-api` + lecture des ReplicaSets ; Pod Security `baseline` ; `ValidatingAdmissionPolicy` qui n'accepte de `a5-executor` que des images épinglées, sans changement de conteneurs, réplicas, compte de service ni volumes ; jeton 1 h dans un dossier à ACL privée ;
  6. orchestrateur : registre `executions` (Policy) — tout résultat A5 autre qu'un refus net (`DENIED`, `EXPIRED`, `STALE_TARGET`) ou incertain y est inscrit ; un autre flux du même incident n'a plus de plan automatique, et le registre est revérifié juste avant `authorize` (corrige la limite I1 du second rollback) ; catalogue service → cible configurable (`ORCH_CATALOG_FILE`).
- **Limites :** démo seulement : digests nginx résolus au premier usage (pas de vérification de signature) ; la « mauvaise version » est nginx 1.28 déployée par l'installateur, et `INC-042` reste un incident des fixtures de A2 : le lien incident ↔ service est mis en scène ; sans télémétrie réelle (I3), A5 rend `HUMAN_REVIEW / INCONCLUSIVE`.
- **Liens :** D-006, D-014, D-029, D-043 · [[evals]] EV-044..046 · [[journal]] session 16

---

## D-045 — Phase I3 : entrée du workflow (dépôt Git ou zip) dans le graphe LangGraph, et console web A5
- **Statut :** Proposée · **Date :** 2026-10-28 · **Origine :** Utilisateur (« la récupération auto des fichiers depuis un lien git et aussi déposer un dépôt zip pour l'entrée du workflow » ; « fait tout … décide par toi-même ») + revues `ecc:python-reviewer` / `ecc:security-reviewer` (0 CRITICAL ; 4 HIGH corrigés)
- **Décision :**
  1. `orchestrator.sources` : une **source** = dépôt Git public cloné ou archive zip extraite dans `ORCH_DATA_DIR/sources/src-<hex>/`, puis **résumée** de façon déterministe (fichiers, extensions, workflows CI, Dockerfiles, fichiers de dépendances, workloads K8s déclarés, lus par regex) ; **rien n'y est exécuté** ;
  2. Git : `https://<hôte de ORCH_GIT_HOSTS>/<owner>/<repo>` seulement (défaut `github.com`) ; `git clone --depth 1` avec https seul, sans redirection, identifiants, proxy, hooks, LFS (`GIT_LFS_SKIP_SMUDGE`, filtres vides), sous-modules ni configuration système/globale de l'utilisateur (`GIT_CONFIG_NOSYSTEM`, `GIT_CONFIG_GLOBAL=nul`, `schannel` sous Windows) ; `--` avant l'URL ; durée (90 s) et taille surveillées **pendant** le clone (arbre de processus tué par `taskkill /T`) ; 2 clones simultanés au plus (sinon 429) ;
  3. zip : corps brut `application/zip` (pas de dépendance multipart), lu en flux borné (50 Mo) ; chemins absolus, `..`, lecteurs, `:` (flux NTFS), noms réservés Windows, liens symboliques, membres chiffrés, doublons (insensibles à la casse) → refus de toute l'archive ; taille décompressée comptée pendant la copie (200 Mo) ; archive corrompue → refus propre (422) ; 2 archives simultanées au plus ;
  4. la source est un **contexte** : `POST /api/a5flow/start {incident_id, source_id?}` ; le nœud `plan` compare la cible (issue **du catalogue**) à l'index complet des workloads de la source → `MATCH` / `MISMATCH` / `NO_MANIFEST` / `UNKNOWN` (index tronqué), affiché à l'humain avant la décision ; **la source ne choisit, n'élargit ni ne bloque jamais la cible** (règle 3 : aucune entrée non fiable dans le chemin de mutation) ;
  5. CORS : seules les origines explicites de la console (`ORCH_CONSOLE_ORIGINS` / `A5_CONSOLE_ORIGINS`, défaut ports 8600 et 5173 en local, motif `schéma://hôte[:port]`) ; orchestrateur : jeton toujours exigé, `TrustedHost` placé en couche externe ; A5 : **lectures (`GET`) seulement** ;
  6. console : page « Remédiation orchestrée » (`/a5/remediation`) : entrée Git/zip, choix d'incident A2, flux, décision humaine, relance après incertitude, résultat A5 avec `infra_mode` toujours affiché ; jeton opérateur en `sessionStorage`, adresse de l'orchestrateur limitée à la boucle locale ou à l'hôte de la page ; `start_all.ps1` lance A5 + orchestrateur avec des secrets aléatoires de session et affiche le jeton ;
  7. A7 (`api_a7.py`, code d'un coéquipier) : `/api/clone-repo` et `/api/upload-zip` corrigés via `safe_ingest.py` (mêmes règles : URL validée, clone surveillé, extraction sûre, verrou, travail hors boucle d'événements) ; réponse JSON inchangée pour le Dashboard. Copie volontaire des règles plutôt qu'un module partagé : chaque agent reste installable seul.
- **Limites :** le résumé ne remplace pas une analyse de code ; le contrôle `MATCH` lit les manifestes par regex (pas de Helm/Kustomize) ; une page de l'origine autorisée peut lire les `GET` d'A5 (non authentifiés, déjà vrai en I1) ; le jeton est affiché en clair par `start_all.ps1` ; les routes A7 corrigées n'ont pas été exécutées dans son environnement (dépendances `dotenv`/`httpx` absentes du venv partagé), seul `safe_ingest` est testé.
- **Liens :** D-039, D-043, D-044 · [[evals]] EV-047..049 · [[journal]] session 17

---

## Gabarit — nouvelle décision

```markdown
## D-0XX — Titre court (verbe + objet)
- **Statut :** Proposée | Acceptée | Remplacée par D-0YY | Abandonnée
- **Date :** AAAA-MM-JJ · **Origine :** Dossier | Réécriture | Moi | Équipe | Enseignante
- **Contexte :** quel problème / quelle contrainte force un choix ?
- **Décision :** ce qu'on fait, en une ou deux phrases.
- **Pourquoi :** les raisons (pas seulement le « quoi »).
- **Alternatives écartées :** option → pourquoi pas.
- **Conséquences :** ce que ça change / ce que ça coûte / ce qu'il faut tester.
- **À réévaluer si :** condition de remise en cause.
- **Liens :** [[architecture]] §x · [[journal]] AAAA-MM-JJ · commit/PR
```
