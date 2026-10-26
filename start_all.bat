@echo off
setlocal
cd /d "%~dp0"
echo [AgentDeploy] Lancement de la plateforme multi-agents...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_all.ps1" %*
