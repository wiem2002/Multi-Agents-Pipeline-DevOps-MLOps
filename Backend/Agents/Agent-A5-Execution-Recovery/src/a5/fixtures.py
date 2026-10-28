"""Chargement des fixtures de démonstration (``data/fixtures/<NOM>.json``).

Seuls les 9 noms connus sont acceptés : aucun chemin construit à partir d'une
entrée arbitraire. Toutes les données sont fictives ; ``now`` est relatif à
l'horloge de test fixe ``FIXTURE_NOW`` (D-013).
Le dossier par défaut suppose une installation éditable (``pip install -e``).
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import Field, StrictBool, StrictInt

from a5.schemas import (
    ApprovedAction,
    AuditStatus,
    ContractModel,
    IdStr,
    MetricsSample,
    OperationStatus,
    ReasonCode,
    RecoveryVerdict,
    TargetState,
    UtcDatetime,
    loads_strict_json,
)

__all__ = [
    "FIXTURE_NAMES",
    "FIXTURE_NOW",
    "Fixture",
    "FixtureExpected",
    "MetricsSample",
    "UnknownFixtureError",
    "load_fixture",
]

FIXTURE_NAMES: frozenset[str] = frozenset(
    {
        "AUTH_VALID",
        "AUTH_EXPIRED",
        "AUTH_WRONG",
        "STALE_TARGET",
        "DUPLICATE",
        "CANARY_BAD",
        "METRICS_MISSING",
        "ROLLBACK_FAILED",
        "AUDIT_DOWN",
    }
)

FIXTURE_NOW: datetime = datetime(2026, 10, 16, 17, 30, tzinfo=UTC)

_DEFAULT_DIR = Path(__file__).resolve().parents[2] / "data" / "fixtures"


class UnknownFixtureError(ValueError):
    """Nom de fixture hors de la liste autorisée."""


class FixtureExpected(ContractModel):
    """Résultat attendu d'un scénario (statuts CONÇU tant que non exécuté)."""

    status: OperationStatus
    reason_code: ReasonCode | None
    verdict: RecoveryVerdict | None
    mutations: StrictInt = Field(ge=0)
    audit_status: AuditStatus


class Fixture(ContractModel):
    """Scénario complet : ordre approuvé, état live, Policy, métriques, attendu."""

    fixture_id: IdStr
    description: str = Field(min_length=1, max_length=500)
    now: UtcDatetime
    approved_action: ApprovedAction
    calls: StrictInt = Field(ge=1, le=10)
    live_state: TargetState
    policy: Literal["valid", "revoked", "unreachable"]
    metrics: tuple[MetricsSample, ...] | None = Field(max_length=100)
    audit_available: StrictBool
    expected: FixtureExpected


def load_fixture(name: str, base_dir: Path | None = None) -> Fixture:
    """Charge et valide la fixture ``name`` (l'un des ``FIXTURE_NAMES``).

    Lève ``UnknownFixtureError`` (nom hors liste), ``DuplicateKeyError`` (JSON ambigu),
    ``ValidationError`` (forme) ou ``ValueError`` (``fixture_id`` ≠ nom du fichier).
    """
    if not isinstance(name, str) or name not in FIXTURE_NAMES:
        raise UnknownFixtureError("fixture inconnue (nom hors liste autorisée)")
    path = (base_dir or _DEFAULT_DIR) / f"{name}.json"
    fixture = Fixture.model_validate(loads_strict_json(path.read_text(encoding="utf-8")))
    if fixture.fixture_id != name:
        raise ValueError(f"fixture_id ne correspond pas au fichier {name}")
    return fixture
