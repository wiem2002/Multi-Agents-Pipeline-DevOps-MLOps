# Lance l'API de l'agent A2 (port 8601) — à exécuter depuis le dossier de l'agent A2 :  .\lancer_a2.ps1
# Options : .\lancer_a2.ps1 --host 127.0.0.1   (ce poste uniquement)   |   .\lancer_a2.ps1 --port 8700
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$pythonExe = $null
foreach ($cand in @(
    (Join-Path $PSScriptRoot "..\.venv\Scripts\python.exe"),
    (Join-Path $PSScriptRoot ".venv\Scripts\python.exe"),
    (Join-Path $PSScriptRoot "..\..\.venv\Scripts\python.exe")
)) {
    if (Test-Path $cand) { $pythonExe = $cand; break }
}
if (-not $pythonExe) { $pythonExe = "python" }

& $pythonExe api_a2.py --host 127.0.0.1 --port 8601 @args
