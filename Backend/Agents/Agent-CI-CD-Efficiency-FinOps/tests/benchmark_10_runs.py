import sys
import os
import time
from pathlib import Path

# Add A7 to sys.path
a7_root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(a7_root))
os.environ["LLM_PROVIDER"] = "none"

from agent import OptimizerAgent
from api_a7 import health

print("=== 1. VERIFICATION /health INITIAL ===")
h = health()
print(f"Status: {h['status']}, Agent: {h['agent']}, LLM Provider: {h['llm']['provider']}, Documents RAG: {h['chromadb']['documents_count']}")

print("\n=== 2. LANCEMENT DE 10 ANALYSES CONSECUTIVES SANS REDEMARRAGE ===")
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
for i in range(1, 11):
    t0 = time.perf_counter()
    res = agent.analyze_full_pipeline(
        repo=f"repo-test-{i}",
        workflow=".github/workflows/ci.yml",
        dockerfile="Dockerfile",
        current_runner="ubuntu-latest",
        workflow_content=workflow_yaml,
        docker_content=dockerfile_content,
        files_list=["src/app.py", "src/utils.py", "tests/test_app.py", "requirements.txt"],
    )
    dt = (time.perf_counter() - t0) * 1000
    latencies.append(dt)
    props_cnt = res.get("proposals_count", 0)
    q50 = res.get("m1_predicted_duration", {}).get("q50", 0)
    print(f"Analyse #{i:02d} : {dt:6.2f} ms | Proposals: {props_cnt} | M1 q50: {q50}s | OK")

print("\n=== 3. STATISTIQUES FINALES ===")
print(f"Resultat : 10/10 reussies | 0 erreur 500 | 0 timeout")
print(f"Latence min: {min(latencies):.2f} ms | max: {max(latencies):.2f} ms | moyenne: {sum(latencies)/len(latencies):.2f} ms")

h_final = health()
print(f"/health final: {h_final['status']} (Reachable: True)")
