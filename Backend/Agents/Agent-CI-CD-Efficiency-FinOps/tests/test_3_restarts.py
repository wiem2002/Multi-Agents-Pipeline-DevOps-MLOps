import subprocess
import time
import httpx
import os
import sys

venv_py = os.path.abspath(r"Multi-Agents-Pipeline-DevOps-MLOps\Backend\Agents\.venv\Scripts\python.exe")
a7_dir = os.path.abspath(r"Multi-Agents-Pipeline-DevOps-MLOps\Backend\Agents\Agent-CI-CD-Efficiency-FinOps")

print("=== TEST DES 3 REDEMARRAGES SUCCESSIFS D AGENT A7 SANS CONFLIT DE PORT ===")

for restart_idx in range(1, 4):
    print(f"Cycle {restart_idx}/3 : Demarrage A7 sur port 8602...")
    p = subprocess.Popen(
        [venv_py, "-m", "uvicorn", "api_a7:app", "--host", "127.0.0.1", "--port", "8602"],
        cwd=a7_dir,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    
    # Attente /health
    ready = False
    for attempt in range(15):
        time.sleep(1.0)
        try:
            r = httpx.get("http://127.0.0.1:8602/health", timeout=1.0)
            if r.status_code == 200 and r.json().get("status") == "ok":
                ready = True
                print(f"Cycle {restart_idx}/3 : A7 en ligne et repondant 200 OK en {(attempt+1)}s (/health OK)")
                break
        except Exception:
            pass
            
    if not ready:
        p.terminate()
        p.wait()
        raise RuntimeError(f"Cycle {restart_idx} : A7 n a pas repondu a temps")
        
    print(f"Cycle {restart_idx}/3 : Arret propre du processus (PID {p.pid})...")
    p.terminate()
    try:
        p.wait(timeout=5)
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()
    time.sleep(1.0)
    print(f"Cycle {restart_idx}/3 : Port 8602 libere avec succes.\n")

print("SUCCES TOTAL : 3/3 redemarrages realises sans conflit de port [WinError 10048] !")
