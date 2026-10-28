"""Lance l'orchestrateur LangGraph (port 8605) : boucle A2 → A4 (provisoire) → Policy/HITL → A5 (D-043).

    ..\\Agents\\Agent-A5-Execution-Recovery\\.venv\\Scripts\\python api_orchestrator.py

Variables d'environnement :
- ``AGENTDEPLOY_POLICY_SECRET`` (**obligatoire**, ≥ 32 caractères, le même que A5) : signe les réponses Policy ;
- ``ORCH_OPERATOR_TOKEN`` (**obligatoire**, ≥ 32 caractères) : jeton exigé dans l'en-tête
  ``X-AgentDeploy-Token`` pour démarrer, consulter, décider (HITL) ou relancer un flux ;
- ``A2_URL`` (défaut ``http://127.0.0.1:8601``), ``A5_URL`` (défaut ``http://127.0.0.1:8604``) ;
- ``ORCH_DATA_DIR`` (défaut ``data/runtime``) : checkpoints LangGraph, index des flux et décisions Policy
  en SQLite — une décision HITL en attente survit au redémarrage ;
- ``ORCH_CATALOG_FILE`` (facultatif) : JSON ``{"service": {"namespace": "...", "deployment": "..."}}`` qui
  relie un service diagnostiqué par A2 à sa cible ; défaut ``prediction-api`` → ``mlops/prediction-api`` ;
- ``ORCH_GIT_HOSTS`` (défaut ``github.com``) : hôtes autorisés pour l'entrée par dépôt Git (D-045) ;
- ``ORCH_CONSOLE_ORIGINS`` : origines de la console web autorisées en CORS, séparées par des virgules ;
  défaut ``http://127.0.0.1:8600,http://localhost:8600,http://127.0.0.1:5173,http://localhost:5173`` ;
  vide → aucune origine (API seulement).

Le service n'écoute que sur la boucle locale.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sqlite3
import sys
from pathlib import Path

import uvicorn
from langgraph.checkpoint.sqlite import SqliteSaver

from a5.clock import SystemClock
from a5.policy_signing import SECRET_ENV, load_secret
from orchestrator.app import create_app
from orchestrator.clients import AgentClient
from orchestrator.graph import DEFAULT_CATALOG, Deps, Orchestrator
from orchestrator.policy import PolicyStore
from orchestrator.sources import SourceStore

ROOT = Path(__file__).resolve().parent
TOKEN_ENV = "ORCH_OPERATOR_TOKEN"
LOOPBACK = ("127.0.0.1", "localhost", "::1")
_DNS = re.compile(r"^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$")
_HOST = re.compile(r"^[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?$")
_ORIGIN = re.compile(r"^https?://[a-z0-9.-]+(:\d{1,5})?$")
DEFAULT_ORIGINS = "http://127.0.0.1:8600,http://localhost:8600,http://127.0.0.1:5173,http://localhost:5173"


def parse_list(raw: str, pattern: re.Pattern[str], what: str) -> tuple[str, ...]:
    """Liste séparée par des virgules ; tout élément hors motif → ``ValueError`` (démarrage refusé)."""
    items = tuple(x.strip() for x in raw.split(",") if x.strip())
    for x in items:
        if not pattern.fullmatch(x):
            raise ValueError(f"{what} : valeur invalide {x[:64]!r}")
    return items


def load_catalog(path: str | None) -> dict[str, dict[str, str]]:
    """Catalogue service → cible ; toute entrée non DNS-1123 → ``ValueError`` (démarrage refusé)."""
    if not path:
        return dict(DEFAULT_CATALOG)
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not raw:
        raise ValueError("catalogue : objet non vide attendu")
    catalog: dict[str, dict[str, str]] = {}
    for service, entry in raw.items():
        ok = isinstance(entry, dict) and set(entry) == {"namespace", "deployment"}
        if not ok or not all(isinstance(v, str) and _DNS.fullmatch(v) for v in (service, *entry.values())):
            raise ValueError(f"catalogue : entrée invalide pour {str(service)[:64]!r}")
        catalog[service] = {"namespace": entry["namespace"], "deployment": entry["deployment"]}
    return catalog


def main() -> None:
    ap = argparse.ArgumentParser(description="Orchestrateur LangGraph AgentDeploy")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8605)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s : %(message)s")
    if args.host not in LOOPBACK:
        sys.exit("l'orchestrateur n'écoute que sur la boucle locale : --host refusé")
    token = os.getenv(TOKEN_ENV, "")
    try:
        secret = load_secret(os.getenv(SECRET_ENV))
        if len(token) < 32:
            raise ValueError(f"{TOKEN_ENV} absent ou trop court (≥ 32 caractères requis)")
        catalog = load_catalog(os.getenv("ORCH_CATALOG_FILE"))
        git_hosts = parse_list(os.getenv("ORCH_GIT_HOSTS", "github.com"), _HOST, "ORCH_GIT_HOSTS")
        origins = parse_list(os.getenv("ORCH_CONSOLE_ORIGINS", DEFAULT_ORIGINS), _ORIGIN, "ORCH_CONSOLE_ORIGINS")
    except (ValueError, OSError) as exc:
        sys.exit(f"démarrage refusé : {exc}")

    data = Path(os.getenv("ORCH_DATA_DIR", ROOT / "data" / "runtime"))
    data.mkdir(parents=True, exist_ok=True)
    clock = SystemClock()
    a2_url = os.getenv("A2_URL", "http://127.0.0.1:8601")
    a5_url = os.getenv("A5_URL", "http://127.0.0.1:8604")
    deps = Deps(
        a2=AgentClient("A2", a2_url, timeout_s=15.0),
        a5=AgentClient("A5", a5_url, timeout_s=150.0),  # > max_duration_s (120 s) d'une action
        policy=PolicyStore(data / "policy.db", clock),
        clock=clock,
        catalog=catalog,
        sources=SourceStore(data / "sources", clock, allowed_hosts=git_hosts),
    )
    conn = sqlite3.connect(data / "checkpoints.db", check_same_thread=False)
    orch = Orchestrator(deps, SqliteSaver(conn), data / "flows.db")
    logging.info("Orchestrateur LangGraph : http://%s:%s (docs : /docs) · A2 : %s · A5 : %s",
                 args.host, args.port, a2_url, a5_url)
    try:
        uvicorn.run(create_app(orch, operator_token=token, policy_secret=secret, console_origins=origins),
                    host=args.host, port=args.port, log_level="info")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
