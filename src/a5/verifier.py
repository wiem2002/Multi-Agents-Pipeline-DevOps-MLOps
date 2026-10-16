"""Port de vérification du rétablissement (S05, D-007, D-026 §1-2).

En Phase 2, S05 n'existe pas encore : ``NoTelemetryVerifier`` répond toujours
``INCONCLUSIVE``. A5 ne déclare donc **jamais** ``RECOVERED`` sans télémétrie :
« action exécutée » ≠ « incident résolu ».
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Protocol

from a5.schemas import (
    ApprovedAction,
    ContractModel,
    IdStr,
    OperationStatus,
    RecoveryReport,
    RecoveryVerdict,
    TargetState,
)

__all__ = ["VERDICT_TO_STATUS", "NoTelemetryVerifier", "VerificationOutcome", "Verifier"]


class VerificationOutcome(ContractModel):
    """Verdict de rétablissement et preuves associées."""

    verdict: RecoveryVerdict
    evidence_ids: tuple[IdStr, ...] = ()
    report: RecoveryReport | None = None


class Verifier(Protocol):
    """Port S05 : juge le rétablissement à partir de l'état après mutation."""

    def verify(self, action: ApprovedAction, after: TargetState) -> VerificationOutcome: ...


class NoTelemetryVerifier:
    """Vérificateur fail-closed de la Phase 2 : sans télémétrie, toujours ``INCONCLUSIVE``."""

    def verify(self, action: ApprovedAction, after: TargetState) -> VerificationOutcome:
        return VerificationOutcome(verdict=RecoveryVerdict.INCONCLUSIVE, evidence_ids=("VERIF-PENDING-S05",))


VERDICT_TO_STATUS: Mapping[RecoveryVerdict, OperationStatus] = MappingProxyType(
    {
        RecoveryVerdict.RECOVERED: OperationStatus.RECOVERED,
        RecoveryVerdict.INCONCLUSIVE: OperationStatus.HUMAN_REVIEW,
        RecoveryVerdict.PARTIAL: OperationStatus.HUMAN_REVIEW,
        RecoveryVerdict.WATCH: OperationStatus.HUMAN_REVIEW,
        RecoveryVerdict.FAILED: OperationStatus.FAILED,
    }
)
"""Seul le verdict ``RECOVERED`` mène au statut ``RECOVERED`` ; ``FAILED`` mène ensuite à ``ESCALATED``."""
