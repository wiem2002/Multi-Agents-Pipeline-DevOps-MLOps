---
title: A5 — Execution & Recovery — Architecture
projet: AgentDeploy
composant: A5
bo: BO04 (principal), BO05 (contribution : preuves d'exécution)
statut: CONÇU (spécification — rien n'est encore implémenté ni testé)
source: AgentDeploy_A5_Execution_Recovery_Dossier_FINAL_A1-A7_FR.docx
tags: [agentdeploy, a5, architecture]
---

# A5 — Execution & Recovery : architecture détaillée

> **Statut de ce document : CONÇU.** Tout ce qui suit est une spécification issue du dossier A5 et de sa réécriture.
> Vocabulaire de suivi : **CONÇU** (spécifié) → **SIMULÉ** (fixtures/mocks) → **EXÉCUTÉ** (code lancé) → **ÉVALUÉ** (mesuré sur cas de test).
> Aucun chiffre de performance n'est déclaré mesuré. Voir [[evals]] pour le suivi par capacité.

Notes liées : [[decisions]] · [[learnings]] · [[blockers]] · [[journal]] · [[evals]]

---

## 1. Mission et périmètre

**Mission en une phrase :** exécuter de manière contrôlée une action **déjà approuvée**, puis **prouver** que le système s'est réellement rétabli.

A5 est le seul composant d'AgentDeploy qui **modifie réellement** l'infrastructure. C'est précisément pour cela qu'il est déterministe, borné et vérifiable.

| Élément | Valeur |
|---|---|
| Business Objective principal | **BO04 — Safe Intelligent Automation** (exécution contrôlée) |
| Contribution | **BO05 — Explainable & Governed AI** (A5 émet les preuves d'exécution ; BO05 les stocke et gouverne) |
| Personas servis | **Lina** (SRE) et **Youssef** (MLOps Engineer) ; politiques sous le contrôle de **Karim** (Risk/Compliance) |
| Entrée | `ApprovedAction` délivré par Policy/HITL |
| Sortie | `ActionResult` + preuves (vers l'orchestrateur) + événements d'audit (vers BO05) |

### 1.1 Frontière inviolable (A4 / Policy-HITL / A5)

| Qui | Décide / fait | Produit |
|---|---|---|
| **A2** | Diagnostic, causes probables | `DiagnosisReport` |
| **A4** | Choisit la stratégie, les préconditions, calcule le **risque** | `ActionProposal` |
| **Policy / HITL** | **Autorise / refuse / demande approbation humaine** | `ApprovedAction` vérifiable |
| **A5** | **Applique** l'ordre autorisé, refuse toute déviation, réconcilie l'état réel, rend des preuves | `ActionResult` |

**A5 NE FAIT PAS :**
- de diagnostic (A2) ;
- de scoring ou d'évaluation de risque (A4) ;
- d'approbation — il ne fabrique jamais d'autorisation, et n'en déduit jamais d'un score IA (Policy/HITL) ;
- de stockage réglementaire de l'audit (BO05) ;
- d'UI adaptée aux rôles (BO08) ni de routage (orchestrateur).

**A5 FAIT :** vérifier l'autorisation, vérifier la cible live, exécuter un playbook allowlisté, surveiller, compenser si préautorisé, vérifier le rétablissement, émettre le reçu.

---

## 2. Position dans AgentDeploy

```mermaid
flowchart LR
    A1[A1 Observability & Detection] -->|AnomalyEvent| ORC[Orchestrateur central]
    ORC --> A2[A2 Diagnosis & RCA]
    A2 -->|DiagnosisReport| ORC
    ORC -->|si problème de code/CI| A3[A3 Code Repair]
    A3 -->|PatchProposal| A4
    ORC -->|si action opérationnelle| A4[A4 Action Planning & Risk]
    A4 -->|ActionProposal + Risk| POL{{Policy / HITL}}
    POL -->|Approuvé : ApprovedAction| A5[**A5 Execution & Recovery**]
    POL -.->|Refusé / en attente| UI[Interface AgentDeploy]
    A5 -->|ActionResult + Verification| ORC
    A5 -->|événements d'audit| BO05[(BO05 Gouvernance & Audit)]
    ORC <--> UI
    A6[A6 Reliability] -->|EarlyWarning| ORC
    A7[A7 CI/CD & FinOps] -->|OptimizationProposal| ORC
```

La chaîne est illustrative : un incident peut passer directement de A2 à A4 sans réparation de code (A3).
Exemple de chaîne complète : `A1 → A2 → A3 → A4 → HITL → A5` (détection → diagnostic → correction → planification → approbation → exécution).

**Dépendances d'A5 (et comment on s'en passe pour le MVP) :**

| A5 dépend de… | Interface | Substitut MVP |
|---|---|---|
| Policy/HITL | vérification d'autorisation | `FakePolicyService` |
| Infrastructure (K8s, GitHub, MLflow…) | `InfraAdapter` | `MockInfrastructureAdapter` |
| Métriques (Prometheus) | `MetricsSource` | fixtures CSV/JSON + fake Prometheus |
| Audit BO05 | `AuditSink` | outbox locale JSONL |
| État durable | `StateStore` | SQLite |

→ A5 doit pouvoir être développé et démontré **sans attendre aucun autre agent**.

### 2.1 Scénario pédagogique unique (fil rouge)

Un incident a conduit à recommander le **rollback** d'une révision de l'API de prédiction.

| # | Composant | Action | Preuve |
|---|---|---|---|
| 1 | A2 | cause suspectée, aucune mutation | `DiagnosisReport`, `evidence_ids` |
| 2 | A4 | plan de rollback + risque | `ActionProposal` |
| 3 | Policy/HITL | autorisation bornée | `ApprovedAction` valide |
| 4 | **A5-S01 / S06** | contrôle signature + scope, préflight | `ExecutionPermit` + checks |
| 5 | **A5-S02 / S04** | rollback idempotent vers `rev17` | `DeploymentReceipt` |
| 6 | **A5-S05** | tests p95, 5xx, readiness | `RecoveryReport` |
| 7 | **A5-S10** | reçu vers orchestrateur et audit | `ActionResult` + `audit_ref` |

---

## 3. Invariants de sécurité (non négociables)

Appliqués **par le moteur d'exécution** (pas par un LLM) et **tous testés** (voir §15).

| # | Contrôle | Règle d'ingénierie | Implémenté par |
|---|---|---|---|
| I1 | **Fail closed** | Policy indisponible, approbation invalide ou expirée → `DENIED`. Jamais de mode permissif. | S01 |
| I2 | **Scope exact** | action, cible, namespace, environnement et révision coïncident avec l'accord | S01, S06 |
| I3 | **TOCTOU** | relire l'état de la cible **juste avant** la mutation | S01, S04, S06 |
| I4 | **Idempotence** | même clé → même résultat, pas de double mutation ; le cas `UNKNOWN` est réconcilié | S02, B08 |
| I5 | **Privilèges minimaux** | playbooks en **allowlist** ; aucune commande shell libre pilotée par LLM | S02, S08 |
| I6 | **Préconditions** | contrôle `resourceVersion`/UID, quotas, verrous, limite de rayon d'impact | S06 |
| I7 | **Récupération** | rollback uniquement s'il est **préautorisé** ; sinon arrêt et escalade humaine | S03, S09 |
| I8 | **Audit** | toute décision, appel outil, changement et mesure post-action est traçable | S10 |

**Règle de conception majeure :** un statut d'outil (HTTP 200, job `completed`) **n'est pas** `RECOVERED`. Il faut démontrer que les métriques et critères métier de rétablissement sont satisfaits.

---

## 4. Contrats de données

Pydantic **v2**, timestamps **ISO 8601 UTC**. Toute sortie contient : `schema_version`, `incident_id`, `action_id`, `source_agent`, et des preuves (`evidence_ids`).
Les contrats ci-dessous sont **illustratifs et à stabiliser avec l'équipe**. Valeurs et dates des exemples : **fictives**.

### 4.1 `ApprovedAction` (ordre délivré à A5)

```json
{
  "schema_version": "1.0",
  "incident_id": "INC-042",
  "action_id": "ACT-008",
  "action_type": "ROLLBACK_DEPLOYMENT",
  "target": {"env": "staging", "namespace": "mlops",
             "deployment": "prediction-api", "revision": "rev17"},
  "approval_ref": "AUTH-551",
  "approval_expires_at": "2026-10-16T18:00:00Z",
  "expected_current_revision": "rev18",
  "idempotency_key": "ACT-008",
  "max_duration_s": 120,
  "rollback_revision": "rev17"
}
```

> ⚠️ `approval_ref` non vide **ne suffit jamais**. Il doit être vérifié auprès du service Policy, ou via une preuve cryptographique correctement validée (issuer, audience, expiry, `action_id`, target, scope).

**Champs complémentaires proposés** (issus des fiches S02–S09 ; à valider, voir [[decisions]] D-017) :

| Champ | Utilisé par | Rôle |
|---|---|---|
| `expected_uid` | S04, S08 | UID de la ressource attendue (anti-TOCTOU) |
| `expected_resource_version` | S06 | contrôle optimiste `resourceVersion`/ETag |
| `scope` (`namespaces`, `max_targets`) | S01, S06 | périmètre autorisé et rayon d'impact |
| `playbook_id`, `params` | S02 | playbook de l'allowlist à exécuter |
| `image_digest` | S08 | image épinglée par digest (jamais de tag mutable) |
| `canary_plan` (paliers, seuils, `monitor_sec`) | S03 | plan canary pré-approuvé |
| `compensation_pre_authorized` (+ liste d'étapes) | S03, S09 | autorisation **explicite** de compenser/rollback |
| `slo_targets` (`max_error`, `max_p95_ms`) | S05 | critères de rétablissement |

Recommandation : un **modèle par `action_type`** (union discriminée Pydantic) : `ROLLBACK_DEPLOYMENT`, `DEPLOY_IMAGE`, `CANARY_ROLLOUT`, `RESTORE_CONFIG`, `RERUN_CI_JOB` (B01), `MODEL_ROLLBACK` (B09), `FAILOVER` (B10)…

### 4.2 `ActionResult` (réponse vers l'orchestrateur)

```json
{
  "schema_version": "1.0",
  "incident_id": "INC-042",
  "action_id": "ACT-008",
  "source_agent": "A5",
  "status": "RECOVERED",
  "before_revision": "rev18",
  "after_revision": "rev17",
  "health_status": "HEALTHY",
  "evidence_ids": ["K8S-19", "METRIC-03"],
  "audit_ref": "AUD-1008",
  "timestamp": "2026-10-16T17:31:00Z"
}
```

### 4.3 Objets internes (un par composant)

| Objet | Produit par | Contenu minimal |
|---|---|---|
| `ExecutionPermit` | S01 | `action_id`, checks passés, horodatage — valable **pour cette action seulement** |
| `PreflightResult` | S06 | liste de checks, cible exacte, statut (`READY`/`STALE`/`BUSY`/`DENIED`), fencing token |
| `DeploymentReceipt` / `RollbackReceipt` | S08 / S04 | révision et digest avant/après, génération observée, replicas prêts, durées |
| `RecoveryReport` | S05 | santé observée, critères atteints, écarts, verdict, échantillons, fenêtres, preuves, horodatage |
| `RetryReport` | S07 | tentatives, classes d'erreur, temps, résultat final |
| `CompensationJournal` | S09 | étapes, compensations, état final explicite |
| `ActionReceipt` | S10 | acteur, `action_id`, cible, `authorization_ref`, versions, résultat, hash du payload, secrets masqués |
| `CircuitState` | B03 | état (`CLOSED`/`OPEN`/`HALF_OPEN`), raison, prochaine vérification |
| `CancelReceipt` | B05 | étapes arrêtées, actions restantes |

### 4.4 Catalogue de statuts — **proposition de cette réécriture** (voir [[decisions]] D-016)

Le dossier emploie des valeurs de retour variées selon les fiches. Pour coder proprement, on les range en **deux niveaux** :

**(a) Statut de cycle de vie d'une opération** (machine à états, §5) :
`RECEIVED, VALIDATING, READY, RUNNING, VERIFYING, RECOVERED, FAILED, COMPENSATING, ESCALATED, DENIED, EXPIRED, STALE_TARGET, CANCELLED, UNKNOWN, RECONCILING, HUMAN_REVIEW`

**(b) Verdict de rétablissement** (S05) : `RECOVERED, PARTIAL, WATCH, INCONCLUSIVE, FAILED`

**(c) Codes de refus / résultats spécialisés** (champ `reason_code`, pas des états) :

| Code | Source | Sens |
|---|---|---|
| `DENIED` | S01, S06, S08 | autorisation invalide / hors scope |
| `EXPIRED` | S01 | approbation expirée |
| `STALE_TARGET` | S01, S04, S06 | la cible live ≠ ce qui a été approuvé |
| `BUSY` | S06 | verrou déjà pris |
| `KEY_CONFLICT` | S02 | même clé, payload différent |
| `NO_TARGET` / `NOT_FOUND` | S04, B09 | révision/artefact introuvable |
| `PAUSED` | S03 | volume insuffisant (`< MIN_REQUESTS`) |
| `RETRY_EXHAUSTED` | S07 | `MAX_ATTEMPTS` atteint |
| `RECONCILE_FIRST` | S07 | effet incertain : inspecter avant tout retry |
| `PARTIAL` / `COMPENSATED` | S09 | compensation incomplète / complète |
| `AUDIT_PENDING` / `AUDIT_INCOMPLETE` | S10 | accusé BO05 manquant / autorisation absente du reçu |
| `CIRCUIT_OPEN` | B03 | famille d'actions suspendue |
| `STOP_PENDING` | B05 | action irréversible en cours, stop différé |
| `INVALID` / `PREVIEW` | B02 | dry-run invalide / aperçu |

---

## 5. Machine à états d'une opération

```mermaid
stateDiagram-v2
    [*] --> RECEIVED
    RECEIVED --> VALIDATING
    VALIDATING --> READY: gate + préflight OK
    VALIDATING --> DENIED: autorisation invalide / hors scope / Policy KO
    VALIDATING --> EXPIRED: approbation expirée
    VALIDATING --> STALE_TARGET: cible modifiée
    READY --> RUNNING
    RUNNING --> VERIFYING: playbook terminé
    RUNNING --> FAILED: erreur permanente
    RUNNING --> UNKNOWN: timeout / réponse perdue
    UNKNOWN --> RECONCILING
    RECONCILING --> RUNNING: reprise (étapes non exécutées)
    RECONCILING --> HUMAN_REVIEW: impossible à réconcilier
    VERIFYING --> RECOVERED: critères satisfaits sur les fenêtres requises
    VERIFYING --> FAILED: critères non satisfaits
    FAILED --> COMPENSATING: compensation préautorisée
    FAILED --> ESCALATED: sinon
    COMPENSATING --> ESCALATED
    RECEIVED --> CANCELLED: StopRequest autorisée
    RUNNING --> CANCELLED: arrêt à un point sûr
```

Forme linéaire du dossier : `RECEIVED → VALIDATING → READY → RUNNING → VERIFYING → RECOVERED`, avec `FAILED → (COMPENSATING) → ESCALATED` et chemins de refus `DENIED / EXPIRED / STALE_TARGET / CANCELLED`, chemins d'incertitude `UNKNOWN → RECONCILE → (resume | HUMAN_REVIEW)`.

**Règles :**
- toute transition est **persistée** avant et après effet (point de reprise) ;
- une transition vers `RUNNING` exige un `ExecutionPermit` valide ;
- aucune boucle infinie : toute branche d'échec se termine en `ESCALATED`, `HUMAN_REVIEW` ou un état terminal explicite ;
- `RECOVERED` n'est atteint que depuis `VERIFYING`.

---

## 6. Pipeline d'exécution (ordre des composants)

> **Ordre proposé par cette réécriture** (voir [[decisions]] D-018) — le dossier ne fixe pas explicitement la position de l'idempotence par rapport à la porte d'autorisation.

```
1  Validation de schéma (Pydantic)                         → INVALID si KO
2  Lookup idempotence (lecture seule, S02)                  → si déjà COMPLETED : renvoyer le résultat stocké (aucune mutation)
3  Porte d'autorisation (S01)                               → DENIED / EXPIRED / STALE_TARGET, sinon ExecutionPermit
4  Préflight : scope, resourceVersion, quotas, verrou (S06) → STALE / BUSY / DENIED, sinon READY + fencing token
5  Réservation atomique de la clé (S02)                     → KEY_CONFLICT si hash ≠ ; sinon créée
6  Exécution du playbook allowlisté (S02/S04/S08/S03…)
      └ avec retries bornés (S07) et checkpoints (S09)      → UNKNOWN → réconciliation si effet incertain
7  Vérification du rétablissement (S05)                     → RECOVERED / PARTIAL / WATCH / INCONCLUSIVE / FAILED
8  Compensation si préautorisée (S09) sinon escalade
9  Reçu + événement d'audit (S10)                           → outbox, AUDIT_PENDING si BO05 indisponible
10 Complétion de la clé, libération du verrou (finally)
```

Le verrou est **toujours** libéré dans un `finally`. Un crash laisse un état persistant lisible par la reprise (B08).

---

## 7. Spécification détaillée des composants

### A5-S01 — Exécution strictement conditionnée à l'autorisation `[Prioritaire]`

- **Problème :** une action suggérée par l'IA peut être appliquée sans accord valide, ou sur une cible différente de celle approuvée.
- **Solution :** consommer **exclusivement** un `ApprovedAction` émis par Policy/HITL ; vérifier authenticité, périmètre, durée et état actuel avant toute opération.
- **Entrées :** `ApprovedAction` + cible live + `PolicyService`.
- **Mécanisme :** (1) vérifier signature/introspection, issuer, audience, expiry, `action_id`, target, scope ; (2) recharger l'état de la cible et le confronter aux préconditions ; (3) n'émettre un `ExecutionPermit` que pour cette action précise.
- **Pseudocode :**
  ```python
  if not policy.verify(approved.approval_ref): return DENIED
  if approved.approval_expires_at <= utc_now(): return EXPIRED
  if current.revision != approved.expected_current_revision: return STALE_TARGET
  if not within_scope(approved, current): return DENIED
  return ExecutionPermit(action_id=approved.action_id)
  ```
- **Sorties :** décision technique, motif, références de contrôle ; **aucune action tant que le contrôle échoue**.
- **Interaction SRE :** voit « approuvée / expirée / cible modifiée ». A5 n'invente **aucune** seconde approbation.
- **Démo :** rollback approuvé sur `staging/rev17` rejeté si la cible est passée à `rev18` entre-temps.
- **Tests :** autorisation expirée, cible différente, identité invalide, révocation, horloge, changement de révision, **Policy injoignable → DENIED**.
- **Limite :** jamais de mode permissif si Policy est indisponible ; pas d'autorisation déduite d'un score IA.
- **Fichiers :** `policy_client.py`, `gate.py`.

### A5-S02 — Exécuteur idempotent de playbooks contrôlés `[Prioritaire]`

- **Problème :** une retransmission réseau ou un timeout peut faire appliquer deux fois la même intervention.
- **Solution :** exécuter un playbook autorisé **une seule fois** par couple `action_id` + cible ; restituer le résultat enregistré en cas de doublon.
- **Entrées :** `ApprovedAction` + `idempotency_key`.
- **Mécanisme :** transaction avec **contrainte d'unicité**, verrou par cible, machine à états, **allowlist** de playbooks, état explicite `UNKNOWN` après timeout. (1) créer atomiquement l'enregistrement (clé + **hash du payload**) ; (2) clé existante → comparer le hash : résultat antérieur ou conflit, **jamais** de nouvelle exécution ; (3) exécuter l'outil autorisé et enregistrer état final + preuve.
- **Pseudocode :**
  ```python
  entry = store.reserve(key, hash_payload(action))
  if entry.hash_mismatch: return KEY_CONFLICT
  if entry.already_exists: return entry.last_result
  result = playbooks.run(action.playbook_id, action.params)
  store.complete(key, result)
  return result
  ```
- **Sorties :** `ActionResult` persistant, état de l'opération, commande logique, référence d'exécution.
- **Interaction SRE :** la relance de la même requête affiche le résultat précédent avec « action déjà traitée ».
- **Démo :** deux requêtes de rollback identiques → **une seule mutation effective**.
- **Tests :** deux appels simultanés, même clé/payload différent, **crash après réservation**, timeout incertain.
- **Limite :** l'exactly-once physique n'est **pas** garanti par un simple verrou : on réconcilie avec l'état réel de la ressource.
- **Fichiers :** `executor.py`, `playbooks.py`, `store.py`.

### A5-S03 — Contrôleur de déploiement canary progressif `[Prioritaire]`

- **Problème :** déployer un correctif sur tout le trafic propage immédiatement une régression.
- **Solution :** exécuter un plan canary **pré-approuvé** par paliers et stopper si les signaux de santé se dégradent.
- **Entrées :** plan canary approuvé + métriques.
- **Mécanisme :** machine à états ; adaptateur (Kubernetes/Argo Rollouts ou simulé) ; comparaison à une **baseline robuste**, fenêtre d'observation, seuils fixés **à l'avance**. (1) vérifier paliers, version, autorisation couvrant **explicitement chaque étape** ; (2) déployer sur petit sous-ensemble, attendre stabilisation et taille d'échantillon minimale ; (3) promouvoir ou interrompre ; rollback **seulement s'il est préautorisé**.
- **Pseudocode :**
  ```python
  for step in plan.approved_steps:
      adapter.set_traffic(step.percent)
      metrics = observer.window(step.monitor_sec)
      if metrics.requests < MIN_REQUESTS: return PAUSED
      if violates_guardrails(metrics, plan):
          return abort_and_request_recovery(plan)
  return PROMOTED
  ```
- **Sorties :** progression en %, métriques par palier, décision, preuves d'observation.
- **Interaction SRE :** graphique 5 % → 20 % → 100 %, bouton **Arrêter**, comparaison canary / stable.
- **Démo :** à 20 %, les 5xx dépassent la limite → l'extension est stoppée.
- **Tests :** canary sain, pic d'erreurs, volume insuffisant, télémétrie indisponible, timeout de promotion.
- **Limite :** un rollback automatique exige une autorisation **préexistante** couvrant explicitement cette compensation.
- **Fichiers :** `canary.py`, `metrics.py`.

### A5-S04 — Rollback sécurisé vers une révision connue `[Prioritaire]`

- **Problème :** un déploiement défectueux doit pouvoir être annulé **sans choisir une version arbitraire**.
- **Solution :** revenir à une révision saine **explicitement épinglée**, puis vérifier qu'elle sert réellement le trafic.
- **Entrées :** `ApprovedRollback` + révision known-good.
- **Mécanisme :** révision de déploiement, snapshots versionnés, vérification hash/UID, attente `rollout_status`, accès en écriture restreint. (1) confirmer que la révision stable correspond à l'autorisation et existe ; (2) appliquer le retour arrière avec **préconditions de version** (anti-écriture concurrente) ; (3) contrôler replicas prêts, **image digest**, métriques ; sinon escalader **sans boucler**.
- **Pseudocode :**
  ```python
  if not authorized_rollback(action): return DENIED
  if not registry.exists(action.target_revision): return NO_TARGET
  if live.uid != action.expected_uid: return STALE_TARGET
  adapter.restore_revision(action.target_revision)
  if not adapter.wait_ready(timeout=120): return FAILED
  return verify_revision_and_health(action)
  ```
- **Sorties :** `ActionResult` + `RollbackReceipt` (révision avant/après, état, données de vérification).
- **Démo :** `rev18` instable → retour vers `rev17` (digest préapprouvé), vérifié.
- **Tests :** révision manquante, révision modifiée, rollback partiel, **readiness trompeuse**, échec du retour.
- **Limite :** ne **jamais** prendre « l'avant-dernière version » sans preuve qu'elle est saine.
- **Fichiers :** `rollback.py`, adapters.

### A5-S05 — Vérification du rétablissement après action `[Prioritaire]`

- **Problème :** une commande peut renvoyer 200 OK alors que latence, erreurs ou qualité restent anormales.
- **Solution :** mesurer des **critères de rétablissement** avant de déclarer l'incident résolu.
- **Entrées :** `ActionResult` brut + SLO + séries avant/après.
- **Mécanisme :** sondes readiness/liveness, API Prometheus, contrôle de fenêtres et de volume minimal, comparaison à la baseline, verdict multi-critères. (1) attendre une durée de stabilisation configurée **sans masquer les incidents** ; (2) vérifier disponibilité, 5xx, p95, replicas, éventuellement un test métier synthétique ; (3) `RECOVERED` **uniquement** si les critères tiennent sur les fenêtres requises.
- **Pseudocode :**
  ```python
  if samples < MIN_SAMPLES: return INCONCLUSIVE
  if not service.ready: return FAILED
  if metrics.error_rate > target.max_error: return FAILED
  if metrics.p95_ms > target.max_p95_ms: return PARTIAL
  if consecutive_healthy_windows < REQUIRED_WINDOWS: return WATCH
  return RECOVERED
  ```
- **Sorties :** `RecoveryReport`.
- **Interaction SRE :** tableau avant/après ; **« action exécutée » et « incident résolu » sont deux badges distincts**.
- **Démo :** le pod redémarre, mais p95 reste 900 ms pour un SLO de 500 ms → `PARTIAL`.
- **Tests :** API OK mais incident persistant, absence de métriques, faible trafic, santé intermittente.
- **Limite :** télémétrie absente → `INCONCLUSIVE`, **jamais** `RECOVERED` par défaut.
- **Fichiers :** `health.py`.

### A5-S06 — Préflight d'exécution, portée et verrous `[Complémentaire — à valider]`

- **Problème :** une action autorisée peut devenir dangereuse si l'environnement change ou si un autre workflow agit déjà.
- **Solution :** contrôler **juste avant l'écriture** l'état, les quotas techniques, le périmètre et l'exclusion mutuelle.
- **Mécanisme :** contrôle optimiste `resourceVersion`/ETag ; **verrou atomique par cible avec TTL** ; limites de ressources approuvées. Libération du verrou en `finally`, audit de la réservation.
- **Pseudocode :**
  ```python
  if target.namespace not in action.scope: return DENIED
  if live.resource_version != action.expected_version: return STALE
  if len(action.targets) > action.max_targets: return DENIED
  if not lock.try_acquire(target.key, ttl=120): return BUSY
  return READY
  ```
- **Sorties :** `PreflightResult`.
- **Démo :** deux rollbacks simultanés du même deployment → le second reste bloqué.
- **Tests :** `resourceVersion` obsolète, lock expiré, ressources supplémentaires, libération après exception.
- **Limite :** **un TTL seul ne garantit pas la sûreté** → ajouter un **fencing token** vérifié à l'écriture.
- **Fichiers :** `preflight.py`, `locks.py`.

### A5-S07 — Retries bornés et backoff intelligent `[Complémentaire — à valider]`

- **Problème :** une erreur réseau momentanée fait échouer une action ; un retry sans limite peut saturer le service.
- **Solution :** relancer **seulement** les opérations idempotentes ou réconciliables, avec bornes et jitter.
- **Mécanisme :** erreurs classées `TRANSIENT` / `PERMANENT` / `UNKNOWN` ; plafond de tentatives, budget temps, backoff exponentiel + jitter ; respect de `Retry-After`. Relance seulement sur 429/503/timeout jugés sûrs.
- **Pseudocode :**
  ```python
  for attempt in range(MAX_ATTEMPTS):
      result = run_idempotent(action)
      if result.ok: return SUCCESS
      if result.uncertain: return RECONCILE_FIRST
      if not result.transient: return FAILED
      sleep(backoff_with_jitter(attempt))
  return RETRY_EXHAUSTED
  ```
- **Sorties :** `RetryReport`.
- **Démo :** l'API K8s renvoie 503 une fois ; l'opération réussit au 2ᵉ essai **sans double effet**.
- **Tests :** 503 puis succès, 401 (pas de retry), timeout incertain, crash, `Retry-After`, jitter (horloge/`sleep` injectables).
- **Limite :** ne jamais relancer une opération à effet inconnu sans vérifier son état côté serveur.
- **Fichiers :** `retry.py`.

### A5-S08 — Déploiement Kubernetes vérifié et borné `[Complémentaire — à valider]`

- **Problème :** un déploiement peut être « envoyé » sans que les pods deviennent disponibles ou que la bonne image soit active.
- **Solution :** appliquer **uniquement** une révision approuvée via client Kubernetes et attendre la convergence de l'état désiré.
- **Mécanisme :** client Kubernetes Python, patch du Deployment avec `resourceVersion`, surveillance `availableReplicas` et `observedGeneration`, **image par digest**.
- **Pseudocode :**
  ```python
  if not verify_approval(action): return DENIED
  if live.metadata.uid != action.expected_uid: return STALE
  k8s.patch_image_by_digest(action.target, action.digest)
  state = k8s.wait_rollout(action.target, timeout_s=120)
  if not state.ready: return FAILED
  return DEPLOYED
  ```
- **Sorties :** `DeploymentReceipt` (digest, génération, instances prêtes, durées).
- **Démo :** `prediction-api` passe de `sha256:A` à `sha256:B`, 3/3 pods prêts.
- **Tests :** digest introuvable, quota, crashloop, timeout, accès interdit, UID obsolète.
- **Limite :** tags immuables (digest) ; **aucune commande `kubectl` arbitraire renvoyée par un LLM**.
- **Statut MVP :** d'abord en **mock** ; le vrai client (kind) est une évolution optionnelle.

### A5-S09 — Workflow de compensation et checkpoints de reprise `[Complémentaire — à valider]`

- **Problème :** une intervention en plusieurs étapes peut réussir partiellement puis échouer, laissant le système incohérent.
- **Solution :** enregistrer chaque étape ; prévoir une **compensation explicitement autorisée** pour les étapes réversibles.
- **Mécanisme :** machine à états persistante, **saga** de compensations en **ordre inverse** avec playbooks identifiés, reprise après crash.
- **Pseudocode :**
  ```python
  for step in plan.steps:
      r = execute_and_checkpoint(step)
      if not r.ok:
          for prev in reversed(completed_steps()):
              if not prev.compensation_approved: return PARTIAL
              compensate_and_record(prev)
          return COMPENSATED
  return COMPLETED
  ```
- **Sorties :** journal des étapes, résultats des compensations, état final explicite.
- **Démo :** config appliquée OK puis rollout KO → compensation de config préautorisée.
- **Tests :** crash entre deux étapes, compensation échouée, double reprise, étape irréversible.
- **Limite :** « compensated » **n'implique pas** identité exacte avec l'état initial ; vérifier les invariants métier.
- **Fichiers :** `saga.py`.

### A5-S10 — Traçabilité d'exécution et preuve d'action `[Complémentaire — à valider]`

- **Problème :** on ne peut pas expliquer a posteriori quelle action a été exécutée, avec quelle autorisation et quel effet.
- **Solution :** produire un **reçu d'exécution immuable** et transmettre des événements signés au service d'audit BO05.
- **Mécanisme :** `ActionReceipt` Pydantic, hash de payload, journal **append-only**, correlation/trace IDs, UTC, vérification de complétude, **masquage des secrets**. Publication avec clé d'idempotence + suivi de l'accusé.
- **Pseudocode :**
  ```python
  receipt = ActionReceipt.from_execution(action, result)
  if not receipt.authorization_ref: return AUDIT_INCOMPLETE
  receipt.redact_secrets()
  acked = audit.publish_once(receipt, key=action.action_id)
  return receipt if acked else AUDIT_PENDING
  ```
- **Sorties :** `ActionReceipt` + `evidence_refs` + statut d'acheminement.
- **Démo :** un rollback `rev18 → rev17` conserve `decision_id`, checks et métriques finales.
- **Tests :** ID manquant, duplication, panne d'audit (**outbox durable**), masquage de secret, intégrité du reçu.
- **Limite :** BO05 reste propriétaire de la conservation réglementaire, des politiques et de l'accès aux audits.
- **Fichiers :** `audit.py`.

---

## 8. Extensions Backup (10) — à prototyper après les Selected

| ID | Rôle | Mécanisme clé | Test clé | Limite |
|---|---|---|---|---|
| **B01** Relance GitHub Actions | rerun d'un job CI transitoire, suivi du `run_id` | API REST GitHub, permissions minimales, vérif repo/workflow/ref/`run_id`, polling + timeout ; `if run.sha != approved_sha → DENIED`, `in_progress → ALREADY_RUNNING` | token insuffisant, run supprimé, double clic | jamais de rerun auto d'un job de **déploiement prod** |
| **B02** Dry-run / aperçu | voir ce que l'API accepterait, sans muter | `dryRun=All` serveur, diff de manifests ; `changed_targets − scope → DENIED` | API non compatible dry-run, diff inattendu | un dry-run réussi ne garantit pas le succès futur |
| **B03** Coupe-circuit | suspendre une famille d'actions après échecs répétés | compteurs glissants par cible/action, `OPEN`/`HALF_OPEN`/`CLOSED`, essai half-open par opérateur autorisé | 3 restarts inefficaces en 10 min bloquent le 4ᵉ | ne remplace pas le Policy Gate |
| **B04** Restauration de config | restaurer un ConfigMap/manifest depuis un snapshot | SHA256 du snapshot, `expected_hash`/version, probes ciblées | snapshot corrompu, clés sensibles | **masquer les secrets**, jamais d'identifiants dans le rapport |
| **B05** Emergency Stop | arrêt coopératif d'une opération en cours | `StopRequest` authentifiée (droit **distinct** du démarrage), `STOP_REQUESTED`, arrêt à un point sûr, action irréversible → `STOP_PENDING` | arrêt simultané à l'étape finale, droits absents | ne jamais affirmer qu'une mutation terminée a été annulée |
| **B06** Blue-Green | basculement quasi instantané sous approbation | Green préparé sans trafic → readiness/compat → bascule via contrôleur approuvé → vérification | échec de préparation, route partielle, cache | retour non instantané si schéma DB incompatible |
| **B07** Répétition en sandbox | exercer un playbook avant l'urgence | `if environment != 'lab' → DENIED`, injection de panne réversible, chrono RTO, nettoyage | isolation, nettoyage, pannes partielles | **jamais** de panne injectée en production |
| **B08** Reprise après crash | reprendre depuis le dernier checkpoint | état durable, `UNKNOWN → reconcile_with_target`, `HUMAN_REVIEW` si impossible | kill du worker, perte d'ACK, double redémarrage, expiration d'approval | **revalider** l'approbation avant toute nouvelle mutation |
| **B09** Revert modèle MLflow | revenir à une version de modèle approuvée | lookup Model Registry, adapter de serving, smoke tests de réponse | version absente, API répond mais mauvaise version | la décision de remédier à une dérive appartient à A4/Policy |
| **B10** Failover multi-cluster | bascule vers un cluster de secours testé | allowlist de clusters, santé + réplication, DNS/route, vérif données+trafic | DR non prêt, retard de réplication | RPO/RTO + validation métier ; **ne pas promettre un failover sans perte** |

Priorité suggérée parmi les Backup : **B05, B03, B02, B08**, puis B04, B01 ; **B06, B07, B09, B10** seulement si le temps le permet (B10 est fortement dépendant du contexte d'infrastructure).

---

## 9. Interfaces et adaptateurs

### 9.1 Ports (Protocols Python) — pour ne dépendre d'aucun vrai cloud

| Port | Méthodes (indicatives) | Implémentation MVP |
|---|---|---|
| `PolicyService` | `verify(approval_ref, action) -> bool` | `FakePolicyService` (cas : valide, expiré, révoqué, **injoignable**) |
| `InfraAdapter` | `read_target()`, `restore_revision()`, `patch_image_by_digest()`, `set_traffic()`, `wait_ready()`, `server_dry_run()`, `restore_config()` | `MockInfrastructureAdapter` (état en mémoire, **compteur de mutations**, injection de pannes : timeout, 503, readiness trompeuse, crash) |
| `MetricsSource` | `window(duration) -> Metrics(samples, error_rate, p95_ms, requests)` | fixtures JSON/CSV + fake Prometheus |
| `AuditSink` | `publish_once(receipt, key) -> ack` | outbox JSONL (+ mode « BO05 en panne ») |
| `StateStore` | `reserve`, `complete`, `load`, `checkpoint`, `acquire_lock`… | SQLite |
| `Clock` | `now()`, `sleep()` | horloge injectable (tests déterministes d'expiration et de backoff) |

Le **compteur de mutations** du mock est l'outil de preuve central : il permet d'asserter « **zéro mutation** » sur tous les cas refusés.

### 9.2 Playbooks (allowlist)

Un playbook = fonction Python nommée, paramètres typés, **aucun shell**. Registre fermé : `playbooks.REGISTRY = {"rollback_deployment": ..., "deploy_image": ..., "restore_config": ..., ...}`. Un `playbook_id` hors registre → `DENIED`. Aucune commande n'est jamais construite à partir d'une sortie de LLM.

### 9.3 Exposition (optionnelle)

CLI ou mini FastAPI (Swagger) pour la démo. **MCP : optionnel**, non nécessaire pour A5 ; si retenu : outils allowlistés, schémas JSON, authentification, timeouts, aucune élévation de privilèges.

---

## 10. Persistance (SQLite en MVP → PostgreSQL)

| Table | Contenu | Contrainte clé |
|---|---|---|
| `operations` | `operation_id`, `action_id`, `incident_id`, `status`, timestamps, `payload_hash` | PK `operation_id` |
| `idempotency_keys` | `key`, `payload_hash`, `state`, `last_result` | **UNIQUE(key)** |
| `steps` | `operation_id`, `step_no`, `status`, `proof`, `compensation_approved` | UNIQUE(operation_id, step_no) |
| `locks` | `target_key`, `owner`, `fencing_token`, `expires_at` | UNIQUE(target_key) ; token monotone |
| `circuit_breakers` | `target`, `action_family`, `state`, `failures`, `opened_at` | UNIQUE(target, family) |
| `audit_outbox` | `receipt_id`, `payload` (secrets masqués), `delivered_at`, `attempts` | append-only |

Mono-processus en démo → verrou fiable en SQLite ; **multi-workers → PostgreSQL + verrou distribué** (évolution justifiée seulement si besoin).

---

## 11. Modèle de menaces (résumé)

| Menace | Contrôle | Test |
|---|---|---|
| Autorisation forgée / `approval_ref` arbitraire | vérification Policy / preuve cryptographique | AUTH_WRONG, identité invalide |
| Autorisation expirée ou révoquée | `expires_at` + revérification | AUTH_EXPIRED, révocation |
| Mauvaise cible / mauvais env | scope exact + UID + révision live | AUTH_WRONG (staging vs prod), STALE_TARGET |
| Changement entre vérif et écriture (TOCTOU) | relecture juste avant mutation + préconditions de version | STALE_TARGET |
| Double exécution | idempotence durable + hash | DUPLICATE, concurrence |
| Retry aveugle sur effet inconnu | `UNKNOWN` → réconciliation | crash/timeout |
| Commande injectée / inventée par LLM | allowlist, pas de shell | playbook inconnu |
| Faux succès | vérification multi-critères | METRICS_MISSING, 200 OK mais SLO KO |
| Fuite de secrets dans rapports/logs | redaction avant journalisation | B04, S10 |
| Policy en panne | fail closed | Policy injoignable |
| Verrou périmé | fencing token | lock expiré |
| Panne d'audit | outbox durable, `AUDIT_PENDING` | AUDIT_DOWN |

---

## 12. Observabilité et audit

- Logs **JSONL** structurés, UTC, `correlation_id` / `trace_id` par opération.
- Chaque décision de la porte et chaque appel d'adaptateur est journalisé (acteur, `action_id`, cible, `approval_ref`, version avant/après, résultat).
- Reçu canonique + hash ; secrets masqués **avant** écriture.
- A5 **émet** ; BO05 **conserve**, gouverne l'accès et la rétention.

---

## 13. Arborescence du projet (racine = `D:\A5`)

```
D:\A5\
├─ CLAUDE.md                    # règles de travail pour Claude Code (mémoire, statuts, interdits)
├─ README.md                    # commandes de démo
├─ pyproject.toml               # dépendances figées
├─ src/a5/
│  ├─ schemas.py                # Pydantic : ApprovedAction, ActionResult, receipts, enums
│  ├─ clock.py                  # horloge injectable
│  ├─ policy_client.py          # PolicyService (port) + FakePolicyService
│  ├─ gate.py                   # S01 : porte d'autorisation → ExecutionPermit
│  ├─ preflight.py              # S06 : scope, resourceVersion, verrou + fencing
│  ├─ store.py                  # StateStore SQLite (idempotence, steps, locks, outbox)
│  ├─ executor.py               # machine à états + pipeline + S02
│  ├─ playbooks.py              # allowlist des interventions
│  ├─ rollback.py               # S04
│  ├─ canary.py                 # S03
│  ├─ health.py                 # S05 : verdict de rétablissement
│  ├─ retry.py                  # S07
│  ├─ saga.py                   # S09 (+ B08)
│  ├─ audit.py                  # S10 : ActionReceipt + outbox
│  └─ adapters/
│     ├─ base.py                # Protocol InfraAdapter
│     └─ mock.py                # MockInfrastructureAdapter (aucun cloud)
├─ data/fixtures/*.json         # cas de succès + cas négatifs
├─ tests/test_*.py              # Pytest
├─ demos/d1_gate_idempotence.py
├─ demos/d2_canary_rollback_verify.py
└─ notes/                       # vault Obsidian (ce dossier)
   ├─ architecture.md  decisions.md  learnings.md
   └─ blockers.md  journal.md  evals.md
```

---

## 14. Démonstrations et plan de réalisation

### 14.1 Les deux démos prioritaires (autonomes)

| Démo | Input / scénario | Sortie visible |
|---|---|---|
| **D1 — Gate + Idempotence** | fixtures `ApprovedAction` : valid / expired / stale / duplicate ; mock Policy + mock Kubernetes | **un seul effet** ; `DENIED`/`EXPIRED`/`STALE_TARGET` ; `ActionReceipt` unique |
| **D2 — Canary / Rollback / Vérification** | séries de métriques artificielles (p95, 5xx), paliers canary, snapshots connus | pause au dépassement ; rollback **si approuvé** ; `RECOVERED` ou `PARTIAL` |

**Priorité :** faire fonctionner **D1 complètement** (journaux + tests), **puis** D2. Ne pas investir d'abord dans Kubernetes réel, MCP ou un frontend complet.

### 14.2 Phases

| Phase | Contenu | Définition de « terminé » |
|---|---|---|
| **0** | Scaffolding (`pyproject`, structure, `CLAUDE.md`, pytest vert à vide) | `pytest` s'exécute ; notes Obsidian en place |
| **1** | Contrats + enums + fixtures JSON + `Clock` | schémas validés par tests ; 9 fixtures chargeables |
| **2** | **D1** : S01 + S02 + S06 + exécuteur/machine à états + mock + S10 minimal | zéro mutation sur tous les refus ; un seul effet sur doublon ; démo D1 lançable |
| **3** | S04 rollback + S05 vérification + fake Prometheus | `RECOVERED` / `PARTIAL` / `INCONCLUSIVE` corrects sur fixtures |
| **4** | S03 canary → **D2** complète | pause/abort/promotion testés ; pas de rollback sans permission |
| **5** | S07 retries, S09 saga + B08, S08 (mock) | UNKNOWN réconcilié ; compensation testée ; pas de retry aveugle |
| **6** | Backups : B05, B03, B02, puis B04/B01 | un test négatif par extension |
| **7** *(optionnel)* | kind/Docker, PostgreSQL, FastAPI | seulement si justifié et documenté dans [[decisions]] |

---

## 15. Fixtures et plan de validation

**Fixtures indispensables :**

| Fixture | Contenu |
|---|---|
| `AUTH_VALID` | target=staging/rev18, allowed_rollback=rev17 |
| `AUTH_EXPIRED` | `expires_at` antérieur à l'heure UTC |
| `AUTH_WRONG` | scope=staging, target=production |
| `STALE_TARGET` | attendu rev18, live rev19 |
| `DUPLICATE` | deux appels avec `idempotency_key=ACT-008` |
| `CANARY_BAD` | 5xx > budget / p95 > SLO sur plusieurs fenêtres |
| `METRICS_MISSING` | `samples=0` → `INCONCLUSIVE` |
| `ROLLBACK_FAILED` | révision cible absente → `ESCALATE` |
| `AUDIT_DOWN` | outbox durable / `AUDIT_PENDING` |

**Assertions minimales :**

| Test | Assertions |
|---|---|
| Autorisation valide | **une seule** mutation sur la bonne cible ; état et preuve complets |
| Expirée / non conforme | **zéro mutation** ; `DENIED` ou `EXPIRED` explicite |
| Doublon / concurrent | un seul effet ; réponse stable ; aucun double redémarrage |
| Canary dégradé | promotion stoppée ; **pas de rollback sans permission de compensation** |
| Métriques absentes | aucun succès déclaré ; `INCONCLUSIVE` / `HUMAN_REVIEW` |
| Crash / timeout | `UNKNOWN` puis réconciliation ; pas de retry aveugle |
| Panne d'audit | trace conservée via outbox ; statut « en attente » explicite |

**KPI de test (objectifs, non mesurés) :** mutations non autorisées (objectif **zéro** sur fixtures), taux de doublons évités, succès de compensation, taux de verdicts `RECOVERED` corrects, durée d'exécution, validité des reçus. → suivi dans [[evals]].

---

## 16. Stack : MVP puis industrialisation

| Besoin | MVP local | Évolution si justifiée |
|---|---|---|
| Contrats / API | Python 3.11+, Pydantic v2, FastAPI | OpenAPI versionné, validation stricte |
| État / idempotence | SQLite + lock fiable mono-processus | PostgreSQL transactionnel + verrou distribué |
| Exécution | `MockAdapter` + playbooks déterministes | client Kubernetes Python / API GitHub |
| Observabilité | fixtures CSV/JSON + fake Prometheus | Prometheus / OpenTelemetry réels |
| Orchestration | adaptateur Python synchrone | LangGraph côté orchestrateur |
| Tests | Pytest + monkeypatch + fixtures | intégration kind/Docker, injection de pannes |
| Audit | JSONL / outbox locale | service BO05 append-only |
| Interface | CLI ou mini FastAPI Swagger | interface BO08 / tableau de bord |

---

## 17. Idées écartées (et pourquoi)

| Idée / pratique | Justification |
|---|---|
| LLM avec shell libre en production | trop de pouvoir, pas de garantie de portée, risque de commandes inventées |
| Exécution directe sur simple `DiagnosisReport` | un diagnostic probable n'est pas une autorisation (A4 + Policy/HITL obligatoires) |
| « Retry jusqu'au succès » sans bornes | répète des mutations, sature les API, étend la panne |
| Rollback vers « dernière image disponible » | « dernière » ≠ « saine » : exiger une révision stable épinglée |
| `RECOVERED` sur HTTP 200 | l'outil peut réussir alors que le SLO reste violé |
| Désactiver Policy si le service d'approbation tombe | échec de validation = `DENIED`/attente, jamais contournement |
| A5 choisit le plan ou recalcule le risque | duplication de A4, violation des frontières |
| A5 fabrique l'historique de conformité | BO05 gère stockage et gouvernance ; A5 émet les événements |

*Note méthodologique : une fonction transférée à un autre agent n'est pas automatiquement « Rejected » au sens Design Thinking.*

---

## 18. Points à trancher / incohérences relevées dans le dossier

À résoudre explicitement (puis consigner dans [[decisions]]) :

1. **Noms de champs divergents.** Le JSON utilise `approval_ref`, `approval_expires_at`, `expected_current_revision` ; les pseudocodes utilisent `authorization_ref`, `expires_at`, `expected_revision`. → proposition : retenir les noms du JSON de contrat.
2. **Vocabulaire de statuts hétérogène** selon les fiches (`DENIED`, `STALE`, `STALE_TARGET`, `FAILED`, `ESCALATE`/`ESCALATED`…). → proposition : catalogue à deux niveaux (§4.4).
3. **« Rollback automatique »** (schéma global d'AgentDeploy) vs **« rollback uniquement si préautorisé »** (dossier). → lecture retenue : *automatique = exécuté sans intervention humaine*, **mais seulement** si une autorisation préexistante couvre explicitement cette compensation.
4. **Ordre idempotence / porte d'autorisation** non fixé. → proposition §6 (lookup → gate → préflight → réservation).
5. **Un refus (`DENIED`/`EXPIRED`) est-il stocké sous la clé d'idempotence ?** Ouvert. Proposition : seules les opérations passées à `READY` réservent la clé ; un refus est journalisé mais ne « consomme » pas la clé.
6. **S06–S10 et Backups** sont des **propositions** à valider par l'équipe et l'enseignante (quota ≥10 Selected + ≥10 Backup rapporté oralement, non validé officiellement).
7. **Version Python / OS** : à confirmer (Windows, `D:\A5`).

---

## 19. Questions techniques probables (coaching)

| Question | Réponse à maîtriser |
|---|---|
| Pourquoi A5 n'utilise-t-il pas forcément un LLM ? | l'exécution est un acte à effet réel : déterministe, bornée, vérifiable ; A2/A4 peuvent proposer des analyses |
| Qu'est-ce qui empêche une action non autorisée ? | validation crypto/introspection Policy, portée exacte, expiration, version live, droits minimaux |
| Pourquoi une clé d'idempotence ? | éviter le double effet lors de retransmissions ; clé liée à un état durable ; réconciliation des statuts inconnus |
| HTTP 200 garantit-il la récupération ? | non : indicateurs techniques **et** métier dans les plages attendues, sur une fenêtre stable |
| Que fait A5 si le rollback échoue ? | `FAILED`/`PARTIAL`, conserve les preuves, stoppe les mutations suivantes, escalade ; jamais de boucle infinie |
| Canary vs blue-green ? | canary : pourcentages progressifs avec observation ; blue-green : deux environnements et bascule contrôlée |
| Qu'est-ce qu'un timeout incertain ? | l'appel a pu être exécuté malgré l'absence de réponse : inspecter l'état réel avant de relancer |
| Rapport avec BO05 ? | A5 émet un reçu technique ; BO05 centralise audit, accès, conservation, conformité |

> Objectif du coaching : montrer **comment chaque idée marche**, pas revendiquer une industrialisation ni des résultats non testés.

---

## 20. Checklist « prêt pour le prototype »

*Cochée le 2026-10-19 (D-042), preuves sur mocks.*

- [x] A5 ne fait ni diagnostic, ni scoring de risque, ni approbation — EV-031/032 ; le LLM ne peut que mettre en pause (EV-038)
- [x] Aucune recommandation n'est exécutée sans `ApprovedAction` authentifiée et bornée — EV-002..006, 032 (Policy simulée)
- [x] Idempotence, timeouts incertains, version cible et rollback décrits **et testés** — EV-007..013, 020, 021 (sur mocks)
- [x] Outputs avec preuves, états et horodatages exploitables pour l'audit — EV-028..030 (reçu minimal)
- [x] Deux démos locales reproductibles (D1, D2) avec tests Pytest — D1 9/9, D2 6/6 (+ D3)
- [x] Seulement des jeux de test fictifs et des infrastructures sandbox — mocks seulement ; aucun cluster
- [x] Résultats simulés/non exécutés **jamais** présentés comme mesures réelles — statuts SIMULÉ / ÉVALUÉ de [[evals]]
- [x] Statuts « propositions » (S06–S10, Backups) annoncés comme tels — acceptés par l'utilisateur le 2026-10-19 (D-042) ; validation équipe/enseignante non consignée

**Conclusion :** A5 transforme une autorisation limitée en intervention observable et contrôlée. Un bon prototype doit prouver autant son **refus des actions invalides** que sa capacité à **exécuter et vérifier** une remédiation sûre.
