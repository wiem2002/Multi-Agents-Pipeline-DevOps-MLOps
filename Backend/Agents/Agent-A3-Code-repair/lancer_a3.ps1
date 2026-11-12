# Lance l'agent A3 (Code Repair Agent) sur le port 8606
$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ScriptDir

$Python = "..\.venv\Scripts\python.exe"
if (-not (Test-Path $Python)) {
    $Python = "python"
}

Write-Host "Démarrage de l'Agent A3 (Code Repair) sur le port 8606..." -ForegroundColor Cyan
& $Python api_a3.py --port 8606
