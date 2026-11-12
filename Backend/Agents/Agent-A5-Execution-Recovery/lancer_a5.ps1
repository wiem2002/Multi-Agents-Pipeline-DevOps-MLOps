# Lance l'API de l'agent A5 (port 8604) - a executer depuis le dossier de l'agent A5 :  .\lancer_a5.ps1
# Options : .\lancer_a5.ps1 --port 8704   |   $env:A5_POLICY_URL = "http://127.0.0.1:8605"
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$candidates = @(
    ".venv\Scripts\python.exe",
    "..\.venv\Scripts\python.exe",
    "..\..\.venv\Scripts\python.exe"
)
$py = $null
foreach ($c in $candidates) {
    if (Test-Path $c) { $py = $c; break }
}
if (-not $py) {
    if (Test-Path "..\.venv\Scripts\python.exe") {
        $py = "..\.venv\Scripts\python.exe"
    } else {
        python -m venv .venv
        $py = ".venv\Scripts\python.exe"
    }
}
& $py api_a5.py @args
