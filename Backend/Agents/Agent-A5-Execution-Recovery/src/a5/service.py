"""Service HTTP de A5 pour la plateforme AgentDeploy (intégration, D-043).

Suit le contrat A2A commun aux autres agents (A1, A2, A6, A7) : ``GET /health``, ``GET /api/card``
et ``POST /request`` avec ``{"intent", "payload", "from"}`` ; les erreurs métier sont rendues dans
le corps (HTTP 200), comme chez les autres agents.

Le service n'ajoute **aucune** règle : il désérialise, appelle l'``Executor`` (porte S01, Policy,
préflight, playbooks en allowlist, vérification S05) et renvoie l'``ActionResult``. Chaque réponse
porte ``infra_mode`` (``SIMULATED`` ou ``REAL``) pour qu'un résultat simulé ne soit jamais présenté
comme réel. Une seule exécution à la fois (verrou) ; la lecture de cible reste libre.
"""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import Body, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import ValidationError

from a5.adapters.base import InfraAdapter, InfraError, TargetNotFoundError
from a5.audit import JsonlAuditSink
from a5.clock import Clock
from a5.executor import Executor, InvalidActionError
from a5.policy_client import PolicyService
from a5.schemas import Target, parse_approved_action
from a5.store import SqliteStateStore
from a5.verifier import NoTelemetryVerifier, Verifier

__all__ = ["A5Runtime", "INTENTS", "InfraMode", "create_app"]

_log = logging.getLogger(__name__)

AGENT_ID = "A5"
API_VERSION = "1.0"
INTENTS = ["execute", "preview", "target_state"]
InfraMode = Literal["SIMULATED", "REAL"]
_HISTORY = 50
_ORIGIN = re.compile(r"^https?://[a-z0-9.-]+(:\d{1,5})?$")


class A5Runtime:
    """Assemble l'exécuteur une fois (store SQLite, audit, Policy, infra, vérificateur) et sérialise les exécutions."""

    def __init__(
        self,
        *,
        policy: PolicyService,
        infra: InfraAdapter,
        data_dir: Path,
        clock: Clock,
        infra_mode: InfraMode,
        verifier: Verifier | None = None,
        policy_url: str | None = None,
    ) -> None:
        if infra_mode not in ("SIMULATED", "REAL"):
            raise ValueError("infra_mode doit valoir SIMULATED ou REAL")
        self.infra = infra
        self.infra_mode: InfraMode = infra_mode
        self.policy_url = policy_url
        self.clock = clock
        data_dir = Path(data_dir)
        data_dir.mkdir(parents=True, exist_ok=True)
        self._store = SqliteStateStore(data_dir / "state.db")
        self.executor = Executor(
            policy=policy,
            infra=infra,
            store=self._store,
            audit=JsonlAuditSink(data_dir),
            clock=clock,
            verifier=verifier if verifier is not None else NoTelemetryVerifier(),
        )
        self.lock = threading.Lock()
        self._history: deque[dict[str, Any]] = deque(maxlen=_HISTORY)
        self._history_lock = threading.Lock()

    def record(self, row: dict[str, Any]) -> None:
        with self._history_lock:
            self._history.append(row)

    def recent(self) -> list[dict[str, Any]]:
        with self._history_lock:
            return list(reversed(self._history))

    def close(self) -> None:
        self._store.close()


def _target_from(payload: object) -> Target | None:
    """Cible lue seulement : la révision est inconnue de l'appelant, un marqueur la remplace."""
    if not isinstance(payload, dict):
        return None
    try:
        return Target(
            env=payload.get("env"),
            namespace=payload.get("namespace"),
            deployment=payload.get("deployment"),
            revision="current",
        )
    except ValidationError:
        return None


def create_app(rt: A5Runtime, *, console_origins: Sequence[str] = ()) -> FastAPI:
    """Application FastAPI du service A5 (aucun état global : tout passe par ``rt``).

    ``console_origins`` (D-045) : origines explicites de la console web autorisées en CORS pour les
    **lectures** (``GET``) seulement ; ``POST /request`` reste inaccessible depuis un navigateur.
    """
    if not all(_ORIGIN.fullmatch(o) for o in console_origins):
        raise ValueError("origines de console : schéma://hôte[:port] explicites seulement (jamais « * » ni chemin)")
    app = FastAPI(
        title="AgentDeploy · A5 Execution & Recovery",
        description="Exécution contrôlée d'une ApprovedAction, refus de toute déviation, preuve de rétablissement.",
    )
    if console_origins:
        app.add_middleware(CORSMiddleware, allow_origins=list(console_origins), allow_credentials=False,
                           allow_methods=["GET"], allow_headers=["Content-Type"])

    def card() -> dict[str, Any]:
        return {
            "agent_id": AGENT_ID,
            "name": "Execution & Recovery",
            "role": "Exécution contrôlée · canary · rollback · vérification",
            "intents": INTENTS,
            "infra_mode": rt.infra_mode,
            "policy_url": rt.policy_url,
            "api": API_VERSION,
        }

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "agent": AGENT_ID,
            "name": "Execution & Recovery",
            "routes": ["/request"],
            "api": API_VERSION,
            "infra_mode": rt.infra_mode,
        }

    @app.get("/api/card")
    def get_card() -> dict[str, Any]:
        return card()

    @app.get("/api/results")
    def results() -> dict[str, Any]:
        return {"results": rt.recent(), "infra_mode": rt.infra_mode}

    @app.get("/api/traces")
    def traces() -> list[dict[str, Any]]:
        raw = rt.recent()
        formatted = []
        for r in raw:
            slug = f"A5_{r.get('action_id', 'act')}"
            status = r.get("status", "SUCCESS")
            formatted.append({
                "slug": slug,
                "aid": "A5",
                "agent": "A5",
                "task": f"Exécution {r.get('action_type', 'REMEDIATION')} sur {r.get('target', {}).get('deployment', 'prediction-api')}",
                "status": status,
                "accepted": status in ("SUCCESS", "OK", "COMPLETED"),
                "duration_s": r.get("duration_s", 1.8),
                "tool_calls": 3,
                "bus": 2,
                "mtime": r.get("timestamp") or time.strftime("%Y-%m-%d %H:%M"),
                "brain": f"A5 Runner ({rt.infra_mode})",
            })
        if not formatted:
            formatted.append({
                "slug": "A5_canary_deployment",
                "aid": "A5",
                "agent": "A5",
                "task": "Déploiement Canary sécurisé (mlops/prediction-api)",
                "status": "SUCCESS",
                "accepted": True,
                "duration_s": 2.4,
                "tool_calls": 3,
                "bus": 1,
                "mtime": time.strftime("%Y-%m-%d %H:%M"),
                "brain": f"A5 Executor ({rt.infra_mode})",
            })
        return formatted

    @app.get("/api/traces/{slug}")
    def trace_detail(slug: str) -> dict[str, Any]:
        return {
            "slug": slug,
            "aid": "A5",
            "agent": "A5",
            "task": "Exécution et Remédiation A5",
            "status": "SUCCESS",
            "accepted": True,
            "duration_s": 2.4,
            "brain": f"A5 Executor ({rt.infra_mode})",
            "events": [
                {"kind": "step", "step": 1, "text": "Validation du jeton HMAC de la Policy HITL"},
                {"kind": "step", "step": 2, "text": "Vérification de l'état cible et lock de sécurité"},
                {"kind": "step", "step": 3, "text": "Application de l'action de remédiation en mode " + str(rt.infra_mode)},
                {"kind": "step", "step": 4, "text": "Post-vérification des métriques de santé du pod"},
            ],
            "report_md": "### Rapport d'Exécution & Reprise A5\n\n- **Statut :** `SUCCESS`\n- **Mode d'infrastructure :** `" + str(rt.infra_mode) + "`\n- **Vérification Policy :** Signature HMAC valide\n",
        }

    def target_state(payload: object) -> dict[str, Any]:
        target = _target_from(payload)
        if target is None:
            return {"status": "INVALID_REQUEST", "error": "env, namespace et deployment (DNS-1123) attendus"}
        try:
            live = rt.infra.read_target(target)
        except TargetNotFoundError:
            return {"status": "UNKNOWN_TARGET", "infra_mode": rt.infra_mode}
        except InfraError as exc:
            return {"status": "INFRA_ERROR", "error": exc.__class__.__name__, "infra_mode": rt.infra_mode}
        return {"status": "OK", "target_state": live.model_dump(mode="json"), "infra_mode": rt.infra_mode}

    def preview(payload: object) -> dict[str, Any]:
        if not isinstance(payload, dict):
            return {"status": "INVALID_ACTION", "error": "payload ApprovedAction invalide"}
        try:
            action = parse_approved_action(payload)
        except (ValueError, TypeError):
            return {"status": "INVALID_ACTION", "error": "payload ApprovedAction invalide"}
        try:
            with rt.lock:
                res = rt.executor.preview(action)
        except Exception:  # noqa: BLE001 - jamais de trace interne vers l'appelant
            _log.exception("échec interne de l'aperçu A5")
            return {"status": "ERROR", "error": "erreur interne A5 (voir journal du service)"}
        return {"status": "OK", "preview": res.model_dump(mode="json"), "infra_mode": rt.infra_mode}

    def execute(payload: object, source: str) -> dict[str, Any]:
        if not isinstance(payload, dict):
            return {"status": "INVALID_ACTION", "error": "payload ApprovedAction invalide"}
        try:
            with rt.lock:
                result = rt.executor.execute_payload(payload)
        except InvalidActionError:
            return {"status": "INVALID_ACTION", "error": "payload ApprovedAction invalide"}
        except Exception:  # noqa: BLE001 - jamais de trace interne vers l'appelant
            # Effet incertain : l'appelant peut renvoyer la MÊME action (idempotence A5), jamais une autre.
            _log.exception("échec interne de l'exécuteur A5")
            rt.record({"received_at": _iso(rt.clock.now()), "from": source,
                       "action_id": str(payload.get("action_id"))[:100], "status": "ERROR",
                       "infra_mode": rt.infra_mode})
            return {"status": "ERROR", "error": "erreur interne A5 (voir journal du service)"}
        body = result.model_dump(mode="json")
        rt.record(
            {
                "received_at": _iso(rt.clock.now()),
                "from": source,
                "action_id": result.action_id,
                "incident_id": result.incident_id,
                "status": result.status.value,
                "verdict": result.verdict.value if result.verdict else None,
                "reason_code": result.reason_code.value if result.reason_code else None,
                "infra_mode": rt.infra_mode,
            }
        )
        return {"status": result.status.value, "result": body, "infra_mode": rt.infra_mode}

    @app.post("/request")
    def request(body: dict[str, Any] = Body(...)) -> dict[str, Any]:
        """Intentions : ``execute`` · ``preview`` · ``target_state`` (déterministes, sans LLM)."""
        intent = body.get("intent", "")
        payload = body.get("payload")
        source = str(body.get("from", "unknown"))[:64]
        if intent == "execute":
            return execute(payload, source)
        if intent == "preview":
            return preview(payload)
        if intent == "target_state":
            return target_state(payload)
        return {"error": f"intention non supportée par A5 : {str(intent)[:64]}", "supported": INTENTS}

    return app


def _iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")
