"""Contrats de données d'A5 (architecture §4, §5 ; décisions D-016, D-017, D-024, D-025).

Principe : **le schéma valide la forme, jamais la décision.** Une autorisation
expirée, hors scope ou une cible périmée est un payload *valide* ; c'est la
porte d'autorisation (S01) qui la refuse, sans aucune mutation.

Durcissement (D-025) : types stricts (aucune coercition silencieuse), entrées
bornées, identifiants qui ne peuvent pas devenir des options ou des chemins,
clés JSON dupliquées refusées, valeurs d'entrée absentes des messages d'erreur.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from enum import StrEnum
from itertools import pairwise
from types import MappingProxyType
from typing import Annotated, Any, Literal, Self

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    TypeAdapter,
    model_validator,
)

# ---------------------------------------------------------------------------
# Énumérations (D-016 : statuts à deux niveaux + codes de motif)
# ---------------------------------------------------------------------------


class OperationStatus(StrEnum):
    """Statut de cycle de vie d'une opération (machine à états §5)."""

    RECEIVED = "RECEIVED"
    VALIDATING = "VALIDATING"
    READY = "READY"
    RUNNING = "RUNNING"
    VERIFYING = "VERIFYING"
    RECOVERED = "RECOVERED"
    FAILED = "FAILED"
    COMPENSATING = "COMPENSATING"
    ESCALATED = "ESCALATED"
    DENIED = "DENIED"
    EXPIRED = "EXPIRED"
    STALE_TARGET = "STALE_TARGET"
    CANCELLED = "CANCELLED"
    UNKNOWN = "UNKNOWN"
    RECONCILING = "RECONCILING"
    HUMAN_REVIEW = "HUMAN_REVIEW"


class RecoveryVerdict(StrEnum):
    """Verdict de rétablissement (S05)."""

    RECOVERED = "RECOVERED"
    PARTIAL = "PARTIAL"
    WATCH = "WATCH"
    INCONCLUSIVE = "INCONCLUSIVE"
    FAILED = "FAILED"


class ReasonCode(StrEnum):
    """Motif d'un refus ou d'un résultat spécialisé (n'est pas un état).

    L'acheminement de l'audit n'est pas un motif : voir ``AuditStatus``.
    """

    DENIED = "DENIED"
    EXPIRED = "EXPIRED"
    STALE_TARGET = "STALE_TARGET"
    BUSY = "BUSY"
    KEY_CONFLICT = "KEY_CONFLICT"
    NO_TARGET = "NO_TARGET"
    PAUSED = "PAUSED"
    RETRY_EXHAUSTED = "RETRY_EXHAUSTED"
    RECONCILE_FIRST = "RECONCILE_FIRST"
    PARTIAL = "PARTIAL"
    COMPENSATED = "COMPENSATED"
    CIRCUIT_OPEN = "CIRCUIT_OPEN"
    STOP_PENDING = "STOP_PENDING"
    INVALID = "INVALID"
    PREVIEW = "PREVIEW"
    ALREADY_RUNNING = "ALREADY_RUNNING"


class AuditStatus(StrEnum):
    """État d'acheminement du reçu vers BO05 (S10), indépendant du motif."""

    DELIVERED = "DELIVERED"
    PENDING = "PENDING"
    INCOMPLETE = "INCOMPLETE"


class PreflightStatus(StrEnum):
    """Issue du préflight S06."""

    READY = "READY"
    STALE = "STALE"
    BUSY = "BUSY"
    DENIED = "DENIED"


class ActionType(StrEnum):
    """Types d'action acceptés. Les types Backup (B01/B09/B10) viendront en Phase 6."""

    ROLLBACK_DEPLOYMENT = "ROLLBACK_DEPLOYMENT"
    DEPLOY_IMAGE = "DEPLOY_IMAGE"
    CANARY_ROLLOUT = "CANARY_ROLLOUT"
    RESTORE_CONFIG = "RESTORE_CONFIG"
    RERUN_CI_JOB = "RERUN_CI_JOB"


# ---------------------------------------------------------------------------
# Types de base
# ---------------------------------------------------------------------------


_ISO_DATETIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d{1,9})?(Z|[+-]\d{2}:\d{2})")


def _require_iso(value: Any) -> Any:
    """N'accepte qu'un ``datetime`` ou une chaîne ISO 8601 complète avec fuseau.

    Refuse l'epoch sous toutes ses formes (nombre ou chaîne de chiffres) et les dates seules.
    """
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and _ISO_DATETIME.fullmatch(value):
        return value
    raise ValueError("horodatage refusé : ISO 8601 complet avec fuseau attendu")


def _to_utc(value: datetime) -> datetime:
    """Normalise un datetime aware en UTC (hash et comparaisons stables)."""
    try:
        return value.astimezone(UTC)
    except OverflowError as exc:
        raise ValueError("datetime hors plage représentable en UTC") from exc


def _normalize_zero(value: float) -> float:
    """Ramène -0.0 à 0.0 (sinon deux JSON canoniques pour la même valeur)."""
    return value + 0.0


UtcDatetime = Annotated[AwareDatetime, BeforeValidator(_require_iso), AfterValidator(_to_utc)]
"""Datetime ISO 8601 obligatoirement aware (naïf/epoch refusés), normalisé en UTC."""

IdStr = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")]
"""Identifiant ASCII ; commence par un alphanumérique (ni option ``--x``, ni ``.``/``..``)."""

DnsLabel = Annotated[str, Field(pattern=r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$")]
"""Nom de ressource DNS-1123 (env, namespace, deployment)."""

ActionIdStr = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$")]
"""Identifiant d'action (≤ 100) : les identifiants dérivés ``RR-``/``RB-<id>-<jeton>`` restent des ``IdStr``."""

PlaybookId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
"""Identifiant de playbook (l'appartenance à l'allowlist est vérifiée en Phase 2)."""

Sha256Ref = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
"""Empreinte ``sha256:<64 hex minuscules>`` (digest d'image ou hash de payload)."""

Rate = Annotated[float, Field(ge=0.0, le=1.0, allow_inf_nan=False), AfterValidator(_normalize_zero)]
"""Taux dans [0, 1], fini, sans zéro négatif."""

ParamKey = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
ParamStr = Annotated[StrictStr, Field(pattern=r"^[\x20-\x7E]{0,256}$")]
ParamInt = Annotated[StrictInt, Field(ge=-1_000_000_000, le=1_000_000_000)]
ParamValue = StrictBool | ParamInt | ParamStr
Params = Annotated[dict[ParamKey, ParamValue], Field(max_length=32)]
"""Paramètres de playbook : ≤ 32 scalaires bornés (ASCII imprimable, entiers ±1e9)."""


class ContractModel(BaseModel):
    """Base de tous les contrats : immuables, champs inconnus refusés, entrée masquée dans les erreurs."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)


def _unique(values: tuple[str, ...], field: str) -> None:
    if len(set(values)) != len(values):
        raise ValueError(f"{field} contient des doublons")


# ---------------------------------------------------------------------------
# JSON strict : clés dupliquées refusées
# ---------------------------------------------------------------------------


class DuplicateKeyError(ValueError):
    """Objet JSON contenant deux fois la même clé (interprétation ambiguë)."""


def _no_duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = [k for k, _ in pairs]
    if len(set(keys)) != len(keys):
        raise DuplicateKeyError("clé JSON dupliquée refusée")
    return dict(pairs)


MAX_JSON_SIZE = 1_000_000
"""Taille maximale d'un document JSON accepté (caractères ou octets)."""


def loads_strict_json(data: str | bytes) -> Any:
    """``json.loads`` défensif ; lève toujours un ``ValueError`` (fail closed).

    Refuse les documents trop gros, trop imbriqués (``RecursionError``) et les
    clés dupliquées (``DuplicateKeyError``).
    """
    if len(data) > MAX_JSON_SIZE:
        raise ValueError("document JSON refusé : taille maximale dépassée")
    try:
        return json.loads(data, object_pairs_hook=_no_duplicate_pairs)
    except RecursionError as exc:
        raise ValueError("document JSON refusé : imbrication trop profonde") from exc


# ---------------------------------------------------------------------------
# Sous-modèles
# ---------------------------------------------------------------------------


class Target(ContractModel):
    """Ressource visée par l'action."""

    env: DnsLabel
    namespace: DnsLabel
    deployment: DnsLabel
    revision: IdStr


class Scope(ContractModel):
    """Périmètre autorisé par Policy et rayon d'impact maximal."""

    envs: tuple[DnsLabel, ...] = Field(min_length=1, max_length=10)
    namespaces: tuple[DnsLabel, ...] = Field(min_length=1, max_length=10)
    max_targets: StrictInt = Field(ge=1, le=10)

    @model_validator(mode="after")
    def _check_unique(self) -> Self:
        _unique(self.envs, "scope.envs")
        _unique(self.namespaces, "scope.namespaces")
        return self


class SloTargets(ContractModel):
    """Critères de rétablissement (S05)."""

    max_error_rate: Rate
    max_p95_ms: StrictInt = Field(gt=0)


class CanaryStep(ContractModel):
    """Palier canary pré-approuvé."""

    percent: StrictInt = Field(ge=1, le=100)
    monitor_sec: StrictInt = Field(gt=0, le=900)


class CanaryPlan(ContractModel):
    """Plan canary : 1 à 10 paliers strictement croissants, terminés à 100 %."""

    steps: tuple[CanaryStep, ...] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def _check_steps(self) -> Self:
        percents = [s.percent for s in self.steps]
        if any(b <= a for a, b in pairwise(percents)):
            raise ValueError("les paliers canary doivent être strictement croissants")
        if percents[-1] != 100:
            raise ValueError("le dernier palier canary doit être 100 %")
        return self


class CompensationStep(ContractModel):
    """Compensation préautorisée : playbook de l'allowlist + paramètres (D-009)."""

    playbook_id: PlaybookId
    params: Params = Field(default_factory=dict)


class MetricsSample(ContractModel):
    """Fenêtre de métriques (type de retour du port ``MetricsSource``)."""

    samples: StrictInt = Field(ge=0)
    requests: StrictInt = Field(ge=0)
    error_rate: Rate
    p95_ms: float = Field(ge=0.0, allow_inf_nan=False)


# ---------------------------------------------------------------------------
# ApprovedAction : union discriminée par action_type (D-017 : noms du JSON)
# ---------------------------------------------------------------------------


class _ApprovedActionBase(ContractModel):
    """Champs communs à toute action approuvée par Policy/HITL."""

    schema_version: Literal["1.0"]
    incident_id: IdStr
    action_id: ActionIdStr
    target: Target
    approval_ref: IdStr
    approval_expires_at: UtcDatetime
    expected_current_revision: IdStr
    idempotency_key: IdStr
    max_duration_s: StrictInt = Field(ge=1, le=900)
    playbook_id: PlaybookId
    scope: Scope
    params: Params = Field(default_factory=dict)
    expected_uid: IdStr | None = None
    expected_resource_version: IdStr | None = None
    compensation_pre_authorized: StrictBool = False
    compensation_steps: tuple[CompensationStep, ...] = Field(default=(), max_length=10)
    slo_targets: SloTargets | None = None

    @model_validator(mode="after")
    def _check_compensation(self) -> Self:
        if self.compensation_steps and not self.compensation_pre_authorized:
            raise ValueError("compensation_steps exige compensation_pre_authorized=True (D-009)")
        return self


class RollbackDeploymentAction(_ApprovedActionBase):
    """Rollback vers une révision épinglée (S04, D-008)."""

    action_type: Literal["ROLLBACK_DEPLOYMENT"]
    rollback_revision: IdStr
    rollback_digest: Sha256Ref
    """Digest épinglé par l'approbation, **obligatoire** (D-008, D-029 option a) : le contenu servi est toujours contrôlé."""

    @model_validator(mode="after")
    def _check_revisions(self) -> Self:
        if self.rollback_revision != self.target.revision:
            raise ValueError("rollback_revision doit être égale à target.revision")
        if self.rollback_revision == self.expected_current_revision:
            raise ValueError("rollback_revision doit différer de expected_current_revision")
        return self


class DeployImageAction(_ApprovedActionBase):
    """Déploiement d'une image épinglée par digest (S08)."""

    action_type: Literal["DEPLOY_IMAGE"]
    image_digest: Sha256Ref
    expected_uid: IdStr

    @model_validator(mode="after")
    def _check_target_revision(self) -> Self:
        if self.target.revision == self.expected_current_revision:
            raise ValueError("un déploiement vise une nouvelle révision, pas celle déjà en service")
        if self.expected_resource_version is None:
            raise ValueError("un déploiement exige expected_resource_version (précondition d'écriture)")
        return self


class CanaryRolloutAction(_ApprovedActionBase):
    """Déploiement canary progressif pré-approuvé (S03)."""

    action_type: Literal["CANARY_ROLLOUT"]
    image_digest: Sha256Ref
    canary_plan: CanaryPlan

    @model_validator(mode="after")
    def _check_target_revision(self) -> Self:
        if self.target.revision == self.expected_current_revision:
            raise ValueError("un canary vise une nouvelle révision, pas celle déjà en service")
        return self

    @model_validator(mode="after")
    def _check_budget(self) -> Self:
        if sum(s.monitor_sec for s in self.canary_plan.steps) > self.max_duration_s:
            raise ValueError("la durée d'observation du canary dépasse max_duration_s")
        return self


class RestoreConfigAction(_ApprovedActionBase):
    """Restauration de configuration (S09, saga en 2 étapes : config puis redémarrage, D-036)."""

    action_type: Literal["RESTORE_CONFIG"]
    config_digest: Sha256Ref
    """Configuration à appliquer, épinglée par l'approbation."""
    expected_config_digest: Sha256Ref
    """Configuration live attendue avant l'étape 1 (précondition ; restaurée par ``config_revert``)."""
    snapshot_ref: IdStr | None = None
    """B04 : snapshot source ; son SHA-256 doit égaler ``config_digest`` avant toute écriture (contenu jamais exposé)."""

    @model_validator(mode="after")
    def _check_config(self) -> Self:
        if self.config_digest == self.expected_config_digest:
            raise ValueError("la configuration à appliquer doit différer de la configuration attendue")
        if self.expected_resource_version is None:
            raise ValueError("une restauration de configuration exige expected_resource_version")
        if self.target.revision != self.expected_current_revision:
            raise ValueError("une restauration de configuration ne change pas la révision servie")
        return self


RepoStr = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")]
"""Dépôt ``propriétaire/nom`` (ASCII, sans espace ni séparateur de commande)."""
GitSha = Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]
"""SHA de commit Git complet (40 hexadécimaux minuscules)."""


class RerunCiJobAction(_ApprovedActionBase):
    """B01 : relance d'un job CI identifié (dépôt, workflow, ref, run, SHA approuvé) ; jamais un déploiement prod."""

    action_type: Literal["RERUN_CI_JOB"]
    repo: RepoStr
    workflow: IdStr
    ref: IdStr
    run_id: StrictInt = Field(ge=1)
    approved_sha: GitSha
    is_prod_deploy: StrictBool = False


class CiRunStatus(StrEnum):
    """État d'un run CI."""

    QUEUED = "QUEUED"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"


class CiRun(ContractModel):
    """Run CI tel que lu par le port CI (B01)."""

    run_id: StrictInt = Field(ge=1)
    workflow: IdStr
    ref: IdStr
    sha: GitSha
    status: CiRunStatus
    conclusion: Literal["success", "failure", "cancelled"] | None = None
    attempt: StrictInt = Field(ge=1)
    deploys_to_prod: StrictBool = False
    """Lu à la source (service CI), pas déclaré par l'approbation : un run qui déploie en prod n'est jamais relancé."""


ApprovedAction = Annotated[
    RollbackDeploymentAction | DeployImageAction | CanaryRolloutAction | RestoreConfigAction | RerunCiJobAction,
    Field(discriminator="action_type"),
]

_APPROVED_ACTION_ADAPTER: TypeAdapter[ApprovedAction] = TypeAdapter(
    ApprovedAction, config=ConfigDict(hide_input_in_errors=True)
)


def parse_approved_action(data: Mapping[str, Any] | str | bytes) -> ApprovedAction:
    """Valide un ``ApprovedAction`` (dict, ou JSON en str/bytes).

    Lève ``ValueError`` : ``ValidationError`` (forme) ou ``DuplicateKeyError`` (JSON ambigu).
    """
    if isinstance(data, (str, bytes)):
        data = loads_strict_json(data)
    return _APPROVED_ACTION_ADAPTER.validate_python(data)


def payload_hash(action: _ApprovedActionBase) -> str:
    """Empreinte canonique ``sha256:<hex>`` d'une action **revalidée**.

    L'objet est revalidé (un ``model_construct`` non conforme lève ``ValidationError``) ;
    les valeurs par défaut sont exclues pour qu'un champ optionnel ajouté plus tard
    ne change pas le hash d'un payload existant (pas de faux ``KEY_CONFLICT``).
    """
    raw = action.model_dump(mode="json", warnings=False)
    validated = _APPROVED_ACTION_ADAPTER.validate_python(raw)
    canonical = json.dumps(
        validated.model_dump(mode="json", exclude_defaults=True),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    )
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Sorties et objets internes
# ---------------------------------------------------------------------------

_REFUSAL_STATUSES = frozenset(
    {OperationStatus.DENIED, OperationStatus.EXPIRED, OperationStatus.STALE_TARGET}
)


class ActionResult(ContractModel):
    """Réponse d'A5 vers l'orchestrateur (§4.2, D-024/D-025).

    ``verdict`` remplace ``health_status`` ; l'acheminement de l'audit est porté
    par ``audit_status`` et non par ``reason_code``.
    """

    schema_version: Literal["1.0"]
    incident_id: IdStr
    action_id: IdStr
    idempotency_key: IdStr
    correlation_id: IdStr | None = None
    source_agent: Literal["A5"] = "A5"
    status: OperationStatus
    reason_code: ReasonCode | None = None
    verdict: RecoveryVerdict | None = None
    before_revision: IdStr | None = None
    after_revision: IdStr | None = None
    evidence_ids: tuple[IdStr, ...] = Field(default=(), max_length=64)
    audit_status: AuditStatus
    audit_ref: IdStr | None = None
    timestamp: UtcDatetime

    @model_validator(mode="after")
    def _check_consistency(self) -> Self:
        recovered_status = self.status is OperationStatus.RECOVERED
        recovered_verdict = self.verdict is RecoveryVerdict.RECOVERED
        if recovered_status != recovered_verdict:
            raise ValueError("status RECOVERED ⇔ verdict RECOVERED (D-007)")
        if self.status in _REFUSAL_STATUSES:
            if self.reason_code is None:
                raise ValueError("un refus exige un reason_code explicite")
            if self.verdict is not None:
                raise ValueError("un refus n'a pas de verdict de rétablissement")
        if (self.audit_status is AuditStatus.DELIVERED) != (self.audit_ref is not None):
            raise ValueError("audit_ref présent si et seulement si audit_status DELIVERED")
        return self


class ExecutionPermit(ContractModel):
    """Permis émis par la porte S01, valable pour cette action seulement.

    ``approval_expires_at`` permet de revérifier l'expiration juste avant RUNNING (I3, B08).
    """

    action_id: IdStr
    incident_id: IdStr
    idempotency_key: IdStr
    target: Target
    approval_ref: IdStr
    approval_expires_at: UtcDatetime
    payload_hash: Sha256Ref
    checks_passed: tuple[IdStr, ...] = Field(min_length=1, max_length=32)
    issued_at: UtcDatetime


class PreflightResult(ContractModel):
    """Résultat du préflight S06 ; READY ⇔ fencing token présent (≥ 1)."""

    status: PreflightStatus
    target: Target
    checks: tuple[IdStr, ...] = Field(default=(), max_length=32)
    fencing_token: StrictInt | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _check_token(self) -> Self:
        if (self.status is PreflightStatus.READY) != (self.fencing_token is not None):
            raise ValueError("fencing_token obligatoire si et seulement si status READY")
        return self


class TargetState(ContractModel):
    """État live d'une cible, tel que lu par l'adaptateur d'infrastructure.

    Champs de rollout (Phase 3, optionnels) : digest d'image servi, replicas prêts /
    désirés et digest connu de chaque révision (contrôle du digest épinglé, D-028).
    """

    env: DnsLabel
    namespace: DnsLabel
    deployment: DnsLabel
    revision: IdStr
    uid: IdStr
    resource_version: IdStr
    available_revisions: tuple[IdStr, ...] = Field(default=(), max_length=256)
    image_digest: Sha256Ref | None = None
    ready_replicas: StrictInt | None = Field(default=None, ge=0)
    desired_replicas: StrictInt | None = Field(default=None, ge=1)
    revision_digests: dict[IdStr, Sha256Ref] = Field(default_factory=dict, max_length=256)
    canary_percent: StrictInt | None = Field(default=None, ge=1, le=99)
    canary_digest: Sha256Ref | None = None
    canary_revision: IdStr | None = None
    """Canary en cours (Phase 4) : part de trafic, digest et révision servis en parallèle du stable."""
    config_digest: Sha256Ref | None = None
    """Digest de la configuration appliquée (Phase 5d, S09)."""
    restart_generation: StrictInt | None = Field(default=None, ge=0)
    """Génération de redémarrage, incrémentée à chaque ``restart_rollout`` (Phase 5d, S09)."""

    @model_validator(mode="after")
    def _check_replicas(self) -> Self:
        if (self.ready_replicas is None) != (self.desired_replicas is None):
            raise ValueError("ready_replicas et desired_replicas sont connus ensemble ou pas du tout")
        canary = (self.canary_percent, self.canary_digest, self.canary_revision)
        if any(v is None for v in canary) and any(v is not None for v in canary):
            raise ValueError("canary_percent, canary_digest et canary_revision vont ensemble")
        return self


class ActionReceipt(ContractModel):
    """Reçu d'exécution minimal (S10) ; enrichi en Phase 2.

    Un reçu impossible à construire (ex. autorisation absente) donne
    ``AuditStatus.INCOMPLETE`` côté exécuteur (EV-030).
    """

    actor: Literal["A5"] = "A5"
    action_id: IdStr
    incident_id: IdStr
    target: Target
    approval_ref: IdStr
    payload_hash: Sha256Ref
    params_redacted: Params = Field(default_factory=dict)
    evidence_ids: tuple[IdStr, ...] = Field(default=(), max_length=64)
    before_revision: IdStr | None = None
    after_revision: IdStr | None = None
    status: OperationStatus
    reason_code: ReasonCode | None = None
    timestamp: UtcDatetime

    @model_validator(mode="after")
    def _check_refusal(self) -> Self:
        if self.status in _REFUSAL_STATUSES and self.reason_code is None:
            raise ValueError("un refus exige un reason_code explicite")
        return self


# ---------------------------------------------------------------------------
# S04 / S05 : reçu de rollback et rapport de rétablissement (Phase 3, D-028)
# ---------------------------------------------------------------------------


class RollbackReceipt(ContractModel):
    """Reçu S04 : ce que le rollback a réellement produit (avant/après, digest, replicas)."""

    receipt_id: IdStr
    action_id: IdStr
    target: Target
    before_revision: IdStr | None = None
    after_revision: IdStr | None = None
    before_digest: Sha256Ref | None = None
    after_digest: Sha256Ref | None = None
    expected_digest: Sha256Ref | None = None
    ready_replicas: StrictInt | None = Field(default=None, ge=0)
    desired_replicas: StrictInt | None = Field(default=None, ge=1)
    resource_version_after: IdStr | None = None
    fencing_token: StrictInt = Field(ge=1)


class DeploymentReceipt(ContractModel):
    """Reçu S08 : déploiement d'une image épinglée par digest (avant/après, UID, replicas, tentatives)."""

    receipt_id: IdStr
    action_id: IdStr
    target: Target
    before_revision: IdStr | None = None
    after_revision: IdStr | None = None
    before_digest: Sha256Ref | None = None
    after_digest: Sha256Ref | None = None
    expected_digest: Sha256Ref
    uid: IdStr
    ready_replicas: StrictInt | None = Field(default=None, ge=0)
    desired_replicas: StrictInt | None = Field(default=None, ge=1)
    resource_version_after: IdStr | None = None
    fencing_token: StrictInt = Field(ge=1)
    attempts: StrictInt = Field(default=1, ge=1)
    duration_s: float = Field(default=0.0, ge=0.0, allow_inf_nan=False)


class HealthDeviation(StrEnum):
    """Écart constaté par S05."""

    NO_SLO = "NO_SLO"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    READINESS_UNKNOWN = "READINESS_UNKNOWN"
    NOT_READY = "NOT_READY"
    REVISION_MISMATCH = "REVISION_MISMATCH"
    DIGEST_MISMATCH = "DIGEST_MISMATCH"
    LOW_SAMPLES = "LOW_SAMPLES"
    ERROR_RATE = "ERROR_RATE"
    P95 = "P95"
    INTERMITTENT = "INTERMITTENT"
    METRICS_ERROR = "METRICS_ERROR"
    DEADLINE = "DEADLINE"
    LOCK_LOST = "LOCK_LOST"


class WindowCheck(ContractModel):
    """Jugement d'une fenêtre d'observation."""

    index: StrictInt = Field(ge=1)
    sample: MetricsSample
    healthy: StrictBool
    deviations: tuple[HealthDeviation, ...] = ()


class RecoveryReport(ContractModel):
    """Rapport S05 : critères, état observé, fenêtres, écarts, verdict, preuves."""

    report_id: IdStr
    action_id: IdStr
    target: Target
    verdict: RecoveryVerdict
    criteria: SloTargets | None = None
    observed_revision: IdStr | None = None
    expected_digest: Sha256Ref | None = None
    observed_digest: Sha256Ref | None = None
    ready_replicas: StrictInt | None = Field(default=None, ge=0)
    desired_replicas: StrictInt | None = Field(default=None, ge=1)
    stabilization_s: StrictInt = Field(default=0, ge=0)
    windows: tuple[WindowCheck, ...] = Field(max_length=10)
    deviations: tuple[HealthDeviation, ...] = ()
    evidence_ids: tuple[IdStr, ...] = Field(default=(), max_length=64)
    observed_at: UtcDatetime

    @model_validator(mode="after")
    def _check_recovered(self) -> Self:
        if self.verdict is RecoveryVerdict.RECOVERED and (
            self.deviations or not self.windows or not all(w.healthy for w in self.windows)
        ):
            raise ValueError("RECOVERED exige des fenêtres toutes saines et aucun écart (D-007)")
        return self


# ---------------------------------------------------------------------------
# S03 : canary progressif (Phase 4, D-031)
# ---------------------------------------------------------------------------


class CanaryDecision(StrEnum):
    """Issue d'un canary : promu, interrompu (garde-fou) ou en pause (doute)."""

    PROMOTED = "PROMOTED"
    ABORTED = "ABORTED"
    PAUSED = "PAUSED"


class CanaryStepResult(ContractModel):
    """Jugement d'un palier (une fenêtre d'observation, ou aucune si le palier a été bloqué)."""

    percent: StrictInt = Field(ge=1, le=100)
    monitor_sec: StrictInt = Field(ge=1)
    sample: MetricsSample | None
    healthy: StrictBool
    deviations: tuple[HealthDeviation, ...] = ()


class CanaryOutcome(ContractModel):
    """Déroulé d'un canary : paliers jugés, paliers appliqués, dernier pourcentage, décision."""

    decision: CanaryDecision
    steps: tuple[CanaryStepResult, ...] = Field(max_length=10)
    applied_steps: StrictInt = Field(ge=0)
    last_percent: StrictInt = Field(ge=0, le=100)
    evidence_ids: tuple[IdStr, ...] = Field(default=(), max_length=64)

    @model_validator(mode="after")
    def _check_promoted(self) -> Self:
        if self.decision is CanaryDecision.PROMOTED and (
            self.last_percent != 100 or not self.steps or not all(s.healthy for s in self.steps)
        ):
            raise ValueError("PROMOTED exige des paliers tous sains jusqu'à 100 %")
        return self


# ---------------------------------------------------------------------------
# Saga S09 (Phase 5d, D-036) : journal des étapes
# ---------------------------------------------------------------------------
class SagaStepStatus(StrEnum):
    """Statut d'une étape de saga journalisée (table ``steps``)."""

    STARTED = "STARTED"
    DONE = "DONE"
    FAILED = "FAILED"
    UNCERTAIN = "UNCERTAIN"
    COMPENSATED = "COMPENSATED"
    COMPENSATION_FAILED = "COMPENSATION_FAILED"


SAGA_STEP_TRANSITIONS: Mapping[SagaStepStatus, frozenset[SagaStepStatus]] = MappingProxyType(
    {
        SagaStepStatus.STARTED: frozenset({SagaStepStatus.DONE, SagaStepStatus.FAILED, SagaStepStatus.UNCERTAIN}),
        # UNCERTAIN → STARTED : reprise de l'étape (step_start) ; → DONE : effet constaté par la réconciliation.
        SagaStepStatus.UNCERTAIN: frozenset({SagaStepStatus.STARTED, SagaStepStatus.DONE, SagaStepStatus.FAILED}),
        SagaStepStatus.DONE: frozenset({SagaStepStatus.COMPENSATED, SagaStepStatus.COMPENSATION_FAILED}),
        SagaStepStatus.FAILED: frozenset(),
        SagaStepStatus.COMPENSATED: frozenset(),
        SagaStepStatus.COMPENSATION_FAILED: frozenset(),
    }
)


class SagaStepRecord(ContractModel):
    """Checkpoint d'une étape : RV avant/après et génération de redémarrage avant l'étape."""

    step_no: StrictInt = Field(ge=1, le=2)
    name: IdStr
    status: SagaStepStatus
    rv_before: IdStr
    rv_after: IdStr | None = None
    generation_before: StrictInt | None = Field(default=None, ge=0)


class SagaOutcome(ContractModel):
    """Déroulé d'une saga : étapes journalisées, étape en échec et sa cause."""

    steps: tuple[SagaStepRecord, ...] = Field(max_length=2)
    failed_step: StrictInt | None = Field(default=None, ge=1, le=2)
    failure_cause: IdStr | None = None


# ---------------------------------------------------------------------------
# B05 Emergency Stop et B03 coupe-circuit (Phase 6, D-037)
# ---------------------------------------------------------------------------
class StopRequest(ContractModel):
    """Demande d'arrêt coopératif : ``stop_ref`` est un droit d'**arrêt**, distinct de ``approval_ref``."""

    action_id: ActionIdStr
    idempotency_key: IdStr
    stop_ref: IdStr
    requested_by: IdStr


class StopStatus(StrEnum):
    """Réponse à une demande d'arrêt (jamais « annulé » pour une mutation terminée)."""

    STOP_REQUESTED = "STOP_REQUESTED"
    STOP_PENDING = "STOP_PENDING"
    ALREADY_FINISHED = "ALREADY_FINISHED"
    NOT_FOUND = "NOT_FOUND"
    DENIED = "DENIED"


class CancelReceipt(ContractModel):
    """Reçu d'une demande d'arrêt ; ``evidence_ids`` = preuves du résultat stocké pour ALREADY_FINISHED."""

    status: StopStatus
    operation_id: IdStr | None
    action_id: ActionIdStr
    detail: IdStr | None = None
    evidence_ids: tuple[IdStr, ...] = Field(default=(), max_length=64)


DiffValue = Annotated[str, Field(max_length=200)]


class DiffEntry(ContractModel):
    """Une ligne de diff d'aperçu (B02) : champ, valeur live, valeur prévue (chaînes ; jamais un secret)."""

    field: IdStr
    before: DiffValue | None = None
    after: DiffValue | None = None


class DryRunResult(ContractModel):
    """Réponse d'un dry-run côté serveur (B02) : cibles touchées et diff."""

    changed_targets: tuple[str, ...] = Field(default=(), max_length=16)
    diff: tuple[DiffEntry, ...] = Field(default=(), max_length=32)


class PreviewResult(ContractModel):
    """Aperçu (B02) : ce que l'action changerait, sans rien changer ni rien écrire."""

    action_id: ActionIdStr
    reason_code: ReasonCode
    detail: IdStr | None = None
    would_change: tuple[str, ...] = Field(default=(), max_length=16)
    diff: tuple[DiffEntry, ...] = Field(default=(), max_length=32)


class CircuitStatus(StrEnum):
    """État d'un coupe-circuit de famille d'actions."""

    CLOSED = "CLOSED"
    OPEN = "OPEN"
    HALF_OPEN = "HALF_OPEN"


FamilyKey = Annotated[str, Field(pattern=r"^[A-Z_]{1,40}:[a-z0-9-]{1,63}/[a-z0-9-]{1,63}/[a-z0-9-]{1,63}$")]
"""Famille d'actions : ``ACTION_TYPE:env/namespace/deployment``."""


class CircuitState(ContractModel):
    """Diagnostic d'un coupe-circuit : état, échecs dans la fenêtre, ouverture et prochain essai."""

    family_key: FamilyKey
    state: CircuitStatus
    failures: StrictInt = Field(ge=0)
    opened_at: UtcDatetime | None = None
    next_check_at: UtcDatetime | None = None


# ---------------------------------------------------------------------------
# Machine à états (§5 + corrections D-024 point 7 et D-025)
# ---------------------------------------------------------------------------

_S = OperationStatus

TERMINAL_STATES: frozenset[OperationStatus] = frozenset(
    {_S.RECOVERED, _S.DENIED, _S.EXPIRED, _S.STALE_TARGET, _S.CANCELLED, _S.ESCALATED, _S.HUMAN_REVIEW}
)

ALLOWED_TRANSITIONS: Mapping[OperationStatus, frozenset[OperationStatus]] = MappingProxyType(
    {
        _S.RECEIVED: frozenset({_S.VALIDATING, _S.CANCELLED}),
        # VALIDATING couvre §6 étapes 3-5 (porte, préflight + verrou, réservation de clé) :
        # BUSY et KEY_CONFLICT sortent en DENIED avec leur reason_code (D-025).
        _S.VALIDATING: frozenset({_S.READY, _S.DENIED, _S.EXPIRED, _S.STALE_TARGET}),
        # READY : dernière revérification juste avant la mutation (I3, B08) → peut encore refuser.
        _S.READY: frozenset({_S.RUNNING, _S.EXPIRED, _S.DENIED, _S.STALE_TARGET, _S.CANCELLED}),
        _S.RUNNING: frozenset({_S.VERIFYING, _S.FAILED, _S.UNKNOWN, _S.CANCELLED}),
        _S.UNKNOWN: frozenset({_S.RECONCILING}),
        # RECONCILING → VERIFYING : effet constaté appliqué, on vérifie sans re-muter (D-025).
        _S.RECONCILING: frozenset({_S.RUNNING, _S.VERIFYING, _S.HUMAN_REVIEW}),
        _S.VERIFYING: frozenset({_S.RECOVERED, _S.FAILED, _S.HUMAN_REVIEW}),
        _S.FAILED: frozenset({_S.COMPENSATING, _S.ESCALATED}),
        # La vérification post-compensation reste dans COMPENSATING (D-025).
        _S.COMPENSATING: frozenset({_S.ESCALATED, _S.HUMAN_REVIEW}),
        **{s: frozenset() for s in TERMINAL_STATES},
    }
)


def is_allowed_transition(src: OperationStatus, dst: OperationStatus) -> bool:
    """Vrai si la transition ``src → dst`` figure dans la machine à états."""
    return dst in ALLOWED_TRANSITIONS[src]
