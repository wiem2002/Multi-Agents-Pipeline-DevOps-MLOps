"""Assemblage de l'agent A2 : prompt + outils + cerveau (LLM / fine-tuné / expert) + services partagés."""
from __future__ import annotations

from agentkit.brains import ExpertBrain
from agentkit.runtime import AgentSpec, run_agent
from agentkit.tools import ToolBox
from agents.a2_diagnostic import expert
from agents.a2_diagnostic.prompts import SYSTEM_PROMPT
from agents.a2_diagnostic.tools import ALL_TOOLS, IncidentStore

SPEC = AgentSpec(agent_id="A2", title="A2 · Diagnostic & Root Cause Analysis", system_prompt=SYSTEM_PROMPT,
                 toolbox=ToolBox(ALL_TOOLS), max_steps=18, max_repairs=2,
                 observation_max_list=12)


def expert_brain() -> ExpertBrain:
    return ExpertBrain(expert.policy, "expert A2 (procédure v3 + catalogue de signatures)")


_STORE: IncidentStore | None = None
_MEMORY = None


def reset_memory() -> None:
    """À appeler après une validation humaine pour recharger la mémoire épisodique."""
    global _MEMORY
    _MEMORY = None


def services(extra: dict | None = None) -> dict:
    """Services transverses partagés : magasin d'incidents, mémoire épisodique (ChromaDB), base de runbooks."""
    global _STORE, _MEMORY
    from agentkit.rag import get_kb
    if _STORE is None:
        _STORE = IncidentStore()
    if _MEMORY is None:
        from a2.s02_incident_memory_rag import load_memory
        from agentkit import memory as ltm
        _MEMORY = load_memory(ltm.validated())        # + incidents validés par un humain (mémoire persistante)
    return {"store": _STORE, "memory": _MEMORY, "kb": get_kb()} | (extra or {})


TASK_VARIANTS = [
    "A1 vient d'ouvrir l'incident {iid}. Diagnostique-le : cause racine probable, preuves, vérifications.",
    "Alerte {iid} en cours. Tu peux trouver ce qui se passe ?",
    "{iid} : le service renvoie des erreurs depuis peu. Quelle est la cause la plus probable ?",
    "Analyse de cause racine demandée pour {iid}, avec les preuves.",
]


def task_for(incident_id: str, audience: str | None = None, variant: int = 0) -> str:
    t = TASK_VARIANTS[variant % len(TASK_VARIANTS)].format(iid=incident_id)
    if audience == "product":
        t += " Le résumé est destiné à la PM produit (non technique)."
    elif audience == "ml_engineer":
        t += " Le résumé est destiné à un ML engineer."
    return t


def diagnose(incident_id: str, brain, bus=None, verbose=True, audience=None, slug=None, extra_services=None,
             variant: int = 0, **kw):
    svc = services(extra_services)
    svc["brain_name"] = brain.name
    return run_agent(SPEC, task_for(incident_id, audience, variant), brain, svc, bus=bus, verbose=verbose,
                     slug=slug or f"A2_{incident_id}", **kw)
