"""Un test de bout en bout par idée A6 : entrée → outils réellement appelés → observation → validation → sortie."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("AGENTDEPLOY_FAST", "1")
os.environ.setdefault("AGENTDEPLOY_MEMORY_DIR", __import__("tempfile").mkdtemp(prefix="agentdeploy_mem_"))

import pytest  # noqa: E402

from agentkit import memory as ltm  # noqa: E402
from agents.a6_sentinel import policy  # noqa: E402
from agents.a6_sentinel.world import ServiceState, World, story_states  # noqa: E402
from platform_agents import Platform  # noqa: E402

DEPLOY = "Peut-on déployer churn-xgb v15 sur prediction-api cet après-midi ?"


@pytest.fixture(scope="module")
def platform():
    return Platform()


def _sig(r, tool):
    return [e["result"] for e in r.trace.events if e["kind"] == "observation" and e["name"] == tool]


def test_s01_slo_guardian_holds_deploy(platform):
    r = platform.assess(DEPLOY, "expert", verbose=False, save_trace=False)
    lat = _sig(r, "forecast_latency")[0]
    assert lat["status"] in ("SLO_RISK", "SLO_BREACH_LIKELY") and r.final["deploy_recommendation"] == "HOLD"


def test_s02_drift_early_warning_fraud_api(platform):
    r = platform.assess("Comment va fraud-api ?", "expert", verbose=False, save_trace=False)
    d = _sig(r, "check_drift")[0]
    assert d["status"] == "DRIFT_SUSPECTED" and not d["drifted_features"]     # seul le détecteur ML le voit
    assert "RB-DRIFT-02" in r.final["report_md"]


def test_s03_cascade_feature_store_failure(platform):
    r = platform.assess("Le feature-store est en panne : quels services sont menacés ?", "expert",
                        verbose=False, save_trace=False)
    c = _sig(r, "simulate_cascade")[0]
    assert c["status"] == "CASCADE_SUSPECTED" and "web-checkout" in c["business_critical_exposed"]


def test_b01_recurrence_radar(platform):
    r = platform.assess("Fais le point sur la fiabilité de prediction-api.", "expert", verbose=False, save_trace=False)
    rec = _sig(r, "estimate_recurrence")[0]
    assert rec["category"] == "DEPENDENCY" and "INC-042" in rec["source_incidents"]


def test_b02_staleness_found_when_everything_looks_green(platform):
    r = platform.assess("Le tableau de bord de ranking-api est tout vert. Tout va vraiment bien ?", "expert",
                        verbose=False, save_trace=False)
    f = _sig(r, "check_data_freshness")[0]
    assert f["status"] == "STALE_INPUT_RISK" and f["frozen_features"] and f.get("interplay_with_drift")
    assert _sig(r, "check_drift")[0]["status"] == "STABLE"
    assert r.final["risk_level"] == "MEDIUM" and "RB-FRESH-01" in r.final["report_md"]


def test_b02_fresh_and_aging_states():
    st = story_states()
    st["ranking-api"].freshness = "fresh"
    st["fraud-api"].freshness = "aging"
    w = World(states=st, name="t", fast=True)
    p = Platform(world=w)
    r = p.assess("Comment va ranking-api ?", "expert", verbose=False, save_trace=False)
    assert _sig(r, "check_data_freshness")[0]["status"] == "FRESH"
    r = p.assess("Comment va fraud-api ?", "expert", verbose=False, save_trace=False)
    assert _sig(r, "check_data_freshness")[0]["status"] == "STALENESS_RISK"


def test_b03_recovery_readiness_web_checkout(platform):
    r = platform.assess("Si la région eu-west-1 tombe, web-checkout peut-il basculer sur la région de secours ?",
                        "expert", verbose=False, save_trace=False)
    rec = _sig(r, "assess_recovery_readiness")[0]
    assert rec["status"] == "RECOVERY_NOT_READY" and rec["blocking_dependencies"] == ["redis"]
    assert not rec["region_loss_simulation"]["can_fail_over"]
    assert r.final["accepted"] and "RB-DR-01" in r.final["report_md"]


def test_b03_ready_when_all_replicated():
    st = {s: ServiceState() for s in story_states()}
    p = Platform(world=World(states=st, name="t2", fast=True))
    r = p.assess("La voie de secours de fraud-api est-elle prête ?", "expert", verbose=False, save_trace=False)
    assert _sig(r, "assess_recovery_readiness")[0]["status"] == "RECOVERY_READY"


def test_policy_new_signals():
    sig = [{"signal_id": "A6-S06:x", "kind": "freshness", "status": "STALE_INPUT_RISK"}]
    assert policy.risk_floor(sig)[0] == "MEDIUM" and policy.deploy_floor(sig)[0] == "PROCEED_WITH_GUARDRAILS"
    sig = [{"signal_id": "A6-S07:x", "kind": "recovery", "status": "RECOVERY_DEGRADED"}]
    assert policy.risk_floor(sig)[0] == "LOW"


def test_validator_requires_freshness_and_recovery(platform):
    from agentkit.ledger import EvidenceLedger
    from agentkit.tools import ToolContext
    from agents.a6_sentinel import agent as a6
    from agents.a6_sentinel.tools import SubmitArgs, validate_assessment
    ctx = ToolContext(agent_id="A6", ledger=EvidenceLedger(), services=a6.services(platform.world))
    errs, _ = validate_assessment(SubmitArgs(task_type="deploy_gate", service="prediction-api", risk_level="LOW",
                                             deploy_recommendation="PROCEED", headline="tout va bien, on déploie"), ctx)
    assert any("check_data_freshness" in e for e in errs) and any("assess_recovery_readiness" in e for e in errs)


def test_long_term_memory_trend(platform):
    for _ in range(2):
        platform.assess(DEPLOY, "expert", verbose=False, save_trace=False)
    assert len(ltm.assessments("prediction-api")) >= 2
    r = platform.assess(DEPLOY, "expert", verbose=False, save_trace=False)
    h = _sig(r, "get_assessment_history")[0]
    assert len(h["assessments"]) >= 2 and h["trend"] == "stable"
