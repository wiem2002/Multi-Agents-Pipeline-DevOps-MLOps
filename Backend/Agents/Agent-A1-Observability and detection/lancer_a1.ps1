# Lance l'API de l'agent A1 Observability & Detection (port 8603)
# Options : .\lancer_a1.ps1 --host 127.0.0.1   |   .\lancer_a1.ps1 --port 8603
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
foreach ($v in @(".venv", "..\.venv", "..\..\.venv", "..\..\..\.venv")) {
    if (Test-Path "$v\Scripts\Activate.ps1") { . "$v\Scripts\Activate.ps1"; break }
}
python api_a1.py @args
