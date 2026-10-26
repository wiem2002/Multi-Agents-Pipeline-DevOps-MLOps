# Première installation du dépôt intégré (une seule fois par PC) : .venv commun + dépendances des deux agents + API.
#   .\installer.ps1                 # Python 3.12 recommandé (comme vos agents)
#   .\installer.ps1 -AvecFinetune   # + torch/transformers/peft pour utiliser votre modèle LoRA dans l'interface
#   .\installer.ps1 -AvecNode       # + npm install du frontend (seulement pour MODIFIER l'interface ; dist/ est déjà fourni)
param([switch]$AvecFinetune, [switch]$AvecNode)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path .venv\Scripts\python.exe)) {
    Write-Host "Création du .venv (Python 3.12)..." -ForegroundColor Cyan
    if (Get-Command py -ErrorAction SilentlyContinue) { py -3.12 -m venv .venv }
    if (-not (Test-Path .venv\Scripts\python.exe)) { python -m venv .venv }
}
. .venv\Scripts\Activate.ps1
python -m pip install --upgrade pip -q
$a6 = if (Test-Path "Backend\Agents\Agent-A6-Reliability-Drift") { "Backend\Agents\Agent-A6-Reliability-Drift" } else { "agentdeploy-A6-reliability" }
$a2 = if (Test-Path "Backend\Agents\Agent-A2-Diagnosis-RCA") { "Backend\Agents\Agent-A2-Diagnosis-RCA" } else { "agentdeploy-A2-diagnostic" }
$a7 = "Backend\Agents\Agent-CI-CD-Efficiency-FinOps"
Write-Host "Dépendances des agents (peut prendre quelques minutes : torch, chromadb, lightgbm...)" -ForegroundColor Cyan
python -m pip install -r "$a6\requirements.txt" -r "$a2\requirements.txt" -r "$a6\requirements-api.txt" -r "$a7\requirements-data.txt" httpx
if ($AvecFinetune) { python -m pip install -r "$a6\requirements-finetune.txt" }
if ($AvecNode) { Push-Location frontend; npm install; Pop-Location }
foreach ($d in @($a6, $a2, $a7)) {
    if ((Test-Path "$d\.env.example") -and (-not (Test-Path "$d\.env"))) {
        Copy-Item "$d\.env.example" "$d\.env"
        Write-Host "créé $d\.env (mettez votre clé LLM dedans si vous en avez une)"
    }
}
Write-Host "`nInstallation terminée. Suite : .\start_all.ps1" -ForegroundColor Green
