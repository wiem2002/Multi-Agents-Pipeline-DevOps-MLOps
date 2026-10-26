#!/usr/bin/env bash
# Evaluation sur un VRAI depot git (reverts). Usage : ./run_real.sh ~/scikit-learn
set -e
[ -n "$1" ] || { echo "Usage: ./run_real.sh chemin_du_depot_git"; exit 1; }
python mine_reverts.py --repo "$1" --out ws_real --window-hours 72
KB=""; [ -f kb_errors.jsonl ] && KB="--kb kb_errors.jsonl"
mkdir -p results
for p in P0_zero_shot P2_fewshot; do
  python dso3.py --workdir ws_real --window-hours 72 --max-candidates 40 $KB --prompt $p | tee results/real_$p.txt
done
