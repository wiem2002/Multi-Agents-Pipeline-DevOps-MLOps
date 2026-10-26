@echo off
setlocal
cd /d "%~dp0"
echo [AgentDeploy] Installation des dependances...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0installer.ps1" %*
