"""Plateforme AgentDeploy — paquet A6 seul : orchestrateur minimal (bus) + fabrique de cerveaux + agent A6.

A6 peut aussi être exposé sur le réseau (python serve_a6.py) pour répondre aux requêtes de A2, installé sur
l'ordinateur d'un autre membre de l'équipe, et recevoir ses incidents diagnostiqués (mémoire partagée).
"""
from __future__ import annotations

from agentkit.brains import ExpertBrain, FallbackBrain, LLMBrain
from agentkit.bus import AgentBus
from agentkit.remote import RemoteAgent
from agents.a6_sentinel import agent as a6
from agents.a6_sentinel.world import World

BRAIN_KINDS = ("auto", "expert", "llm", "llm-json", "hf")


def make_brain(agent: str = "A6", kind: str = "auto", adapter: str | None = None, base_model: str | None = None,
               verbose: bool = True):
    """auto = LLM si une clé est configurée (repli expert), sinon expert."""
    expert: ExpertBrain = a6.expert_brain()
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
    bus = AgentBus()
    bus.register("A1", RemoteAgent(name="A1").handle)
    bus.register("A2", RemoteAgent(name="A2").handle)
    bus.register("A5", RemoteAgent(name="A5").handle)
    bus.register("A7", RemoteAgent(name="A7").handle)
    return bus


class Platform:
    def __init__(self, world: World | None = None) -> None:
        self.world = world or a6.default_world()
        self.bus = make_bus()

    def assess(self, task: str, brain_kind: str = "auto", **kw):
        brain = kw.pop("brain", None) or make_brain("A6", brain_kind, kw.pop("adapter", None), kw.pop("base_model", None))
        return a6.assess(task, brain, world=self.world, bus=self.bus, **kw)
