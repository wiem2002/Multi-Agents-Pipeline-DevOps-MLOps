# Première installation du dépôt intégré (une seule fois par PC) : .venv commun + dépendances des agents + API.
#   .\installer.ps1                 # Python 3.12 ou 3.13 recommandé
#   .\installer.ps1 -AvecFinetune   # + torch/transformers/peft pour utiliser votre modèle LoRA dans l'interface
#   .\installer.ps1 -AvecNode       # + npm install du frontend
param([switch]$AvecFinetune, [switch]$AvecNode)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$base = if (Test-Path "Backend\Agents") { "Backend\Agents" } elseif (Test-Path "Multi-Agents-Pipeline-DevOps-MLOps-integration-finops\Backend\Agents") { "Multi-Agents-Pipeline-DevOps-MLOps-integration-finops\Backend\Agents" } else { "Backend\Agents" }
$feDir = if (Test-Path "frontend") { "frontend" } elseif (Test-Path "Multi-Agents-Pipeline-DevOps-MLOps-integration-finops\frontend") { "Multi-Agents-Pipeline-DevOps-MLOps-integration-finops\frontend" } else { "frontend" }

if (-not (Test-Path .venv\Scripts\python.exe)) {
    Write-Host "Création du .venv..." -ForegroundColor Cyan
    if (Get-Command py -ErrorAction SilentlyContinue) { py -3.12 -m venv .venv }
    if (-not (Test-Path .venv\Scripts\python.exe)) { python -m venv .venv }
}
if (Test-Path .venv\Scripts\Activate.ps1) {
    . .venv\Scripts\Activate.ps1
}

python -m pip install --upgrade pip -q
$a6 = Join-Path $base "Agent-A6-Reliability-Drift"
$a2 = Join-Path $base "Agent-A2-Diagnosis-RCA"
$a7 = Join-Path $base "Agent-CI-CD-Efficiency-FinOps"
$a1 = Join-Path $base "Agent-A1-Observability and detection"

Write-Host "Dépendances des agents (torch, scikit-learn, statsmodels, pyyaml, fastapi, uvicorn, httpx...)" -ForegroundColor Cyan
python -m pip install -r "$a6\requirements.txt" -r "$a2\requirements.txt" -r "$a6\requirements-api.txt" -r "$a7\requirements-data.txt" -r "$a1\requirements-api.txt" httpx statsmodels networkx pyyaml "ruamel.yaml>=0.18"

if ($AvecFinetune -and (Test-Path "$a6\requirements-finetune.txt")) {
    python -m pip install -r "$a6\requirements-finetune.txt"
}
if ($AvecNode -and (Test-Path $feDir)) {
    Push-Location $feDir
    npm install
    Pop-Location
}
foreach ($d in @($a6, $a2, $a7, $a1)) {
    if ((Test-Path "$d\.env.example") -and (-not (Test-Path "$d\.env"))) {
        Copy-Item "$d\.env.example" "$d\.env"
        Write-Host "créé $d\.env"
    }
}
Write-Host "`nInstallation terminée. Suite : .\start_all.ps1" -ForegroundColor Green
