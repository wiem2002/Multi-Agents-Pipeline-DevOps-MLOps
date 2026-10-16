"""Correctifs de la revue de sécurité du LLM conseiller (D-039) — tests écrits avant le code (RED).

- un contexte canary impossible à construire (valeur hors bornes) ne fait jamais planter le canary : décision
  déterministe (``None`` → ``LLM-UNAVAILABLE``) ;
- un LLM trop lent est abandonné après ``LLM_TIMEOUT_S`` : décision déterministe, le canary n'est jamais gelé ;
- l'adaptateur réel refuse tout fichier de poids pickle (``.bin``) : safetensors seulement.
"""

from __future__ import annotations

import threading
import time

import pytest

import a5.playbooks as playbooks
from a5.llm import CanaryAdvice, CanaryContext, FakeLlmAdvisor


def ctx() -> CanaryContext:
    return CanaryContext(
        step_percent=5, next_percent=20, monitor_sec=60, samples=60, requests=600,
        error_rate=0.004, p95_ms=320.0, max_error_rate=0.01, max_p95_ms=500.0,
    )


def test_an_invalid_context_falls_back_to_the_deterministic_decision():
    def build():
        return CanaryContext(
            step_percent=5, next_percent=20, monitor_sec=60, samples=60, requests=600,
            error_rate=2.0, p95_ms=320.0, max_error_rate=0.01, max_p95_ms=500.0,  # hors bornes
        )

    advisor = FakeLlmAdvisor("PAUSE")
    assert playbooks._consult_advisor(advisor, build) is None
    assert advisor.calls == []  # jamais consulté avec un contexte invalide


def test_a_valid_context_is_passed_to_the_advisor():
    advisor = FakeLlmAdvisor("PAUSE")
    advice = playbooks._consult_advisor(advisor, ctx)
    assert isinstance(advice, CanaryAdvice) and advice.decision == "PAUSE"


def test_a_slow_llm_is_abandoned_after_the_timeout(monkeypatch):
    release = threading.Event()

    class Slow:
        def advise_canary(self, c):
            release.wait(5)  # simule un LLM bloqué
            return CanaryAdvice(decision="PAUSE", rationale="trop tard")

    monkeypatch.setattr(playbooks, "LLM_TIMEOUT_S", 0.05)
    started = time.perf_counter()
    try:
        assert playbooks._consult_advisor(Slow(), ctx) is None
        assert time.perf_counter() - started < 2
    finally:
        release.set()


def test_the_llm_timeout_is_bounded():
    assert 0 < playbooks.LLM_TIMEOUT_S <= 30


def test_the_real_adapter_refuses_pickle_weights(tmp_path):
    from a5.adapters.hf_llm import ensure_safetensors_only

    (tmp_path / "model.safetensors").write_bytes(b"x")
    ensure_safetensors_only(tmp_path)  # accepté
    (tmp_path / "pytorch_model.bin").write_bytes(b"x")
    with pytest.raises(ValueError):
        ensure_safetensors_only(tmp_path)
