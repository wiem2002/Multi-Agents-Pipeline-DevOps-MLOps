"""Client A2A générique : ``POST <agent>/request`` avec ``{"intent", "payload", "from"}`` (contrat de l'équipe).

Toute réponse inexploitable (réseau, délai, HTTP ≠ 200, redirection, corps non JSON, de plus de 2 Mio
— coupé pendant la lecture — ou non objet) lève ``AgentUnavailableError`` ; le graphe en fait un statut
explicite, jamais une valeur par défaut. Le proxy de l'environnement est ignoré (``trust_env=False``).
"""

from __future__ import annotations

import json
from typing import Any

import httpx

__all__ = ["AgentClient", "AgentUnavailableError"]

_MAX_BODY_BYTES = 2 * 1024 * 1024
SENDER = "ORCHESTRATOR"


class AgentUnavailableError(Exception):
    """Agent injoignable ou réponse inexploitable."""


class AgentClient:
    """Appels A2A vers un agent ; ``client`` injectable (tests : ``TestClient`` FastAPI ou ``MockTransport``)."""

    def __init__(
        self,
        name: str,
        base_url: str,
        *,
        timeout_s: float = 10.0,
        transport: httpx.BaseTransport | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.name = name
        self.base_url = base_url.rstrip("/")
        self._timeout = timeout_s
        self._transport = transport
        self._client = client

    def _read(self, response: httpx.Response) -> bytes:
        chunks: list[bytes] = []
        size = 0
        for chunk in response.iter_bytes():
            size += len(chunk)
            if size > _MAX_BODY_BYTES:
                raise AgentUnavailableError(f"{self.name} : réponse trop volumineuse")
            chunks.append(chunk)
        return b"".join(chunks)

    def ask(self, intent: str, payload: object) -> dict[str, Any]:
        body = {"intent": intent, "payload": payload, "from": SENDER}
        url = self.base_url + "/request"
        try:
            if self._client is not None:  # client injecté : sa propre configuration (délai compris) s'applique
                with self._client.stream("POST", url, json=body) as response:
                    status, content = response.status_code, self._read(response)
            else:
                with httpx.Client(
                    timeout=self._timeout, transport=self._transport, follow_redirects=False, trust_env=False
                ) as client, client.stream("POST", url, json=body) as response:
                    status, content = response.status_code, self._read(response)
        except httpx.HTTPError as exc:
            raise AgentUnavailableError(f"{self.name} injoignable ({exc.__class__.__name__})") from exc
        if status != 200:
            raise AgentUnavailableError(f"{self.name} : réponse HTTP {status}")
        try:
            data = json.loads(content)
        except ValueError as exc:
            raise AgentUnavailableError(f"{self.name} : réponse non JSON") from exc
        if not isinstance(data, dict):
            raise AgentUnavailableError(f"{self.name} : réponse non objet")
        return data
