"""Construit le jeu d'entraînement synthétique du conseiller canary (D-039).

Usage : ``.venv\\Scripts\\python scripts\\llm\\build_dataset.py [--train 400] [--test 100]``
Écrit ``data/llm/canary_train.jsonl`` et ``data/llm/canary_test.jsonl`` (graines fixes : reproductible).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from a5.llm import build_canary_dataset

OUT = Path(__file__).resolve().parents[2] / "data" / "llm"


def write(rows: list[dict[str, object]], path: Path) -> None:
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    pauses = sum(1 for r in rows if r["label"] == "PAUSE")
    print(f"{path.name} : {len(rows)} exemples ({pauses} PAUSE, {len(rows) - pauses} CONTINUE)")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--train", type=int, default=400)
    parser.add_argument("--test", type=int, default=100)
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    write(build_canary_dataset(args.train, seed=1), OUT / "canary_train.jsonl")
    write(build_canary_dataset(args.test, seed=2), OUT / "canary_test.jsonl")


if __name__ == "__main__":
    main()
