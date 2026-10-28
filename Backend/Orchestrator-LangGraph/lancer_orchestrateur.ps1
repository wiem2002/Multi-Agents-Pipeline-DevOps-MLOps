# Lance l'orchestrateur LangGraph (port 8605) - utilise l'environnement Python de l'agent A5.
# Prerequis : .\Backend\Agents\Agent-A5-Execution-Recovery\lancer_a5.ps1 lance une fois (cree le venv).
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = "..\Agents\Agent-A5-Execution-Recovery\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) { throw "venv A5 absent : lancez d'abord Backend\Agents\Agent-A5-Execution-Recovery\lancer_a5.ps1" }
& $py api_orchestrator.py @args
