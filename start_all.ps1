# Démarre toute la plateforme intégrée sur UN ordinateur : API A6 (8600) + API A2 (8601) + API A7 (8602) + API A1 (8603)
# + A5 (8604) + orchestrateur LangGraph (8605) + frontend.
# À lancer depuis la racine du repo :  .\start_all.ps1        (ajouter -Dev pour le frontend en mode dev)
param([switch]$Dev)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot

$a6 = Get-ChildItem -Path $root -Filter api_a6.py -Recurse -Depth 8 -ErrorAction SilentlyContinue | Select-Object -First 1
$a2 = Get-ChildItem -Path $root -Filter api_a2.py -Recurse -Depth 8 -ErrorAction SilentlyContinue | Select-Object -First 1
$a3 = Get-ChildItem -Path $root -Filter api_a3.py -Recurse -Depth 8 -ErrorAction SilentlyContinue | Select-Object -First 1
$a7 = Get-ChildItem -Path $root -Filter api_a7.py -Recurse -Depth 8 -ErrorAction SilentlyContinue | Select-Object -First 1
$a1 = Get-ChildItem -Path $root -Filter api_a1.py -Recurse -Depth 8 -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $a6 -or -not $a2) { Write-Error "api_a6.py ou api_a2.py introuvable sous $root" }
Write-Host "A6 : $($a6.DirectoryName)" -ForegroundColor Green
Write-Host "A2 : $($a2.DirectoryName)" -ForegroundColor Green
if ($a3) { Write-Host "A3 : $($a3.DirectoryName)" -ForegroundColor Green }
if ($a7) { Write-Host "A7 : $($a7.DirectoryName)" -ForegroundColor Green }
if ($a1) { Write-Host "A1 : $($a1.DirectoryName)" -ForegroundColor Green }

# Libération préventive des ports pour éviter [WinError 10048]
foreach ($p in @(8600, 8601, 8602, 8603, 8604, 8605, 8606)) {
    $occupied = Get-NetTCPConnection -LocalPort $p -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique
    if ($occupied) {
        foreach ($pid_to_kill in $occupied) {
            if ($pid_to_kill -and $pid_to_kill -ne $PID) {
                Stop-Process -Id $pid_to_kill -Force -ErrorAction SilentlyContinue
            }
        }
    }
}
Start-Sleep -Milliseconds 500

# Sur un seul poste, chaque agent connaît les autres en local
if (-not $env:A6_URL) { $env:A6_URL = "http://127.0.0.1:8600" }
if (-not $env:A2_URL) { $env:A2_URL = "http://127.0.0.1:8601" }
if (-not $env:A3_URL) { $env:A3_URL = "http://127.0.0.1:8606" }
if (-not $env:A7_URL) { $env:A7_URL = "http://127.0.0.1:8602" }
if (-not $env:A1_URL) { $env:A1_URL = "http://127.0.0.1:8603" }

Start-Process powershell -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-Command", "& '$($a6.DirectoryName)\lancer_a6.ps1'"
Start-Process powershell -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-Command", "& '$($a2.DirectoryName)\lancer_a2.ps1'"
if ($a3) {
    Start-Process powershell -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-Command", "& '$($a3.DirectoryName)\lancer_a3.ps1'"
}
if ($a7) {
    Start-Process powershell -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-Command", "& '$($a7.DirectoryName)\lancer_a7.ps1'"
}
if ($a1) {
    Start-Process powershell -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-Command", "& '$($a1.DirectoryName)\lancer_a1.ps1'"
}

# A5 (8604) + orchestrateur LangGraph (8605) : secrets aléatoires propres à cette session s'ils ne sont pas fournis.
$a5 = Get-ChildItem -Path $root -Filter api_a5.py -Recurse -Depth 8 -ErrorAction SilentlyContinue | Select-Object -First 1
$orchDir = Join-Path $root "Backend\Orchestrator-LangGraph"
if ($a5 -and (Test-Path (Join-Path $orchDir "api_orchestrator.py"))) {
    function New-Secret { $b = New-Object byte[] 32; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); -join ($b | ForEach-Object { $_.ToString("x2") }) }
    if (-not $env:AGENTDEPLOY_POLICY_SECRET) { $env:AGENTDEPLOY_POLICY_SECRET = New-Secret }
    if (-not $env:ORCH_OPERATOR_TOKEN) { $env:ORCH_OPERATOR_TOKEN = New-Secret }
    if (-not $env:A5_URL) { $env:A5_URL = "http://127.0.0.1:8604" }
    Write-Host "A5 : $($a5.DirectoryName)" -ForegroundColor Green
    Start-Process powershell -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-Command", "& '$($a5.DirectoryName)\lancer_a5.ps1'"
    Start-Sleep -Seconds 3
    Start-Process powershell -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-Command", "& '$orchDir\lancer_orchestrateur.ps1'"
    Write-Host ""
    Write-Host "Jeton operateur de l'orchestrateur (page 'Remediation orchestree' de la console) :" -ForegroundColor Yellow
    Write-Host "  $($env:ORCH_OPERATOR_TOKEN)" -ForegroundColor Yellow
    Write-Host ""
}

$fePkg = Get-ChildItem -Path $root -Filter "package.json" -Recurse -Depth 8 -ErrorAction SilentlyContinue | Where-Object { $_.DirectoryName -match "frontend" } | Select-Object -First 1
if ($fePkg) {
    $fe = $fePkg.DirectoryName
} else {
    $fe = Join-Path $root "frontend"
}

if ($Dev) {
    Start-Process powershell -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-Command", "cd '$fe'; if (-not (Test-Path node_modules)) { npm install }; npm run dev"
    Start-Sleep -Seconds 6
    Start-Process "http://localhost:5173"
} else {
    if (-not (Test-Path (Join-Path $fe "dist\index.html"))) {
        Push-Location $fe
        if (-not (Test-Path node_modules)) { npm install }
        npm run build
        Pop-Location
    }
    Write-Host "Attente de l'initialisation complète des agents (A6, A2, A7)..." -ForegroundColor Cyan
    for ($i = 0; $i -lt 25; $i++) {
        try {
            $h6 = Invoke-RestMethod -Uri "http://127.0.0.1:8600/health" -TimeoutSec 1 -ErrorAction Stop
            $h7 = Invoke-RestMethod -Uri "http://127.0.0.1:8602/health" -TimeoutSec 1 -ErrorAction Stop
            if ($h6.status -eq "ok" -and $h7.status -eq "ok") {
                Write-Host "Agents A6 et A7 prêts et en ligne !" -ForegroundColor Green
                break
            }
        } catch {
            Start-Sleep -Seconds 1
        }
    }
    Start-Process "http://localhost:8600"
}
