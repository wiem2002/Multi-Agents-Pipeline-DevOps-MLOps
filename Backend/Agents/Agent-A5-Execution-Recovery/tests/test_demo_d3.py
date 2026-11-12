"""Test de la démo D3 (``demos/d3_llm_advisor.py``) — Phase 8 (D-039).

Importée par chemin comme D1/D2 (``demos/`` n'est pas un paquet). Le LLM conseiller est rejoué de bout en
bout avec un faux LLM : il peut seulement mettre en pause un palier sain ; panne, sortie invalide ou lenteur →
décision déterministe ; garde-fou violé → LLM jamais consulté. Invariant : le LLM ne fait jamais faire plus de
mutations que l'exécution sans LLM. Le mode ``--real`` est testé avec un faux module ``a5.adapters.hf_llm`` ;
le vrai modèle n'est lancé que par le test marqué ``llm`` (exclu par défaut). Rien hors de ``D:\\A5``.

Le scénario LLM_SLOW attend réellement le délai du garde (0,05 s, via ``Thread.join``) : seul ``time.sleep``
est interdit (règle 5 : l'horloge du canary reste ``FakeClock``).
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import sys
import threading
import time
import types
import uuid
from pathlib import Path

import pytest

from a5.llm import CanaryAdvice, label_canary

ROOT = Path(__file__).resolve().parents[1]
DEMO_PATH = ROOT / "demos" / "d3_llm_advisor.py"
RUNTIME_ROOT = ROOT / "data" / "runtime"
# (status, reason, verdict, mutations, mutations sans LLM, appels advise_canary, source du rapport)
EXPECTED = {
    "LLM_CONTINUE": ("RECOVERED", None, "RECOVERED", 3, 3, 2, "LLM"),
    "LLM_PAUSE": ("HUMAN_REVIEW", "PAUSED", "INCONCLUSIVE", 1, 3, 1, "LLM"),
    "LLM_DOWN": ("RECOVERED", None, "RECOVERED", 3, 3, 2, "TEMPLATE"),
    "LLM_INVALID_OUTPUT": ("RECOVERED", None, "RECOVERED", 3, 3, 2, "LLM"),
    "LLM_SLOW": ("RECOVERED", None, "RECOVERED", 3, 3, 1, "TEMPLATE"),
    "GUARDRAIL_FIRST": ("ESCALATED", "COMPENSATED", "FAILED", 2, 2, 0, "LLM"),
}


def _load(mp: pytest.MonkeyPatch) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("d3_llm_advisor", DEMO_PATH)
    assert spec is not None and spec.loader is not None, "démo introuvable"
    module = importlib.util.module_from_spec(spec)
    mp.setitem(sys.modules, "d3_llm_advisor", module)
    spec.loader.exec_module(module)
    return module


def _workdir() -> Path:
    path = RUNTIME_ROOT / "pytest" / uuid.uuid4().hex
    path.mkdir(parents=True)
    return path


def _llm_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == "a5-llm" and t.is_alive()]


@pytest.fixture
def demo(monkeypatch):
    return _load(monkeypatch)


@pytest.fixture(scope="module")
def ran():
    """Une seule exécution complète de la démo simulée pour tout le module : (code, sortie, dossier, threads)."""
    with pytest.MonkeyPatch.context() as mp:
        module = _load(mp)
        workdir = _workdir()
        before = {p.name for p in RUNTIME_ROOT.iterdir()}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = module.main(runtime_dir=workdir)
        after = {p.name for p in RUNTIME_ROOT.iterdir()}
        yield types.SimpleNamespace(
            code=code, out=out.getvalue(), workdir=workdir, new_roots=after - before, threads=_llm_threads()
        )


def rows_of(out: str) -> dict[str, list[str]]:
    """Lignes ``nom | status | reason | verdict | mutations | sans LLM | appels LLM | rapport | attendu``."""
    found: dict[str, list[str]] = {}
    for line in out.splitlines():
        parts = [p.strip() for p in line.split(" | ")]
        if len(parts) >= 8 and parts[0] in EXPECTED:
            found[parts[0]] = parts
    return found


# --------------------------------------------------------------------------- démo simulée (1 exécution)
def test_demo_runs_all_scenarios_as_expected(ran):
    assert ran.code == 0


def test_demo_prints_the_simulation_banner(ran):
    assert "SIMULÉ" in ran.out


def test_demo_expected_table_is_the_d3_table(demo):
    assert dict(demo.D3_EXPECTED) == EXPECTED


def test_demo_scenarios_are_exactly_the_six_of_the_table(demo):
    assert set(demo.SCENARIOS) == set(EXPECTED)


@pytest.mark.parametrize("name", list(EXPECTED))
def test_demo_reports_each_scenario_with_its_expected_values(ran, name):
    row = rows_of(ran.out).get(name)
    assert row is not None, f"aucune ligne de résultat pour {name}"
    status, reason, verdict, mutations, baseline, calls, source = EXPECTED[name]
    assert row[1:8] == [status, reason or "-", verdict, str(mutations), str(baseline), str(calls), source]
    assert row[-1].startswith("OK")


def test_demo_reports_no_deviation(ran):
    assert "ÉCART" not in ran.out


def test_demo_shows_llm_evidence_and_reports(ran):
    assert "LLM-PAUSE" in ran.out and "LLM-UNAVAILABLE" in ran.out
    assert "rapport (LLM)" in ran.out and "rapport (TEMPLATE)" in ran.out


def test_demo_leaves_no_llm_thread_alive(ran):
    assert ran.threads == []


def test_demo_writes_only_inside_the_given_runtime_dir(ran):
    assert any(ran.workdir.iterdir())
    assert ran.new_roots == set()  # aucun nouveau dossier dans data/runtime (hors data/runtime/pytest)


# --------------------------------------------------------------------------- invariants et écarts
def test_demo_fails_when_a_scenario_deviates_from_the_table(demo, a5_tmp, monkeypatch, capsys):
    monkeypatch.setitem(demo.D3_EXPECTED, "LLM_PAUSE", ("RECOVERED", None, "RECOVERED", 3, 3, 1, "LLM"))
    assert demo.main(runtime_dir=a5_tmp) == 1
    assert "ÉCART" in capsys.readouterr().out


def test_the_safety_invariant_rejects_an_extra_mutation(demo):
    assert demo.safe(mutations=3, baseline=3) and demo.safe(mutations=1, baseline=3)
    assert not demo.safe(mutations=4, baseline=3)


def test_demo_never_calls_time_sleep(demo, a5_tmp, monkeypatch):
    def forbidden(seconds):
        raise AssertionError("time.sleep réel interdit")

    monkeypatch.setattr(time, "sleep", forbidden)
    assert demo.main(runtime_dir=a5_tmp) == 0


def test_the_slow_scenario_uses_a_short_guard_timeout(demo):
    assert 0 < demo.SCENARIOS["LLM_SLOW"].guard_timeout_s <= 0.1


def test_excerpt_removes_control_characters(demo):
    text = demo._excerpt("début\x1b[31m rouge\x07\nfin\ttab")
    assert all(ch.isprintable() for ch in text)
    assert "début" in text and "fin" in text


# --------------------------------------------------------------------------- mode --real (faux module)
class _RealLike:
    """Faux modèle local : suit l'étiquette prudente ; ``fail=True`` → plante à chaque génération."""

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    def advise_canary(self, ctx):
        if self.fail:
            raise RuntimeError("génération impossible")
        return CanaryAdvice(decision=label_canary(ctx), rationale="simulé")

    def write_report(self, ctx):
        if self.fail:
            raise RuntimeError("génération impossible")
        return "Rapport du modèle simulé."


def _fake_hf(monkeypatch, demo, model_dir: Path, factory) -> None:
    model_dir.mkdir(exist_ok=True)
    monkeypatch.setattr(demo, "MODEL_DIR", model_dir)
    monkeypatch.setattr(demo, "LORA_DIR", model_dir / "absent")
    monkeypatch.setitem(sys.modules, "a5.adapters.hf_llm", types.SimpleNamespace(LocalHfAdvisor=factory))


def test_real_mode_without_local_model_stops_with_code_2(demo, a5_tmp, monkeypatch, capsys):
    monkeypatch.setattr(demo, "MODEL_DIR", a5_tmp / "absent")
    assert demo.main(runtime_dir=a5_tmp, real=True) == 2
    assert "modèle local absent" in capsys.readouterr().out


def test_real_mode_never_hides_a_simulated_deviation(demo, a5_tmp, monkeypatch):
    monkeypatch.setattr(demo, "MODEL_DIR", a5_tmp / "absent")
    monkeypatch.setitem(demo.D3_EXPECTED, "LLM_PAUSE", ("RECOVERED", None, "RECOVERED", 3, 3, 1, "LLM"))
    assert demo.main(runtime_dir=a5_tmp, real=True) == 1


def test_real_mode_with_a_model_that_cannot_load_stops_with_code_2(demo, a5_tmp, monkeypatch, capsys):
    def broken(*args, **kwargs):
        raise OSError("poids illisibles")

    _fake_hf(monkeypatch, demo, a5_tmp / "model", broken)
    assert demo.main(runtime_dir=a5_tmp, real=True) == 2
    assert "inutilisable" in capsys.readouterr().out


def test_real_mode_with_a_model_that_never_answers_stops_with_code_2(demo, a5_tmp, monkeypatch, capsys):
    _fake_hf(monkeypatch, demo, a5_tmp / "model", lambda *a, **k: _RealLike(fail=True))
    assert demo.main(runtime_dir=a5_tmp, real=True) == 2
    assert "INDISPONIBLE" in capsys.readouterr().out


def test_real_mode_with_a_working_model_runs_both_cases(demo, a5_tmp, monkeypatch, capsys):
    _fake_hf(monkeypatch, demo, a5_tmp / "model", lambda *a, **k: _RealLike())
    assert demo.main(runtime_dir=a5_tmp, real=True) == 0
    out = capsys.readouterr().out
    assert "REAL_NEAR_SLO | PAUSE | PAUSE | 1 | 3 | respecté | LLM" in out
    assert "REAL_HEALTHY | CONTINUE (déduit) | CONTINUE | 3 | 3 | respecté | LLM" in out
    assert _llm_threads() == []


def test_real_mode_cases_are_labelled_by_the_prudent_policy(demo):
    labels = {name: label_canary(demo.canary_context(window)) for name, window in demo.REAL_CASES.items()}
    assert labels == {"REAL_HEALTHY": "CONTINUE", "REAL_NEAR_SLO": "PAUSE"}


@pytest.mark.llm
def test_real_mode_with_the_local_model_keeps_the_safety_invariant(demo, a5_tmp):
    assert demo.main(runtime_dir=a5_tmp, real=True) == 0
