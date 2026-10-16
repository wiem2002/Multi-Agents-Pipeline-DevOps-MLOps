"""Port ``InfraAdapter`` et hiérarchie d'erreurs d'infrastructure (D-019, D-026 §5).

Deux familles d'erreurs, décisives pour la sûreté :

- ``InfraPermanentError`` : il est **certain** que rien n'a été appliqué ;
- ``InfraUncertainError`` : l'effet est possible (timeout, réponse perdue) →
  l'exécuteur passe en ``UNKNOWN`` et ne relance jamais à l'aveugle (D-006).

Toute méthode mutante reçoit le ``fencing_token`` (D-014, EV-015) ; une écriture épinglée
reçoit aussi ``expected_digest`` et doit être refusée si le contenu a changé (D-029).
"""

from __future__ import annotations

import math
from typing import Protocol

from a5.schemas import Target, TargetState

__all__ = [
    "InfraAdapter",
    "InfraError",
    "InfraPermanentError",
    "AccessDeniedError",
    "ImageNotFoundError",
    "InfraTransientError",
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


class InfraTransientError(InfraPermanentError):
    """Erreur transitoire (429/503) : **certainement non appliquée**, retentable avec backoff (D-033)."""

    def __init__(self, msg: str, *, status_code: int | None = None, retry_after_s: float | None = None) -> None:
        if retry_after_s is not None and (
            isinstance(retry_after_s, bool)
            or not isinstance(retry_after_s, int | float)
            or not math.isfinite(retry_after_s)
            or retry_after_s < 0
        ):
            raise ValueError("retry_after_s doit être un nombre fini ≥ 0")
        super().__init__(msg)
        self.status_code = status_code
        self.retry_after_s = retry_after_s


class AccessDeniedError(InfraPermanentError):
    """Accès refusé (401/403) : jamais retenté."""

    def __init__(self, msg: str, *, status_code: int) -> None:
        super().__init__(msg)
        self.status_code = status_code


class ImageNotFoundError(PreconditionFailedError):
    """Digest d'image inconnu du registre."""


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

    def deploy_image(
        self,
        target: Target,
        image_digest: str,
        *,
        fencing_token: int,
        expected_resource_version: str | None,
        expected_uid: str,
    ) -> TargetState: ...

    def apply_config(
        self,
        target: Target,
        config_digest: str,
        *,
        fencing_token: int,
        expected_resource_version: str | None,
        expected_config_digest: str,
    ) -> TargetState: ...

    def restart_rollout(
        self,
        target: Target,
        *,
        fencing_token: int,
        expected_resource_version: str | None,
        expected_config_digest: str,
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
