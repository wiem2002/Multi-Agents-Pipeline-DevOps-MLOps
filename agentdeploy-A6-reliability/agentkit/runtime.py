"""Boucle d'agent (ReAct + function calling) avec garde-fous.

    tâche ─▶ CERVEAU (LLM) ─▶ appel(s) d'outil ─▶ observation ─▶ CERVEAU ─▶ … ─▶ submit_* ─▶ VALIDATEUR
                                                                                     │ refus = erreurs renvoyées
                                                                                     ▼ au LLM (auto-correction)
Garde-fous du runtime :
  • budget de tours (max_steps) et d'auto-corrections (max_repairs)
  • outils en lecture seule uniquement ; arguments validés (Pydantic) ; erreurs rendues au LLM
  • appel identique répété → résultat réutilisé + avertissement (anti-boucle)
  • réponse sans outil → relance ; trop de relances / LLM en panne / budget épuisé → l'expert REPREND
  • l'outil final (submit_*) applique les validateurs métier : seul un rapport ACCEPTÉ est publié
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from common import OUT
from agentkit.brains import Brain, BrainError, FallbackBrain
from agentkit.ledger import EvidenceLedger
from agentkit.tools import ToolBox, ToolContext, compact
from agentkit.trace import Trace

TRACE_DIR = OUT / "traces"
AUDIT_PATH = OUT / "audit" / "tool_calls.jsonl"


@dataclass
class AgentSpec:
    agent_id: str
    title: str
    system_prompt: str
    toolbox: ToolBox
    max_steps: int = 16
    max_repairs: int = 2
    observation_max_list: int = 8


@dataclass
class AgentResult:
    status: str
    accepted: bool
    final: dict | None
    messages: list[dict]
    trace: Trace
    ledger: EvidenceLedger
    brain: str
    steps: int
    tool_calls: int
    repairs: int
    handoffs: list[str] = field(default_factory=list)
    duration_s: float = 0.0
    trace_html: Path | None = None

    def tools_used(self) -> list[str]:
        return [e["name"] for e in self.trace.events if e["kind"] == "tool_call"]


NUDGE = ("Rappel du protocole : tu dois appeler au moins un OUTIL à chaque tour "
         "(ou l'outil final {final} pour conclure). N'écris pas la réponse en texte libre.")


def _canon(name: str, raw) -> str:
    try:
        args = raw if isinstance(raw, dict) else json.loads(raw or "{}")
        return name + json.dumps(args, sort_keys=True, ensure_ascii=False)
    except json.JSONDecodeError:
        return name + str(raw)


def _summary(name: str, res: dict) -> str:
    if "error" in res:
        return f"erreur : {res['error']}"
    if "headline" in res:
        return str(res["headline"])
    if "status" in res:
        return f"{res['status']}"
    return ", ".join(list(res)[:5])


def run_agent(spec: AgentSpec, task: str, brain: Brain, services: dict, bus=None, verbose: bool = True,
              slug: str | None = None, save_trace: bool = True, extra_messages: list[dict] | None = None) -> AgentResult:
    t0 = time.time()
    ledger = EvidenceLedger()
    trace = Trace(agent=spec.title, task=task, brain=brain.name, verbose=verbose)
    ctx = ToolContext(agent_id=spec.agent_id, ledger=ledger, bus=bus, services=services, audit_path=AUDIT_PATH)
    if bus is not None:
        bus.on_event = lambda e: trace.add("bus", ctx.step, src=e["src"], dst=e["dst"], intent=e["intent"])
    schemas = spec.toolbox.schemas()
    finals = spec.toolbox.final_names()
    final_name = next(iter(finals))
    messages = [{"role": "system", "content": spec.system_prompt}, {"role": "user", "content": task}]
    messages += extra_messages or []
    if verbose:
        print(f"\n▶ {spec.title} · cerveau : {brain.name}\n  tâche : {task}")

    cache: dict[str, tuple[int, dict]] = {}
    nudges = repairs = n_calls = 0
    status, final, accepted = None, None, False
    max_steps, extended = spec.max_steps, False
    n_handoffs = 0
    step = 0
    while step < max_steps:
        step += 1
        ctx.step = step
        try:
            msg = brain.next_message(messages, schemas)
        except BrainError as exc:
            trace.add("error", step, text=f"cerveau indisponible : {exc}")
            status = "BRAIN_ERROR"
            break
        if isinstance(brain, FallbackBrain) and len(brain.handoffs) > n_handoffs:
            for r in brain.handoffs[n_handoffs:]:
                trace.add("handoff", step, reason=r)
            n_handoffs = len(brain.handoffs)
        clean = {k: v for k, v in msg.items() if k in ("role", "content", "tool_calls", "reasoning")}
        clean.setdefault("content", "")
        for c in clean.get("tool_calls") or []:          # arguments illisibles : on garde une trace JSON valide
            try:                                         # (certaines API refusent un historique au JSON invalide)
                json.loads(c["function"]["arguments"] or "{}")
            except (json.JSONDecodeError, TypeError):
                c["function"]["arguments"] = json.dumps({"_invalid_json": str(c["function"]["arguments"])[:200]})
        messages.append(clean)
        trace.add("thought", step, text=(msg.get("content") or msg.get("reasoning") or "").strip(),
                  model=msg.get("_model"), latency_s=msg.get("_latency_s"))

        calls = msg.get("tool_calls") or []
        if not calls:
            nudges += 1
            if nudges > 3:
                status = "NO_ACTION"
                break
            text = NUDGE.format(final=final_name)
            messages.append({"role": "user", "content": text})
            trace.add("nudge", step, text=text)
            continue

        for call in calls:
            name, raw = call["function"]["name"], call["function"]["arguments"]
            try:
                shown = json.loads(raw) if isinstance(raw, str) else raw
            except json.JSONDecodeError:
                shown = {"_raw": str(raw)[:200]}
            trace.add("tool_call", step, name=name, args=shown, id=call["id"])
            n_calls += 1
            key = _canon(name, raw)
            if key in cache and name not in finals:
                prev_step, prev = cache[key]
                res = {"note": f"appel identique déjà effectué au tour {prev_step} : résultat réutilisé, "
                               f"passe à l'étape suivante de l'enquête", **prev}
                meta = {"ok": True, "latency_ms": 0.0}
            else:
                res, meta = spec.toolbox.execute(name, raw, ctx)
                if name not in finals and "error" not in res:
                    cache[key] = (step, res)
            shown_res = compact({k: v for k, v in res.items() if k != "report_md"}, spec.observation_max_list)
            messages.append({"role": "tool", "tool_call_id": call["id"], "name": name,
                             "content": json.dumps(shown_res, ensure_ascii=False, default=str)})
            trace.add("observation", step, name=name, ok=meta.get("ok"), latency_ms=meta.get("latency_ms"),
                      summary=_summary(name, res), result=shown_res)
            if name in finals:
                if res.get("accepted"):
                    trace.add("validation", step, accepted=True)
                    final, accepted, status = res, True, res.get("status", "ACCEPTED")
                else:
                    repairs += 1
                    trace.add("validation", step, accepted=False, errors=res.get("errors") or res.get("error"))
                    if repairs > spec.max_repairs:
                        if isinstance(brain, FallbackBrain) and brain.active is brain.primary:
                            brain.handoff(f"{repairs} soumissions refusées par le validateur")
                        else:
                            status = "REJECTED_BY_VALIDATOR"
        if final is not None or status:
            break
        if step >= max_steps and not extended and isinstance(brain, FallbackBrain) and brain.active is brain.primary:
            brain.handoff(f"budget de {max_steps} tours épuisé")
            max_steps += 12
            extended = True
    if status is None:
        status = "BUDGET_EXCEEDED"
    if isinstance(brain, FallbackBrain) and len(brain.handoffs) > n_handoffs:
        for r in brain.handoffs[n_handoffs:]:
            trace.add("handoff", step, reason=r)
    trace.add("final", step, status=status if accepted else f"{status} → HUMAN_REVIEW")
    trace.meta = {"status": status, "accepted": accepted, "agent_id": spec.agent_id,
                  "ideas": spec.toolbox.ideas()}
    trace.artifacts = list(ctx.state.get("artifacts", []))   # ex. graphe causal SVG, dossier d'incident
    trace.brain = brain.name                     # inclut l'éventuel repli (« LLM … → repli expert »)
    res = AgentResult(status=status, accepted=accepted, final=final, messages=messages, trace=trace, ledger=ledger,
                      brain=brain.name, steps=step, tool_calls=n_calls, repairs=repairs,
                      handoffs=list(getattr(brain, "handoffs", [])), duration_s=round(time.time() - t0, 2))
    if save_trace:
        slug = slug or f"{spec.agent_id}_{int(t0)}"
        _, res.trace_html = trace.save(TRACE_DIR, slug, (final or {}).get("report_md"))
    if verbose:
        tag = "✓ ACCEPTÉ" if accepted else "⚠ non accepté → revue humaine"
        print(f"  ■ {tag} · statut={status} · {n_calls} appels d'outils · {step} tours · "
              f"{repairs} auto-correction(s) · {res.duration_s} s")
        if res.trace_html:
            print(f"    trace : {res.trace_html}")
    return res
