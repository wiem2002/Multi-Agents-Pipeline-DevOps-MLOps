# Lance l'API de l'agent A7 (port 8602) — à exécuter depuis le dossier de l'agent A7 : .\lancer_a7.ps1
# Options : .\lancer_a7.ps1 --host 127.0.0.1   (ce poste uniquement)   |   .\lancer_a7.ps1 --port 8602
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
foreach ($v in @("..\.venv", ".venv", "..\..\.venv", "..\..\..\.venv")) {
    if (Test-Path "$v\Scripts\Activate.ps1") { . "$v\Scripts\Activate.ps1"; break }
}
if (Test-Path "..\Agent-A6-Reliability-Drift\requirements-api.txt") {
    python -m pip install -q -r ..\Agent-A6-Reliability-Drift\requirements-api.txt
} elseif (Test-Path "requirements-data.txt") {
    python -m pip install -q -r requirements-data.txt
}
python api_a7.py @args
