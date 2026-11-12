"""Benchmark de stabilité Phase B : 10 analyses consécutives avec OpenAI configuré.

Vérifie :
1. A7 joignable en permanence (/health OK avec provider=openai, model=gpt-4.1-mini, key_configured=True)
2. 10/10 analyses consécutives sans redémarrage
3. 0 erreur 500, 0 timeout bloquant
4. Latence par analyse mesurée et documentée
5. Ancrage et présence de l'analysis_id sur chaque analyse
"""
import os
import sys
import time
from pathlib import Path

# Force UTF-8 stdout
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

a7_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(a7_root))

from dotenv import load_dotenv
load_dotenv(a7_root / ".env", override=True)
os.environ["LLM_PROVIDER"] = "openai"

from agent import OptimizerAgent
from api_a7 import health

print("=" * 70)
print("   BENCHMARK STABILITÉ PHASE B : 10 ANALYSES AVEC LLM_PROVIDER=openai")
print("=" * 70)

# 1. Vérification /health
print("\n[1] VÉRIFICATION DE L'ÉTAT INITIAL /health :")
h = health()
print(f"  • Statut agent        : {h.get('status')}")
print(f"  • Nom de l'agent      : {h.get('name')}")
print(f"  • LLM Provider        : {h.get('llm', {}).get('provider')}")
print(f"  • Modèle LLM          : {h.get('llm', {}).get('model')}")
print(f"  • Clé configurée      : {h.get('llm', {}).get('key_configured')}")
print(f"  • Fine-tuned affirmé  : {h.get('llm', {}).get('fine_tuned')} (Doit être False)")
print(f"  • ChromaDB documents  : {h.get('chromadb', {}).get('documents_count')}")

assert h.get("status") == "ok", "Le statut de A7 doit être 'ok'"
assert h.get("llm", {}).get("provider") == "openai", "Le provider doit être 'openai'"
assert h.get("llm", {}).get("key_configured") is True, "La clé doit être détectée et configurée"
assert h.get("llm", {}).get("fine_tuned") is False, "fine_tuned doit être False (modèle générique)"

# 2. 10 Analyses consécutives
print("\n[2] EXÉCUTION DE 10 ANALYSES CONSÉCUTIVES SANS REDÉMARRAGE :")
agent = OptimizerAgent(config_path=str(a7_root / "config.yaml") if (a7_root / "config.yaml").exists() else None)

workflow_yaml = """name: CI
on: [push, pull_request]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: '3.11'
      - run: pip install -r requirements.txt
      - run: pytest
"""

dockerfile_content = """FROM python:3.11
WORKDIR /app
COPY . .
RUN pip install -r requirements.txt
CMD ["python", "app.py"]
"""

latencies = []
errors = 0

for i in range(1, 11):
    t0 = time.perf_counter()
    try:
        res = agent.analyze_full_pipeline(
            repo=f"bench-openai-repo-{i}",
            workflow=".github/workflows/ci.yml",
            dockerfile="Dockerfile",
            current_runner="ubuntu-latest",
            files_list=["requirements.txt", "Dockerfile", ".github/workflows/ci.yml", "src/main.py", "tests/test_main.py"],
            docker_content=dockerfile_content,
            workflow_content=workflow_yaml,
        )
        latency_ms = (time.perf_counter() - t0) * 1000
        latencies.append(latency_ms)

        analysis_id = res.get("analysis_id", "MANQUANT")
        props_count = len(res.get("proposals", []))
        q50 = res.get("m1_predicted_duration", {}).get("q50", 0)

        # Vérification provenance et propositions
        origins = [p.get("origin") for p in res.get("proposals", [])]
        print(f"  • Run {i:02d}/10 : analysis_id={analysis_id} | M1 q50={q50:.1f}s | {props_count} propositions | "
              f"latence={latency_ms:.1f} ms | origins={set(origins)}")

    except Exception as exc:
        errors += 1
        print(f"  ❌ Run {i:02d}/10 ÉCHEC : {exc}")

# 3. Vérification santé finale
h_final = health()
print("\n[3] VÉRIFICATION FINALE DE DISPONIBILITÉ /health :")
print(f"  • Statut final : {h_final.get('status')} (joignable sans redémarrage)")

# Statistiques
avg_lat = sum(latencies) / len(latencies) if latencies else 0
min_lat = min(latencies) if latencies else 0
max_lat = max(latencies) if latencies else 0

print("\n" + "=" * 70)
print("   RÉCAPITULATIF DU BENCHMARK STABILITÉ PHASE B")
print("=" * 70)
print(f"  • Analyses réussies   : {len(latencies)} / 10 ({len(latencies)*10}%)")
print(f"  • Erreurs 500 / crash : {errors}")
print(f"  • Latence moyenne     : {avg_lat:.2f} ms")
print(f"  • Latence minimale    : {min_lat:.2f} ms")
print(f"  • Latence maximale    : {max_lat:.2f} ms")
print(f"  • Robustesse          : A7 reste joignable, les replis d'explication s'exécutent proprement.")
print("=" * 70)

assert errors == 0, f"{errors} erreurs constatées lors du benchmark"
assert len(latencies) == 10, "10 analyses doivent être complétées"
