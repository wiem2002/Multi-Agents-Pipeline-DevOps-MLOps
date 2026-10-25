"""Client LLM commun (A2 & A6) — API compatible OpenAI : OpenAI, Groq, Ollama, Gemini, Mistral…

Configuration (une seule fois, dans le terminal) :
    OpenAI (recommandé)   : export LLM_PROVIDER=openai  OPENAI_API_KEY=sk-...  LLM_MODEL=gpt-4.1-mini
    Groq (gratuit, mais quotas très bas) : export LLM_PROVIDER=groq   GROQ_API_KEY=gsk_...
    Ollama (local)        : export LLM_PROVIDER=ollama  (après `ollama pull qwen2.5:7b`)
    Gemini                : export LLM_PROVIDER=gemini  GEMINI_API_KEY=...
    OpenAI                : export LLM_PROVIDER=openai  OPENAI_API_KEY=sk-...
    Windows PowerShell    : $env:LLM_PROVIDER="openai"; $env:OPENAI_API_KEY="sk-..."
Surcharges possibles : LLM_MODEL=..., LLM_BASE_URL=...
Le plus simple : copier .env.example en .env et y mettre la clé (fichier ignoré par git).

⚠ Correction v4 : `llama-3.3-70b-versatile` a été retiré par Groq le 16/08/2026 → c'est l'erreur 404
  vue dans la v3 (le LLM n'avait donc jamais tourné). Les modèles par défaut sont maintenant
  `openai/gpt-oss-120b` puis `openai/gpt-oss-20b` ; si un modèle renvoie 404, le client essaie le suivant.
⚠ v5.1 : le compte Groq gratuit plafonne les jetons par jour ; un benchmark (≈ 30 épisodes de 10 à 18 appels
  d'outils) l'épuise vite → repli expert en silence. Recommandé : OpenAI gpt-4.1-mini (payant, quelques dollars
  pour tous les benchmarks). Un quota JOURNALIER épuisé arrête désormais le client net (message clair) au lieu
  d'attendre des dizaines de minutes ; les paramètres refusés par certains modèles (temperature,
  max_tokens → max_completion_tokens) sont adaptés automatiquement.

Deux usages :
  • chat(messages, tools)  → appel d'OUTILS natif (function calling OpenAI) : cerveau des agents A2 / A6
  • chat_json(system, user) → sortie JSON imposée (ancien usage des démos v3, conservé)
"""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field

# fournisseur → (URL, variable de clé, modèles candidats dans l'ordre de préférence)
PROVIDERS: dict[str, tuple[str, str | None, list[str]]] = {
    "groq":    ("https://api.groq.com/openai/v1", "GROQ_API_KEY",
                ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"]),
    "ollama":  ("http://localhost:11434/v1", None, ["qwen2.5:7b", "llama3.1"]),
    "gemini":  ("https://generativelanguage.googleapis.com/v1beta/openai/", "GEMINI_API_KEY",
                ["gemini-2.5-flash", "gemini-flash-latest"]),
    "openai":  ("https://api.openai.com/v1", "OPENAI_API_KEY", ["gpt-4.1-mini", "gpt-5-mini", "gpt-4o-mini"]),
    "mistral": ("https://api.mistral.ai/v1", "MISTRAL_API_KEY", ["mistral-small-latest"]),
    # doublure de test (tests/mock_llm_server.py) : PAS un LLM, rejoue la politique experte
    "mock":    ("http://127.0.0.1:8765/v1", None, ["mock-expert"]),
}


@dataclass
class LLMResult:
    data: dict
    model: str
    latency_s: float
    raw: str


@dataclass
class LLMStats:
    calls: int = 0
    prompt_tokens: int = 0
    cached_tokens: int = 0
    completion_tokens: int = 0
    latency_s: float = 0.0
    model_switches: list[str] = field(default_factory=list)


class LLMClient:
    def __init__(self, provider: str, base_url: str, api_key: str, models: list[str]) -> None:
        from openai import OpenAI
        self.provider, self.models = provider, list(models)
        self.model = self.models[0]
        self.client = OpenAI(base_url=base_url, api_key=api_key or "not-needed", timeout=90, max_retries=0)
        self.stats = LLMStats()

    @property
    def name(self) -> str:
        return f"{self.provider}:{self.model}"

    # ── appel bas niveau avec repli de modèle (404) et attente sur quota (429) ──────────────
    def _create(self, **kw):
        from openai import APIConnectionError, NotFoundError, RateLimitError, BadRequestError
        attempts = 0
        while True:
            attempts += 1
            t0 = time.time()
            try:
                resp = self.client.chat.completions.create(model=self.model, **kw)
                self.stats.calls += 1
                self.stats.latency_s += time.time() - t0
                if getattr(resp, "usage", None):
                    self.stats.prompt_tokens += resp.usage.prompt_tokens or 0
                    self.stats.completion_tokens += resp.usage.completion_tokens or 0
                    details = getattr(resp.usage, "prompt_tokens_details", None)
                    self.stats.cached_tokens += (getattr(details, "cached_tokens", 0) or 0) if details else 0
                _record_usage(self)
                return resp, time.time() - t0
            except NotFoundError:
                # modèle retiré / inaccessible → candidat suivant (cas réel de la v3 : llama-3.3-70b retiré)
                idx = self.models.index(self.model)
                if idx + 1 >= len(self.models):
                    raise
                self.stats.model_switches.append(f"{self.model} → {self.models[idx + 1]} (404)")
                self.model = self.models[idx + 1]
            except BadRequestError as exc:
                # paramètres refusés selon le modèle : on adapte et on retente (une fois par paramètre)
                msg = str(exc).lower()
                if "max_tokens" in msg and "max_tokens" in kw:              # gpt-5 / o-series
                    kw["max_completion_tokens"] = kw.pop("max_tokens")
                    continue
                if "temperature" in msg and "temperature" in kw:            # modèles de raisonnement
                    kw.pop("temperature")
                    continue
                if "response_format" in kw and attempts <= 3:
                    kw.pop("response_format")
                    continue
                raise exc
            except RateLimitError as exc:
                msg = str(exc).lower()
                if "insufficient_quota" in msg or "exceeded your current quota" in msg:
                    raise QuotaExhausted("crédit OpenAI épuisé ou carte non ajoutée (platform.openai.com → Billing)") from exc
                wait = _retry_after(exc) or min(2 ** attempts, 20)
                if "per day" in msg or "tpd" in msg or "rpd" in msg or wait > 90:
                    raise QuotaExhausted(f"quota JOURNALIER atteint chez {self.provider} (réessayer dans "
                                         f"{int(wait // 60)} min, ou changer de fournisseur)") from exc
                if attempts > 6:
                    raise
                time.sleep(wait)
            except APIConnectionError:
                if attempts > 2:
                    raise
                time.sleep(1.5 * attempts)

    # ── function calling natif : utilisé par le runtime des agents ─────────────────────────
    def chat(self, messages: list[dict], tools: list[dict] | None = None, temperature: float = 0.0,
             tool_choice: str = "auto", max_tokens: int = 2048) -> dict:
        kw = dict(messages=_clean_messages(messages), temperature=temperature, max_tokens=max_tokens)
        if tools:
            kw |= dict(tools=tools, tool_choice=tool_choice)
        resp, latency = self._create(**kw)
        m = resp.choices[0].message
        out = {"role": "assistant", "content": m.content or ""}
        reasoning = getattr(m, "reasoning", None) or getattr(m, "reasoning_content", None)
        if reasoning:
            out["reasoning"] = str(reasoning)[:2000]
        if m.tool_calls:
            out["tool_calls"] = [{"id": tc.id, "type": "function",
                                  "function": {"name": tc.function.name, "arguments": tc.function.arguments or "{}"}}
                                 for tc in m.tool_calls]
        out["_latency_s"] = round(latency, 2)
        out["_model"] = self.name
        return out

    # ── sortie JSON imposée (démos v3) ────────────────────────────────────────────────────
    def chat_json(self, system: str, user: str, few_shot: list[tuple[str, str]] | None = None,
                  temperature: float = 0.0) -> LLMResult:
        messages = [{"role": "system", "content": system}]
        for q, a in few_shot or []:
            messages += [{"role": "user", "content": q}, {"role": "assistant", "content": a}]
        messages.append({"role": "user", "content": user})
        last_err = None
        for _ in range(2):
            resp, latency = self._create(messages=messages, temperature=temperature,
                                         response_format={"type": "json_object"})
            raw = resp.choices[0].message.content or ""
            try:
                return LLMResult(parse_json_loose(raw), self.name, round(latency, 2), raw)
            except ValueError as exc:
                last_err = exc
                messages.append({"role": "user", "content": "Ta réponse n'était pas du JSON valide. Réponds UNIQUEMENT en JSON."})
        raise ValueError(f"JSON invalide après 2 tentatives : {last_err}")


class QuotaExhausted(RuntimeError):
    """Quota épuisé (jour / crédit) : inutile d'attendre ou de réessayer."""


# usage cumulé de tous les clients du processus (benchmark : coût estimé)
USAGE = {"calls": 0, "prompt_tokens": 0, "cached_tokens": 0, "completion_tokens": 0, "model": None}

# prix publics en $ par million de jetons (entrée, entrée en cache, sortie) — indicatif, à vérifier sur openai.com
PRICES = {"gpt-4.1-mini": (0.40, 0.10, 1.60), "gpt-4o-mini": (0.15, 0.075, 0.60), "gpt-5-mini": (0.25, 0.025, 2.00)}


def _record_usage(client: "LLMClient") -> None:
    s = client.stats
    prev = getattr(client, "_usage_prev", (0, 0, 0, 0))
    cur = (s.calls, s.prompt_tokens, s.cached_tokens, s.completion_tokens)
    for k, a, b in zip(("calls", "prompt_tokens", "cached_tokens", "completion_tokens"), cur, prev):
        USAGE[k] += a - b
    client._usage_prev = cur
    USAGE["model"] = client.model


def usage_summary() -> dict:
    """Jetons consommés depuis le début du processus + coût estimé (si le prix du modèle est connu)."""
    out = dict(USAGE)
    price = next((v for k, v in PRICES.items() if out["model"] and out["model"].startswith(k)), None)
    if price:
        fresh = out["prompt_tokens"] - out["cached_tokens"]
        out["cost_usd_estimate"] = round((fresh * price[0] + out["cached_tokens"] * price[1]
                                          + out["completion_tokens"] * price[2]) / 1e6, 3)
    return out


def _retry_after(exc) -> float | None:
    try:
        h = exc.response.headers
        if h.get("retry-after"):
            return float(h["retry-after"])
    except Exception:  # noqa: BLE001
        pass
    m = re.search(r"try again in (?:(\d+)h)?(?:(\d+)m)?(?:([\d.]+)s)?", str(exc))
    if not m or not any(m.groups()):
        return None
    h, mi, se = (float(g) if g else 0.0 for g in m.groups())
    return h * 3600 + mi * 60 + se + 0.5


def _clean_messages(messages: list[dict]) -> list[dict]:
    """Retire les champs internes (préfixés _ ou 'reasoning') avant l'envoi à l'API."""
    out = []
    for m in messages:
        c = {k: v for k, v in m.items() if not k.startswith("_") and k != "reasoning"}
        if c.get("role") == "tool":
            c = {k: c[k] for k in ("role", "tool_call_id", "content") if k in c}
        if c.get("role") == "assistant" and c.get("tool_calls") and not c.get("content"):
            c["content"] = ""
        out.append(c)
    return out


def parse_json_loose(raw: str) -> dict:
    """JSON strict, sinon premier objet {...} trouvé dans le texte (modèles bavards)."""
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pass
    m = re.search(r"\{.*\}", raw, re.S)
    if m:
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError as exc:
            raise ValueError(str(exc)) from exc
    raise ValueError("aucun objet JSON dans la réponse")


def get_llm(verbose: bool = True) -> LLMClient | None:
    """Renvoie un client configuré, ou None (les agents basculent alors sur le cerveau expert)."""
    from common import load_dotenv            # lit .env (LLM_PROVIDER, OPENAI_API_KEY…) s'il existe
    load_dotenv()
    provider = os.getenv("LLM_PROVIDER", "").lower()
    if not provider:                                   # auto-détection par clé présente
        provider = next((p for p, (_, k, _) in PROVIDERS.items() if k and os.getenv(k)), "")
    if not provider:
        if verbose:
            print("   ⚠ LLM non configuré (voir llm.py : LLM_PROVIDER + clé API) → cerveau expert déterministe")
        return None
    if provider not in PROVIDERS:
        print(f"   ⚠ fournisseur LLM inconnu : {provider}")
        return None
    base, key_env, models = PROVIDERS[provider]
    base = os.getenv("LLM_BASE_URL", base)
    if os.getenv("LLM_MODEL"):
        models = [os.getenv("LLM_MODEL")] + [m for m in models if m != os.getenv("LLM_MODEL")]
    key = os.getenv(key_env, "") if key_env else os.getenv("LLM_API_KEY", "")
    if key_env and not key:
        print(f"   ⚠ {key_env} manquante pour {provider} → cerveau expert déterministe")
        return None
    try:
        return LLMClient(provider, base, key, models)
    except ImportError:
        print("   ⚠ paquet `openai` absent (pip install openai) → cerveau expert déterministe")
        return None
