"""Configure la liaison réseau entre les agents A2 et A6 (écrit A6_URL / A2_URL dans le .env de chaque agent).

    python configurer_connexion.py --local              # les deux agents sur CE PC (démo / tests)
    python configurer_connexion.py --a6 192.168.1.23    # sur le PC de Wissal (A2) : adresse du PC de Wissem (A6)
    python configurer_connexion.py --a2 192.168.1.42    # sur le PC de Wissem (A6) : adresse du PC de Wissal (A2)
    python configurer_connexion.py                      # mode question / réponse
    python configurer_connexion.py --check              # teste seulement les liaisons configurées

Le .env n'est jamais commité (.gitignore) : chaque poste garde ses adresses et ses clés.
Uniquement la bibliothèque standard.
"""
from __future__ import annotations

import argparse
import json
import shutil
import socket
import sys
import urllib.request
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent
A6_DIR = (ROOT / "Backend" / "Agents" / "Agent-A6-Reliability-Drift") if (ROOT / "Backend" / "Agents" / "Agent-A6-Reliability-Drift").exists() else (ROOT / "agentdeploy-A6-reliability")
A2_DIR = (ROOT / "Backend" / "Agents" / "Agent-A2-Diagnosis-RCA") if (ROOT / "Backend" / "Agents" / "Agent-A2-Diagnosis-RCA").exists() else (ROOT / "agentdeploy-A2-diagnostic")
A7_DIR = ROOT / "Backend" / "Agents" / "Agent-CI-CD-Efficiency-FinOps"
A1_DIR = ROOT / "Backend" / "Agents" / "Agent-A1-Observability and detection"
PORTS = {"A6": 8600, "A2": 8601, "A7": 8602, "A1": 8603}


def env_path(agent_dir: Path) -> Path:
    env = agent_dir / ".env"
    if not env.exists() and (agent_dir / ".env.example").exists():
        shutil.copy(agent_dir / ".env.example", env)
        print(f"   (créé {env.relative_to(ROOT)} depuis .env.example — pensez à y mettre votre clé LLM si besoin)")
    return env


def set_var(agent_dir: Path, key: str, value: str) -> None:
    p = env_path(agent_dir)
    lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
    out, done = [], False
    for line in lines:
        s = line.strip()
        if s.startswith(f"{key}=") or s.startswith(f"# {key}=") or s.startswith(f"#{key}="):
            if not done:
                out.append(f"{key}={value}")
                done = True
            continue
        out.append(line)
    if not done:
        out += ["", f"{key}={value}"]
    p.write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"✓ {p.relative_to(ROOT)} : {key}={value}")


def read_var(agent_dir: Path, key: str) -> str | None:
    p = agent_dir / ".env"
    if not p.exists():
        return None
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip().startswith(f"{key}="):
            return line.split("=", 1)[1].strip()
    return None


def url(host: str, agent: str) -> str:
    host = host.strip().rstrip("/")
    if host.startswith("http"):
        return host
    return f"http://{host}" if ":" in host else f"http://{host}:{PORTS[agent]}"


def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def check(u: str | None, label: str) -> None:
    if not u:
        print(f"   {label} : non configuré")
        return
    try:
        with urllib.request.urlopen(u + "/health", timeout=3) as r:
            h = json.loads(r.read().decode("utf-8"))
        print(f"   {label} : {u} → JOIGNABLE ({h.get('agent')} {h.get('name', '')})")
    except Exception as exc:  # noqa: BLE001
        print(f"   {label} : {u} → pas de réponse ({exc.__class__.__name__}) : l'agent est-il lancé ? pare-feu ?")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--local", action="store_true", help="A2, A6 et A7 sur ce PC")
    ap.add_argument("--a6", metavar="IP", help="adresse du PC qui fait tourner A6")
    ap.add_argument("--a2", metavar="IP", help="adresse du PC qui fait tourner A2")
    ap.add_argument("--a7", metavar="IP", help="adresse du PC qui fait tourner A7")
    ap.add_argument("--a1", metavar="IP", help="adresse du PC qui fait tourner A1")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    print(f"Ce PC : {lan_ip()}  (A6 → http://{lan_ip()}:8600 · A2 → http://{lan_ip()}:8601 · A7 → http://{lan_ip()}:8602 · A1 → http://{lan_ip()}:8603)\n")
    if not a.check:
        if a.local:
            set_var(A2_DIR, "A6_URL", "http://127.0.0.1:8600")
            set_var(A2_DIR, "A7_URL", "http://127.0.0.1:8602")
            set_var(A2_DIR, "A1_URL", "http://127.0.0.1:8603")
            set_var(A6_DIR, "A2_URL", "http://127.0.0.1:8601")
            set_var(A6_DIR, "A7_URL", "http://127.0.0.1:8602")
            set_var(A6_DIR, "A1_URL", "http://127.0.0.1:8603")
            set_var(A7_DIR, "A2_URL", "http://127.0.0.1:8601")
            set_var(A7_DIR, "A6_URL", "http://127.0.0.1:8600")
            set_var(A7_DIR, "A1_URL", "http://127.0.0.1:8603")
            set_var(A1_DIR, "A6_URL", "http://127.0.0.1:8600")
            set_var(A1_DIR, "A2_URL", "http://127.0.0.1:8601")
            set_var(A1_DIR, "A7_URL", "http://127.0.0.1:8602")
        elif a.a6 or a.a2 or a.a7 or a.a1:
            if a.a6:
                set_var(A2_DIR, "A6_URL", url(a.a6, "A6"))
                set_var(A7_DIR, "A6_URL", url(a.a6, "A6"))
                set_var(A1_DIR, "A6_URL", url(a.a6, "A6"))
            if a.a2:
                set_var(A6_DIR, "A2_URL", url(a.a2, "A2"))
                set_var(A7_DIR, "A2_URL", url(a.a2, "A2"))
                set_var(A1_DIR, "A2_URL", url(a.a2, "A2"))
            if a.a7:
                set_var(A2_DIR, "A7_URL", url(a.a7, "A7"))
                set_var(A6_DIR, "A7_URL", url(a.a7, "A7"))
                set_var(A1_DIR, "A7_URL", url(a.a7, "A7"))
            if a.a1:
                set_var(A2_DIR, "A1_URL", url(a.a1, "A1"))
                set_var(A6_DIR, "A1_URL", url(a.a1, "A1"))
                set_var(A7_DIR, "A1_URL", url(a.a1, "A1"))
    print("\nVérification (les agents doivent être lancés) :")
    check(read_var(A2_DIR, "A6_URL"), "A2 → A6 (A6_URL)")
    check(read_var(A2_DIR, "A7_URL"), "A2 → A7 (A7_URL)")
    check(read_var(A2_DIR, "A1_URL"), "A2 → A1 (A1_URL)")
    check(read_var(A6_DIR, "A2_URL"), "A6 → A2 (A2_URL)")
    check(read_var(A6_DIR, "A7_URL"), "A6 → A7 (A7_URL)")
    check(read_var(A6_DIR, "A1_URL"), "A6 → A1 (A1_URL)")
    check(read_var(A7_DIR, "A2_URL"), "A7 → A2 (A2_URL)")
    check(read_var(A7_DIR, "A6_URL"), "A7 → A6 (A6_URL)")
    check(read_var(A7_DIR, "A1_URL"), "A7 → A1 (A1_URL)")
    check(read_var(A1_DIR, "A6_URL"), "A1 → A6 (A6_URL)")
    check(read_var(A1_DIR, "A2_URL"), "A1 → A2 (A2_URL)")
    check(read_var(A1_DIR, "A7_URL"), "A1 → A7 (A7_URL)")
    print("\nRedémarrez l'API d'un agent après avoir changé son .env (ou utilisez la page Collaboration du frontend).")


if __name__ == "__main__":
    main()
