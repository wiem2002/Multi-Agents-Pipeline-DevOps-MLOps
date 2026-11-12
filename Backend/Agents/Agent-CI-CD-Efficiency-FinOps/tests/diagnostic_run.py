"""Diagnostic avant modification (Section 0 du prompt utilisateur)
Exécute 4 passages (Repo 1 -> Repo 2 -> Repo 3 -> Repo 1) sur le code existant non modifié.
"""
import io
import json
import os
import sys
import uuid
import zipfile
from pathlib import Path

A7_DIR = Path(__file__).resolve().parent.parent
if str(A7_DIR) not in sys.path:
    sys.path.insert(0, str(A7_DIR))

from safe_ingest import safe_extract_zip
from api_a7 import scan_project_dir
from agent import OptimizerAgent

def make_zips():
    # 1. Python/ML avec Dockerfile et tests
    repo1 = {
        "requirements.txt": "torch>=2.0.0\ntransformers\nscikit-learn\npytest\n",
        "Dockerfile": "FROM python:3.11-slim\nWORKDIR /app\nCOPY requirements.txt .\nRUN pip install -r requirements.txt\nCOPY . .\nCMD [\"python\", \"train.py\"]\n",
        ".github/workflows/ci.yml": (
            "name: ML Training\njobs:\n  train:\n    runs-on: ubuntu-22.04\n    steps:\n"
            "      - uses: actions/checkout@v4\n      - run: pytest tests/test_model.py\n"
        ),
        "src/model.py": "def train_model():\n    return 'model_trained'\n",
        "tests/test_model.py": "from src.model import train_model\ndef test_train():\n    assert train_model() == 'model_trained'\n",
    }

    # 2. Node sans tests ni Dockerfile
    repo2 = {
        "package.json": json.dumps({
            "name": "sample-node-service",
            "version": "1.0.0",
            "dependencies": {"express": "^4.18.2", "cors": "^2.8.5"}
        }, indent=2),
        "server.js": "const express = require('express');\nconst app = express();\napp.get('/', (req,res)=>res.send('ok'));\napp.listen(3000);\n",
        "index.js": "module.exports = require('./server');\n",
        ".github/workflows/deploy.yml": (
            "name: Node Deploy\njobs:\n  deploy:\n    runs-on: ubuntu-latest\n    steps:\n"
            "      - uses: actions/checkout@v4\n      - run: node server.js &\n"
        ),
    }

    # 3. Mauvais workflow et mauvais Dockerfile
    repo3 = {
        "requirements.txt": "flask\nrequests\npytest\n",
        "Dockerfile": (
            "FROM python:3.11\n"
            "COPY . /app\n"
            "WORKDIR /app\n"
            "RUN apt-get update && apt-get install -y curl\n"
            "RUN pip install -r requirements.txt\n"
            "CMD [\"python\", \"app.py\"]\n"
        ),
        ".github/workflows/ci.yml": (
            "name: Bad CI\njobs:\n  test:\n    runs-on: windows-latest\n    steps:\n"
            "      - uses: actions/checkout@v2\n"
            "      - uses: actions/setup-python@v2\n"
            "      - run: pytest tests/test_api.py\n"
        ),
        "src/app.py": "def handle():\n    return 'ok'\n",
        "tests/test_api.py": "from src.app import handle\ndef test_handle():\n    assert handle() == 'ok'\n",
    }

    zips = {}
    for name, files in [("repo1_ml", repo1), ("repo2_node", repo2), ("repo3_bad", repo3)]:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for p, c in files.items():
                zf.writestr(p, c)
        zips[name] = buf.getvalue()
    return zips

def run_diagnostic():
    zips = make_zips()
    passes = [
        ("Pass 1 (Repo ML)", zips["repo1_ml"]),
        ("Pass 2 (Repo Node)", zips["repo2_node"]),
        ("Pass 3 (Repo Bad)", zips["repo3_bad"]),
        ("Pass 4 (Repo ML - Repeat)", zips["repo1_ml"]),
    ]

    agent = OptimizerAgent()
    records = []

    workspaces_base = A7_DIR / "data" / "workspaces"
    workspaces_base.mkdir(parents=True, exist_ok=True)

    for pass_label, zip_bytes in passes:
        analysis_id = f"ws_diag_{uuid.uuid4().hex[:8]}"
        ws_dir = workspaces_base / analysis_id
        ws_dir.mkdir(parents=True, exist_ok=True)
        safe_extract_zip(zip_bytes, ws_dir)

        scan = scan_project_dir(ws_dir)
        repo_name = pass_label.split()[2].strip("()")
        res = agent.analyze_full_pipeline(
            repo=repo_name,
            workflow=scan.get("wf_path") or ".github/workflows/ci.yml",
            dockerfile=scan.get("docker_path") or "Dockerfile",
            current_runner=scan.get("current_runner"),
            files_list=scan.get("files_list"),
            docker_content=scan.get("docker_content"),
            workflow_content=scan.get("wf_content"),
            workspace_path=str(ws_dir),
        )

        pred = res.get("m1_predicted_duration") or {}
        q50 = pred.get("q50") if isinstance(pred, dict) else getattr(pred, "q50", None)

        m2 = next((p for p in res.get("proposals", []) if p.get("proposal_type") == "change_runner"), {})
        m3 = next((p for p in res.get("proposals", []) if p.get("proposal_type") == "select_tests"), {})
        m4 = next((p for p in res.get("proposals", []) if p.get("proposal_type") == "patch_dockerfile"), {})
        m5 = next((p for p in res.get("proposals", []) if p.get("proposal_type") == "patch_cache"), {})
        m6 = next((p for p in res.get("proposals", []) if p.get("proposal_type") == "delay_job"), {})
        m7 = next((p for p in res.get("proposals", []) if p.get("proposal_type") == "runner_autoscale"), {})

        # Extract values + provenance
        m2_payload = m2.get("payload", {})
        m2_gain = m2.get("expected_gain", {})
        m2_val = f"{m2_payload.get('recommended_runner')} ({m2_gain.get('cost_pct', 0)}%)"

        m3_payload = m3.get("payload", {})
        m3_val = f"{len(m3_payload.get('selected_tests', []))}/{m3_payload.get('all_tests_count', 0)} tests"

        m4_payload = m4.get("payload", {})
        m4_val = f"{m4_payload.get('action_type') or m4_payload.get('action', 'none')}"

        m5_payload = m5.get("payload", {})
        m5_val = f"{m5_payload.get('action_type') or m5_payload.get('action', 'none')}"

        m6_payload = m6.get("payload", {})
        m6_gain = m6.get("expected_gain", {})
        m6_val = f"delay={m6_payload.get('delay_minutes')}m, avoid={m6_gain.get('co2_g', 0)}g"

        m7_payload = m7.get("payload", {})
        m7_val = f"target={m7_payload.get('target_capacity', {}).get('value')}, action={m7_payload.get('action')}"

        records.append({
            "pass": pass_label,
            "analysis_id": analysis_id,
            "runner": f"{scan.get('current_runner')} [{scan.get('runner_info', {}).get('provenance', 'unknown')}]",
            "m1_q50": f"{round(q50, 1)}s [CALCULÉ]" if q50 is not None else "indisponible",
            "m2": f"{m2_val} [CALCULÉ]",
            "m3": f"{m3_val} [MESURÉ]",
            "m4": f"{m4_val} [{m4_payload.get('provenance', {}).get('action_type', 'none')}]",
            "m5": f"{m5_val} [{m5_payload.get('provenance', {}).get('action_type', 'none')}]",
            "m6": f"{m6_val} [CALCULÉ]",
            "m7": f"{m7_val} [CALCULÉ]",
        })

    print(json.dumps(records, indent=2, ensure_ascii=False))

if __name__ == "__main__":
    run_diagnostic()
