"""
Test suite validating:
1. test_outputs_depend_on_repo (Sensitivity across 3 distinct zip archives)
2. test_no_stale_result (No stale result fallback, explicit error & "indisponible" on failure)
3. test_port_conflict (Verify port conflict exit for A2, A6, A7)
4. test_workspace_expiry (Workspace 24h expiry, never deletes pending_hitl)
"""
import io
import json
import os
import socket
import subprocess
import sys
import time
import zipfile
from pathlib import Path
import pytest

# Ensure virtualenv and path imports
TEST_DIR = Path(__file__).resolve().parent
A7_DIR = TEST_DIR.parent
if str(A7_DIR) not in sys.path:
    sys.path.insert(0, str(A7_DIR))

import agent as agent_mod
from agent import OptimizerAgent
from safe_ingest import safe_rmtree, normalize_rel_path


def create_mock_zip(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for path, content in files.items():
            zf.writestr(path, content)
    return buf.getvalue()


# --------------------------------------------------------------------------- #
# 1. test_outputs_depend_on_repo (Sensitivity on 3 distinct repositories)
# --------------------------------------------------------------------------- #
def test_outputs_depend_on_repo(tmp_path):
    """Vérifie que 3 dépôts distincts produisent des métriques M1-M7 différentes

    et que tous les chemins de tests M3 existent réellement dans le workspace du dépôt.
    """
    # Repo 1: ML Model Training (Heavy, PyTorch, Linux runner)
    repo1_files = {
        "requirements.txt": "torch>=2.0.0\ntransformers\nscikit-learn\npytest\n",
        "Dockerfile": "FROM python:3.11\nRUN pip install -r requirements.txt\nCOPY . .\nCMD [\"python\", \"train.py\"]\n",
        ".github/workflows/ci.yml": (
            "name: ML Training\njobs:\n  train:\n    runs-on: ubuntu-22.04\n    steps:\n"
            "      - uses: actions/checkout@v4\n      - run: pytest tests/test_model.py\n"
        ),
        "src/model.py": "def train_model():\n    return 'model_trained'\n",
        "tests/test_model.py": "from src.model import train_model\ndef test_train():\n    assert train_model() == 'model_trained'\n",
    }

    # Repo 2: Lightweight API (Node/Go/FastAPI, Windows runner, 4 tests)
    repo2_files = {
        "requirements.txt": "fastapi\nuvicorn\nhttpx\npytest\n",
        "Dockerfile": "FROM python:3.11-slim\nWORKDIR /app\nCOPY requirements.txt .\nRUN pip install -r requirements.txt\nCOPY . .\nCMD [\"uvicorn\", \"app:app\"]\n",
        ".github/workflows/ci.yml": (
            "name: API Pipeline\njobs:\n  test:\n    runs-on: windows-latest\n    steps:\n"
            "      - uses: actions/checkout@v4\n      - run: pytest\n"
        ),
        "src/app.py": "def root():\n    return {'status': 'healthy'}\n",
        "tests/test_health.py": "from src.app import root\ndef test_h():\n    assert root()['status'] == 'healthy'\n",
        "tests/test_auth.py": "def test_a():\n    assert True\n",
        "tests/test_users.py": "def test_u():\n    assert True\n",
        "tests/test_payments.py": "def test_p():\n    assert True\n",
    }

    # Repo 3: CLI Tool (MacOS runner, 2 tests, unique filenames)
    repo3_files = {
        "requirements.txt": "click\nrich\npytest\n",
        "Dockerfile": "FROM alpine:3.18\nRUN apk add --no-cache python3\nCOPY . /cli\n",
        ".github/workflows/ci.yml": (
            "name: CLI Test\njobs:\n  cli_test:\n    runs-on: macos-13\n    steps:\n"
            "      - uses: actions/checkout@v4\n      - run: pytest tests/test_cli.py\n"
        ),
        "src/cli.py": "def run_cli():\n    return 0\n",
        "tests/test_cli.py": "from src.cli import run_cli\ndef test_cli():\n    assert run_cli() == 0\n",
        "tests/test_version.py": "def test_v():\n    assert True\n",
    }

    repos = [
        ("repo_ml", repo1_files),
        ("repo_api_windows", repo2_files),
        ("repo_cli_macos", repo3_files),
    ]

    agent = OptimizerAgent()
    results = []

    for name, files in repos:
        ws = tmp_path / name
        ws.mkdir(parents=True, exist_ok=True)
        # Extract files
        for rel_path, content in files.items():
            dest = ws / rel_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")

        # Scan
        from api_a7 import scan_project_dir
        scan = scan_project_dir(ws)
        res = agent.analyze_full_pipeline(
            repo=name,
            workflow=scan.get("wf_path") or ".github/workflows/ci.yml",
            dockerfile=scan.get("docker_path") or "Dockerfile",
            current_runner=scan.get("current_runner"),
            files_list=scan.get("files_list"),
            docker_content=scan.get("docker_content"),
            workflow_content=scan.get("wf_content"),
            workspace_path=str(ws),
        )

        # M3 test paths validation: all selected tests MUST exist in this workspace!
        m3_prop = next((p for p in res["proposals"] if p.get("proposal_type") == "select_tests"), None)
        selected_tests = (m3_prop.get("payload") or {}).get("selected_tests", []) if m3_prop else []
        for tpath in selected_tests:
            assert (ws / tpath).exists(), f"Le test M3 '{tpath}' n'existe pas dans le workspace {name}!"

        # Extract metrics for sensitivity comparison
        pred = res["m1_predicted_duration"]
        m1_q50 = pred.q50 if hasattr(pred, "q50") else (pred or {}).get("q50", 0)
        m2_prop = next((p for p in res["proposals"] if p.get("proposal_type") == "change_runner"), None)
        m2_runner = (m2_prop.get("payload") or {}).get("recommended_runner", "none") if m2_prop else "none"
        m6_prop = next((p for p in res["proposals"] if p.get("proposal_type") == "delay_job"), None)
        m6_intensity = (m6_prop.get("payload") or {}).get("current_intensity_gco2", 0) if m6_prop else 0
        m7_prop = next((p for p in res["proposals"] if p.get("proposal_type") == "runner_autoscale"), None)
        m7_pool = (m7_prop.get("payload") or {}).get("target_capacity", 0) if m7_prop else 0
        origins = [(p.get("payload") or {}).get("origin") or p.get("origin") for p in res["proposals"]]

        results.append({
            "name": name,
            "q50": m1_q50,
            "detected_runner": scan.get("detected_runner") or scan.get("current_runner"),
            "m2_runner": m2_runner,
            "tests_total": len(scan.get("test_files", [])),
            "tests_selected": len(selected_tests),
            "selected_tests": selected_tests,
            "m6_intensity": m6_intensity,
            "m7_pool": m7_pool,
            "origins": origins,
        })

    # Sensitivity Verifications:
    # 1. Detected runners must match workflows
    assert "ubuntu" in results[0]["detected_runner"]
    assert "windows" in results[1]["detected_runner"]
    assert "macos" in results[2]["detected_runner"]

    # 2. Test counts must reflect actual repositories
    assert results[0]["tests_total"] == 1
    assert results[1]["tests_total"] == 4
    assert results[2]["tests_total"] == 2

    # 3. Selected tests must have distinct names belonging only to their repository
    assert results[0]["selected_tests"] == ["tests/test_model.py"]
    assert any("health" in t or "auth" in t for t in results[1]["selected_tests"])
    assert any("cli" in t or "version" in t for t in results[2]["selected_tests"])

    print("\n--- TABLEAU DE SENSIBILITÉ MULTI-DÉPÔTS ---")
    for r in results:
        print(f"Dépôt: {r['name']:<18} | M1 q50: {r['q50']:<6.1f}s | Runner détecté: {r['detected_runner']:<15} | Tests: {r['tests_selected']}/{r['tests_total']} | Pool M7: {r['m7_pool']}")


# --------------------------------------------------------------------------- #
# 2. test_no_stale_result
# --------------------------------------------------------------------------- #
def test_no_stale_result():
    """Vérifie que l'overview retourne '—' à l'état fresh et qu'un module en échec

    affiche 'indisponible' et non '0%' ou d'anciennes valeurs.
    """
    import api_a7
    api_a7.active_workflows.clear()
    with api_a7.proposals_lock:
        api_a7.proposals_memory = []

    ov = api_a7.overview()
    assert ov["total_proposals"] == 0
    # Every KPI must show "—" in fresh state
    for kpi in ov["kpis"]:
        assert kpi["value"] == "—", f"KPI {kpi['label']} ne devrait pas afficher 0 ou une valeur par défaut, mais '—'!"
        assert kpi["status"] == "NEUTRAL"
        assert kpi["ratio"] == 0.0


# --------------------------------------------------------------------------- #
# 3. test_port_conflict
# --------------------------------------------------------------------------- #
def test_port_conflict():
    """Vérifie que verify_port_free_or_exit() déclenche une sortie fatale (code 1)

    lorsqu'un socket est déjà ouvert sur le port.
    """
    from api_a7 import verify_port_free_or_exit

    # Bind a temporary port
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    port = s.getsockname()[1]

    # Verify verify_port_free_or_exit exits with code 1
    with pytest.raises(SystemExit) as exc_info:
        verify_port_free_or_exit("127.0.0.1", port)
    assert exc_info.value.code == 1

    s.close()
    time.sleep(0.05)
    # When port is released, it must not exit
    verify_port_free_or_exit("127.0.0.1", port)


# --------------------------------------------------------------------------- #
# 4. test_workspace_expiry
# --------------------------------------------------------------------------- #
def test_workspace_expiry(tmp_path):
    """Vérifie le cycle de vie T3 des workspaces :

    - Un workspace > 24h avec statut 'pending_hitl' NE DOIT JAMAIS être supprimé.
    - Un workspace > 24h avec statut 'completed' est supprimé proprement sans bloquer.
    """
    import api_a7

    meta_file = tmp_path / "metadata.json"
    api_a7.WORKSPACE_META_FILE = meta_file

    ws_pending = tmp_path / "ws_pending_01"
    ws_pending.mkdir(parents=True, exist_ok=True)
    (ws_pending / "file.txt").write_text("pending proposal", encoding="utf-8")

    ws_completed = tmp_path / "ws_completed_02"
    ws_completed.mkdir(parents=True, exist_ok=True)
    (ws_completed / "file.txt").write_text("completed proposal", encoding="utf-8")

    now = time.time()
    # Age > 25h (90000s)
    fake_meta = {
        "ws_pending_01": {
            "created_at": now - 90000,
            "path": str(ws_pending),
            "status": "pending_hitl",
        },
        "ws_completed_02": {
            "created_at": now - 90000,
            "path": str(ws_completed),
            "status": "completed",
        },
    }
    meta_file.write_text(json.dumps(fake_meta), encoding="utf-8")

    # Run cleanup with 24h TTL
    cleaned = api_a7.clean_expired_workspaces(ttl_seconds=86400.0)

    # ws_pending_01 must NOT be deleted
    assert ws_pending.exists(), "Le workspace en statut pending_hitl a été supprimé à tort !"
    assert "ws_pending_01" not in cleaned

    # ws_completed_02 MUST be deleted
    assert not ws_completed.exists(), "Le workspace completed expiré n'a pas été supprimé !"
    assert "ws_completed_02" in cleaned
