"""Tests unitaires et de conformité pour la Phase B (OpenAI + RAG + Fallback + Grounding).

Vérifie :
1. test_env_key_handling : clé présente et masquée, rejet format invalide, absence sans crash.
2. test_openai_provider_fallback : avec fausse clé -> bascule static_rule sans crash.
3. test_secret_redaction : faux secret (GH token, AWS key, mot de passe) masqué.
4. test_rag_passages_in_prompt : les [R1]..[Rk] injectés correspondent aux passages ChromaDB.
5. test_numbers_grounded : aucun nombre dans changes[] qui n'était pas dans [M].
"""
import os
import pytest
from pathlib import Path

from llm.provider import (
    redact_secrets,
    get_llm_provider,
    OpenAIProvider,
    NoneLLMProvider,
)
from llm.a7_explainer import (
    build_messages,
    validate,
    explain,
    Explanation,
    Change,
)
from check_llm_config import mask_key


def test_env_key_handling(monkeypatch):
    """Vérifie le masquage de la clé, le format sk- et le comportement en cas d'absence."""
    valid_key = "sk-proj-1234567890abcdef1234567890test"
    masked = mask_key(valid_key)
    assert masked == "sk-...test"
    assert "1234567890abcdef" not in masked

    # Format invalide
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "invalid_key_without_prefix")
    provider = get_llm_provider()
    assert isinstance(provider, NoneLLMProvider)
    assert provider.fallback_reason == "missing_or_invalid_api_key"

    # Clé absente
    monkeypatch.setenv("OPENAI_API_KEY", "")
    provider_empty = get_llm_provider()
    assert isinstance(provider_empty, NoneLLMProvider)
    assert provider_empty.fallback_reason == "missing_or_invalid_api_key"


def test_openai_provider_fallback(monkeypatch):
    """Avec une clé OpenAI invalide ou quota épuisé, explain() bascule sur static_rule sans crash."""
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-proj-invalidfakekey1234567890abcdefghijklmnopqrstuvwxyz")
    monkeypatch.setenv("LLM_TIMEOUT", "3")

    metrics = {
        "build_time_before_s": 120,
        "build_time_after_s": 60,
        "time_pct": 50.0,
        "action_type": "optimization",
    }
    diff = "[D1] -COPY . .\n[D2] +COPY requirements.txt ."
    rag = [{"source": "Docker Doc", "text": "Isoler les dépendances accélère le build."}]

    # Ne doit pas crasher, doit basculer sur static_rule
    expl = explain("M4", metrics=metrics, diff_text=diff, rag_passages=rag)
    assert isinstance(expl, Explanation)
    assert expl.origin == "static_rule"
    assert expl.fallback_reason is not None
    assert len(expl.changes) >= 1

    # L'explication générée doit être valide
    messages, ctx = build_messages("M4", metrics, diff, rag)
    problems = validate(expl, ctx)
    assert problems == []


def test_secret_redaction():
    """Faux secret (GH token, AWS key, mot de passe, clé privée) masqué systématiquement."""
    sensitive_prompt = (
        "git clone https://ghp_123456789012345678901234567890123456@github.com/repo.git\n"
        "export AWS_ACCESS_KEY_ID=AKIAIOSFODNN7EXAMPLE\n"
        "export AWS_SECRET_ACCESS_KEY=wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY\n"
        "db_password = 'SuperSecretPassword99!'\n"
        "api_key = sk-proj-supersecretkey1234567890abcdef\n"
        "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA0\n-----END RSA PRIVATE KEY-----"
    )

    clean = redact_secrets(sensitive_prompt)

    assert "ghp_123456789012345678901234567890123456" not in clean
    assert "[REDACTED_GH_TOKEN]" in clean
    assert "AKIAIOSFODNN7EXAMPLE" not in clean
    assert "[REDACTED_AWS_KEY]" in clean
    assert "SuperSecretPassword99!" not in clean
    assert "sk-proj-supersecretkey1234567890abcdef" not in clean
    assert "MIIEowIBAAKCAQEA0" not in clean
    assert "[REDACTED_PRIVATE_KEY]" in clean


def test_rag_passages_in_prompt():
    """Les passages injectés [R1]..[Rk] correspondent fidèlement à la recherche ChromaDB."""
    passages = [
        {"source": "Hadolint DL3008", "text": "Pin versions in apt get install."},
        {"source": "Actions Cache", "text": "Use hashFiles for dependency lockfiles."},
    ]
    messages, ctx = build_messages(
        module="M5",
        metrics={"duration_saved_s": 30.0},
        diff_text="[D1] +uses: actions/cache@v4",
        rag_passages=passages,
    )

    user_content = messages[-1]["content"]
    assert "[R1] (Hadolint DL3008) Pin versions in apt get install." in user_content
    assert "[R2] (Actions Cache) Use hashFiles for dependency lockfiles." in user_content
    assert ctx["rag_ids"] == {"R1", "R2"}
    assert ctx["has_rag"] is True


def test_numbers_grounded():
    """validate() rejette impérativement tout nombre dans changes[] qui n'est pas dans [M] ou diff."""
    metrics = {"duration_before_s": 200, "duration_after_s": 100, "time_pct": 50.0}
    diff = "+cache: true"
    messages, ctx = build_messages("M5", metrics, diff, rag_passages=[])

    # 1. Explication avec un chiffre inventé (ex: 88.5% absent des métriques)
    hallucinated_expl = Explanation(
        summary="Optimisation réduisant la durée de 200 à 100 s (-50.0%) [M].",
        changes=[
            Change(
                what="Activation du cache CI",
                why="Réduit le temps de téléchargement",
                impact="Gain imaginaire de 88.5% sur le réseau",  # 88.5 n'est pas dans metrics
                sources=["D1", "M"],
            )
        ],
        risks=["Risque d'invalidation"],
        unknowns=[],
        hitl_recommendation="accept",
        hitl_reason="Gain mesuré.",
        origin="llm_only",
    )

    problems = validate(hallucinated_expl, ctx)
    assert any("Chiffre non fondé : 88.5" in p for p in problems)

    # 2. Explication avec des chiffres autorisés (200, 100, 50.0 issus de [M])
    grounded_expl = Explanation(
        summary="Optimisation réduisant la durée de 200 à 100 s (-50.0%) [M].",
        changes=[
            Change(
                what="Activation du cache CI",
                why="Réduit le temps de téléchargement",
                impact="Réduction de 50.0% du temps total [M]",
                sources=["D1", "M"],
            )
        ],
        risks=["Risque d'invalidation"],
        unknowns=[],
        hitl_recommendation="accept",
        hitl_reason="Gain mesuré conforme aux métriques.",
        origin="llm_only",
    )

    clean_problems = validate(grounded_expl, ctx)
    assert clean_problems == []
