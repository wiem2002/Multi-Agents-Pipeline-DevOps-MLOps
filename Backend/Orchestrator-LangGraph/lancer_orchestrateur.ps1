# Lance l'orchestrateur LangGraph (port 8605) - utilise l'environnement Python de l'agent A5.
# Prerequis : .\Backend\Agents\Agent-A5-Execution-Recovery\lancer_a5.ps1 lance une fois (cree le venv).
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$candidates = @(
    "..\Agents\.venv\Scripts\python.exe",
    "..\Agents\Agent-A5-Execution-Recovery\.venv\Scripts\python.exe",
    "..\..\.venv\Scripts\python.exe",
    ".venv\Scripts\python.exe"
)
$py = $null
foreach ($c in $candidates) {
    if (Test-Path $c) { $py = $c; break }
}
if (-not $py) {
    if (Get-Command python -ErrorAction SilentlyContinue) { $py = "python" }
    else { throw "Environnement Python introuvable. Lancez .\installer.ps1" }
}
& $py api_orchestrator.py @args
