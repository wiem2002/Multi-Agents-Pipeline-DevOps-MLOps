@echo off
chcp 65001 >nul
REM Pipeline complet DSO 3 (Windows). Pour un vrai LLM : set ANTHROPIC_API_KEY=sk-... avant de lancer.
pip install -q -r requirements.txt
if errorlevel 1 echo (pip a echoue : verifiez que numpy, scikit-learn, pydantic sont installes)
if not exist ws50 python simulate.py --workdir ws50 --seed 7 --rounds 10
set KB=
if exist data\datascience\Posts.xml (
  python build_kb.py data\datascience\Posts.xml --out kb_datascience.jsonl --site datascience.stackexchange.com
  copy /Y kb_datascience.jsonl kb_errors.jsonl >nul
  if exist data\devops\Posts.xml (
    python build_kb.py data\devops\Posts.xml --out kb_devops.jsonl --site devops.stackexchange.com
    type kb_datascience.jsonl kb_devops.jsonl > kb_errors.jsonl
  )
  set KB=--kb kb_errors.jsonl
)
if not exist results mkdir results
for %%p in (P0_zero_shot P1_role_rules P2_fewshot) do python dso3.py --workdir ws50 %KB% --prompt %%p > results\res_%%p.txt && type results\res_%%p.txt
