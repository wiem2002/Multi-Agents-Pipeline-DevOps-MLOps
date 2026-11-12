"""Plateforme AgentDeploy — paquet A2 seul : orchestrateur minimal (bus) + fabrique de cerveaux + agent A2.

    bus (orchestrateur) ── A2 Diagnostic ──(HTTP, si A6_URL est défini)──▶ A6 chez un autre membre de l'équipe
A2 publie ses DiagnosisReport sur le bus ; si A6 est joignable, les incidents diagnostiqués sont aussi envoyés
dans la mémoire d'incidents partagée de A6 (risque de récurrence).
"""
from __future__ import annotations

from agentkit.brains import ExpertBrain, FallbackBrain, LLMBrain
from agentkit.bus import AgentBus
from agentkit.remote import RemoteAgent, RemoteIncidentSink
from agents.a2_diagnostic import agent as a2

BRAIN_KINDS = ("auto", "expert", "llm", "llm-json", "hf")


def make_brain(agent: str = "A2", kind: str = "auto", adapter: str | None = None, base_model: str | None = None,
               verbose: bool = True):
    """auto = LLM si une clé est configurée (repli expert), sinon expert."""
    expert: ExpertBrain = a2.expert_brain()
    if kind == "expert":
        return expert
    if kind == "hf":
        from finetune.hf_brain import HFLocalBrain
        return FallbackBrain(HFLocalBrain(base_model=base_model, adapter=adapter), expert)
    from llm import get_llm
    client = get_llm(verbose=verbose)
    if client is None:
        if kind in ("llm", "llm-json") and verbose:
            print("   ⚠ aucun LLM configuré → cerveau expert (voir GUIDE.md : fichier .env)")
        return expert
    return FallbackBrain(LLMBrain(client, mode="json" if kind == "llm-json" else "native"), expert)


def make_bus() -> AgentBus:
    """Tous les agents de la plateforme sont joignables via le bus."""
    bus = AgentBus()
    bus.register("A1", RemoteAgent(name="A1").handle)
    bus.register("A5", RemoteAgent(name="A5").handle)
    bus.register("A6", RemoteAgent(name="A6").handle)
    bus.register("A7", RemoteAgent(name="A7").handle)
    return bus


class Platform:
    def __init__(self) -> None:
        self.bus = make_bus()
        self.shared_incidents = RemoteIncidentSink()

    def diagnose(self, incident_id: str, brain_kind: str = "auto", **kw):
        brain = kw.pop("brain", None) or make_brain("A2", brain_kind, kw.pop("adapter", None), kw.pop("base_model", None))
        return a2.diagnose(incident_id, brain, bus=self.bus,
                           extra_services={"shared_incidents": self.shared_incidents}, **kw)

    def add_incident(self, scenario: dict) -> str:
        return a2.services()["store"].add(scenario)
