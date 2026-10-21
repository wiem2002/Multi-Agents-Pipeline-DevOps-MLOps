"""Tests unitaires pour M6 - Carbon-Aware Scheduler."""
from datetime import datetime, timezone
import pytest
from schemas import OptimizationProposal, ProposalType
from modules.carbon_scheduler.intensity import synthetic, to_series
from modules.carbon_scheduler.scheduler import candidates, decide, energy_kwh, load_cfg, propose


@pytest.fixture(scope="module")
def carbon_series():
    start = datetime(2026, 10, 1, 0, 0, tzinfo=timezone.utc)
    df = synthetic(start, days=3, seed=42)
    return to_series(df, "forecast")


def test_candidates():
    t_now = 1700000000.0
    c = candidates(t_now, max_delay_s=7200.0)
    assert len(c) > 1
    assert c[0] == t_now
    assert all(c[i] <= c[i + 1] for i in range(len(c) - 1))


def test_energy_kwh():
    cfg = {"watts_per_core": 3.0, "pue": 1.2}
    kwh = energy_kwh(duration_s=3600, cores=2, cfg=cfg)
    # 2 cores * 3 W * 1 h / 1000 * 1.2 = 0.0072 kWh
    assert round(kwh, 5) == 0.0072


def test_urgency_critical(carbon_series):
    cfg = load_cfg()
    now = datetime.fromtimestamp(carbon_series.t0 + 3600, tz=timezone.utc)
    d = decide(now, duration_s=600, cores=2, urgency="critical", fc=carbon_series, cfg=cfg)
    assert d["decision"] == "run_now"
    prop = propose(now, duration_s=600, cores=2, urgency="critical", fc=carbon_series, cfg=cfg)
    assert prop is None  # Aucun délai pour critical


def test_urgency_low_proposal(carbon_series):
    cfg = load_cfg()
    now = datetime.fromtimestamp(carbon_series.t0 + 3600, tz=timezone.utc)
    d = decide(now, duration_s=1800, cores=2, urgency="low", fc=carbon_series, cfg=cfg)
    assert d["decision"] in ("delay", "run_now")
    prop = propose(now, duration_s=1800, cores=2, urgency="low", fc=carbon_series, cfg=cfg)
    if prop:
        assert isinstance(prop, OptimizationProposal)
        assert prop.proposal_type == ProposalType.DELAY_JOB
        assert prop.expected_gain.co2_g >= 0
        assert 0.0 <= prop.risk <= 1.0
