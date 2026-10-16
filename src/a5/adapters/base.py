"""Port ``InfraAdapter`` et hiérarchie d'erreurs d'infrastructure (D-019, D-026 §5).

Deux familles d'erreurs, décisives pour la sûreté :

- ``InfraPermanentError`` : il est **certain** que rien n'a été appliqué ;
- ``InfraUncertainError`` : l'effet est possible (timeout, réponse perdue) →
  l'exécuteur passe en ``UNKNOWN`` et ne relance jamais à l'aveugle (D-006).

Toute méthode mutante reçoit le ``fencing_token`` (D-014, EV-015) ; une écriture épinglée
reçoit aussi ``expected_digest`` et doit être refusée si le contenu a changé (D-029).
"""

from __future__ import annotations

from typing import Protocol

from a5.schemas import Target, TargetState

__all__ = [
    "InfraAdapter",
    "InfraError",
    "InfraPermanentError",
    "InfraUncertainError",
    "PreconditionFailedError",
    "StaleFencingTokenError",
    "TargetNotFoundError",
]


class InfraError(Exception):
    """Erreur d'infrastructure."""


class InfraPermanentError(InfraError):
    """Échec certain : aucune modification appliquée."""


class PreconditionFailedError(InfraPermanentError):
    """``resourceVersion`` attendue différente de la version live (écriture concurrente)."""


class StaleFencingTokenError(InfraPermanentError):
    """Jeton de fencing inférieur au plus haut déjà vu : écriture périmée refusée."""


class TargetNotFoundError(InfraPermanentError):
    """Ressource introuvable."""


class InfraUncertainError(InfraError):
    """Effet incertain (timeout, réponse perdue) : inspecter avant toute relance."""


class InfraAdapter(Protocol):
    """Port d'infrastructure (Kubernetes simulé en MVP)."""

    def read_target(self, target: Target) -> TargetState: ...

    def restore_revision(
        self,
        target: Target,
        revision: str,
        *,
        fencing_token: int,
        expected_resource_version: str | None,
        expected_digest: str | None = None,
    ) -> TargetState: ...

    def set_traffic(
        self,
        target: Target,
        percent: int,
        *,
        image_digest: str,
        fencing_token: int,
        expected_resource_version: str | None = None,
    ) -> TargetState: ...
