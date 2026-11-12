"""Catalogue service → cible chargé au démarrage de l'orchestrateur (toute entrée douteuse = démarrage refusé)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from api_orchestrator import load_catalog
from orchestrator.graph import DEFAULT_CATALOG


def test_default_catalog() -> None:
    assert load_catalog(None) == DEFAULT_CATALOG


def test_catalog_file(tmp_path: Path) -> None:
    p = tmp_path / "catalog.json"
    p.write_text(json.dumps({"prediction-api": {"namespace": "agentdeploy-demo", "deployment": "prediction-api"}}),
                 encoding="utf-8")
    assert load_catalog(str(p)) == {"prediction-api": {"namespace": "agentdeploy-demo", "deployment": "prediction-api"}}


@pytest.mark.parametrize("content", [
    {}, [], {"Bad_Name": {"namespace": "ns", "deployment": "d"}},
    {"svc": {"namespace": "kube system", "deployment": "d"}}, {"svc": {"namespace": "ns"}},
    {"svc": {"namespace": "ns", "deployment": "d", "x": "y"}}, {"svc": "ns/d"},
])
def test_invalid_catalog(tmp_path: Path, content: object) -> None:
    p = tmp_path / "catalog.json"
    p.write_text(json.dumps(content), encoding="utf-8")
    with pytest.raises(ValueError):
        load_catalog(str(p))
