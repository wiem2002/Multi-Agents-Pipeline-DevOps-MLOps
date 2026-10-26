"""Tests unitaires pour le module M7 (Predictive Runner Autoscaler)."""
import pytest
from datetime import datetime, timezone
from modules.runner_autoscaler.scaler import RunnerAutoscaler, propose_runner_autoscaling
from schemas import ProposalType


def test_runner_autoscaler_demand():
    scaler = RunnerAutoscaler(min_runners=2, max_runners=20)
    # Heure de pointe en semaine (mardi 14h)
    dt_peak = datetime(2026, 10, 20, 14, 0, tzinfo=timezone.utc)
    res_peak = scaler.predict_optimal_pool(current_active_runners=10, target_timestamp=dt_peak)
    assert res_peak["optimal_pool"] >= 5

    # Nuit de week-end (dimanche 03h)
    dt_night = datetime(2026, 10, 18, 3, 0, tzinfo=timezone.utc)
    res_night = scaler.predict_optimal_pool(current_active_runners=15, target_timestamp=dt_night)
    assert res_night["optimal_pool"] <= 5
    assert res_night["action"] == "scale_down"


def test_propose_runner_autoscaling():
    prop = propose_runner_autoscaling(current_pool=15, queue_pending=2)
    assert prop.proposal_type == ProposalType.SCALE_RUNNERS
    assert 0.0 <= prop.risk <= 0.40
    assert prop.confidence >= 0.80
    assert prop.is_auto_executable() is True
