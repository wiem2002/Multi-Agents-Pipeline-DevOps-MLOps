# Lance l'API de l'agent A6 (port 8600) — à exécuter depuis le dossier de l'agent A6 :  .\lancer_a6.ps1
# Options : .\lancer_a6.ps1 --host 127.0.0.1   (ce poste uniquement)   |   .\lancer_a6.ps1 --port 8700
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
foreach ($v in @(".venv", "..\.venv", "..\..\.venv", "..\..\..\.venv")) {
    if (Test-Path "$v\Scripts\Activate.ps1") { . "$v\Scripts\Activate.ps1"; break }
}
python -m pip install -q -r requirements-api.txt
python api_a6.py @args
