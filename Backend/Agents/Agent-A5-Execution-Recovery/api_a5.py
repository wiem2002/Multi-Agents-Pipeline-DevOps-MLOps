"""Lance le service HTTP de l'agent A5 (port 8604) pour la plateforme AgentDeploy (D-043).

    .venv\\Scripts\\python api_a5.py                    # 127.0.0.1:8604
    .venv\\Scripts\\python api_a5.py --port 8704

Variables d'environnement :
- ``AGENTDEPLOY_POLICY_SECRET`` (**obligatoire**, ≥ 32 caractères, le même que l'orchestrateur) : sans lui,
  A5 refuse de démarrer ; une réponse Policy non signée avec ce secret vaut refus ;
- ``A5_POLICY_URL`` : service Policy/HITL (orchestrateur LangGraph), défaut ``http://127.0.0.1:8605`` ;
  injoignable → toute exécution est refusée sans mutation (fail closed) ;
- ``A5_DATA_DIR`` : store SQLite + reçus d'audit JSONL, défaut ``data/runtime/service``.

Le service n'écoute que sur la boucle locale (aucune authentification de ses lectures en I1).

Phase I1 : l'infrastructure est **SIMULÉE** (``MockInfrastructureAdapter`` amorcé avec
``prediction-api`` en staging/mlops, révisions rev16 → rev18) ; chaque réponse porte
``infra_mode: SIMULATED``. L'adaptateur Kubernetes réel arrive en phase I2.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

import uvicorn

from a5.adapters.mock import MockInfrastructureAdapter
from a5.clock import SystemClock
from a5.fixtures import load_fixture
from a5.http_policy import HttpPolicyService
from a5.policy_signing import SECRET_ENV, load_secret
from a5.service import A5Runtime, create_app

ROOT = Path(__file__).resolve().parent
LOOPBACK = ("127.0.0.1", "localhost", "::1")


def main() -> None:
    ap = argparse.ArgumentParser(description="Service HTTP de l'agent A5")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8604)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s : %(message)s")
    if args.host not in LOOPBACK:
        sys.exit("A5 n'écoute que sur la boucle locale en I1 (lectures non authentifiées) : --host refusé")
    try:
        secret = load_secret(os.getenv(SECRET_ENV))
    except ValueError as exc:
        sys.exit(f"démarrage refusé : {exc}")

    policy_url = os.getenv("A5_POLICY_URL", "http://127.0.0.1:8605")
    data_dir = Path(os.getenv("A5_DATA_DIR", ROOT / "data" / "runtime" / "service"))
    runtime = A5Runtime(
        policy=HttpPolicyService(policy_url, secret=secret),
        infra=MockInfrastructureAdapter(load_fixture("AUTH_VALID").live_state),
        data_dir=data_dir,
        clock=SystemClock(),
        infra_mode="SIMULATED",
        policy_url=policy_url,
    )
    print(f"  A5 Execution & Recovery : http://{args.host}:{args.port}  (docs : /docs)")
    print(f"  Policy/HITL             : {policy_url}")
    print("  Infrastructure          : SIMULÉE (MockInfrastructureAdapter) — phase I1")
    try:
        uvicorn.run(create_app(runtime), host=args.host, port=args.port, log_level="info")
    finally:
        runtime.close()


if __name__ == "__main__":
    main()
