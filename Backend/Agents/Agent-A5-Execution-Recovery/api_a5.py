"""Lance le service HTTP de l'agent A5 (port 8604) pour la plateforme AgentDeploy (D-043, D-044).

    .venv\\Scripts\\python api_a5.py                    # 127.0.0.1:8604
    .venv\\Scripts\\python api_a5.py --port 8704

Variables d'environnement :
- ``AGENTDEPLOY_POLICY_SECRET`` (**obligatoire**, ≥ 32 caractères, le même que l'orchestrateur) : sans lui,
  A5 refuse de démarrer ; une réponse Policy non signée avec ce secret vaut refus ;
- ``A5_POLICY_URL`` : service Policy/HITL (orchestrateur LangGraph), défaut ``http://127.0.0.1:8605`` ;
  injoignable → toute exécution est refusée sans mutation (fail closed) ;
- ``A5_DATA_DIR`` : store SQLite + reçus d'audit JSONL, défaut ``data/runtime/service`` ;
- ``A5_CONSOLE_ORIGINS`` : origines de la console web autorisées en CORS pour les lectures (``GET``) ;
  défaut : console servie par A6 (8600) ou Vite (5173) en local ; vide → aucune (D-045) ;
- ``A5_INFRA`` : ``mock`` (défaut, ``infra_mode: SIMULATED``) ou ``kubernetes`` (``infra_mode: REAL``) ;
  pour ``kubernetes`` (I2) : ``A5_K8S_API`` (URL https de l'API), ``A5_K8S_TOKEN_FILE`` (jeton du
  ServiceAccount, fichier), ``A5_K8S_CA_FILE`` (CA du cluster), ``A5_K8S_ENV`` (défaut ``staging``),
  ``A5_K8S_NAMESPACES`` (liste séparée par des virgules, défaut ``agentdeploy-demo``).
  Ces valeurs sont écrites par ``deploy/k8s/installer_demo.ps1``.

Le service n'écoute que sur la boucle locale (ses lectures ne sont pas authentifiées).
"""

from __future__ import annotations

import argparse
import logging
import os
import re
import socket
import ssl
import sys
from pathlib import Path

# Support encodage UTF-8 et patch critique Windows Proactor (WinError 10054)
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if sys.platform == "win32":
    try:
        from asyncio.proactor_events import _ProactorBasePipeTransport

        def _safe_call_connection_lost(self, exc):
            if getattr(self, "_called_connection_lost", False):
                return
            try:
                if getattr(self, "_protocol", None) is not None:
                    self._protocol.connection_lost(exc)
            except Exception:
                pass
            finally:
                sock = getattr(self, "_sock", None)
                if sock is not None:
                    try:
                        if hasattr(sock, "shutdown") and sock.fileno() != -1:
                            sock.shutdown(socket.SHUT_RDWR)
                    except (ConnectionResetError, OSError):
                        pass
                    try:
                        sock.close()
                    except (ConnectionResetError, OSError):
                        pass
                    self._sock = None
                server = getattr(self, "_server", None)
                if server is not None:
                    try:
                        server._detach(self)
                    except Exception:
                        pass
                    self._server = None
                self._called_connection_lost = True

        _ProactorBasePipeTransport._call_connection_lost = _safe_call_connection_lost
    except Exception:
        pass

import httpx
import uvicorn

from a5.adapters.base import InfraAdapter
from a5.adapters.kubernetes import KubernetesConfig, KubernetesInfraAdapter
from a5.adapters.mock import MockInfrastructureAdapter
from a5.clock import Clock, SystemClock
from a5.fixtures import load_fixture
from a5.http_policy import HttpPolicyService
from a5.policy_signing import SECRET_ENV, load_secret
from a5.service import A5Runtime, InfraMode, create_app

ROOT = Path(__file__).resolve().parent
LOOPBACK = ("127.0.0.1", "localhost", "::1")
DEFAULT_ORIGINS = "http://127.0.0.1:8600,http://localhost:8600,http://127.0.0.1:5173,http://localhost:5173"
_ORIGIN = re.compile(r"^https?://[a-z0-9.-]+(:\d{1,5})?$")


def console_origins() -> tuple[str, ...]:
    """Origines de ``A5_CONSOLE_ORIGINS`` ; toute valeur hors motif → ``ValueError`` (démarrage refusé)."""
    items = tuple(x.strip() for x in os.getenv("A5_CONSOLE_ORIGINS", DEFAULT_ORIGINS).split(",") if x.strip())
    for x in items:
        if not _ORIGIN.fullmatch(x):
            raise ValueError(f"A5_CONSOLE_ORIGINS : valeur invalide {x[:64]!r}")
    return items


def build_infra(clock: Clock) -> tuple[InfraAdapter, InfraMode, str]:
    """Adaptateur choisi par ``A5_INFRA`` ; toute configuration incomplète → ``ValueError`` (démarrage refusé)."""
    kind = os.getenv("A5_INFRA", "mock")
    if kind == "mock":
        return MockInfrastructureAdapter(load_fixture("AUTH_VALID").live_state), "SIMULATED", "SIMULÉE (mock)"
    if kind != "kubernetes":
        raise ValueError("A5_INFRA doit valoir mock ou kubernetes")
    token_file = Path(os.getenv("A5_K8S_TOKEN_FILE", ""))
    if not token_file.is_file():
        raise ValueError("A5_K8S_TOKEN_FILE introuvable")
    cfg = KubernetesConfig(
        api_url=os.getenv("A5_K8S_API", ""),
        token=token_file.read_text(encoding="utf-8").strip(),
        ca_file=Path(os.getenv("A5_K8S_CA_FILE", "")),
        env=os.getenv("A5_K8S_ENV", "staging"),
        namespaces=frozenset(n.strip() for n in os.getenv("A5_K8S_NAMESPACES", "agentdeploy-demo").split(",") if n.strip()),
    )
    return KubernetesInfraAdapter(cfg, clock), "REAL", f"RÉELLE (Kubernetes {cfg.api_url}, {sorted(cfg.namespaces)})"


def main() -> None:
    ap = argparse.ArgumentParser(description="Service HTTP de l'agent A5")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8604)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s : %(message)s")
    if args.host not in LOOPBACK:
        sys.exit("A5 n'écoute que sur la boucle locale (lectures non authentifiées) : --host refusé")
    clock = SystemClock()
    try:
        secret = load_secret(os.getenv(SECRET_ENV))
        infra, mode, label = build_infra(clock)
        origins = console_origins()
    except (ValueError, OSError, ssl.SSLError, httpx.InvalidURL) as exc:  # CA illisible, URL invalide, jeton absent…
        sys.exit(f"démarrage refusé : {exc.__class__.__name__} : {exc}")

    policy_url = os.getenv("A5_POLICY_URL", "http://127.0.0.1:8605")
    data_dir = Path(os.getenv("A5_DATA_DIR", ROOT / "data" / "runtime" / "service"))
    runtime = A5Runtime(
        policy=HttpPolicyService(policy_url, secret=secret),
        infra=infra,
        data_dir=data_dir,
        clock=clock,
        infra_mode=mode,
        policy_url=policy_url,
    )
    logging.info("A5 Execution & Recovery : http://%s:%s (docs : /docs) · Policy : %s · infrastructure %s",
                 args.host, args.port, policy_url, label)
    try:
        uvicorn.run(create_app(runtime, console_origins=origins), host=args.host, port=args.port, log_level="info")
    finally:
        runtime.close()


if __name__ == "__main__":
    main()
