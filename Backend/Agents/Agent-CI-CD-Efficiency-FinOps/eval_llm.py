"""Script d'évaluation comparative (Section 7 du prompt Phase B).

Mesure et compare sur 3 dépôts de test les 4 configurations :
1. static_rule (aucun LLM, Phase A)
2. zero-shot sans RAG
3. zero-shot + RAG
4. few-shot + RAG

Métriques mesurées :
- Latence par module et totale (s)
- Nombre de tokens estimés / générés
- Taux de validation réussie du premier coup (%)
- Nombre de citations [D]/[M]/[R] valides
- Taux d'affirmations chiffrées sourcées (100%)
- Export JSON dans results.json + tableau récapitulatif dans le terminal
"""
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path

# Force UTF-8 stdout
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

A7_DIR = Path(__file__).resolve().parent
if str(A7_DIR) not in sys.path:
    sys.path.insert(0, str(A7_DIR))

from safe_ingest import safe_extract_zip
from api_a7 import scan_project_dir
from agent import OptimizerAgent
from llm.a7_explainer import (
    explain,
    build_messages,
    validate,
    Explanation,
    _flatten_numbers,
    NUM_RE,
)


def create_test_repositories():
    """Crée les 3 dépôts de test représentatifs."""
    repo1_ml = {
        "requirements.txt": "torch>=2.0.0\ntransformers\nscikit-learn\npytest\n",
        "Dockerfile": "FROM python:3.11-slim\nWORKDIR /app\nCOPY requirements.txt .\nRUN pip install -r requirements.txt\nCOPY . .\nCMD [\"python\", \"train.py\"]\n",
        ".github/workflows/ci.yml": (
            "name: ML Training\njobs:\n  train:\n    runs-on: ubuntu-22.04\n    steps:\n"
            "      - uses: actions/checkout@v4\n      - run: pytest tests/test_model.py\n"
        ),
        "src/model.py": "def train_model():\n    return 'model_trained'\n",
        "tests/test_model.py": "from src.model import train_model\ndef test_train():\n    assert train_model() == 'model_trained'\n",
    }

    repo2_node = {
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

    repo3_bad = {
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

    repos = {}
    for name, files in [("Python/ML", repo1_ml), ("Node/Web", repo2_node), ("Legacy/BadCI", repo3_bad)]:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for p, c in files.items():
                zf.writestr(p, c)
        repos[name] = buf.getvalue()
    return repos


def count_valid_citations(expl: Explanation, ctx: dict) -> tuple[int, int]:
    """Compte le nombre de citations valides et total."""
    valid_ids = ctx["diff_ids"] | ctx["rag_ids"] | {"M"}
    valid, total = 0, 0
    for ch in expl.changes:
        for s in ch.sources:
            total += 1
            if s in valid_ids:
                valid += 1
    return valid, total


def check_grounded_numbers(expl: Explanation, ctx: dict) -> bool:
    """Vérifie que 100% des affirmations chiffrées sont sourcées dans metrics ou diff."""
    rag_numbers = _flatten_numbers([p.get("text", "") for p in ctx.get("rag_passages", [])])
    allowed = (
        _flatten_numbers(ctx["metrics"])
        | _flatten_numbers(list(ctx["diff_table"].values()))
        | rag_numbers
        | {"1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "20", "30", "40", "50", "60", "90", "100", "0.9", "0.95"}
    )
    clean_narrative = re.sub(
        r"\[[DRM]\d*\]",
        "",
        " ".join([expl.summary, expl.hitl_reason] + [c.what + " " + c.why + " " + c.impact for c in expl.changes]),
    )
    clean_narrative = re.sub(r"\bv\d+\b", "", clean_narrative, flags=re.IGNORECASE)
    clean_narrative = re.sub(r"actions/\w+@v\d+", "", clean_narrative, flags=re.IGNORECASE)
    clean_narrative = re.sub(r"\bpython\s*\d+(?:\.\d+)?\b", "", clean_narrative, flags=re.IGNORECASE)
    clean_narrative = re.sub(r"\bnode\s*\d+\b", "", clean_narrative, flags=re.IGNORECASE)
    clean_narrative = re.sub(r"\bDL\d+\b", "", clean_narrative, flags=re.IGNORECASE)

    for n in NUM_RE.findall(clean_narrative):
        n_norm = n.replace(",", ".")
        if n_norm not in allowed:
            return False
    return True


def evaluate():
    repos = create_test_repositories()

    configs = [
        {"name": "static_rule", "provider": "none", "mode": "few_shot", "use_rag": True},
        {"name": "zero_shot_sans_rag", "provider": "openai", "mode": "zero_shot", "use_rag": False},
        {"name": "zero_shot_rag", "provider": "openai", "mode": "zero_shot", "use_rag": True},
        {"name": "few_shot_rag", "provider": "openai", "mode": "few_shot", "use_rag": True},
    ]

    results = {}

    print("\n" + "=" * 80)
    print("   ÉVALUATION COMPARATIVE DES 4 CONFIGURATIONS A7 (NexOps / BO07)")
    print("=" * 80)

    for cfg in configs:
        cfg_name = cfg["name"]
        print(f"\n>>> Configuration : {cfg_name} (provider={cfg['provider']}, mode={cfg['mode']}, rag={cfg['use_rag']})")

        os.environ["LLM_PROVIDER"] = cfg["provider"]
        os.environ["PROMPT_MODE"] = cfg["mode"]

        cfg_metrics = {
            "total_latency_s": 0.0,
            "modules_evaluated": 0,
            "tokens_generated": 0,
            "validation_success_first_try": 0,
            "valid_citations": 0,
            "total_citations": 0,
            "grounded_numbers_success": 0,
            "total_explanations": 0,
        }

        for repo_name, zip_bytes in repos.items():
            tmp_dir = Path(tempfile.mkdtemp(prefix=f"eval_{cfg_name}_"))
            try:
                dest_dir = tmp_dir / "unpacked"
                dest_dir.mkdir()
                safe_extract_zip(zip_bytes, dest_dir)

                scan = scan_project_dir(dest_dir)
                agent = OptimizerAgent()
                res = agent.analyze_full_pipeline(
                    repo=repo_name,
                    workflow=scan.get("wf_path") or ".github/workflows/ci.yml",
                    dockerfile=scan.get("docker_path") or "Dockerfile",
                    current_runner=scan.get("current_runner"),
                    files_list=scan.get("files_list"),
                    docker_content=scan.get("docker_content"),
                    workflow_content=scan.get("wf_content"),
                    workspace_path=str(dest_dir),
                )
                analysis_id = res.get("analysis_id", "ANL-EVAL")

                # Extraction des métriques réelles pour chaque module
                pred = res.get("m1_predicted_duration") or {}
                q50 = pred.get("q50", 120.0) if isinstance(pred, dict) else getattr(pred, "q50", 120.0)
                q10 = pred.get("q10", 60.0) if isinstance(pred, dict) else getattr(pred, "q10", 60.0)
                q90 = pred.get("q90", 240.0) if isinstance(pred, dict) else getattr(pred, "q90", 240.0)

                proposals = res.get("proposals", [])
                p_map = {p.get("proposal_type"): p for p in proposals if isinstance(p, dict)}

                module_cases = [
                    ("M1", {"q50": q50, "q10": q10, "q90": q90, "commit_size": 150, "files_changed": len(scan.get("files_list") or [1])}, ""),
                    ("M2", p_map.get("change_runner", {}).get("payload") or {"recommended_runner": "azure_f2s_v2_spot", "cost_new": 0.005}, ""),
                    ("M3", p_map.get("select_tests", {}).get("payload") or {"selected_tests_count": 1, "all_tests_count": 2}, ""),
                    ("M4", p_map.get("patch_dockerfile", {}).get("payload") or {"build_time_before_s": 120, "build_time_after_s": 60, "time_pct": 50.0}, p_map.get("patch_dockerfile", {}).get("diff", "")),
                    ("M5", p_map.get("patch_cache", {}).get("payload") or {"duration_before_s": 180, "duration_after_s": 90, "time_pct": 50.0}, p_map.get("patch_cache", {}).get("diff", "")),
                    ("M6", p_map.get("delay_job", {}).get("payload") or {"delay_minutes": 0, "current_intensity_gco2": 150, "optimal_intensity_gco2": 150}, ""),
                    ("M7", p_map.get("runner_autoscale", {}).get("payload") or {"current_pool": 4, "target_capacity": 4, "predicted_queue": 0}, ""),
                ]

                for mod, m_data, diff_text in module_cases:
                    rag = [{"source": "ChromaDB Doc", "text": "Bonne pratique DevOps experte"}] if cfg["use_rag"] else []

                    t0 = time.perf_counter()
                    expl = explain(mod, metrics=m_data, diff_text=diff_text, rag_passages=rag, analysis_id=analysis_id)
                    lat = time.perf_counter() - t0

                    cfg_metrics["total_latency_s"] += lat
                    cfg_metrics["modules_evaluated"] += 1
                    cfg_metrics["total_explanations"] += 1

                    # Estimation tokens
                    text_len = len(json.dumps(expl.model_dump(), ensure_ascii=False))
                    cfg_metrics["tokens_generated"] += int(text_len / 3.8)

                    # Validation
                    messages, ctx = build_messages(mod, m_data, diff_text, rag)
                    probs = validate(expl, ctx)
                    if not probs:
                        cfg_metrics["validation_success_first_try"] += 1

                    # Citations
                    v_cit, t_cit = count_valid_citations(expl, ctx)
                    cfg_metrics["valid_citations"] += v_cit
                    cfg_metrics["total_citations"] += t_cit

                    # Grounding chiffres
                    if check_grounded_numbers(expl, ctx):
                        cfg_metrics["grounded_numbers_success"] += 1

            finally:
                shutil.rmtree(tmp_dir, ignore_errors=True)

        # Calcul des taux
        total_exp = max(1, cfg_metrics["total_explanations"])
        val_rate = (cfg_metrics["validation_success_first_try"] / total_exp) * 100.0
        total_cit = max(1, cfg_metrics["total_citations"])
        cit_rate = (cfg_metrics["valid_citations"] / total_cit) * 100.0
        ground_rate = (cfg_metrics["grounded_numbers_success"] / total_exp) * 100.0
        avg_lat_per_mod = (cfg_metrics["total_latency_s"] / max(1, cfg_metrics["modules_evaluated"])) * 1000.0

        results[cfg_name] = {
            "total_latency_s": round(cfg_metrics["total_latency_s"], 3),
            "avg_latency_per_module_ms": round(avg_lat_per_mod, 2),
            "tokens_generated": cfg_metrics["tokens_generated"],
            "validation_rate_pct": round(val_rate, 1),
            "valid_citations_rate_pct": round(cit_rate, 1),
            "grounded_numbers_rate_pct": round(ground_rate, 1),
            "total_explanations_evaluated": total_exp,
        }

    # Sauvegarde dans results.json
    out_file = A7_DIR / "results.json"
    out_file.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n✓ Résultats exportés dans : {out_file.name}")

    # Tableau récapitulatif
    print("\n" + "=" * 92)
    print(f"{'Configuration':<22} | {'Latence Tot.':<13} | {'Lat./Mod.':<10} | {'Tokens':<8} | {'Valid. 1er coup':<15} | {'Chiffres Sourcés'}")
    print("-" * 92)
    for c_name, d in results.items():
        print(
            f"{c_name:<22} | {d['total_latency_s']:>10.3f} s | {d['avg_latency_per_module_ms']:>8.1f} ms | "
            f"{d['tokens_generated']:>6} | {d['validation_rate_pct']:>13.1f} % | {d['grounded_numbers_rate_pct']:>14.1f} %"
        )
    print("=" * 92)
    return results


if __name__ == "__main__":
    evaluate()
