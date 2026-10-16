"""Port Policy/HITL (S01) et son faux pour le MVP (D-019).

A5 ne fabrique jamais d'autorisation : il **demande** à Policy si l'``approval_ref``
est valide. Policy injoignable = exception, que la porte transforme en refus
(fail closed, D-002).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal, Protocol

from a5.schemas import ApprovedAction, StopRequest

__all__ = ["FakePolicyService", "PolicyDecision", "PolicyService", "PolicyUnavailableError"]


class PolicyDecision(StrEnum):
    """Réponse de Policy sur une autorisation."""

    VALID = "VALID"
    REVOKED = "REVOKED"
    UNKNOWN_REF = "UNKNOWN_REF"


class PolicyUnavailableError(Exception):
    """Service Policy injoignable (la porte refuse : fail closed)."""


class PolicyService(Protocol):
    """Port de vérification d'une autorisation ; lève si le service est injoignable."""

    def verify(self, action: ApprovedAction) -> PolicyDecision: ...

    def verify_stop(self, request: StopRequest) -> PolicyDecision:
        """Droit d'arrêt (B05), distinct du droit de démarrer ; lève si le service est injoignable."""
        ...


class FakePolicyService:
    """Faux Policy déterministe : ``valid``, ``revoked`` ou ``unreachable``.

    ``calls`` compte chaque appel (y compris ceux qui lèvent).
    """

    def __init__(
        self,
        mode: Literal["valid", "revoked", "unreachable"] = "valid",
        known_refs: frozenset[str] = frozenset({"AUTH-551", "AUTH-552"}),
        known_stop_refs: frozenset[str] = frozenset({"STOP-551"}),
    ) -> None:
        self.mode = mode
        self.known_refs = known_refs
        self.known_stop_refs = known_stop_refs
        self.calls = 0

    def verify(self, action: ApprovedAction) -> PolicyDecision:
        self.calls += 1
        if self.mode == "unreachable":
            raise PolicyUnavailableError("Policy injoignable (simulé)")
        if action.approval_ref not in self.known_refs:
            return PolicyDecision.UNKNOWN_REF
        if self.mode == "revoked":
            return PolicyDecision.REVOKED
        return PolicyDecision.VALID

    def verify_stop(self, request: StopRequest) -> PolicyDecision:
        """Droit d'arrêt simulé : référentiel ``known_stop_refs`` distinct de ``known_refs``."""
        self.calls += 1
        if self.mode == "unreachable":
            raise PolicyUnavailableError("Policy injoignable (simulé)")
        if request.stop_ref not in self.known_stop_refs:
            return PolicyDecision.UNKNOWN_REF
        if self.mode == "revoked":
            return PolicyDecision.REVOKED
        return PolicyDecision.VALID
