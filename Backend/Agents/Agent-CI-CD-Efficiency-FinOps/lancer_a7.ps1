# Lance l'API de l'agent A7 (port 8602) — à exécuter depuis le dossier de l'agent A7 : .\lancer_a7.ps1
# Options : .\lancer_a7.ps1 --host 127.0.0.1   (ce poste uniquement)   |   .\lancer_a7.ps1 --port 8602
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

# Libérer le port 8602 s'il est déjà occupé par un processus orphelin
$occupied = Get-NetTCPConnection -LocalPort 8602 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique
if ($occupied) {
    foreach ($p in $occupied) {
        if ($p -and $p -ne $PID) {
            Stop-Process -Id $p -Force -ErrorAction SilentlyContinue
        }
    }
    Start-Sleep -Milliseconds 500
}

# Détection de l'exécutable Python dans .venv
$pythonExe = $null
foreach ($cand in @(
    (Join-Path $PSScriptRoot "..\.venv\Scripts\python.exe"),
    (Join-Path $PSScriptRoot ".venv\Scripts\python.exe"),
    (Join-Path $PSScriptRoot "..\..\.venv\Scripts\python.exe")
)) {
    if (Test-Path $cand) { $pythonExe = $cand; break }
}
if (-not $pythonExe) { $pythonExe = "python" }

& $pythonExe api_a7.py --host 127.0.0.1 --port 8602 @args
