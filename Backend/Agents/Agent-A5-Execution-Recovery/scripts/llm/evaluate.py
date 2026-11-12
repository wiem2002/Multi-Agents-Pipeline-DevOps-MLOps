"""Évalue le conseiller canary sur le jeu de test (D-039) : modèle de base ou adaptateur LoRA.

Usage : ``.venv\\Scripts\\python scripts\\llm\\evaluate.py [--lora] [--limit 100]``
Mesures : taux de sorties JSON valides, accord avec l'étiquette prudente, PAUSE manquées (CONTINUE alors que
l'étiquette dit PAUSE), latence moyenne. Écrit ``data/llm/eval_base.json`` ou ``data/llm/eval_lora.json``.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from a5.adapters.hf_llm import LocalHfAdvisor
from a5.llm import CanaryContext

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "models" / "Qwen3-0.6B"
LORA = ROOT / "models" / "a5-advisor-lora"
DATA = ROOT / "data" / "llm" / "canary_test.jsonl"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--lora", action="store_true", help="charger l'adaptateur LoRA entraîné")
    parser.add_argument("--limit", type=int, default=100)
    args = parser.parse_args()
    advisor = LocalHfAdvisor(BASE, LORA if args.lora else None)
    rows = [json.loads(line) for line in DATA.read_text(encoding="utf-8").splitlines()][: args.limit]
    valid = agree = missed_pause = 0
    started = time.perf_counter()
    for row in rows:
        try:
            advice = advisor.advise_canary(CanaryContext.model_validate(row["context"]))
        except ValueError:
            continue
        valid += 1
        agree += advice.decision == row["label"]
        missed_pause += advice.decision == "CONTINUE" and row["label"] == "PAUSE"
    elapsed = time.perf_counter() - started
    n = len(rows)
    report = {
        "model": "lora" if args.lora else "base",
        "examples": n,
        "valid_json_rate": valid / n if n else 0.0,
        "agreement": agree / n if n else 0.0,
        "missed_pause": missed_pause,
        "mean_latency_s": elapsed / n if n else 0.0,
    }
    out = ROOT / "data" / "llm" / f"eval_{report['model']}.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
