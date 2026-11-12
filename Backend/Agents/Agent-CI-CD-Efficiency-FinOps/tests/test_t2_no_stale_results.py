"""Tests T2 : Suppression des replis trompeurs et constantes en dur (R1, R2)."""
import io
import zipfile
import pytest
from pathlib import Path
import api_a7
from api_a7 import overview, get_latest_workflow, scan_project_dir, active_workflows, proposals_memory


def test_t2_fresh_overview_has_zero_kpis():
    """Vérifie que l'ouverture de l'application (état fresh) affiche des métriques à '—' sans valeur résiduelle."""
    active_workflows.clear()
    proposals_memory.clear()
    data = overview()
    kpis = {k["label"]: k["value"] for k in data.get("kpis", [])}
    assert kpis.get("Économie FinOps moyenne") == "—"
    assert kpis.get("Réduction durée CI") == "—"
    assert kpis.get("Empreinte CO2 évitée") == "—"
    assert kpis.get("Propositions en attente HITL") == "—"


def test_t2_latest_workflow_none_when_fresh():
    """Vérifie que /api/workflow/latest renvoie bien status 'none' sans ancien workflow."""
    active_workflows.clear()
    res = get_latest_workflow()
    assert res.get("status") == "none"


def test_t2_scan_project_detects_clean_structure(tmp_path):
    """Vérifie que scan_project_dir inspecte correctement un dépôt sans données résiduelles."""
    ws = tmp_path / "test_workspace"
    ws.mkdir()
    (ws / "src").mkdir()
    (ws / "src" / "api.py").write_text("print('clean code')\n", encoding="utf-8")
    (ws / ".github").mkdir()
    (ws / ".github" / "workflows").mkdir(parents=True)
    (ws / ".github" / "workflows" / "ci.yml").write_text(
        "name: CI\non: push\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n      - run: pytest\n",
        encoding="utf-8"
    )

    scan = scan_project_dir(ws)
    assert scan["total_files"] == 2
    assert "ci.yml" in scan["wf_path"]
    assert scan["detected_runner"] == "ubuntu-latest"
    assert scan["current_runner"] == "linux_2_core"
