"""Expose l'agent A6 sur le réseau pour l'agent A2 installé sur un autre ordinateur.

    python serve_a6.py                          # local uniquement : http://127.0.0.1:8600
    python serve_a6.py --host 0.0.0.0           # visible sur le réseau (même Wi-Fi) : donner son IP à A2

Routes :
    GET  /health                    → état du serveur
    POST /request   {"intent": "drift" | "freshness" | "recovery" | "latency" | "error_budget" | "recent_incidents", "payload": {"service": "..."}}
    POST /incidents {"id": "INC-101", "date": "2026-10-16", "service": "prediction-api", "category": "DATA", ...}
A6 répond avec ses OUTILS déterministes (pas de LLM côté serveur : réponse rapide, gratuite, reproductible).
"""
from __future__ import annotations

import argparse
import socket

from agentkit.remote import serve
from agents.a6_sentinel.agent import bus_handler, default_world


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8600)
    args = ap.parse_args()
    world = default_world()
    handler = bus_handler(world)

    def incidents(body: dict) -> dict:
        if body.get("validated"):                     # validé par un humain côté A2 → mémoire PERSISTANTE de A6
            from agentkit import memory as ltm
            ltm.add_validated({"incident_id": body["id"], "date": body.get("date"), "service": body.get("service"),
                               "category": body.get("category"), "summary": body.get("summary", ""),
                               "resolution": body.get("resolution", ""), "source": "A2 + validation humaine"})
            world.extra_incidents[:] = [x for x in world.extra_incidents if x.get("id") != body["id"]]
            tag = "VALIDÉ (mémorisé)"
        else:
            world.extra_incidents.append(body)
            tag = "non validé (session)"
        print(f"   [A6 API] incident reçu de A2 : {body.get('id')} ({body.get('service')}/{body.get('category')}) · {tag}")
        return {"status": "RECORDED", "known_incidents": len(world.incident_history())}

    routes = {"/request": lambda b: handler(b.get("intent", ""), b.get("payload", {})), "/incidents": incidents}
    srv = serve(routes, args.host, args.port)
    ip = socket.gethostbyname(socket.gethostname()) if args.host == "0.0.0.0" else args.host
    print(f"A6 écoute sur http://{ip}:{args.port}  (dans le .env de A2 : A6_URL=http://{ip}:{args.port})  — Ctrl+C pour arrêter")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("arrêt")


if __name__ == "__main__":
    main()
