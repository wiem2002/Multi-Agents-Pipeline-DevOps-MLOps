@echo off
chcp 65001 >nul
REM Evaluation sur un VRAI depot git (reverts). Usage : run_real.bat C:\Users\ousse\scikit-learn
REM Pour un vrai LLM : set ANTHROPIC_API_KEY=sk-... avant.
if "%1"=="" (echo Usage: run_real.bat chemin_du_depot_git & exit /b 1)
python mine_reverts.py --repo %1 --out ws_real --window-hours 72
set KB=
if exist kb_errors.jsonl set KB=--kb kb_errors.jsonl
if not exist results mkdir results
for %%p in (P0_zero_shot P2_fewshot) do python dso3.py --workdir ws_real --window-hours 72 --max-candidates 40 %KB% --prompt %%p > results\real_%%p.txt && type results\real_%%p.txt
