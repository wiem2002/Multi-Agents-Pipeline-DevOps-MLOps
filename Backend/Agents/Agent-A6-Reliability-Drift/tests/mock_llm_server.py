"""DOUBLURE DE TEST — faux serveur compatible OpenAI (/v1/chat/completions). CE N'EST PAS UN LLM.

Il sert à vérifier, SANS clé API, toute la plomberie « cerveau LLM » : sérialisation des outils, appels de
fonction (tool_calls), messages `tool`, protocole JSON, relances, auto-correction et replis.
Derrière l'API, les décisions viennent de la politique EXPERTE (A2 ou A6), avec injection de pannes
selon le nom de modèle demandé :
    mock-expert       : rejoue la politique experte (comportement nominal)
    mock-hallucinate  : 1re soumission volontairement fausse (preuve inventée, risque sous-estimé…)
                        → le validateur doit la refuser et l'agent doit se corriger
    mock-lazy         : 1re réponse en texte libre sans outil → le runtime doit relancer
    mock-broken       : 1er appel d'outil avec des arguments JSON invalides
    mock-down         : renvoie HTTP 500 → le runtime doit basculer sur le cerveau expert
Les anciennes requêtes v3 (chat_json) reçoivent toujours leurs réponses écrites à la main.

    python tests/mock_llm_server.py            # écoute sur http://127.0.0.1:8765/v1
    LLM_PROVIDER=mock LLM_MODEL=mock-hallucinate python run_agents.py a2 INC-042
"""
from __future__ import annotations

import json
import sys
import threading
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# ── réponses v3 (chat_json) inchangées ───────────────────────────────────────────────────
A2_S01 = {"hypotheses": [
    {"type": "DEPENDENCY_CONFLICT", "statement": "La montée de scikit-learn de 1.2.2 à 1.5.2 casse le chargement du modèle picklé (suspecté)",
     "evidence_ids": ["DEP-311", "CI-084", "MLF-12", "LOG-122", "LOG-181"], "next_checks": ["comparer pip freeze et MLflow"]},
    {"type": "CONFIG_ERROR", "statement": "Variable d'environnement manquante au démarrage (suspecté)",
     "evidence_ids": ["LOG-777"], "next_checks": ["lister les variables du pod"]}]}
A2_S03 = {"summary": "prediction-api renvoie 0.31 d'erreurs 5xx : conflit de version scikit-learn suspecté "
                     "(DEP-311, LOG-122). À confirmer en comparant pip freeze avec MLflow."}
A6_BRIEF = {"headline": "Latence et budget d'erreur à surveiller en priorité", "risks": [
    {"priority": 1, "signal_id": "A6-S01", "summary": "p95 prévue au-dessus du SLO de 300 ms dans 15 min",
     "runbook_id": "RB-SLO-01", "recommended_check": "consulter la mémoire des pods"},
    {"priority": 2, "signal_id": "A6-S05", "summary": "web-checkout exposé à la panne du feature-store",
     "runbook_id": "RB-CASC-99", "recommended_check": "vérifier les timeouts"}]}


def _policy_for(system: str):
    if "A2 — Diagnostic" in system:
        from agents.a2_diagnostic.expert import policy
        return policy, "A2"
    from agents.a6_sentinel.expert import policy_fn
    return policy_fn, "A6"


def from_json_protocol(messages: list[dict]) -> list[dict]:
    """Conversation « protocole JSON » (texte) → conversation function calling (pour rejouer l'expert)."""
    out, pending = [], []
    for m in messages:
        if m["role"] == "assistant":
            try:
                d = json.loads(m["content"])
            except json.JSONDecodeError:
                out.append(m)
                continue
            calls = [{"id": "call_" + uuid.uuid4().hex[:10], "type": "function",
                      "function": {"name": c["name"], "arguments": json.dumps(c.get("arguments", {}))}}
                     for c in d.get("tool_calls", [])]
            out.append({"role": "assistant", "content": d.get("thought", ""), "tool_calls": calls})
            pending = list(calls)
        elif m["role"] == "user" and m["content"].startswith("OBSERVATION") and pending:
            call = pending.pop(0)
            out.append({"role": "tool", "tool_call_id": call["id"], "content": m["content"].split(" : ", 1)[1]})
        else:
            out.append(m)
    return out


def _n_assistant(messages):
    return sum(1 for m in messages if m["role"] == "assistant")


def _first_submit(messages) -> bool:
    for m in messages:
        for c in m.get("tool_calls", []) or []:
            if c["function"]["name"].startswith("submit_"):
                return False
        if m["role"] == "assistant" and m.get("content", "").startswith("{") and '"submit_' in m.get("content", ""):
            return False
    return True


def _corrupt(msg: dict, agent: str) -> dict:
    """Injecte des erreurs typiques d'un LLM dans la 1re soumission."""
    for c in msg.get("tool_calls", []):
        if not c["function"]["name"].startswith("submit_"):
            continue
        a = json.loads(c["function"]["arguments"])
        if agent == "A2":
            if a.get("hypotheses"):
                a["hypotheses"][0]["evidence_ids"] = a["hypotheses"][0]["evidence_ids"] + ["LOG-999"]
            a["summary"] = "Cause racine confirmée : " + a["summary"] + " 47 % des requêtes perdues."
            a["runbooks"] = a.get("runbooks", []) + ["RB-NET-99"]
        else:
            levels = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]
            a["risk_level"] = levels[max(0, levels.index(a["risk_level"]) - 1)]      # risque sous-estimé
            if a.get("findings"):
                a["findings"][0]["runbook_id"] = "RB-NET-99"                          # runbook inventé
                if len(a["findings"]) > 1:
                    a["findings"].pop(1)                                              # un signal passé sous silence
            if a.get("deploy_recommendation") == "HOLD":
                a["deploy_recommendation"] = "PROCEED"                                # feu vert imprudent
        c["function"]["arguments"] = json.dumps(a, ensure_ascii=False)
    return msg


def agent_reply(body: dict) -> dict:
    model = body.get("model", "mock-expert")
    messages = body["messages"]
    system = messages[0]["content"]
    json_mode = not body.get("tools")
    conv = from_json_protocol(messages) if json_mode else messages
    policy, agent = _policy_for(system)
    if model == "mock-lazy" and _n_assistant(conv) == 0:
        return {"role": "assistant", "content": "Je pense que c'est un problème de dépendances, sans doute."}
    msg = policy(conv)
    if model == "mock-hallucinate" and _first_submit(conv) and any(
            c["function"]["name"].startswith("submit_") for c in msg.get("tool_calls", [])):
        msg = _corrupt(msg, agent)
    if model == "mock-broken" and _n_assistant(conv) == 0:
        if json_mode:                                 # JSON tronqué : le runtime doit relancer
            return {"role": "assistant", "content": '{"thought": "je lis l\'alerte", "tool_calls": [{"name": "get_'}
        msg["tool_calls"][0]["function"]["arguments"] = '{"incident_id": INC-042'
    if json_mode:
        calls = [{"name": c["function"]["name"], "arguments": json.loads(c["function"]["arguments"])}
                 for c in msg.get("tool_calls", [])]
        return {"role": "assistant", "content": json.dumps({"thought": msg.get("content", ""), "tool_calls": calls},
                                                           ensure_ascii=False)}
    return {"role": "assistant", "content": msg.get("content", ""), "tool_calls": msg.get("tool_calls", [])}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code: int, payload: dict) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        model = body.get("model", "mock")
        if model == "mock-down":
            return self._send(500, {"error": {"message": "mock server down (test de repli)"}})
        system = body["messages"][0]["content"]
        if "A2 — Diagnostic" in system or "A6 — Reliability" in system:
            msg = agent_reply(body)
        else:                                            # requêtes v3 (chat_json)
            content = A2_S01 if "agent A2" in system else A2_S03 if "résumé de relève" in system else A6_BRIEF
            msg = {"role": "assistant", "content": json.dumps(content, ensure_ascii=False)}
        if not msg.get("tool_calls"):
            msg.pop("tool_calls", None)
        resp = {"id": "mock", "object": "chat.completion", "created": 0, "model": model,
                "choices": [{"index": 0, "finish_reason": "tool_calls" if msg.get("tool_calls") else "stop",
                             "message": msg}],
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}}
        self._send(200, resp)


def start(port: int = 8765) -> HTTPServer:
    srv = HTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


if __name__ == "__main__":
    print("faux serveur LLM (politique experte + pannes injectées) sur http://127.0.0.1:8765/v1 — Ctrl+C pour arrêter")
    HTTPServer(("127.0.0.1", 8765), Handler).serve_forever()
