"""test_explanations_grounded.py : vérifie que les explications de M1 à M7 sont ancrées et valides.

En mode LLM_PROVIDER=none :
- origin='static_rule'
- fallback_reason='no_llm_configured'
- validate(expl, ctx) == [] (aucune violation de citation, de format ni de chiffre non fondé)
- Respect strict du schéma Explanation (Pydantic v2)
"""
from __future__ import annotations

import os
from pathlib import Path
import pytest

from llm.a7_explainer import (
    explain,
    validate,
    build_messages,
    Explanation,
    Change,
)


@pytest.fixture(autouse=True)
def set_env():
    old = os.environ.get("LLM_PROVIDER")
    os.environ["LLM_PROVIDER"] = "none"
    yield
    if old is not None:
        os.environ["LLM_PROVIDER"] = old
    else:
        os.environ.pop("LLM_PROVIDER", None)


def test_m1_grounded_explanation():
    metrics = {
        "q50": 142.5,
        "q10": 85.0,
        "q90": 260.0,
        "commit_size": 180,
        "files_changed": 6,
        "num_jobs": 2,
    }
    rag = [{"source": "Quantile Random Forest", "text": "Les features commit_size, files_changed et num_jobs déterminent la durée médiane."}]
    e = explain("M1", metrics, rag_passages=rag)
    _, ctx = build_messages("M1", metrics, "", rag)

    assert isinstance(e, Explanation)
    assert e.origin == "static_rule"
    assert e.fallback_reason == "no_llm_configured"
    assert "142.5" in e.summary or "142" in e.summary
    assert validate(e, ctx) == []


def test_m2_finops_grounded_explanation():
    metrics = {
        "runner_current": "ubuntu-latest",
        "recommended_runner": "azure_f2s_v2_spot",
        "cost_saving_pct": 88.7,
        "monthly_saving": 26.08,
    }
    rag = [{"source": "Cloud Pricing Guide", "text": "Allocation vCPU selon la loi d'Amdahl."}]
    e = explain("M2", metrics, rag_passages=rag)
    _, ctx = build_messages("M2", metrics, "", rag)

    assert e.origin == "static_rule"
    assert e.fallback_reason == "no_llm_configured"
    assert "azure_f2s_v2_spot" in e.summary
    assert "88.7" in e.summary
    assert validate(e, ctx) == []


def test_m3_test_selection_grounded_explanation():
    diff = "+ test: tests/test_core.py\n+ test: tests/test_api.py"
    metrics = {
        "all_tests_count": 8,
        "selected_tests_count": 2,
        "time_saving_pct": 75.0,
    }
    rag = [{"source": "Test Impact Analysis", "text": "Imports AST reliant directement le code aux tests."}]
    e = explain("M3", metrics, diff_text=diff, rag_passages=rag)
    _, ctx = build_messages("M3", metrics, diff, rag)

    assert e.origin == "static_rule"
    assert e.fallback_reason == "no_llm_configured"
    assert "75.0" in e.summary or "75" in e.summary
    assert any(s in e.changes[0].sources for s in ["D1", "D2"])
    assert validate(e, ctx) == []


def test_m4_docker_grounded_explanation():
    diff = "--- a/Dockerfile\n+++ b/Dockerfile\n@@ -1,4 +1,6 @@\n-[D1] COPY . .\n+[D2] COPY requirements.txt .\n+[D3] RUN pip install --no-cache-dir -r requirements.txt\n+[D4] USER appuser"
    metrics = {
        "build_speedup_pct": 50.0,
        "size_reduction_pct": 45.0,
    }
    rag = [{"source": "Hadolint DL3008", "text": "Préservation du cache de couches et exécution rootless."}]
    e = explain("M4", metrics, diff_text=diff, rag_passages=rag)
    _, ctx = build_messages("M4", metrics, diff, rag)

    assert e.origin == "static_rule"
    assert e.fallback_reason == "no_llm_configured"
    assert any(s in e.changes[0].sources for s in ["D1", "D2", "D3", "D4"])
    assert validate(e, ctx) == []


def test_m5_cache_grounded_explanation():
    diff = "--- a/ci.yml\n+++ b/ci.yml\n@@ -10,3 +10,6 @@\n+[D1] + - uses: actions/cache@v4\n+[D2] +   with:\n+[D3] +     key: pip-${{ hashFiles('requirements.txt') }}"
    metrics = {
        "cache_hit_ratio_target": 0.9,
        "time_saving_pct": 40.0,
    }
    rag = [{"source": "actions/cache Documentation", "text": "La clé basée sur hashFiles évite les téléchargements réseau."}]
    e = explain("M5", metrics, diff_text=diff, rag_passages=rag)
    _, ctx = build_messages("M5", metrics, diff, rag)

    assert e.origin == "static_rule"
    assert e.fallback_reason == "no_llm_configured"
    assert any(s in e.changes[0].sources for s in ["D1", "D2", "D3"])
    assert validate(e, ctx) == []


def test_m6_carbon_grounded_explanation():
    metrics = {
        "delay_minutes": 90,
        "co2_reduction_g": 18.4,
    }
    rag = [{"source": "NESO API", "text": "Déplacement temporel vers une période à forte production renouvelable."}]
    e = explain("M6", metrics, rag_passages=rag)
    _, ctx = build_messages("M6", metrics, "", rag)

    assert e.origin == "static_rule"
    assert e.fallback_reason == "no_llm_configured"
    assert "90" in e.summary
    assert "18.4" in e.summary
    assert validate(e, ctx) == []


def test_m7_autoscaler_grounded_explanation():
    metrics = {
        "current_pool": 8,
        "target_capacity": 4,
        "cost_saving_pct": 50.0,
        "predicted_queue": 0.2,
    }
    rag = [{"source": "Queueing Theory M/M/c", "text": "Dimensionnement par la loi de Little et les formules Erlang C."}]
    e = explain("M7", metrics, rag_passages=rag)
    _, ctx = build_messages("M7", metrics, "", rag)

    assert e.origin == "static_rule"
    assert e.fallback_reason == "no_llm_configured"
    assert "4" in e.summary
    assert "50.0" in e.summary or "50" in e.summary
    assert validate(e, ctx) == []
