@echo off
title AgentDeploy - BO07 Optimizer Streamlit UI
cd /d "%~dp0"
echo ========================================================================
echo   Lancement de l'interface Streamlit BO07 Optimizer & Assistant IA
echo ========================================================================
..\.venv\Scripts\python.exe -m streamlit run app.py
pause
