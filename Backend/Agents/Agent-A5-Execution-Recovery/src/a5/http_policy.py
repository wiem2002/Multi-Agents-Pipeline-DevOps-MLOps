"""Client HTTP du service Policy/HITL réel (intégration AgentDeploy, D-043).

A5 ne fabrique toujours aucune autorisation : il **demande** au service Policy (porté par
l'orchestrateur) si ``approval_ref`` est valide **pour ce payload exact** (``payload_hash``).
La réponse doit être **signée** (HMAC, secret partagé, nonce par requête — ``a5.policy_signing``).
Toute réponse douteuse — panne réseau, délai dépassé, code HTTP ≠ 200, redirection, corps non
JSON ou de plus de 64 Kio (coupé pendant la lecture), valeur hors énumération, signature absente
ou fausse — lève ``PolicyUnavailableError`` : la porte S01 refuse sans mutation (fail closed, D-002).
Le proxy de l'environnement est ignoré (``trust_env=False``) ; en HTTP clair, l'hôte doit être local.
"""

from __future__ import annotations

import json
import math
import secrets
from typing import Any

import httpx

from a5.policy_client import PolicyDecision, PolicyUnavailableError
from a5.policy_signing import verify_signature
from a5.schemas import ApprovedAction, StopRequest, payload_hash

__all__ = ["HttpPolicyService"]

_MAX_BODY_BYTES = 64 * 1024
_MAX_TIMEOUT_S = 30.0
_LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})


class HttpPolicyService:
    """Port ``PolicyService`` sur HTTP ; ``calls`` compte chaque appel (y compris ceux qui lèvent).

    ``calls`` n'est pas atomique : les appels sont sérialisés par le verrou d'exécution du service A5.
    """

    def __init__(
        self,
        base_url: str,
        *,
        secret: bytes,
        timeout_s: float = 3.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        try:
            url = httpx.URL(base_url) if base_url else None
        except httpx.InvalidURL as exc:
            raise ValueError("base_url invalide") from exc
        if url is None or url.scheme not in ("http", "https") or not url.host:
            raise ValueError("base_url doit être une URL http(s) absolue")
        if url.scheme == "http" and url.host not in _LOOPBACK:
            raise ValueError("Policy en HTTP clair : seul un hôte local est accepté (utiliser https sinon)")
        if (
            isinstance(timeout_s, bool)
            or not isinstance(timeout_s, int | float)
            or not math.isfinite(timeout_s)
            or not 0 < timeout_s <= _MAX_TIMEOUT_S
        ):
            raise ValueError(f"timeout_s doit être dans ]0, {_MAX_TIMEOUT_S:g}]")
        if not isinstance(secret, bytes) or not secret:
            raise ValueError("secret partagé requis")
        self._base = base_url.rstrip("/")
        self._timeout = float(timeout_s)
        self._transport = transport
        self._secret = secret
        self.calls = 0

    def verify(self, action: ApprovedAction) -> PolicyDecision:
        """Autorisation liée au payload : ``approval_ref`` + ``payload_hash`` de l'action revalidée."""
        ph = payload_hash(action)
        return self._ask(
            "/policy/verify",
            {
                "approval_ref": action.approval_ref,
                "action_id": action.action_id,
                "incident_id": action.incident_id,
                "idempotency_key": action.idempotency_key,
                "payload_hash": ph,
            },
            ref=action.approval_ref,
            bound_hash=ph,
        )

    def verify_stop(self, request: StopRequest) -> PolicyDecision:
        """Droit d'arrêt (B05), demandé sur une route distincte du droit de démarrer."""
        return self._ask(
            "/policy/verify_stop",
            {
                "stop_ref": request.stop_ref,
                "action_id": request.action_id,
                "idempotency_key": request.idempotency_key,
                "requested_by": request.requested_by,
            },
            ref=request.stop_ref,
            bound_hash="",
        )

    def _post(self, path: str, body: dict[str, Any]) -> tuple[int, bytes]:
        """POST borné : le corps est coupé dès qu'il dépasse 64 Kio (jamais chargé en entier)."""
        with httpx.Client(
            timeout=self._timeout, transport=self._transport, follow_redirects=False, trust_env=False
        ) as client, client.stream("POST", self._base + path, json=body) as response:
            chunks: list[bytes] = []
            size = 0
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > _MAX_BODY_BYTES:
                    raise PolicyUnavailableError("Policy : réponse trop volumineuse")
                chunks.append(chunk)
            return response.status_code, b"".join(chunks)

    def _ask(self, path: str, body: dict[str, Any], *, ref: str, bound_hash: str) -> PolicyDecision:
        self.calls += 1
        nonce = secrets.token_hex(16)
        try:
            status, content = self._post(path, {**body, "nonce": nonce})
        except httpx.HTTPError as exc:
            raise PolicyUnavailableError(f"Policy injoignable ({exc.__class__.__name__})") from exc
        if status != 200:
            raise PolicyUnavailableError(f"Policy : réponse HTTP {status}")
        try:
            data = json.loads(content)
        except ValueError as exc:
            raise PolicyUnavailableError("Policy : réponse non JSON") from exc
        if not isinstance(data, dict):
            raise PolicyUnavailableError("Policy : réponse non objet")
        raw = data.get("decision")
        try:
            decision = PolicyDecision(raw) if isinstance(raw, str) else None
        except ValueError:
            decision = None
        if decision is None:
            raise PolicyUnavailableError("Policy : décision absente ou inconnue")
        if not verify_signature(
            self._secret, data.get("signature"), nonce=nonce, ref=ref, payload_hash=bound_hash, decision=raw
        ):
            raise PolicyUnavailableError("Policy : signature absente ou invalide")
        return decision
