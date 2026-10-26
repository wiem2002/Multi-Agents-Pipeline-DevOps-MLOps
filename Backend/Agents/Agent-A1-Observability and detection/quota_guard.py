#!/usr/bin/env python3
"""DSO 3 — Quota Guard & LLM Orchestrator.

Protège STRICTEMENT le compte de l'utilisateur contre le dépassement du quota journalier (max 20 requêtes/jour).
Fournit :
  - Compteur persistant (SQLite `quota_tracker`) avec alerte visuelle
  - Cache déterministe automatique (0 requête si déjà calculé)
  - Bascule transparente : Gemini API -> Cache -> Moteur SRE Local intelligent hors-ligne
  - Estimation du nombre de tokens (entrée / sortie) et détection des pannes de quota (HTTP 429)
"""

import hashlib
import json
import os
import re
import time
from datetime import datetime, date
from pathlib import Path
from typing import Dict, Any, Optional, Tuple

import db

BASE = Path(__file__).resolve().parent
MAX_CALLS_DEFAULT = 20  # Limite journalière stricte


class QuotaExceededException(Exception):
    """Levée lorsque la limite journalière d'appels LLM est atteinte."""
    pass


class QuotaGuard:
    def __init__(self, max_daily_calls: int = MAX_CALLS_DEFAULT):
        self.max_daily_calls = max_daily_calls
        self.session_calls = 0
        self.session_cache_hits = 0

    def get_status(self) -> Dict[str, Any]:
        """Retourne l'état complet du quota journalier et de la session."""
        info = db.check_quota(self.max_daily_calls)
        info["session_calls"] = self.session_calls
        info["session_cache_hits"] = self.session_cache_hits
        info["warning"] = info["remaining"] <= 3
        info["exhausted"] = not info["can_call"]
        return info

    def can_make_request(self) -> bool:
        """Indique si un appel API réel peut être effectué sans risquer d'épuiser le quota."""
        status = self.get_status()
        return bool(status["can_call"])

    def record_call(self) -> bool:
        """Incrémente le compteur si le quota n'est pas dépassé."""
        ok = db.increment_quota(self.max_daily_calls)
        if ok:
            self.session_calls += 1
        return ok

    def record_cache_hit(self) -> None:
        self.session_cache_hits += 1

    @staticmethod
    def estimate_tokens(text: str) -> int:
        """Estimation rapide et robuste du nombre de tokens (~4 caractères par token en moyenne)."""
        if not text:
            return 0
        # Mots + ponctuation
        words = len(re.findall(r"\w+|[^\w\s]", text, re.UNICODE))
        chars = len(text)
        return max(1, int((words * 0.75 + chars / 4) / 2))


# Instance singleton
GUARD = QuotaGuard()


def orchestrate_llm(
    system_prompt: str,
    user_prompt: str,
    backend: str = "auto",
    model: str = "gemini-3.5-flash",
    temperature: float = 0.0,
    force_offline: bool = False,
    local_reasoner_fn: Optional[Any] = None
) -> Tuple[str, Dict[str, Any]]:
    """Orchestrateur central des appels LLM avec protection de quota stricte.
    
    Retourne : (texte_reponse, metadonnees_d_execution)
    """
    prompt_full = f"{system_prompt}\n---\n{user_prompt}"
    cache_key = hashlib.sha256(f"{backend}|{model}|{prompt_full}".encode("utf-8")).hexdigest()
    est_prompt_tokens = GUARD.estimate_tokens(prompt_full)
    
    meta = {
        "backend_used": backend,
        "model_used": model,
        "from_cache": False,
        "quota_consumed": 0,
        "tokens_prompt_est": est_prompt_tokens,
        "tokens_resp_est": 0,
        "offline_reasoner": False,
        "timestamp": datetime.now().isoformat()
    }

    # 1. Vérification dans le cache SQLite (GRATUIT, 0 requête)
    cached = db.get_cached_llm(cache_key)
    if cached:
        GUARD.record_cache_hit()
        meta["from_cache"] = True
        meta["tokens_resp_est"] = GUARD.estimate_tokens(cached)
        return cached, meta

    # 2. Si forcé hors ligne ou si backend est stub
    if force_offline or backend == "stub":
        meta["backend_used"] = "stub"
        meta["offline_reasoner"] = True
        resp = local_reasoner_fn(system_prompt, user_prompt, temperature) if local_reasoner_fn else "{}"
        meta["tokens_resp_est"] = GUARD.estimate_tokens(resp)
        return resp, meta

    # 3. Vérifier le quota journalier avant de contacter l'API distante
    quota_info = GUARD.get_status()
    if not quota_info["can_call"]:
        # Quota épuisé : bascule automatique sur le moteur local intelligent pour ne JAMAIS bloquer l'utilisateur
        meta["backend_used"] = "offline_fallback (quota épuisé)"
        meta["offline_reasoner"] = True
        meta["quota_warning"] = "Quota journalier (20/20) atteint. Moteur expert SRE local engagé."
        resp = local_reasoner_fn(system_prompt, user_prompt, temperature) if local_reasoner_fn else "{}"
        meta["tokens_resp_est"] = GUARD.estimate_tokens(resp)
        return resp, meta

    # 4. Exécuter l'appel API réel avec garde-fou
    try:
        from google import genai
        from google.genai import types

        key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        if not key:
            raise ValueError("GEMINI_API_KEY absente.")

        client = genai.Client(api_key=key)
        cfg = types.GenerateContentConfig(
            temperature=temperature,
            system_instruction=system_prompt,
            response_mime_type="application/json"
        )
        
        # Consommer le quota UNIQUEMENT si l'appel démarre
        if not GUARD.record_call():
            raise QuotaExceededException("Quota maximum atteint.")
        meta["quota_consumed"] = 1

        response = client.models.generate_content(
            model=model,
            contents=user_prompt,
            config=cfg
        )
        out_text = response.text or "{}"
        meta["tokens_resp_est"] = GUARD.estimate_tokens(out_text)

        # Mettre en cache immédiatement dans SQLite
        db.save_cached_llm(
            cache_key=cache_key,
            backend="gemini",
            model=model,
            prompt_text=prompt_full,
            response_json=out_text,
            tokens=est_prompt_tokens + meta["tokens_resp_est"]
        )
        return out_text, meta

    except Exception as e:
        err_msg = str(e)
        if "429" in err_msg or "RESOURCE_EXHAUSTED" in err_msg:
            # Enregistrer l'épuisement de quota
            meta["backend_used"] = "offline_fallback (429 détecté)"
            meta["offline_reasoner"] = True
            meta["quota_warning"] = "L'API Gemini a retourné 429 Quota Dépassé. Bascule automatique sur moteur SRE local."
            resp = local_reasoner_fn(system_prompt, user_prompt, temperature) if local_reasoner_fn else "{}"
            return resp, meta
        else:
            # Autre erreur -> repli local
            meta["backend_used"] = f"offline_fallback ({type(e).__name__})"
            meta["offline_reasoner"] = True
            meta["error"] = err_msg
            resp = local_reasoner_fn(system_prompt, user_prompt, temperature) if local_reasoner_fn else "{}"
            return resp, meta
