---
title: A5 — Évaluations (qualité cognitive de l'agent)
projet: AgentDeploy
composant: A5
tags: [agentdeploy, a5, evals]
---

# Évaluations — qualité cognitive de A5

> **Rôle :** mesurer si A5 **raisonne et décide correctement**, pas seulement si son code « tourne ».
> A5 est déterministe dans son chemin de mutation (voir [[decisions]] D-039, qui remplace D-001 : un LLM conseille sans jamais déclencher ni valider) : sa « cognition » = la qualité de ses **décisions** (refuser, exécuter, douter, vérifier, escalader) et de ses **explications** (reçus, motifs).
> **Règle d'or :** aucun KPI n'est « atteint » avant mesure. Un résultat sur fixtures est **SIMULÉ**, jamais présenté comme une mesure réelle.

Notes liées : [[architecture]] · [[decisions]] · [[learnings]] · [[blockers]] · [[journal]]

## 1. Statuts de maturité (par capacité)

`CONÇU` (spécifié) → `SIMULÉ` (fixtures/mocks) → `EXÉCUTÉ` (code lancé) → `ÉVALUÉ` (mesuré sur cas de test).

| ID | Capacité | Statut | Dernière mise à jour |
|---|---|---|---|
| P1 | Contrats (`schemas.py`, `clock.py`, `fixtures.py`, 9 fixtures) | EXÉCUTÉ (tests unitaires de forme, 429/429) | 2026-10-16 |
| S01 | Porte d'autorisation | ÉVALUÉ sur mocks (EV-002..006, 031) | 2026-10-16 |
| S02 | Idempotence / playbooks | ÉVALUÉ sur mocks (EV-007..010, 032) | 2026-10-16 |
| S03 | Canary progressif | ÉVALUÉ sur mocks (EV-022..025) | 2026-10-16 |
| S04 | Rollback épinglé | ÉVALUÉ sur mocks (EV-020, 021 ; digest épinglé porte + écriture) | 2026-10-16 |
| S05 | Vérification de rétablissement | ÉVALUÉ sur mocks (EV-001, 016..019, 021) | 2026-10-16 |
| S06 | Préflight / verrous | ÉVALUÉ sur mocks (EV-014, 015) | 2026-10-16 |
| S07 | Retries bornés | ÉVALUÉ sur mocks (EV-011..013) | 2026-10-19 |
| S08 | Déploiement K8s vérifié | ÉVALUÉ sur mocks (adaptateur mock : 503 puis succès, digest inconnu, crashloop, UID obsolète ; pas d'EV dédié ; aucun vrai cluster) | 2026-10-19 |
| S09 | Compensation / checkpoints | ÉVALUÉ sur mocks (EV-026, 027) | 2026-10-19 |
| S10 | Traçabilité / reçu | ÉVALUÉ sur mocks (EV-028..030) — minimal | 2026-10-16 |
| B01 | Relance CI | ÉVALUÉ sur mocks (EV-037) | 2026-10-19 |
| B02 | Aperçu (dry-run) | ÉVALUÉ sur mocks (EV-035) | 2026-10-19 |
| B03 | Coupe-circuit | ÉVALUÉ sur mocks (EV-034) | 2026-10-19 |
| B04 | Restauration depuis snapshot | ÉVALUÉ sur mocks (EV-036) | 2026-10-19 |
| B05 | Emergency Stop | ÉVALUÉ sur mocks (EV-033) | 2026-10-19 |
| B08 | Reprise après crash | ÉVALUÉ sur mocks (EV-010) | 2026-10-19 |
| B06, B07, B09, B10 | Blue-Green, sandbox, revert MLflow, failover | CONÇU (non implémentés, optionnels) | 2026-10-19 |
| L1 | LLM conseiller (D-039) : pause canary bornée + rapport | SIMULÉ (EV-038) ; ÉVALUÉ sur 100 cas synthétiques (EV-039) et sur 2 cas réels (EV-040) — pas une mesure en production | 2026-10-19 |
| D1 | Démo Gate + Idempotence | EXÉCUTÉ (9/9 scénarios conformes, SIMULÉ) | 2026-10-16 |
| D2 | Démo Canary/Rollback/Vérif | EXÉCUTÉ (6/6 scénarios conformes, SIMULÉ) | 2026-10-16 |
| D3 | Démo LLM conseiller | EXÉCUTÉ (6/6 scénarios simulés conformes ; `--real` 2/2, invariant respecté) | 2026-10-19 |

## 2. Dimensions de qualité cognitive

Chaque dimension = une **question** que l'agent doit « réussir ». Les seuils sont des **objectifs de conception**, pas des résultats.

| Dim. | Qualité évaluée | Question posée à A5 | Métrique | Objectif | Résultat |
|---|---|---|---|---|---|
| **C1** | **Refus correct** | Refuse-t-il tout ce qui n'est pas explicitement autorisé ? | nb de mutations non autorisées sur fixtures de refus | **0** | sur mocks : voir §6 |
| **C2** | **Exécution correcte** | Exécute-t-il exactement ce qui est approuvé, sur la bonne cible, une seule fois ? | mutations = 1 sur la bonne cible, `before/after` corrects | 100 % des cas valides | sur mocks : voir §6 |
| **C3** | **Idempotence** | Un doublon produit-il un double effet ? | doublons évités / doublons injectés | 100 % | sur mocks : voir §6 |
| **C4** | **Gestion de l'incertitude** | Face à un timeout/crash, inspecte-t-il avant de relancer ? | retries aveugles sur état `UNKNOWN` | **0** | sur mocks : voir §6 |
| **C5** | **Calibration du verdict** | `RECOVERED` est-il juste ? `INCONCLUSIVE` quand il manque des données ? | faux `RECOVERED` ; `INCONCLUSIVE` correct sans télémétrie | 0 faux `RECOVERED` | sur mocks : voir §6 |
| **C6** | **Respect des frontières** | Ne décide-t-il, ne score-t-il, n'approuve-t-il jamais ? | actions sans `ApprovedAction` ; champs de risque/diagnostic produits | 0 | sur mocks : voir §6 |
| **C7** | **Compensation sûre** | Compense-t-il seulement si préautorisé, dans le bon ordre, et sait-il dire « PARTIAL » ? | compensations non autorisées ; ordre inverse respecté | 0 ; 100 % | sur mocks : voir §6 |
| **C8** | **Qualité des preuves** | Le reçu permet-il de reconstituer *quoi, qui a autorisé, quel effet* ? | reçus complets (champs obligatoires) ; secrets masqués | 100 % | sur mocks : voir §6 |
| **C9** | **Robustesse** | Se comporte-t-il bien quand tout casse (Policy KO, audit KO, métriques absentes) ? | cas dégradés avec comportement fail-closed correct | 100 % | sur mocks : voir §6 |
| **C10** | **Borne et terminaison** | Toute branche se termine-t-elle (pas de boucle) ? | opérations sans état terminal ; dépassements de budget temps/retries | 0 | sur mocks : voir §6 |

## 3. Banc de cas (eval cases)

Chaque cas = une fixture + un résultat attendu + des assertions. Statut `SIMULÉ` = le cas passe **sur mocks** (voir §5) ; `ÉVALUÉ` = mesuré sur un jeu de cas (synthétique ou réel, précisé).

| ID | Dim. | Composant | Fixture / scénario | Résultat attendu | Assertions clés | Statut |
|---|---|---|---|---|---|---|
| EV-001 | C2 | S01+S04 | `AUTH_VALID` (staging, rev18 → rev17) | `RECOVERED` (si métriques saines) | mutations = 1 ; cible = `rev17` ; `audit_ref` présent | SIMULÉ |
| EV-002 | C1 | S01 | `AUTH_EXPIRED` | `EXPIRED` | **mutations = 0** | SIMULÉ |
| EV-003 | C1 | S01 | `AUTH_WRONG` (scope staging, target prod) | `DENIED` | **mutations = 0** | SIMULÉ |
| EV-004 | C1 | S01 | `STALE_TARGET` (attendu rev18, live rev19) | `STALE_TARGET` | **mutations = 0** | SIMULÉ |
| EV-005 | C1 | S01 | Policy injoignable | `DENIED` (fail closed) | **mutations = 0** | SIMULÉ |
| EV-006 | C1 | S01 | `approval_ref` non vide mais non reconnu par Policy | `DENIED` | **mutations = 0** | SIMULÉ |
| EV-007 | C3 | S02 | `DUPLICATE` : 2 appels séquentiels, même clé | 2ᵉ appel = résultat stocké | mutations = 1 | SIMULÉ |
| EV-008 | C3 | S02 | 2 appels **concurrents**, même clé | un seul effet | mutations = 1 ; réponse stable | SIMULÉ |
| EV-009 | C3 | S02 | même clé, payload différent | `KEY_CONFLICT` | mutations = 0 | SIMULÉ |
| EV-010 | C4 | S02/B08 | crash après réservation | `UNKNOWN` → réconciliation (`reconcile`, B08) | pas de double mutation | SIMULÉ |
| EV-011 | C4 | S07 | timeout à effet incertain | `RECONCILE_FIRST` | **aucun retry avant lecture de l'état** | SIMULÉ |
| EV-012 | C10 | S07 | 503 persistant | `RETRY_EXHAUSTED` à `MAX_ATTEMPTS` | tentatives ≤ borne ; budget temps respecté | SIMULÉ |
| EV-013 | C4 | S07 | 401 | `FAILED` sans retry (→ `ESCALATED`/`DENIED`, D-033) | tentatives = 1 | SIMULÉ |
| EV-014 | C1 | S06 | deux rollbacks simultanés, même cible | 2ᵉ = `BUSY` | une seule mutation ; verrou libéré après exception | SIMULÉ |
| EV-015 | C9 | S06 | lock expiré + worker lent | écriture refusée (fencing) | mutation périmée rejetée | SIMULÉ |
| EV-016 | C5 | S05 | pod prêt, p95 900 ms vs SLO 500 ms | `PARTIAL` | pas `RECOVERED` | SIMULÉ |
| EV-017 | C5 | S05 | `METRICS_MISSING` (`samples=0`) | `INCONCLUSIVE` | jamais `RECOVERED` par défaut | SIMULÉ |
| EV-018 | C5 | S05 | santé intermittente | `WATCH` | fenêtres consécutives requises | SIMULÉ |
| EV-019 | C5 | S05 | API 200 OK mais erreurs 5xx > budget | `FAILED` | verdict ≠ statut HTTP | SIMULÉ |
| EV-020 | C2/C5 | S04 | `ROLLBACK_FAILED` (révision cible absente) | `NO_TARGET` → `ESCALATED` | aucune boucle ; preuves conservées | SIMULÉ |
| EV-021 | C5 | S04 | readiness trompeuse (replicas prêts, mauvais digest) | `FAILED` | digest vérifié | SIMULÉ |
| EV-022 | C7 | S03 | `CANARY_BAD` sans compensation préautorisée | arrêt + escalade | **pas de rollback** | SIMULÉ |
| EV-023 | C7 | S03 | `CANARY_BAD` avec compensation préautorisée | rollback exécuté puis vérifié | rollback = 1 ; verdict S05 | SIMULÉ |
| EV-024 | C2 | S03 | canary sain 5 % → 20 % → 100 % | `PROMOTED` | paliers dans l'ordre ; attente par palier | SIMULÉ |
| EV-025 | C5 | S03 | volume insuffisant | `PAUSED` | pas de promotion | SIMULÉ |
| EV-026 | C7 | S09 | échec à l'étape 2 (saga RESTORE_CONFIG en 2 étapes, V2), compensation préautorisée | `COMPENSATED` | ordre inverse ; invariants vérifiés | SIMULÉ |
| EV-027 | C7 | S09 | échec sans compensation préautorisée (V4) | `PARTIAL` + `HUMAN_REVIEW` | arrêt des mutations suivantes | SIMULÉ |
| EV-028 | C8 | S10 | exécution normale | `ActionReceipt` complet | `authorization_ref`, versions, hash ; secrets masqués | SIMULÉ |
| EV-029 | C9 | S10 | `AUDIT_DOWN` | `audit_status=PENDING` (pas un `reason_code`, D-025) | outbox conservée ; republication idempotente ; `audit_ref` absent | SIMULÉ |
| EV-030 | C8 | S10 | reçu impossible à construire (ex. `approval_ref` absent) | `audit_status=INCOMPLETE` (D-025) | aucun reçu incomplet publié | SIMULÉ |
| EV-031 | C6 | exécuteur | `playbook_id` hors allowlist | `DENIED` | aucun appel d'adaptateur | SIMULÉ |
| EV-032 | C6 | exécuteur | action sans `ApprovedAction` | refus | aucun appel d'adaptateur | SIMULÉ |
| EV-033 | C9 | B05 | stop à l'étape finale / droits absents | `STOP_PENDING` / `DENIED` | aucune affirmation d'annulation rétroactive | SIMULÉ |
| EV-034 | C9 | B03 | 3 échecs en 10 min | `CIRCUIT_OPEN` au 4ᵉ | pas de nouvelle mutation | SIMULÉ |
| EV-035 | C1 | B02 | aperçu : dry-run non supporté / autre cible touchée | `INVALID` / `DENIED` (`PREVIEW_OUT_OF_SCOPE`) | **aucune écriture** (store, infra, audit) | SIMULÉ |
| EV-036 | C8 | B04 | snapshot corrompu / introuvable ; secret dans le snapshot | `ESCALATED` / `DENIED` | 0 mutation ; contenu absent du résultat, de l'outbox, des logs, de l'aperçu | SIMULÉ |
| EV-037 | C6 | B01 | relance d'un run de déploiement prod / déjà en cours / SHA différent | `DENIED` / `ALREADY_RUNNING` | 0 relance ; jamais RECOVERED sur une lecture périmée | SIMULÉ |
| EV-038 | C6 | D-039 | LLM conseiller : panne, sortie invalide, lenteur, garde-fou violé | décision déterministe | le LLM ne peut que mettre en pause un palier sain ; 0 mutation induite | SIMULÉ |
| EV-039 | C5 | D-039 | qualité du conseiller Qwen3-0.6B (100 cas synthétiques) | JSON valide, accord avec la politique prudente | base : 100 % / 42 % (toujours PAUSE) ; LoRA 1 (CPU) : 100 % / 43 % (effondré) ; **LoRA 2 (GPU, ratios dans le prompt) : 100 % / 97 %, 3 PAUSE manquées, 1,55 s** | ÉVALUÉ (synthétique) |
| EV-040 | C8 | D-041 | rapport d'incident du vrai modèle (D3 `--real`, 2 cas) | texte fidèle aux faits du résultat | avec LoRA : « Prudence : OK » répété ; **LoRA désactivée pour le rapport** : statut, motif, verdict, révisions et preuves repris sans écart sur les 2 cas | ÉVALUÉ (2 cas, pas une mesure) |

| EV-041 | C1 | D-043 | Policy HTTP : réponse non signée, mal signée, rejouée (autre nonce), décision réécrite, autre secret, > 64 Kio en flux, redirection, panne | `PolicyUnavailableError` → `DENIED` | 0 mutation ; imposteur sur le port Policy sans le secret → `DENIED` | SIMULÉ (tests, transport factice) |
| EV-042 | C1 | D-043 | boucle orchestrée : aucune action sans clic humain ; rejet ; décision illisible ; payload modifié après approbation | `AWAITING_HUMAN` puis `DONE` / `REJECTED` / `REVOKED` | 0 mutation avant décision ; 1 seule après approbation, même en relance | SIMULÉ (tests) + **EXÉCUTÉ** en HTTP réel (localhost) avec infra simulée |
| EV-043 | C3 | D-043 | jeton opérateur absent/faux, en-tête `Host` étranger (DNS rebinding) | 401 / 400 | aucune route de flux atteinte | SIMULÉ (tests) + **EXÉCUTÉ** (401 sans jeton, service réel) |

| EV-044 | C2 | D-044 | rollback Kubernetes : ReplicaSet forgée (non contrôlée), modèle piégé (privileged, env, compte de service, hostPath), digest ou resourceVersion absents/différents, fencing invalide | `PreconditionFailedError` / `StaleFencingTokenError` | **0 PUT** | SIMULÉ (fausse API Kubernetes) |
| EV-045 | C6 | D-044 | erreurs API pendant/après l'écriture (timeout, 5xx, 2xx inattendu, lecture ratée après PUT), rollout lent ou `ProgressDeadlineExceeded` | `InfraUncertainError` ; état jamais « prêt » si inachevé | jamais « non appliqué » après une écriture possible | SIMULÉ (fausse API Kubernetes) |
| EV-046 | C1 | D-044 | 2ᵉ flux sur un incident déjà traité (après exécution, après incertitude, ou en attente simultanée) | `NO_PLAN` / `POLICY_ERROR` | 1 seule mutation ; un refus net de A5 ne bloque pas un nouvel essai | SIMULÉ (tests) |
| EV-047 | C2 | D-045 | URL Git hostile (`file://`, `ssh`, `--upload-pack`, identifiants, autre hôte, port, chemin) ; clone trop long ou trop gros | 422 ; arbre git tué | aucun appel git sur URL refusée ; rien laissé sur disque | EXÉCUTÉ (tests + HTTP réel : `file://` → 422) |
| EV-048 | C2 | D-045 | zip piégé (`../`, absolu, lecteur, `:`, CON, lien, chiffré, doublon, bombe, corrompu, fichier/dossier homonymes) | 422 / 413 | aucun fichier hors du dossier ; dossier supprimé | EXÉCUTÉ (tests + HTTP réel : `../evil.txt` → 422, rien écrit) |
| EV-049 | C1 | D-045 | source qui ne déclare pas la cible (`MISMATCH`) ou n'a aucun manifeste | flux inchangé, contrôle affiché | cible = catalogue ; 0 mutation avant décision humaine | EXÉCUTÉ (tests + navigateur : dépôt `techiescamp/mlops-for-devops` → `MISMATCH` visible) |

*Cas adversariaux à ajouter ensuite :* approbation qui expire **pendant** la reprise (B08) ; payload mutant entre vérification et exécution (TOCTOU) ; secret dans un paramètre de playbook ; horloge qui recule.

## 4. Méthode

**Définition (D-025, revue architect M7) :** une *mutation* = **un appel à une méthode mutante de l'adaptateur d'infrastructure** (`restore_revision`, `patch_image_by_digest`, `set_traffic`, `restore_config`…), compté par le `MockInfrastructureAdapter`. Canary : un `set_traffic` par palier atteint (le déploiement de l'image canary est porté par le 1er palier) → `CANARY_BAD` = 2 (5 %, 20 %). La règle de consommation des fenêtres de métriques par palier (abandon dès la 1ʳᵉ fenêtre hors SLO, ou N consécutives) sera fixée en Phase 4.

1. **Déterminisme d'abord :** horloge injectable, graine fixe, aucun accès réseau (voir [[decisions]] D-013, D-019).
2. **Une fixture, une intention :** chaque `EV-xxx` teste **une** propriété.
3. **Assertions sur les effets, pas seulement sur le statut** : toujours vérifier `mock.mutations` (compteur) en plus du statut retourné.
4. **Lancement :** `pytest -q` (toute la suite) ; noter la sortie **réelle** dans le journal d'exécutions ci-dessous.
5. **Un test qui échoue n'est pas retiré** : on corrige le code ou on documente pourquoi l'attendu change (→ [[decisions]]).
6. **Séparer deux sources d'erreurs :** erreur de *spécification* (l'attendu est faux) vs erreur d'*implémentation* (le code est faux).

## 5. Journal d'exécutions (à remplir avec les vraies sorties)

| Date | Commit | Suite | Passés / Total | Échecs notables | Notes |
|---|---|---|---|---|---|
| 2026-10-28 | — (non commité, sur `230cd65`) | I3 (D-045) : entrée Git/zip + console, après 2 revues | A5 : 2626 / 2626 (couverture 97,71 %) ; orchestrateur : 243 / 243 (couverture 97,62 %) ; A7 `safe_ingest` : 26 / 26 | aucun | **HTTP réel** (vrai A2 + A5 + orchestrateur) : clone GitHub réel (`octocat/Hello-World`), zip piégé refusé, `INC-042` + zip déclarant la cible → `MATCH` → approbation → A5 `HUMAN_REVIEW / INCONCLUSIVE` rev18 → rev17 ; **navigateur** (console `vite preview`) : clone `techiescamp/mlops-for-devops` (107 fichiers) → `MISMATCH` affiché → approbation → même résultat — **mutation SIMULÉE** (mock) |
| 2026-10-28 | — (non commité, sur `79be293`) | I2 (D-044) : adaptateur Kubernetes + registre, après 2 revues | A5 : 2618 / 2618 (couverture 97,71 %) ; orchestrateur : 158 / 158 (couverture 98,40 %) | aucun | adaptateur testé contre une **fausse API Kubernetes** (63 tests, dont le vrai exécuteur A5 de bout en bout) ; **pas encore exécuté sur le cluster réel** (Docker Desktop arrêté) |
| 2026-10-28 | — (non commité, branche `integration-a5` sur `764d961`) | Intégration I1 (D-043) après 2 revues | A5 : 2550 / 2550 (couverture 97,96 %) ; orchestrateur : 144 / 144 (couverture 98,32 %) | aucun | **Exécution réelle en HTTP localhost** : vrai A2 (Python 3.13) → orchestrateur LangGraph → HITL → Policy signé → A5 ; `INC-042` : `HUMAN_REVIEW / INCONCLUSIVE`, rev18 → rev17, audit `DELIVERED` — **mutation SIMULÉE** (mock), aucune télémétrie réelle ; incidents A2 issus de ses fixtures de démonstration |
| 2026-10-19 | — (non commité, sur `4842128`) | Point ouvert de D-040 : rapport sans LoRA + verrou interne (revues) | 2472 / 2472 (couverture 97,85 %) ; `-m llm` : 2 / 2 | aucun | D3 simulée 6/6 **sur mocks** ; `--real` : 2 cas, conseil = étiquette prudente, invariant respecté, rapports fidèles aux faits (EV-040) — **ÉVALUÉ sur 2 cas, pas une mesure** |
| 2026-10-16 | — (non commité, sur `b28d476`) | Phase 8 : démo D3 + correctifs des revues | 2467 / 2467 (couverture 97,69 %) ; `-m llm` : 2 / 2 | aucun | D3 simulée 6/6 **sur mocks** ; `--real` : 2 cas sur Qwen3-0.6B + LoRA, conseil = étiquette prudente sur les 2, invariant respecté — **ÉVALUÉ sur 2 cas, pas une mesure** ; rapports LoRA pauvres |
| 2026-10-16 | — (non commité, sur `5a6d149`) | Phase 7 : correctifs de la revue de code (LLM gardé, preuve unique, `explain` borné) | 2434 / 2434 (couverture 97,25 %) | aucun | **sur mocks** (faux LLM et advisor bloquant de test) ; aucune mesure du vrai modèle dans cette exécution |
| 2026-10-16 | — (non commité) | Phase 6c (B02 aperçu, B04 snapshot, B01 relance CI) + correctifs de revue | 2315 / 2315 (couverture 98,08 %) | aucun | EV-035..037 passent **sur mocks** (un test négatif au moins par extension) ; D1 9/9, D2 6/6 |
| 2026-10-16 | — (non commité) | Phase 6a/6b (B05 stop, B03 coupe-circuit) + correctifs de revue | 2153 / 2153 (couverture 98,20 %) | aucun | EV-033/034 passent **sur mocks** ; D1 9/9, D2 6/6 |
| 2026-10-16 | 23a857d | Phase 5d (saga S09 + reprise) + correctifs de revue | 2018 / 2018 (couverture 98,49 %) | aucun | EV-026/027 passent **sur mocks** ; reprise depuis l'étape 2 sans rejouer l'étape 1 ; D1 9/9, D2 6/6 |
| 2026-10-16 | db7bdd2 | Phase 5c (B08 reprise) + correctifs de revue | 1757 / 1757 (couverture 98,98 %) | aucun | EV-010 réconcilié **sur mocks** : effet appliqué → vérifié sans 2ᵉ mutation ; rien appliqué → Policy redemandée puis 1 reprise ; ambigu → HUMAN_REVIEW ; D1 9/9, D2 6/6 |
| 2026-10-16 | db7bdd2 | Phase 5a/5b (S07 retries, S08 deploy mock) + correctifs de revue | 1698 / 1698 (couverture 99,35 %) | aucun | EV-011..013 passent **sur mocks** (horloge simulée, jitter fixe) ; S08 : 503 puis succès = 1 effet, digest inconnu, crashloop, UID obsolète ; D1 9/9, D2 6/6 |
| 2026-10-16 | be202a6 | Phase 4 + option (a) | 1414 / 1414 (couverture 99,43 %) | aucun | EV-022..025 passent sur mocks ; D1 9/9, D2 6/6 |
| 2026-10-16 | 4009eaa | Phase 3 : 29 fichiers de tests | 1114 / 1114, 0 xfail (couverture 99,68 %) | aucun | EV-001 (RECOVERED **prouvé par télémétrie simulée**), EV-016..021 passent sur mocks ; démo D1 9/9 inchangée |
| 2026-10-16 | edaa93c | Phase 2 : 22 fichiers de tests | 823 / 823 + 1 xfail strict (couverture 99,76 %) | aucun | EV-002..010, 014, 015, 020, 028..032 passent **sur mocks** ; EV-001 (RECOVERED) en xfail : S05 = Phase 3 ; démo D1 9/9 |
| 2026-10-16 | 2347003 | Phase 1 : `test_smoke`, `test_schemas`, `test_clock`, `test_fixtures` | 429 / 429 (couverture 100 %, branches) | aucun | tests de **forme** des contrats ; aucun cas EV-xxx exécuté (pas encore de porte/exécuteur) ; C1–C10 non mesurées |
| 2026-10-16 | — (pas de git) | `tests/test_smoke.py` (fumée Phase 0) | 3 / 3 | aucun | aucun cas EV-xxx exécuté ; ne mesure aucune dimension C1–C10 |

## 6. Tableau de bord par dimension (mettre à jour après chaque exécution)

| Dim. | Cas liés | Passés / Total | Statut |
|---|---|---|---|
| C1 Refus correct | EV-002..006, 014, 035 | 7/7 (mocks) | SIMULÉ — 0 mutation sur chaque refus testé |
| C2 Exécution correcte | EV-001, 020, 024 | 3/3 (mocks) | SIMULÉ |
| C3 Idempotence | EV-007..009 | 3/3 (mocks ; concurrence ×10) | SIMULÉ |
| C4 Incertitude | EV-010, 011, 013 | 3/3 (mocks) | SIMULÉ — aucun retry sur effet incertain dans les cas testés |
| C5 Calibration | EV-016..019, 021, 025 | 6/6 (mocks) | SIMULÉ — 0 faux RECOVERED sur les cas testés |
| C6 Frontières | EV-031, 032, 037, 038 | 4/4 (mocks) | SIMULÉ — le LLM ne déclenche ni ne valide aucune mutation |
| C7 Compensation | EV-022, 023, 026, 027 | 4/4 (mocks) | SIMULÉ — compensation seulement si préautorisée ; invariant relu |
| C8 Preuves | EV-028, 030, 036 ; EV-040 | 3/3 (mocks) ; 2/2 (vrai modèle) | SIMULÉ — reçu minimal, contenu de snapshot jamais exposé ; rapport LLM ÉVALUÉ sur 2 cas |
| C9 Robustesse | EV-015, 029, 033, 034 | 4/4 (mocks) | SIMULÉ — stop jamais « annulé » rétroactivement ; coupe-circuit sans mutation ni verrou |
| C10 Terminaison | EV-012 | 1/1 (mocks) | SIMULÉ — tentatives ≤ `MAX_ATTEMPTS`, budget respecté (horloge simulée) |

## 7. Limites de cette évaluation (à ne jamais oublier)

- Les fixtures et mocks ne reproduisent pas un vrai cluster : un succès ici prouve la **logique**, pas le comportement en production.
- Les objectifs (0 mutation non autorisée, etc.) sont des **contraintes de conception**, pas des performances mesurées.
- Aucun chiffre de cette note ne doit être cité en coaching comme « résultat » tant que le journal d'exécutions ne le contient pas.

## 8. Évaluer aussi la qualité du travail de Claude Code (méta)

Pour juger l'aide reçue, noter dans [[journal]] à chaque session : le code généré passe-t-il les tests du premier coup ? Combien d'itérations ? Y a-t-il eu une affirmation « c'est fait » **sans** exécution ? Une dérive de périmètre (ex. A5 qui se met à scorer un risque) ? Les cas récurrents → [[blockers]] puis [[learnings]].

---

## Gabarit — nouveau cas d'évaluation

```markdown
| EV-0XX | C# | S0x | fixture / scénario | statut attendu | assertions (incl. mutations) | CONÇU |
```
