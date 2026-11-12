"""Gestionnaire central du référentiel d'hypothèses et de provenance (assumptions.yaml).

Règle de provenance stricte :
  - MESURÉ  ('measured')  : extrait directement du code source, git log, workflows, Dockerfiles.
  - CALCULÉ ('computed')  : résultat d'une formule mathématique/physique sur des données mesurées.
  - ESTIMÉ  ('estimated') : s'appuie sur une hypothèse formellement déclarée dans assumptions.yaml.
"""
from __future__ import annotations
from pathlib import Path
from typing import Any, Dict, Optional
import yaml

_ASSUMPTIONS_PATH = Path(__file__).resolve().parent / "assumptions.yaml"

_cached_assumptions: Optional[Dict[str, Any]] = None


def load_assumptions(path: Optional[Path] = None) -> Dict[str, Any]:
    global _cached_assumptions
    p = path or _ASSUMPTIONS_PATH
    if not p.exists():
        return {}
    with open(p, "r", encoding="utf-8") as f:
        _cached_assumptions = yaml.safe_load(f) or {}
    return _cached_assumptions


def get_assumptions() -> Dict[str, Any]:
    global _cached_assumptions
    if _cached_assumptions is None:
        _cached_assumptions = load_assumptions()
    return _cached_assumptions


def get_assumption_item(category: str, key: str) -> Dict[str, Any]:
    """Récupère l'entrée brute d'une hypothèse (value, unit, source, date, description)."""
    assumptions = get_assumptions()
    cat = assumptions.get(category, {})
    item = cat.get(key)
    if isinstance(item, dict):
        return {
            "key": f"{category}.{key}",
            "value": item.get("value"),
            "unit": item.get("unit", ""),
            "source": item.get("source", "assumptions.yaml"),
            "date": item.get("date", "2026-10-15"),
            "description": item.get("description", ""),
            "provenance": "estimated",
        }
    return {
        "key": f"{category}.{key}",
        "value": item,
        "unit": "",
        "source": "assumptions.yaml",
        "date": "2026-10-15",
        "description": "",
        "provenance": "estimated",
    }


def get_assumption_value(category: str, key: str, fallback: Any = None) -> Any:
    item = get_assumption_item(category, key)
    return item.get("value") if item.get("value") is not None else fallback


def make_measured(value: Any, unit: str = "", source: str = "", details: Optional[str] = None) -> Dict[str, Any]:
    return {
        "value": value,
        "unit": unit,
        "provenance": "measured",
        "source": source,
        "details": details or f"Mesuré directement dans {source}",
    }


def make_computed(value: Any, unit: str = "", formula: str = "", inputs: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    return {
        "value": value,
        "unit": unit,
        "provenance": "computed",
        "formula": formula,
        "inputs": inputs or {},
    }


def make_estimated(category: str, key: str, override_value: Any = None) -> Dict[str, Any]:
    item = get_assumption_item(category, key)
    val = override_value if override_value is not None else item.get("value")
    return {
        "value": val,
        "unit": item.get("unit", ""),
        "provenance": "estimated",
        "source": item.get("source", "assumptions.yaml"),
        "date": item.get("date", "2026-10-15"),
        "key": item.get("key"),
        "description": item.get("description", ""),
    }
