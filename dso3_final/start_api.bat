@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === DSO 3 - API back-end ===
pip install -q -r requirements_api.txt
if not exist ws50 python simulate.py --workdir ws50 --seed 7 --rounds 10
echo.
echo L'API demarre. Le navigateur s'ouvre sur http://127.0.0.1:8000/docs dans quelques secondes.
echo Fermez cette fenetre (ou Ctrl+C) pour arreter l'API.
start "" cmd /c "timeout /t 6 /nobreak >nul & start http://127.0.0.1:8000/docs"
python -m uvicorn api:app --host 127.0.0.1 --port 8000
pause
