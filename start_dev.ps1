# ==============================================================================
# AgentDeploy Platform - Script de Démarrage et Validation Fiable (T1)
# ==============================================================================
param(
    [switch]$Stop,
    [switch]$TestPortConflict
)

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot

# 1. Chargement de la source unique de configuration (.env)
$envFile = Join-Path $root ".env"
if (Test-Path $envFile) {
    Get-Content $envFile | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith("#") -and $line.Contains("=")) {
            $parts = $line.Split("=", 2)
            $k = $parts[0].Trim()
            $v = $parts[1].Trim().Trim('"').Trim("'")
            [System.Environment]::SetEnvironmentVariable($k, $v, "Process")
        }
    }
}

$ports = @(8600, 8601, 8602, 8603, 8604, 8605, 8606)

# 2. Fonction de libération propre des ports (sans processus orphelins)
function Clear-Ports {
    Write-Host "[T1] Libération préventive des ports (8600-8606)..." -ForegroundColor Cyan
    foreach ($p in $ports) {
        $conns = Get-NetTCPConnection -LocalPort $p -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique
        if ($conns) {
            foreach ($pid_to_kill in $conns) {
                if ($pid_to_kill -and $pid_to_kill -ne $PID) {
                    Write-Host "   -> Arrêt du processus PID $pid_to_kill sur le port $p" -ForegroundColor Yellow
                    Stop-Process -Id $pid_to_kill -Force -ErrorAction SilentlyContinue
                }
            }
        }
    }
    Start-Sleep -Milliseconds 600
}

if ($Stop) {
    Clear-Ports
    Write-Host "[T1] Tous les services AgentDeploy ont été arrêtés." -ForegroundColor Green
    exit 0
}

Clear-Ports

# 3. Test de Conflit de Port (Critère T1)
if ($TestPortConflict) {
    Write-Host "`n[TEST T1] Test de détection de conflit de port sur A7 (8602)..." -ForegroundColor Cyan
    $dummyListener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Parse("127.0.0.1"), 8602)
    $dummyListener.Start()
    Write-Host "   [x] Socket de test temporaire ouvert sur 127.0.0.1:8602" -ForegroundColor Yellow
    
    $pythonExe = Join-Path $root "Backend\Agents\.venv\Scripts\python.exe"
    $a7Script = Join-Path $root "Backend\Agents\Agent-CI-CD-Efficiency-FinOps\api_a7.py"
    
    $proc = Start-Process -FilePath $pythonExe -ArgumentList "$a7Script", "--port", "8602", "--host", "127.0.0.1" -NoNewWindow -Wait -PassThru -RedirectStandardError "nul"
    $exitCode = $proc.ExitCode
    $dummyListener.Stop()
    
    if ($exitCode -eq 1) {
        Write-Host "   [OK] L'agent A7 a détecté le conflit et s'est arrêté avec code 1 (aucun basculement silencieux)." -ForegroundColor Green
    } else {
        Write-Host "   [FAIL] A7 n'a pas quitté avec le code attendu (Code: $exitCode)." -ForegroundColor Red
    }
    exit 0
}

# 4. Lancement contrôlé des Agents
$pythonExe = Join-Path $root "Backend\Agents\.venv\Scripts\python.exe"
if (-not (Test-Path $pythonExe)) {
    $pythonExe = "python"
}

Write-Host "[T1] Démarrage des micro-services AgentDeploy..." -ForegroundColor Cyan

# A6 (8600)
$a6Dir = Join-Path $root "Backend\Agents\Agent-A6-Reliability-Drift"
Start-Process $pythonExe -ArgumentList @("api_a6.py", "--port", "8600", "--host", "127.0.0.1") -WorkingDirectory $a6Dir -RedirectStandardOutput (Join-Path $root "a6.log") -RedirectStandardError (Join-Path $root "a6_err.log")

# A2 (8601)
$a2Dir = Join-Path $root "Backend\Agents\Agent-A2-Diagnosis-RCA"
Start-Process $pythonExe -ArgumentList @("api_a2.py", "--port", "8601", "--host", "127.0.0.1") -WorkingDirectory $a2Dir -RedirectStandardOutput (Join-Path $root "a2.log") -RedirectStandardError (Join-Path $root "a2_err.log")

# A7 (8602)
$a7Dir = Join-Path $root "Backend\Agents\Agent-CI-CD-Efficiency-FinOps"
Start-Process $pythonExe -ArgumentList @("api_a7.py", "--port", "8602", "--host", "127.0.0.1") -WorkingDirectory $a7Dir -RedirectStandardOutput (Join-Path $root "a7.log") -RedirectStandardError (Join-Path $root "a7_err.log")

# 5. Sonde de vérification des endpoints /health
$services = @(
    @{ Name = "A6 (Reliability & Drift)"; Url = "http://127.0.0.1:8600/health"; Port = 8600 },
    @{ Name = "A2 (Diagnosis & RCA)";     Url = "http://127.0.0.1:8601/health"; Port = 8601 },
    @{ Name = "A7 (FinOps & Optimizer)";  Url = "http://127.0.0.1:8602/health"; Port = 8602 }
)

Write-Host "[T1] Attente de la disponibilité des endpoints /health..." -ForegroundColor Cyan
$maxAttempts = 25
$allGreen = $true

foreach ($svc in $services) {
    $ready = $false
    for ($i = 1; $i -le $maxAttempts; $i++) {
        try {
            $resp = Invoke-RestMethod -Uri $svc.Url -Method Get -TimeoutSec 1.5 -ErrorAction Stop
            if ($resp.status -eq "ok") {
                $ready = $true
                break
            }
        } catch {
            Start-Sleep -Milliseconds 600
        }
    }
    if ($ready) {
        Write-Host "   [OK] $($svc.Name) est VERT sur le port $($svc.Port)" -ForegroundColor Green
    } else {
        Write-Host "   [ERREUR] $($svc.Name) n'a pas répondu sur $($svc.Url)" -ForegroundColor Red
        $allGreen = $false
    }
}

if ($allGreen) {
    Write-Host "`n==========================================================================" -ForegroundColor Green
    Write-Host "  AgentDeploy Platform : Services opérationnels et /health vérifiés !" -ForegroundColor Green
    Write-Host "  Console Web  : http://127.0.0.1:8600/ (Frontend servi par A6)" -ForegroundColor Green
    Write-Host "  API A7 Health: http://127.0.0.1:8602/health" -ForegroundColor Green
    Write-Host "==========================================================================" -ForegroundColor Green
} else {
    Write-Host "`n[ATTENTION] Certains services n'ont pas démarré correctement." -ForegroundColor Red
    exit 1
}
