"""Tests v3 (fonctions d'origine) : cas normal / positif / cas limite. python -m pytest -q"""
import json
import math
import sys
from datetime import date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from a6 import s01_slo_forecast as a6s01  # noqa: E402
from a6 import s02_drift_psi_wasserstein as a6s02  # noqa: E402
from a6 import s03_error_budget as a6s03  # noqa: E402
from a6 import s04_recurrence_poisson as a6s04  # noqa: E402
from a6 import s05_cascade_networkx as a6s05  # noqa: E402
from a6 import s01b_lstm_forecast as a6s01b  # noqa: E402
from a6 import s06_llm_reliability_brief as a6s06  # noqa: E402

def test_a6s01_forecast():
    assert a6s01.forecast(a6s01.make_series("stable")).status == "OK"
    assert a6s01.forecast(a6s01.make_series("degrading")).status in {"SLO_RISK", "SLO_BREACH_LIKELY"}
    assert a6s01.forecast(a6s01.make_series("stable", n=40)).status == "INSUFFICIENT_HISTORY"


def test_a6s02_psi_identical_is_zero_and_drift_detected():
    x = np.random.default_rng(0).normal(0, 1, 5000)
    assert a6s02.psi(x, x) < 1e-9
    assert a6s02.drift_report(*a6s02.make_data(7), "w").status == "STABLE"
    m = a6s02.drift_report(*a6s02.make_data(7, drift=True), "w")
    assert m.status == "DRIFT_SUSPECTED" and "sessions_7d" not in m.payload["drifted_features"]
    assert a6s02.drift_report(*a6s02.make_data(7, n_prod=50), "w").status == "INSUFFICIENT_SAMPLES"


def test_a6s03_burn_rate_exact_example():
    assert math.isclose(a6s03.burn_rate(40, 10_000, 0.999), 4.0, rel_tol=1e-9)   # exemple du dossier
    assert a6s03.error_budget("s", 0.999, *a6s03.SCENARIOS["fast_burn"]).status == "PAGE"
    assert a6s03.error_budget("s", 0.999, *a6s03.SCENARIOS["no_traffic"]).status == "UNDEFINED"


def test_a6s04_poisson():
    hist = a6s04.make_history()
    m = a6s04.recurrence_risk(hist, "prediction-api", "DEPENDENCY", date(2026, 10, 15))
    lam = m.payload["lambda_per_day"]
    assert math.isclose(m.payload["risk_7d"], round(1 - math.exp(-7 * lam), 3))
    assert a6s04.recurrence_risk(hist[:3], "prediction-api", "DEPENDENCY", date(2026, 4, 30)).status == "NO_ESTIMATE"


def test_a6s05_cascade():
    G = a6s05.build_graph()
    m = a6s05.cascade_risk(G, "feature-store")
    risk = {d["service"]: d["risk"] for d in m.payload["at_risk_services"]}
    assert math.isclose(risk["web-checkout"], 1 - (1 - .85 * .6) * (1 - .8 * .5), abs_tol=1e-3)   # noisy-OR
    assert a6s05.cascade_risk(G, "reco-batch").status == "NO_CASCADE"
    assert a6s05.cascade_risk(G, "kafka").status == "UNKNOWN_TOPOLOGY"


def test_a6s02_ml_detector_sees_correlation_drift_psi_misses():
    ref, prod = a6s02.make_corr_drift()
    assert a6s02.drift_report(ref, prod, "w").status == "STABLE"            # PSI aveugle
    assert a6s02.classifier_drift(ref, prod, "w").status == "DRIFT_SUSPECTED"
    assert a6s02.classifier_drift(*a6s02.make_data(7), "w").status == "STABLE"


def test_a6s01_dl_beats_naive_in_backtest():
    m, _, _ = a6s01b.run()
    mae = m.payload["backtest"]["mae_ms"]
    assert m.payload["backtest"]["best_model"] == min(mae, key=mae.get)
    assert mae[a6s01b.DL_NAME] < mae["naïf (valeur actuelle)"]


def test_every_output_has_contract_fields():
    for f in (ROOT / "outputs").glob("*.json"):   # sorties des démos v3 (python run_all.py)
        d = json.loads(f.read_text(encoding="utf-8"))
        for k in ("schema_version", "source_agent", "idea_id", "status", "model", "computed_at", "input_id"):
            assert k in d, f"{f.name} sans {k}"

def test_llm_paths_with_mock_server(monkeypatch):
    """Vérifie le câblage LLM v3 du brief A6 avec une DOUBLURE (faux serveur, pas un LLM)."""
    from tests.mock_llm_server import start
    import llm as llm_mod
    srv = start(8799)
    try:
        monkeypatch.setenv("LLM_PROVIDER", "ollama")
        monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:8799/v1")
        monkeypatch.setenv("LLM_MODEL", "mock")
        client = llm_mod.get_llm()
        if len(a6s06.collect_signals()) < 5:              # signaux v3 absents → on rejoue les démos A6
            from run_all import run_a6
            run_a6()
        b = a6s06.brief(a6s06.collect_signals(), client)
        assert any("RB-CASC-99" in r["reason"] for r in b.payload["rejected"])
    finally:
        srv.shutdown()
