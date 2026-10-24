"""Les « cerveaux » interchangeables d'un agent.

Un cerveau reçoit la conversation (format OpenAI : system / user / assistant(tool_calls) / tool)
et renvoie le prochain message assistant : une courte réflexion + un ou plusieurs appels d'outils.

  • LLMBrain     : un vrai LLM (OpenAI gpt-4.1-mini, Groq gpt-oss, Ollama qwen2.5…) — function calling natif
                   ou protocole JSON (pour les modèles sans function calling, ex. modèle fine-tuné)
  • HFLocalBrain : notre modèle FINE-TUNÉ (Qwen2.5 + adaptateur LoRA) chargé localement → finetune/hf_brain.py
  • ExpertBrain  : la procédure experte écrite à la main (politique déterministe). Sert :
                   1) de repli quand aucun LLM n'est disponible, 2) de PROFESSEUR pour générer
                   le jeu de fine-tuning, 3) de référence dans le benchmark.
  • FallbackBrain: LLM d'abord ; si le LLM tombe (réseau, quota, sorties invalides répétées),
                   l'expert REPREND la même conversation là où elle en est (handoff tracé).
"""
from __future__ import annotations

import json
import re
import uuid
from typing import Callable

from llm import parse_json_loose


class BrainError(Exception):
    """Le cerveau ne peut plus produire d'action exploitable (déclenche le repli)."""


class Brain:
    name = "brain"
    kind = "abstract"

    def next_message(self, messages: list[dict], tools: list[dict]) -> dict:
        raise NotImplementedError


def new_call_id() -> str:
    return "call_" + uuid.uuid4().hex[:12]


def make_call(name: str, args: dict) -> dict:
    return {"id": new_call_id(), "type": "function",
            "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}


# ─────────────────────────────────────────────────────────────────────────────────────────
class LLMBrain(Brain):
    kind = "llm"

    def __init__(self, client, mode: str = "native", temperature: float = 0.0) -> None:
        self.client, self.mode, self.temperature = client, mode, temperature

    @property
    def name(self) -> str:
        return f"LLM {self.client.name} ({'function calling natif' if self.mode == 'native' else 'protocole JSON'})"

    def next_message(self, messages, tools):
        try:
            if self.mode == "native":
                return self.client.chat(messages, tools=tools, temperature=self.temperature)
            return self._json_mode(messages, tools)
        except BrainError:
            raise
        except Exception as exc:  # noqa: BLE001 — réseau, quota, modèle retiré… → repli
            raise BrainError(f"{exc.__class__.__name__}: {str(exc)[:200]}") from exc

    def _json_mode(self, messages, tools):
        msgs = to_json_protocol(messages, tools)
        res = self.client.chat(msgs, tools=None, temperature=self.temperature)
        return parse_json_action(res.get("content", ""), extra={k: v for k, v in res.items() if k.startswith("_")})


JSON_PROTOCOL = """
## Protocole de réponse (OBLIGATOIRE)
Tu n'as pas d'appel de fonction natif : réponds UNIQUEMENT par un objet JSON de la forme
{"thought": "<raisonnement court, 1-2 phrases>", "tool_calls": [{"name": "<outil>", "arguments": {...}}]}
Tu peux mettre plusieurs appels dans "tool_calls". Pour conclure, appelle l'outil final.
## Outils disponibles (JSON Schema des arguments)
"""


def to_json_protocol(messages: list[dict], tools: list[dict]) -> list[dict]:
    """Convertit une conversation « function calling » en conversation texte (modèles sans tools)."""
    catalog = "\n".join(f"- {t['function']['name']}: {t['function']['description']}\n  arguments: "
                        f"{json.dumps(t['function']['parameters'], ensure_ascii=False)}" for t in tools)
    out = []
    for m in messages:
        if m["role"] == "system":
            out.append({"role": "system", "content": m["content"] + "\n" + JSON_PROTOCOL + catalog})
        elif m["role"] == "assistant":
            calls = [{"name": c["function"]["name"], "arguments": json.loads(c["function"]["arguments"] or "{}")}
                     for c in m.get("tool_calls", [])]
            out.append({"role": "assistant", "content": json.dumps({"thought": m.get("content", ""),
                                                                    "tool_calls": calls}, ensure_ascii=False)})
        elif m["role"] == "tool":
            out.append({"role": "user", "content": f"OBSERVATION ({m.get('name', 'outil')}) : {m['content']}"})
        else:
            out.append({"role": m["role"], "content": m["content"]})
    return out


def parse_json_action(text: str, extra: dict | None = None) -> dict:
    """Texte JSON {"thought", "tool_calls"} → message assistant normalisé."""
    try:
        data = parse_json_loose(text)
    except ValueError:
        return {"role": "assistant", "content": text[:500], **(extra or {})}     # pas d'outil → relance
    calls = data.get("tool_calls") or ([data] if "name" in data and "arguments" in data else [])
    msg = {"role": "assistant", "content": str(data.get("thought", ""))[:800], **(extra or {})}
    norm = []
    for c in calls:
        if isinstance(c, dict) and c.get("name"):
            args = c.get("arguments", {})
            norm.append(make_call(c["name"], args if isinstance(args, dict) else parse_json_loose(str(args))))
    if norm:
        msg["tool_calls"] = norm
    return msg


# Format Qwen2.5 / Hermes : <tool_call>{"name": ..., "arguments": {...}}</tool_call>
TOOL_CALL_RE = re.compile(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", re.S)


def parse_hermes_tool_calls(text: str) -> dict:
    calls = []
    for blob in TOOL_CALL_RE.findall(text):
        try:
            d = json.loads(blob)
            calls.append(make_call(d["name"], d.get("arguments", {})))
        except (json.JSONDecodeError, KeyError):
            continue
    thought = TOOL_CALL_RE.sub("", text).strip()
    msg = {"role": "assistant", "content": thought[:800]}
    if calls:
        msg["tool_calls"] = calls
    return msg


# ─────────────────────────────────────────────────────────────────────────────────────────
class ExpertBrain(Brain):
    """Politique experte : fonction (messages) → message assistant. Sans état : elle relit
    la conversation à chaque tour, donc elle peut reprendre un épisode commencé par un LLM."""
    kind = "expert"

    def __init__(self, policy: Callable[[list[dict]], dict], name: str) -> None:
        self.policy, self.name = policy, name

    def next_message(self, messages, tools):
        return self.policy(messages)


class FallbackBrain(Brain):
    kind = "fallback"

    def __init__(self, primary: Brain, secondary: Brain, max_invalid: int = 2) -> None:
        self.primary, self.secondary, self.max_invalid = primary, secondary, max_invalid
        self.active, self.handoffs, self._invalid = primary, [], 0

    @property
    def name(self) -> str:
        return self.primary.name if not self.handoffs else f"{self.primary.name} → repli {self.secondary.name}"

    def handoff(self, reason: str) -> None:
        if self.active is self.primary:
            self.active = self.secondary
            self.handoffs.append(reason)

    def next_message(self, messages, tools):
        if self.active is self.primary:
            try:
                msg = self.primary.next_message(messages, tools)
                self._invalid = 0 if msg.get("tool_calls") else self._invalid + 1
                if self._invalid > self.max_invalid:
                    self.handoff(f"{self._invalid} réponses sans appel d'outil")
                    return self.secondary.next_message(messages, tools)
                return msg
            except BrainError as exc:
                self.handoff(str(exc))
        return self.secondary.next_message(messages, tools)


# ─────────────────────────────────────────────────────────────────────────────────────────
class ConversationView:
    """Lecture structurée d'une conversation (utilisée par les politiques expertes)."""

    def __init__(self, messages: list[dict]) -> None:
        self.messages = messages
        self.task = next((m["content"] for m in messages if m["role"] == "user"), "")
        calls = {}
        for m in messages:
            for c in m.get("tool_calls", []) or []:
                try:
                    args = json.loads(c["function"]["arguments"] or "{}")
                except json.JSONDecodeError:
                    args = {}
                calls[c["id"]] = (c["function"]["name"], args)
        self.results: list[tuple[str, dict, dict]] = []
        for m in messages:
            if m["role"] == "tool" and m.get("tool_call_id") in calls:
                name, args = calls[m["tool_call_id"]]
                try:
                    res = json.loads(m["content"])
                except json.JSONDecodeError:
                    res = {"raw": m["content"]}
                self.results.append((name, args, res))

    def called(self, name: str, **match) -> bool:
        """Vrai si l'outil a été appelé AVEC SUCCÈS (une erreur d'arguments ne compte pas)."""
        return any(n == name and "error" not in r and all(a.get(k) == v for k, v in match.items())
                   for n, a, r in self.results)

    def attempted(self, name: str) -> bool:
        """Vrai si l'outil a été appelé, même en erreur (évite de le rappeler en boucle)."""
        return any(n == name for n, _, _ in self.results)

    def ok_results(self, name: str) -> list[tuple[dict, dict]]:
        return [(a, r) for n, a, r in self.results if n == name and "error" not in r]

    def last(self, name: str) -> dict | None:
        """Dernier résultat RÉUSSI de l'outil (les observations d'erreur sont ignorées)."""
        res = [r for n, _, r in self.results if n == name and "error" not in r]
        return res[-1] if res else None

    def last_final_feedback(self) -> dict | None:
        """Dernier retour de l'outil final (pour la boucle d'auto-correction)."""
        for n, _, r in reversed(self.results):
            if n.startswith("submit_"):
                return r
        return None
