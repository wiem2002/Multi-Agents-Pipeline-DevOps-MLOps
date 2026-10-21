#!/usr/bin/env bash
# Pipeline complet DSO 3. Usage : ./run_all.sh                      (stub hors ligne)
#                               ANTHROPIC_API_KEY=... ./run_all.sh   (vrai Claude)
set -e
pip install -q -r requirements.txt || echo "(pip non exécuté : on suppose numpy, scikit-learn, pydantic déjà installés)"
[ -d ws50 ] || python simulate.py --workdir ws50 --seed 7 --rounds 10          # 50 incidents
KB=""
if [ -f data/datascience/Posts.xml ]; then
  python build_kb.py data/datascience/Posts.xml --out kb_datascience.jsonl --site datascience.stackexchange.com
  cp kb_datascience.jsonl kb_errors.jsonl
  if [ -f data/devops/Posts.xml ]; then
    python build_kb.py data/devops/Posts.xml --out kb_devops.jsonl --site devops.stackexchange.com
    cat kb_datascience.jsonl kb_devops.jsonl > kb_errors.jsonl
  fi
  KB="--kb kb_errors.jsonl"
fi
mkdir -p results
for p in P0_zero_shot P1_role_rules P2_fewshot; do
  python dso3.py --workdir ws50 $KB --prompt $p | tee results/res_$p.txt
done
