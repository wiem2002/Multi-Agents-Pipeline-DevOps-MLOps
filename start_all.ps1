# Démarre toute la plateforme intégrée sur UN ordinateur : API A6 (8600) + API A2 (8601) + API A7 (8602) + API A1 (8603) + frontend.
# À lancer depuis la racine du repo :  .\start_all.ps1        (ajouter -Dev pour le frontend en mode dev)
param([switch]$Dev)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot

$a6 = Get-ChildItem -Path $root -Filter api_a6.py -Recurse -Depth 8 -ErrorAction SilentlyContinue | Select-Object -First 1
$a2 = Get-ChildItem -Path $root -Filter api_a2.py -Recurse -Depth 8 -ErrorAction SilentlyContinue | Select-Object -First 1
$a7 = Get-ChildItem -Path $root -Filter api_a7.py -Recurse -Depth 8 -ErrorAction SilentlyContinue | Select-Object -First 1
$a1 = Get-ChildItem -Path $root -Filter api_a1.py -Recurse -Depth 8 -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $a6 -or -not $a2) { Write-Error "api_a6.py ou api_a2.py introuvable sous $root" }
Write-Host "A6 : $($a6.DirectoryName)" -ForegroundColor Green
Write-Host "A2 : $($a2.DirectoryName)" -ForegroundColor Green
if ($a7) { Write-Host "A7 : $($a7.DirectoryName)" -ForegroundColor Green }
if ($a1) { Write-Host "A1 : $($a1.DirectoryName)" -ForegroundColor Green }

# Sur un seul poste, chaque agent connaît les autres en local
if (-not $env:A6_URL) { $env:A6_URL = "http://127.0.0.1:8600" }
if (-not $env:A2_URL) { $env:A2_URL = "http://127.0.0.1:8601" }
if (-not $env:A7_URL) { $env:A7_URL = "http://127.0.0.1:8602" }
if (-not $env:A1_URL) { $env:A1_URL = "http://127.0.0.1:8603" }

Start-Process powershell -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-Command", "& '$($a6.DirectoryName)\lancer_a6.ps1'"
Start-Process powershell -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-Command", "& '$($a2.DirectoryName)\lancer_a2.ps1'"
if ($a7) {
    Start-Process powershell -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-Command", "& '$($a7.DirectoryName)\lancer_a7.ps1'"
}
if ($a1) {
    Start-Process powershell -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-Command", "& '$($a1.DirectoryName)\lancer_a1.ps1'"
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
    Start-Sleep -Seconds 8
    Start-Process "http://localhost:8600"
}
