"""
Test d'intégration complet et de cohérence multi-agents A2 & A6 :
1. A6 évaluation de fiabilité et prédiction de dérive (ReliabilityAssessment)
2. A2 diagnostic de cause racine et consultation du drift (DiagnosisReport)
3. Synchronisation A2 -> A6 lors de la validation d'un incident
4. Workflow orchestré complet intégrant A1, A6, A2, A3, A7 et HITL
"""
import subprocess
import sys
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
VENV_PYTHON = ROOT / ".venv" / "Scripts" / "python.exe"
PYTHON = str(VENV_PYTHON) if VENV_PYTHON.exists() else sys.executable
A7_DIR = ROOT / "Agent-CI-CD-Efficiency-FinOps"
A6_DIR = ROOT / "Agent-A6-Reliability-Drift"
A2_DIR = ROOT / "Agent-A2-Diagnosis-RCA"


def run_isolated(code: str, cwd: Path, timeout: int = 120) -> dict:
    """Exécute un bloc de code Python dans le contexte propre d'un agent."""
    res = subprocess.run(
        [PYTHON, "-c", code],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if res.returncode != 0:
        raise RuntimeError(f"Code failed ({res.returncode}):\nSTDOUT: {res.stdout}\nSTDERR: {res.stderr}")
    for line in res.stdout.strip().splitlines()[::-1]:
        if line.startswith("{") and line.endswith("}"):
            return json.loads(line)
    return {"raw_stdout": res.stdout}


def test_a6_reliability_assessment_isolated():
    """A6 évalue la fiabilité, prédit le risque et formule une recommandation (ReliabilityAssessment)."""
    code = """
import json
import api_a6

# Test intention drift
drift = api_a6.bus_handle("drift", {"service": "prediction-api"})
assert drift.get("service") == "prediction-api"

# Test intention reliability_assessment
req_body = {
    "intent": "reliability_assessment",
    "payload": {"service": "prediction-api"},
    "from": "ORCHESTRATOR"
}
res = api_a6.request(req_body)
assert res.get("status") == "OK"
assert res.get("message_type") == "ReliabilityAssessment"
assessment = res.get("assessment", {})
assert assessment.get("risk_level") in ("LOW", "MEDIUM", "HIGH", "CRITICAL")
assert assessment.get("deploy_recommendation") in ("DEPLOY", "WAIT", "ROLLBACK")
assert "signals" in assessment

print(json.dumps({
    "status": "OK",
    "risk_level": assessment.get("risk_level"),
    "recommendation": assessment.get("deploy_recommendation"),
    "drift_features": len(drift.get("features", []))
}))
"""
    out = run_isolated(code, A6_DIR)
    assert out.get("status") == "OK"
    assert out.get("risk_level") in ("LOW", "MEDIUM", "HIGH", "CRITICAL")
    assert out.get("drift_features", 0) > 0


def test_a2_diagnosis_and_rca_report_isolated():
    """A2 reçoit un incident, exécute l'analyse causale et produit un DiagnosisReport."""
    code = """
import json
import api_a2

assert "INC-101" in api_a2.store.cases

# Déclenchement du diagnostic complet
res = api_a2.request({
    "intent": "diagnosis",
    "payload": {"incident_id": "INC-101"},
    "from": "ORCHESTRATOR"
})
assert res.get("status") in ("OK", "DIAGNOSIS_PROPOSED", "UNCONFIRMED", "NEEDS_HUMAN_REVIEW")
assert res.get("root_cause") == "DATA_ISSUE"
assert "report" in res
assert res.get("confidence", 0) > 0.5

print(json.dumps({
    "status": "OK",
    "root_cause": res.get("root_cause"),
    "confidence": res.get("confidence")
}))
"""
    out = run_isolated(code, A2_DIR)
    assert out.get("status") == "OK"
    assert out.get("root_cause") == "DATA_ISSUE"
    assert out.get("confidence", 0) > 0.5


def test_a2_to_a6_incident_validation_isolated():
    """A6 reçoit et intègre les incidents validés par A2 dans sa mémoire longue durée."""
    code = """
import json
import api_a6

init_len = len(api_a6.world.incident_history())
fake_validated = {
    "id": "INC-TEST-VALIDATED",
    "service": "prediction-api",
    "category": "DATA",
    "validated": True,
    "summary": "Résolution de drift par validation humaine",
    "resolution": "Pipeline réentraîné"
}
resp = api_a6.incidents_in(fake_validated)
assert resp.get("status") == "RECORDED"
assert resp.get("known_incidents") >= init_len

print(json.dumps({"status": "OK", "known_incidents": resp.get("known_incidents")}))
"""
    out = run_isolated(code, A6_DIR)
    assert out.get("status") == "OK"
    assert out.get("known_incidents", 0) > 0


def test_orchestration_loop_with_a2_and_a6_isolated():
    """L'orchestrateur exécute le workflow et coordonne A1, A6, A2, A3, A7 et HITL."""
    code = """
import json
import api_a7

body = {
    "repo": "agentdeploy/demo-service",
    "workflow": ".github/workflows/ci.yml",
    "runner": "ubuntu-latest",
    "metrics": {"p95_ms": 1.2, "psi": 0.22, "peak_mib": 3.1}
}

wf = api_a7.start_orchestrated_workflow(body)
assert wf.get("workflow_id") is not None
stages = {st["id"]: st for st in wf.get("stages", [])}
assert stages["reliability"]["status"] == "success"
assert stages["rca"]["status"] == "success"
assert stages["optimizer"]["status"] == "success"

print(json.dumps({
    "status": "OK",
    "workflow_id": wf.get("workflow_id"),
    "a6_detail": stages["reliability"]["detail"],
    "a2_detail": stages["rca"]["detail"],
    "proposals": len(wf.get("hitl_proposals", []))
}))
"""
    out = run_isolated(code, A7_DIR)
    assert out.get("status") == "OK"
    assert "A6" in out.get("a6_detail") or "SLO" in out.get("a6_detail")
    assert "A2" in out.get("a2_detail") or "Incident" in out.get("a2_detail")
