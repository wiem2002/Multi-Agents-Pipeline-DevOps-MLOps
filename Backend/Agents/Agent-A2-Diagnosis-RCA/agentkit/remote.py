"""Liaison RÉSEAU entre agents installés sur des ordinateurs différents (A2 chez Wissal, A6 chez Wissem).

    A6 :  python serve_a6.py --host 0.0.0.0 --port 8600          (expose ses outils déterministes)
    A2 :  A6_URL=http://<ip-de-A6>:8600  dans le fichier .env      (A2 l'interroge via HTTP)

Sans A6_URL (ou si A6 est injoignable), A2 reçoit un statut A6_UNAVAILABLE et poursuit son enquête :
la collaboration est un plus, jamais un point de blocage. Uniquement la bibliothèque standard (urllib, http.server).
"""
from __future__ import annotations

import json
import os
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable


def _post(url: str, payload: dict, timeout: float = 30.0) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


class RemoteAgent:
    """Client d'un agent distant : même signature qu'un handler du bus local (intent, payload) → dict."""

    def __init__(self, url: str | None = None, name: str = "A6") -> None:
        self.url = (url or os.getenv(f"{name}_URL") or "").rstrip("/")
        self.name = name

    def handle(self, intent: str, payload: dict) -> dict:
        if not self.url:
            return {"status": f"{self.name}_UNAVAILABLE",
                    "headline": f"{self.name} non joignable ({self.name}_URL non configurée) : poursuis l'enquête sans cette information"}
        try:
            return _post(f"{self.url}/request", {"intent": intent, "payload": payload})
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            return {"status": f"{self.name}_UNAVAILABLE",
                    "headline": f"{self.name} injoignable ({exc.__class__.__name__}) : poursuis l'enquête sans cette information"}


class RemoteIncidentSink(list):
    """Liste locale + envoi best-effort des incidents diagnostiqués vers la mémoire partagée de A6."""

    def __init__(self, url: str | None = None) -> None:
        super().__init__()
        self.url = (url or os.getenv("A6_URL") or "").rstrip("/")

    def append(self, incident: dict) -> None:
        super().append(incident)
        if self.url:
            try:
                _post(f"{self.url}/incidents", incident, timeout=5)
            except (urllib.error.URLError, TimeoutError, OSError, ValueError):
                pass


def serve(routes: dict[str, Callable[[dict], dict]], host: str = "127.0.0.1", port: int = 8600,
          background: bool = False) -> ThreadingHTTPServer:
    """Petit serveur JSON : POST <route> → routes[route](corps) ; GET /health."""

    class H(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            print("   [A6 API]", fmt % args)

        def _send(self, code: int, obj: dict) -> None:
            data = json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._send(200, {"status": "ok", "routes": sorted(routes)} if self.path == "/health" else {"error": "GET /health uniquement"})

        def do_POST(self):
            fn = routes.get(self.path)
            if fn is None:
                return self._send(404, {"error": f"route inconnue {self.path}", "routes": sorted(routes)})
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
                self._send(200, fn(body))
            except Exception as exc:  # noqa: BLE001
                self._send(500, {"error": f"{exc.__class__.__name__}: {exc}"})

    srv = ThreadingHTTPServer((host, port), H)
    if background:
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
