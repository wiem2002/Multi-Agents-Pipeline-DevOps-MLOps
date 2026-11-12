"""Fournisseur d'inférence LLM pour l'agent A7 (NexOps / BO07).

Définit l'interface standardisée LLMProvider et ses implémentations :
- NoneLLMProvider : par défaut, aucun appel externe ; repli déterministe expert ancré.
- OpenAIProvider : inférence via OpenAI gpt-4.1-mini avec cache disque, masquage des secrets et repli statique.
- LocalQwenProvider : inférence locale Qwen2.5-1.5B-Instruct + LoRA.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, List, Optional


# --------------------------------------------------------------------------- #
# MASQUAGE DES SECRETS (Sécurité et conformité)
# --------------------------------------------------------------------------- #
SECRET_PATTERNS = [
    # Clés GitHub
    (re.compile(r"ghp_[a-zA-Z0-9]{20,}", re.IGNORECASE), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"github_pat_[a-zA-Z0-9_]{30,}", re.IGNORECASE), "[REDACTED_GH_PAT]"),
    # Clés OpenAI
    (re.compile(r"sk-[a-zA-Z0-9_-]{20,}", re.IGNORECASE), "[REDACTED_OPENAI_KEY]"),
    # Clés AWS
    (re.compile(r"AKIA[0-9A-Z]{16}"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"(?i)aws_secret_access_key\s*[:=]\s*[^\s]+"), "aws_secret_access_key=[REDACTED_AWS_SECRET]"),
    # Mots de passe, tokens et clés secrètes génériques
    (
        re.compile(r"(?i)(password|passwd|secret|token|api_key|apikey)\s*[:=]\s*['\"]?([^\s'\"`]+)['\"]?"),
        r"\1=[REDACTED_CREDENTIAL]",
    ),
    # Clés privées PEM
    (
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
        "[REDACTED_PRIVATE_KEY]",
    ),
]


def redact_secrets(text: str) -> str:
    """Neutralise et masque tout secret sensible détecté dans le texte avant envoi au LLM."""
    if not text:
        return ""
    redacted = text
    for pattern, repl in SECRET_PATTERNS:
        redacted = pattern.sub(repl, redacted)
    return redacted


# --------------------------------------------------------------------------- #
# INTERFACE ABSTRAITE
# --------------------------------------------------------------------------- #
class LLMProvider(ABC):
    """Interface abstraite pour les fournisseurs de modèles de langage."""

    @abstractmethod
    def generate(
        self,
        messages: List[Dict[str, str]],
        max_new_tokens: int = 400,
        timeout: float = 20.0,
    ) -> str:
        """Génère une réponse textuelle à partir d'une liste de messages.

        Args:
            messages: Liste de dictionnaires avec 'role' et 'content'.
            max_new_tokens: Nombre maximal de tokens à générer.
            timeout: Délai d'attente maximal en secondes.

        Returns:
            La chaîne textuelle générée (idéalement JSON).
        """
        pass


class NoneLLMProvider(LLMProvider):
    """Fournisseur par défaut : aucun LLM n'est sollicité.

    Déclenche explicitement RuntimeError avec fallback_reason pour router
    directement vers le moteur de synthèse déterministe ancrée (static_rule).
    """

    def __init__(self, fallback_reason: str = "no_llm_configured"):
        self.fallback_reason = fallback_reason

    def generate(
        self,
        messages: List[Dict[str, str]],
        max_new_tokens: int = 400,
        timeout: float = 20.0,
    ) -> str:
        raise RuntimeError(self.fallback_reason)


class OpenAIProvider(LLMProvider):
    """Fournisseur d'inférence via OpenAI (ex: gpt-4.1-mini) avec cache disque et masquage des secrets."""

    def __init__(
        self,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout: Optional[float] = None,
        temperature: Optional[float] = None,
        cache_dir: Optional[Path] = None,
    ):
        self.model = model or os.getenv("OPENAI_MODEL", "gpt-4.1-mini").strip()
        self.api_key = api_key or os.getenv("OPENAI_API_KEY", "").strip()
        self.timeout = float(timeout or os.getenv("LLM_TIMEOUT", "20"))
        self.temperature = float(temperature or os.getenv("LLM_TEMPERATURE", "0.2"))
        self.cache_dir = cache_dir or (Path(__file__).parent.parent / "data" / "llm_cache")
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        if not self.api_key or not self.api_key.startswith("sk-"):
            raise ValueError("missing_or_invalid_api_key")

    def _cache_key(self, messages: List[Dict[str, str]], max_new_tokens: int) -> str:
        """Calcule un hachage SHA-256 unique pour l'entrée et les hyperparamètres."""
        payload = {
            "model": self.model,
            "messages": messages,
            "max_new_tokens": max_new_tokens,
            "temperature": self.temperature,
        }
        raw_bytes = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(raw_bytes).hexdigest()

    def generate(
        self,
        messages: List[Dict[str, str]],
        max_new_tokens: int = 400,
        timeout: float = 20.0,
    ) -> str:
        """Appel OpenAI avec vérification du cache disque et masquage des secrets."""
        # 1. Masquage préalable de tous les secrets dans les messages
        sanitized_messages = []
        for msg in messages:
            sanitized_messages.append({
                "role": msg.get("role", "user"),
                "content": redact_secrets(msg.get("content", "")),
            })

        # 2. Vérification du cache disque (déduplication / économie d'appels)
        effective_timeout = timeout if timeout > 0 else self.timeout
        cache_key = self._cache_key(sanitized_messages, max_new_tokens)
        cache_file = self.cache_dir / f"{cache_key}.json"

        if cache_file.exists():
            try:
                cached_data = json.loads(cache_file.read_text(encoding="utf-8"))
                if "response" in cached_data:
                    return cached_data["response"]
            except Exception:
                pass

        # 3. Appel de l'API OpenAI
        try:
            from openai import OpenAI

            client = OpenAI(api_key=self.api_key, timeout=effective_timeout)
            response = client.chat.completions.create(
                model=self.model,
                messages=sanitized_messages,
                max_tokens=max_new_tokens,
                temperature=self.temperature,
                response_format={"type": "json_object"},
            )

            result_text = response.choices[0].message.content or "{}"
            result_text = result_text.strip()

            # 4. Enregistrement en cache disque
            try:
                cache_file.write_text(
                    json.dumps({"response": result_text, "model": response.model}, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            except Exception:
                pass

            return result_text

        except Exception as e:
            error_type = type(e).__name__
            # Ne jamais exposer la clé dans le message d'erreur
            clean_err = re.sub(r"sk-[a-zA-Z0-9_-]{20,}", "[REDACTED_KEY]", str(e))
            raise RuntimeError(f"OpenAI error ({error_type}): {clean_err}")


class LocalQwenProvider(LLMProvider):
    """Fournisseur local pour Qwen2.5-1.5B-Instruct + adaptateur LoRA."""

    def __init__(self, model_path: Optional[str] = None):
        self.model_path = model_path or os.getenv("LOCAL_QWEN_PATH", "models/qwen2.5-1.5b")
        self._model = None
        self._tokenizer = None

    def generate(
        self,
        messages: List[Dict[str, str]],
        max_new_tokens: int = 400,
        timeout: float = 30.0,
    ) -> str:
        raise NotImplementedError(
            "LocalQwenProvider sera activé après entraînement et validation du checkpoint local."
        )


def get_llm_provider() -> LLMProvider:
    """Instancie le fournisseur LLM selon la variable d'environnement LLM_PROVIDER.

    Bascule en toute sécurité sur NoneLLMProvider si la clé OpenAI est manquante ou invalide.
    """
    provider_name = os.getenv("LLM_PROVIDER", "none").strip().lower()

    if provider_name == "openai":
        api_key = os.getenv("OPENAI_API_KEY", "").strip()
        if not api_key or not api_key.startswith("sk-") or len(api_key) < 20:
            return NoneLLMProvider(fallback_reason="missing_or_invalid_api_key")
        try:
            return OpenAIProvider(api_key=api_key)
        except Exception:
            return NoneLLMProvider(fallback_reason="missing_or_invalid_api_key")

    elif provider_name == "local_qwen":
        return LocalQwenProvider()

    return NoneLLMProvider(fallback_reason="no_llm_configured")
