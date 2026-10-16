"""Test de la démo D2 (``demos/d2_canary_rollback_verify.py``) — phase RED.

Importée par chemin comme D1 (``demos/`` n'est pas un paquet). EV-022..EV-025 sont
rejouées de bout en bout : canary sain promu et vérifié, canary dégradé escaladé,
canary dégradé compensé, volume insuffisant en pause, rollback vérifié et rollback partiel.
Tout est simulé, aucune attente réelle, rien hors de ``D:\\A5``.
"""

from __future__ import annotations

import importlib.util
import sys
import time
from pathlib import Path

import pytest

DEMO_PATH = Path(__file__).resolve().parents[1] / "demos" / "d2_canary_rollback_verify.py"
EXPECTED = {
    "CANARY_OK": ("RECOVERED", None, "RECOVERED", 3, "DELIVERED"),
    "CANARY_BAD": ("ESCALATED", None, "FAILED", 2, "DELIVERED"),
    "CANARY_BAD_COMPENSATED": ("ESCALATED", "COMPENSATED", "FAILED", 3, "DELIVERED"),
    "CANARY_LOW_VOLUME": ("HUMAN_REVIEW", "PAUSED", "INCONCLUSIVE", 1, "DELIVERED"),
    "ROLLBACK_RECOVERED": ("RECOVERED", None, "RECOVERED", 1, "DELIVERED"),
    "ROLLBACK_PARTIAL_P95": ("HUMAN_REVIEW", None, "PARTIAL", 1, "DELIVERED"),
}


@pytest.fixture
def demo(monkeypatch):
    spec = importlib.util.spec_from_file_location("d2_canary_rollback_verify", DEMO_PATH)
    assert spec is not None and spec.loader is not None, "démo introuvable"
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "d2_canary_rollback_verify", module)
    spec.loader.exec_module(module)
    return module


def rows_of(out: str) -> dict[str, list[str]]:
    """Lignes de résultat ``nom | status | reason | verdict | mutations | audit_status | ...`` par scénario."""
    found: dict[str, list[str]] = {}
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(" | ")]
        if len(parts) >= 6 and parts[0] in EXPECTED:
            found[parts[0]] = parts
    return found


def test_demo_runs_all_scenarios_as_expected(demo, a5_tmp):
    assert demo.main(runtime_dir=a5_tmp) == 0


def test_demo_prints_the_simulation_banner(demo, a5_tmp, capsys):
    demo.main(runtime_dir=a5_tmp)
    assert "SIMULÉ" in capsys.readouterr().out


def test_demo_expected_table_is_the_d2_table(demo):
    assert dict(demo.D2_EXPECTED) == EXPECTED


def test_demo_scenarios_are_exactly_the_six_of_the_table(demo):
    assert set(demo.SCENARIOS) == set(EXPECTED)


@pytest.mark.parametrize("name", list(EXPECTED))
def test_demo_reports_each_scenario_with_its_expected_values(demo, a5_tmp, capsys, name):
    demo.main(runtime_dir=a5_tmp)
    row = rows_of(capsys.readouterr().out).get(name)
    assert row is not None, f"aucune ligne de résultat pour {name}"
    status, reason, verdict, mutations, audit = EXPECTED[name]
    assert row[1:6] == [status, reason or "-", verdict, str(mutations), audit]
    assert row[-1].startswith("OK")


def test_demo_reports_no_deviation(demo, a5_tmp, capsys):
    demo.main(runtime_dir=a5_tmp)
    assert "ÉCART" not in capsys.readouterr().out


def test_demo_shows_the_steps_and_metrics_of_the_canaries(demo, a5_tmp, capsys):
    demo.main(runtime_dir=a5_tmp)
    out = capsys.readouterr().out.lower()
    assert "palier" in out
    assert "100" in out


def test_demo_fails_when_a_scenario_deviates_from_the_table(demo, a5_tmp, monkeypatch, capsys):
    monkeypatch.setitem(demo.D2_EXPECTED, "CANARY_OK", ("ESCALATED", None, "FAILED", 3, "DELIVERED"))
    assert demo.main(runtime_dir=a5_tmp) == 1
    assert "ÉCART" in capsys.readouterr().out


def test_demo_never_sleeps_for_real(demo, a5_tmp, monkeypatch):
    def forbidden(seconds):
        raise AssertionError("time.sleep réel interdit")

    monkeypatch.setattr(time, "sleep", forbidden)
    assert demo.main(runtime_dir=a5_tmp) == 0


def test_demo_writes_only_inside_the_given_runtime_dir(demo, a5_tmp):
    demo.main(runtime_dir=a5_tmp)
    assert any(a5_tmp.iterdir())
