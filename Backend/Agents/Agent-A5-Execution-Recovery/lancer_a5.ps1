# Lance l'API de l'agent A5 (port 8604) - a executer depuis le dossier de l'agent A5 :  .\lancer_a5.ps1
# Options : .\lancer_a5.ps1 --port 8704   |   $env:A5_POLICY_URL = "http://127.0.0.1:8605"
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    py -3.11 -m venv .venv
    .venv\Scripts\python -m pip install -q -e ".[dev,api]"
    .venv\Scripts\python -m pip install -q -e "..\..\Orchestrator-LangGraph[dev]"
}
.venv\Scripts\python api_a5.py @args
