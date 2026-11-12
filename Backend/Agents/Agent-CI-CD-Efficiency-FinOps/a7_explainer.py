"""a7_explainer.py - Façade racine pour l'import direct ou rétrocompatible.

Délègue l'intégralité des fonctionnalités à llm.a7_explainer.
"""
from __future__ import annotations
from llm.a7_explainer import (
    Change,
    Explanation,
    SYSTEM_PROMPT,
    MODULE_GUIDES,
    build_messages,
    number_diff,
    format_rag,
    validate,
    build_deterministic_explanation,
    explain,
)

__all__ = [
    "Change",
    "Explanation",
    "SYSTEM_PROMPT",
    "MODULE_GUIDES",
    "build_messages",
    "number_diff",
    "format_rag",
    "validate",
    "build_deterministic_explanation",
    "explain",
]
