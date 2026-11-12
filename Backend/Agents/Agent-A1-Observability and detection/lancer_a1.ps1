# Lance l'API de l'agent A1 Observability & Detection (port 8603)
# Options : .\lancer_a1.ps1 --host 127.0.0.1   |   .\lancer_a1.ps1 --port 8603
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

& $pythonExe api_a1.py --host 127.0.0.1 --port 8603 @args
