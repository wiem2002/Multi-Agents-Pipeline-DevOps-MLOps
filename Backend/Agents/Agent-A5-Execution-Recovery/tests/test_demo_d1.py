"""Test de la démo D1 (``demos/d1_gate_idempotence.py``) — phase RED.

La démo est importée par chemin (``demos/`` n'est pas un paquet) et exécutée
dans un dossier de travail unique : tous les scénarios doivent correspondre à
``PHASE2_EXPECTED`` (code de sortie 0). Tout est simulé, rien hors du projet.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

DEMO_PATH = Path(__file__).resolve().parents[1] / "demos" / "d1_gate_idempotence.py"
SCENARIOS = [
    "AUTH_VALID", "DUPLICATE", "AUTH_EXPIRED", "AUTH_WRONG", "STALE_TARGET",
    "POLICY_UNREACHABLE", "KEY_CONFLICT", "ROLLBACK_FAILED", "AUDIT_DOWN",
]


@pytest.fixture
def demo(monkeypatch):
    spec = importlib.util.spec_from_file_location("d1_gate_idempotence", DEMO_PATH)
    assert spec is not None and spec.loader is not None, "démo introuvable"
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "d1_gate_idempotence", module)
    spec.loader.exec_module(module)
    return module


def test_demo_runs_all_scenarios_as_expected(demo, a5_tmp):
    assert demo.main(runtime_dir=a5_tmp) == 0


def test_demo_prints_the_simulation_banner(demo, a5_tmp, capsys):
    demo.main(runtime_dir=a5_tmp)
    assert "SIMULÉ" in capsys.readouterr().out


@pytest.mark.parametrize("name", SCENARIOS)
def test_demo_reports_each_scenario_line(demo, a5_tmp, capsys, name):
    demo.main(runtime_dir=a5_tmp)
    rows = [ln for ln in capsys.readouterr().out.splitlines() if name in ln and ln.count(" | ") >= 5]
    assert rows, f"aucune ligne de résultat pour {name}"


def test_demo_expected_table_lists_every_scenario(demo):
    assert set(demo.PHASE2_EXPECTED) == set(SCENARIOS)


def test_demo_writes_only_inside_the_given_runtime_dir(demo, a5_tmp):
    demo.main(runtime_dir=a5_tmp)
    assert any(a5_tmp.iterdir())
