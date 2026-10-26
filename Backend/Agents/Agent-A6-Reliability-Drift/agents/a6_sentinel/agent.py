"""Assemblage de l'agent A6 : prompt + outils + cerveau + monde simulé + point d'entrée bus (requêtes de A2)."""
from __future__ import annotations

from agentkit.brains import ExpertBrain
from agentkit.runtime import AgentSpec, run_agent
from agentkit.tools import ToolBox, ToolContext
from agents.a6_sentinel import expert
from agents.a6_sentinel.prompts import SYSTEM_PROMPT
from agents.a6_sentinel.tools import ALL_TOOLS
from agents.a6_sentinel.world import World

SPEC = AgentSpec(agent_id="A6", title="A6 · Reliability & Drift Sentinel", system_prompt=SYSTEM_PROMPT,
                 toolbox=ToolBox(ALL_TOOLS), max_steps=14, max_repairs=2)

_WORLD: World | None = None


def default_world() -> World:
    global _WORLD
    if _WORLD is None:
        _WORLD = World()
    return _WORLD


def expert_brain() -> ExpertBrain:
    return ExpertBrain(expert.policy_fn, "expert A6 (procédure d'astreinte fiabilité)")


def services(world: World | None = None, extra: dict | None = None) -> dict:
    from agentkit.rag import get_kb
    return {"world": world or default_world(), "kb": get_kb()} | (extra or {})


def assess(task: str, brain, world: World | None = None, bus=None, verbose=True, slug=None, **kw):
    svc = services(world)
    svc["brain_name"] = brain.name
    return run_agent(SPEC, task, brain, svc, bus=bus, verbose=verbose, slug=slug or "A6_assessment", **kw)


INTENT_TO_TOOL = {"drift": "check_drift", "latency": "forecast_latency", "error_budget": "get_error_budget",
                  "recent_incidents": "get_recent_incidents", "freshness": "check_data_freshness",
                  "recovery": "assess_recovery_readiness"}


def bus_handler(world: World | None = None):
    """A6 répond aux requêtes des autres agents (via l'orchestrateur) avec ses outils déterministes."""
    tb = ToolBox(ALL_TOOLS)

    def handle(intent: str, payload: dict) -> dict:
        tool_name = INTENT_TO_TOOL.get(intent)
        if tool_name is None:
            return {"error": f"intention non supportée par A6 : {intent}", "supported": sorted(INTENT_TO_TOOL)}
        ctx = ToolContext(agent_id="A6", ledger=None, services=services(world))
        res, _ = tb.execute(tool_name, {"service": payload.get("service", "")}, ctx)
        return {"answered_by": "A6 (outil déterministe, sans LLM)", **res}
    return handle
