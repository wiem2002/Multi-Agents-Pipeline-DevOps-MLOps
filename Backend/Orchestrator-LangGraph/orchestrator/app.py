"""API HTTP de l'orchestrateur LangGraph (port 8605 par défaut, D-043).

- Flux de remédiation (jeton opérateur ``X-AgentDeploy-Token`` exigé) : ``POST /api/a5flow/start`` ·
  ``GET /api/a5flow`` · ``GET /api/a5flow/{id}`` · ``POST /api/a5flow/{id}/decision`` (HITL) ·
  ``POST /api/a5flow/{id}/retry`` (après résultat A5 incertain) · ``GET /api/policy/decisions``.
- Policy (appelé par A5) : ``POST /policy/verify`` · ``POST /policy/verify_stop`` ; corps strict, sinon 422
  (A5 traite tout code ≠ 200 comme « Policy injoignable » → refus) ; réponse **signée** HMAC (nonce
  de A5). Routes ``async`` : servies sur la boucle d'événements, jamais privées de thread par un flux long.
- Entrée du workflow (D-045, jeton exigé) : ``POST /api/sources/git`` ``{"url"}`` · ``POST /api/sources/zip``
  (corps brut ``application/zip``, nom dans ``X-Filename``) · ``GET /api/sources`` · ``GET /api/sources/{id}`` ;
  ``POST /api/a5flow/start`` accepte ``source_id``.
- Contrat A2A de l'équipe : ``GET /health`` · ``GET /api/card`` (publics) · ``POST /request`` (jeton).

Protections (revue sécurité I1 H1) : en-tête ``Host`` limité à la boucle locale (DNS rebinding) ; le
jeton dans un en-tête personnalisé rend toute requête inter-origine soumise au préflight CORS. Seules
les origines **explicites** de la console (``console_origins``) passent ce préflight (D-045) : une autre
page web ne peut ni lire ni écrire, et la console elle-même doit présenter le jeton.
"""

from __future__ import annotations

import hmac
import logging
import re
from collections.abc import Callable, Sequence
from typing import Annotated, Any

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr

from a5.policy_signing import sign_decision

from orchestrator.graph import FlowConflictError, FlowNotFoundError, InvalidRequestError, Orchestrator
from orchestrator.policy import REVIEWER_PATTERN
from orchestrator.sources import SourceBusyError, SourceError
from starlette.requests import ClientDisconnect

__all__ = ["FILENAME_HEADER", "LOCAL_HOSTS", "ORIGIN_RE", "TOKEN_HEADER", "create_app"]

_log = logging.getLogger(__name__)
Ref = Annotated[StrictStr, Field(min_length=1, max_length=128)]
TOKEN_HEADER = "X-AgentDeploy-Token"
FILENAME_HEADER = "X-Filename"
ORIGIN_RE = re.compile(r"^https?://[a-z0-9.-]+(:\d{1,5})?$")
LOCAL_HOSTS = ["127.0.0.1", "localhost", "::1", "[::1]"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VerifyBody(_Strict):
    approval_ref: Ref
    action_id: Ref
    incident_id: Ref
    idempotency_key: Ref
    payload_hash: Ref
    nonce: Annotated[StrictStr, Field(min_length=16, max_length=64)]


class VerifyStopBody(_Strict):
    stop_ref: Ref
    action_id: Ref
    idempotency_key: Ref
    requested_by: Ref
    nonce: Annotated[StrictStr, Field(min_length=16, max_length=64)]


class StartBody(_Strict):
    incident_id: Ref
    source_id: Ref | None = None


class GitBody(_Strict):
    url: Annotated[StrictStr, Field(min_length=1, max_length=300)]


class DecisionBody(_Strict):
    approve: StrictBool
    reviewer: Annotated[StrictStr, Field(pattern=REVIEWER_PATTERN)]
    comment: Annotated[StrictStr, Field(max_length=500)] = ""


def create_app(orch: Orchestrator, *, operator_token: str, policy_secret: bytes,
               console_origins: Sequence[str] = ()) -> FastAPI:
    if len(operator_token) < 32 or not policy_secret:
        raise ValueError("jeton opérateur (≥ 32 caractères) et secret Policy requis")
    if not all(ORIGIN_RE.fullmatch(o) for o in console_origins):
        raise ValueError("origines de console : schéma://hôte[:port] explicites seulement (jamais « * » ni chemin)")
    app = FastAPI(
        title="AgentDeploy · Orchestrateur LangGraph (A2 → A4 → Policy/HITL → A5)",
        description="Boucle de remédiation orchestrée par LangGraph, arrêt obligatoire sur décision humaine.",
    )
    if console_origins:
        app.add_middleware(CORSMiddleware, allow_origins=list(console_origins), allow_credentials=False,
                           allow_methods=["GET", "POST"], allow_headers=["Content-Type", TOKEN_HEADER, FILENAME_HEADER])
    # Ajouté en dernier = couche la plus externe : même un préflight CORS passe d'abord le contrôle Host.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL_HOSTS)

    def operator(token: Annotated[str | None, Header(alias=TOKEN_HEADER)] = None) -> None:
        if token is None or not hmac.compare_digest(token.encode("utf-8"), operator_token.encode("utf-8")):
            raise HTTPException(401, "jeton opérateur absent ou invalide")

    guarded = [Depends(operator)]

    def _run(fn: Callable[..., dict[str, Any]], *args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            return fn(*args, **kwargs)
        except FlowNotFoundError as exc:
            raise HTTPException(404, "flux inconnu") from exc
        except FlowConflictError as exc:
            raise HTTPException(409, str(exc)) from exc
        except SourceBusyError as exc:
            raise HTTPException(429, str(exc)) from exc
        except (InvalidRequestError, SourceError) as exc:
            raise HTTPException(422, str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - jamais de trace interne vers l'appelant
            _log.exception("échec interne de l'orchestrateur")
            raise HTTPException(500, "erreur interne de l'orchestrateur (voir journal)") from exc

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "agent": "ORCHESTRATOR", "name": "Orchestrateur LangGraph", "routes": ["/request"],
                "api": "1.0"}

    @app.get("/api/card")
    def card() -> dict[str, Any]:
        return {
            "agent_id": "ORCHESTRATOR",
            "name": "Orchestrateur LangGraph",
            "role": "A2 → A4 (provisoire) → Policy/HITL → A5",
            "intents": ["start_remediation", "flow_status"],
            "planner": "A4-PROVISIONAL (déterministe, remplaçable par le vrai A4)",
            "auth": f"en-tête {TOKEN_HEADER} requis sur /request et /api/a5flow/*",
        }

    @app.post("/request", dependencies=guarded)
    def request(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        intent, payload = body.get("intent", ""), body.get("payload", {})
        if not isinstance(payload, dict):
            return {"status": "INVALID_REQUEST", "error": "payload objet attendu"}
        if intent == "start_remediation":
            try:
                sid = payload.get("source_id")
                return {"status": "OK", "flow": _run(orch.start, payload.get("incident_id"),
                                                     sid if isinstance(sid, str) or sid is None else "?")}
            except HTTPException as exc:
                return {"status": "INVALID_REQUEST" if exc.status_code == 422 else "ERROR", "error": exc.detail}
        if intent == "flow_status":
            tid = payload.get("thread_id")
            view = orch.view(tid) if isinstance(tid, str) and len(tid) <= 128 else None
            return {"status": "UNKNOWN_FLOW"} if view is None else {"status": "OK", "flow": view}
        return {"error": f"intention non supportée : {str(intent)[:64]}",
                "supported": ["start_remediation", "flow_status"]}

    @app.post("/api/a5flow/start", dependencies=guarded)
    def start(body: StartBody) -> dict[str, Any]:
        return _run(orch.start, body.incident_id, body.source_id)

    def _sources() -> Any:
        if orch.deps.sources is None:
            raise HTTPException(503, "entrée par source désactivée sur cet orchestrateur")
        return orch.deps.sources

    @app.post("/api/sources/git", dependencies=guarded)
    def source_git(body: GitBody) -> dict[str, Any]:
        return _run(_sources().from_git, body.url)

    @app.post("/api/sources/zip", dependencies=guarded)
    async def source_zip(request: Request,
                         filename: Annotated[str, Header(alias=FILENAME_HEADER, max_length=200)] = "archive.zip",
                         ) -> dict[str, Any]:
        store = _sources()
        cap = store.limits.max_archive_bytes
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > cap:
            raise HTTPException(413, "archive trop lourde")
        data = bytearray()
        try:
            async for chunk in request.stream():  # lu par morceaux : jamais plus que la borne en mémoire
                if len(data) + len(chunk) > cap:
                    raise HTTPException(413, "archive trop lourde")
                data += chunk
        except ClientDisconnect as exc:
            raise HTTPException(400, "envoi de l'archive interrompu") from exc
        return await run_in_threadpool(_run, store.from_zip, data, filename)

    @app.get("/api/sources", dependencies=guarded)
    def sources() -> dict[str, Any]:
        return {"sources": _sources().list_sources()}

    @app.get("/api/sources/{source_id}", dependencies=guarded)
    def source(source_id: str) -> dict[str, Any]:
        rec = _sources().get(source_id)
        if rec is None:
            raise HTTPException(404, "source inconnue")
        return rec

    @app.get("/api/a5flow", dependencies=guarded)
    def flows() -> dict[str, Any]:
        return {"flows": orch.list_flows()}

    @app.get("/api/a5flow/{thread_id}", dependencies=guarded)
    def flow(thread_id: str) -> dict[str, Any]:
        return _run(orch._require, thread_id)  # noqa: SLF001 - même module applicatif

    @app.post("/api/a5flow/{thread_id}/decision", dependencies=guarded)
    def decision(thread_id: str, body: DecisionBody) -> dict[str, Any]:
        return _run(orch.decide, thread_id, approve=body.approve, reviewer=body.reviewer, comment=body.comment)

    @app.post("/api/a5flow/{thread_id}/retry", dependencies=guarded)
    def retry(thread_id: str) -> dict[str, Any]:
        return _run(orch.retry, thread_id)

    @app.get("/api/policy/decisions", dependencies=guarded)
    def decisions() -> dict[str, Any]:
        return {"decisions": orch.deps.policy.list_decisions()}

    @app.post("/policy/verify")
    async def verify(body: VerifyBody) -> dict[str, str]:
        fields = body.model_dump(exclude={"nonce"})
        decision_ = orch.deps.policy.verify(**fields)
        sig = sign_decision(policy_secret, nonce=body.nonce, ref=body.approval_ref, payload_hash=body.payload_hash,
                            decision=decision_)
        return {"decision": decision_, "signature": sig}

    @app.post("/policy/verify_stop")
    async def verify_stop(body: VerifyStopBody) -> dict[str, str]:
        decision_ = orch.deps.policy.verify_stop(**body.model_dump(exclude={"nonce"}))
        sig = sign_decision(policy_secret, nonce=body.nonce, ref=body.stop_ref, payload_hash="", decision=decision_)
        return {"decision": decision_, "signature": sig}

    return app
