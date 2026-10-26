"""Bus d'agents — version minimale de l'ORCHESTRATEUR CENTRAL du schéma d'architecture.

  • les agents publient leurs résultats (DiagnosisReport, ReliabilityAssessment…) vers l'orchestrateur ;
  • un agent peut interroger un autre agent (A2 → A6 : « y a-t-il un drift sur ce modèle ? ») ;
  • chaque message est journalisé (enveloppe AgentMessage commune) → traçabilité / audit.
La profondeur des requêtes est limitée pour éviter les boucles A2 ↔ A6.
"""
from __future__ import annotations

from typing import Callable

from common import AgentMessage


class AgentBus:
    MAX_DEPTH = 2

    def __init__(self) -> None:
        self.handlers: dict[str, Callable[[str, dict], dict]] = {}
        self.log: list[dict] = []
        self.published: list[AgentMessage] = []
        self._depth = 0
        self.on_event: Callable[[dict], None] | None = None     # branché sur la trace de l'agent appelant

    def register(self, agent_id: str, handler: Callable[[str, dict], dict]) -> None:
        self.handlers[agent_id] = handler

    def request(self, src: str, dst: str, intent: str, payload: dict) -> dict:
        entry = {"src": src, "dst": dst, "intent": intent, "payload": payload}
        if self.on_event:
            self.on_event(entry)
        if dst not in self.handlers:
            res = {"error": f"agent {dst} non enregistré sur le bus", "available": sorted(self.handlers)}
        elif self._depth >= self.MAX_DEPTH:
            res = {"error": "profondeur maximale de requêtes inter-agents atteinte (anti-boucle)"}
        else:
            self._depth += 1
            try:
                res = self.handlers[dst](intent, payload)
            finally:
                self._depth -= 1
        self.log.append(entry | {"response_status": res.get("status", "error" if "error" in res else "ok")})
        return res

    def publish(self, msg: AgentMessage) -> None:
        """Résultat final d'un agent → orchestrateur (qui routera vers A3/A4/Policy/HITL)."""
        self.published.append(msg)
        self.log.append({"src": msg.source_agent, "dst": "ORCHESTRATOR", "intent": msg.message_type,
                         "payload": {"input_id": msg.input_id, "status": msg.status}})
