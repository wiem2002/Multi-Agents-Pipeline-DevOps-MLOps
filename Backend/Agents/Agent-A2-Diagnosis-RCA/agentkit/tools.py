"""Outils = les FONCTIONS des démos v3, exposées au cerveau LLM avec un contrat strict.

Un outil, c'est :
  • un nom + une description (ce que le LLM lit pour décider QUAND l'appeler)
  • un schéma d'arguments Pydantic → converti en JSON Schema (function calling OpenAI)
  • une fonction Python déterministe (Drain3, LSTM, PSI, Poisson, NetworkX…) qui fait le vrai calcul
  • des garde-fous : validation des arguments, erreurs renvoyées comme observation (le LLM peut corriger),
    mesure de latence, enregistrement dans le registre de preuves et dans le journal d'audit.

Le LLM ne calcule rien lui-même : il CHOISIT les outils, lit leurs résultats et rédige.
"""
from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from pydantic import BaseModel, ValidationError


@dataclass
class Tool:
    name: str
    description: str
    args_model: type[BaseModel]
    fn: Callable[[Any, "ToolContext"], dict]
    final: bool = False             # outil de conclusion (submit_*) : termine l'épisode s'il est accepté
    read_only: bool = True          # aucun outil A2/A6 ne modifie la production
    category: str = "analysis"      # analysis | memory | knowledge | collaboration | final
    idea: str = ""                  # idée Selected/Backup que l'outil implémente (ex. "S01", "B02")

    def schema(self) -> dict:
        params = inline_refs(self.args_model.model_json_schema())
        return {"type": "function",
                "function": {"name": self.name, "description": self.description, "parameters": params}}


def tool(name: str, description: str, args: type[BaseModel], final: bool = False, category: str = "analysis",
         idea: str = ""):
    """Décorateur : transforme une fonction Python en outil appelable par le LLM."""
    def wrap(fn):
        return Tool(name=name, description=description, args_model=args, fn=fn, final=final,
                    category="final" if final else category, idea=idea)
    return wrap


def inline_refs(schema: dict) -> dict:
    """JSON Schema Pydantic → schéma autonome (sans $defs/$ref ni titres) : plus court, accepté partout."""
    defs = schema.get("$defs", {})

    def resolve(node):
        if isinstance(node, dict):
            if "$ref" in node:
                return resolve(defs[node["$ref"].split("/")[-1]])
            return {k: resolve(v) for k, v in node.items() if k not in ("$defs", "title")}
        if isinstance(node, list):
            return [resolve(x) for x in node]
        return node
    out = resolve(schema)
    out.setdefault("properties", {})
    return out


@dataclass
class ToolContext:
    """Ce que les outils partagent pendant UN épisode d'agent."""
    agent_id: str
    ledger: Any                      # agentkit.ledger.EvidenceLedger
    bus: Any = None                  # agentkit.bus.AgentBus (collaboration inter-agents)
    services: dict = field(default_factory=dict)   # accès aux données (incidents, monde simulé, KB…)
    state: dict = field(default_factory=dict)      # mémoire de travail libre (ex. dernier classement)
    audit_path: Path | None = None
    step: int = 0


class ToolBox:
    def __init__(self, tools: list[Tool]) -> None:
        self.tools = {t.name: t for t in tools}

    def schemas(self) -> list[dict]:
        return [t.schema() for t in self.tools.values()]

    def names(self) -> list[str]:
        return list(self.tools)

    def ideas(self) -> dict[str, str]:
        return {n: t.idea for n, t in self.tools.items() if t.idea}

    def final_names(self) -> set[str]:
        return {n for n, t in self.tools.items() if t.final}

    def execute(self, name: str, raw_args: str | dict | None, ctx: ToolContext) -> tuple[dict, dict]:
        """Exécute un appel d'outil. Ne lève JAMAIS : toute erreur devient une observation lisible
        par le LLM (il peut alors corriger ses arguments au tour suivant)."""
        t0 = time.time()
        meta = {"tool": name, "ok": False}
        if name not in self.tools:
            res = {"error": f"outil inconnu '{name}'", "available_tools": self.names()}
            return self._done(res, meta, t0, ctx, raw_args)
        t = self.tools[name]
        try:
            args = raw_args if isinstance(raw_args, dict) else json.loads(raw_args or "{}")
        except json.JSONDecodeError as exc:
            res = {"error": f"arguments JSON invalides : {exc}", "hint": "renvoie un objet JSON valide"}
            return self._done(res, meta, t0, ctx, raw_args)
        if isinstance(args, dict) and "_invalid_json" in args:
            res = {"error": f"arguments JSON invalides : {args['_invalid_json'][:120]}",
                   "hint": "renvoie un objet JSON valide conforme au schéma"}
            return self._done(res, meta, t0, ctx, args)
        try:
            parsed = t.args_model.model_validate(args)
        except ValidationError as exc:
            errs = [f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:5]]
            res = {"error": "arguments invalides", "details": errs,
                   "expected_schema": t.schema()["function"]["parameters"]}
            return self._done(res, meta, t0, ctx, args)
        try:
            res = t.fn(parsed, ctx)
            meta["ok"] = "error" not in res
        except Exception as exc:  # noqa: BLE001 — l'erreur est rendue au LLM, pas cachée
            res = {"error": f"{exc.__class__.__name__}: {str(exc)[:200]}"}
        # les retours de l'outil final (erreurs du validateur) ne comptent PAS comme preuves observées
        if ctx.ledger is not None and meta["ok"] and not t.final:
            ctx.ledger.register(name, args, res, step=ctx.step)
        return self._done(res, meta, t0, ctx, args)

    def _done(self, res, meta, t0, ctx, args):
        meta["latency_ms"] = round(1000 * (time.time() - t0), 1)
        if ctx.audit_path is not None:                     # Gouvernance & Audit (service transverse)
            ctx.audit_path.parent.mkdir(parents=True, exist_ok=True)
            entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "agent": ctx.agent_id,
                     "step": ctx.step, "tool": meta["tool"], "ok": meta["ok"], "latency_ms": meta["latency_ms"],
                     "args_sha1": hashlib.sha1(json.dumps(args, sort_keys=True, default=str).encode()).hexdigest()[:12],
                     "read_only": True}
            with open(ctx.audit_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return res, meta


def compact(obj: Any, max_list: int = 8, max_str: int = 300) -> Any:
    """Réduit une observation avant de la donner au LLM (économie de contexte / de tokens)."""
    if isinstance(obj, dict):
        return {k: compact(v, max_list, max_str) for k, v in obj.items()}
    if isinstance(obj, list):
        out = [compact(v, max_list, max_str) for v in obj[:max_list]]
        if len(obj) > max_list:
            out.append(f"… {len(obj) - max_list} élément(s) supplémentaire(s) omis")
        return out
    if isinstance(obj, str) and len(obj) > max_str:
        return obj[:max_str] + "…"
    if isinstance(obj, float):
        return round(obj, 4)
    return obj
