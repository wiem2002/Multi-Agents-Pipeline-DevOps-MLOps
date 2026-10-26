#!/usr/bin/env python3
"""Supervision (stack d'observabilité simulée) : exécute de VRAIS contrôles sur le code du dépôt.

Usage : monitor.py init  <repo> <obs_dir>
        monitor.py check <repo> <obs_dir> [run_id]
Sortie : une ligne JSON {"alerts": [...], "metrics": {...}} sur stdout.
"""
import importlib, json, random, re, subprocess, sys, time, tracemalloc
from pathlib import Path
import numpy as np

mode, REPO, OBS = sys.argv[1], Path(sys.argv[2]).resolve(), Path(sys.argv[3]).resolve()
RUN_ID = sys.argv[4] if len(sys.argv) > 4 else "0"
sys.path.insert(0, str(REPO))
sys.dont_write_bytecode = True
STATE = OBS / "monitor_state.json"
MEM_LIMIT_MIB = 3.0
PSI_THRESHOLD = 0.2
KNOWN = {"numpy": "numpy", "scikit-learn": "sklearn", "pandas": "pandas", "scipy": "scipy"}


def raw_data(n=1000, d=30):
    return np.random.default_rng(0).normal(size=(n, d))


def p95_latency_ms(fn, X, n=20, repeats=3):
    best = float("inf")
    fn(X)                                                    # échauffement
    for _ in range(repeats):
        ts = []
        for _ in range(n):
            t = time.perf_counter(); fn(X); ts.append((time.perf_counter() - t) * 1000)
        best = min(best, float(np.percentile(ts, 95)))
    return best


def psi(ref, cur, bins=10):
    edges = np.quantile(ref, np.linspace(0, 1, bins + 1)); edges[0], edges[-1] = -np.inf, np.inf
    r = np.histogram(ref, edges)[0] / len(ref) + 1e-6
    c = np.histogram(cur, edges)[0] / len(cur) + 1e-6
    return float(np.sum((c - r) * np.log(c / r)))


def peak_mib(batch_size, n_in=4096, n_hidden=512):
    W = np.ones((n_in, n_hidden))                            # poids du modèle (hors mesure)
    tracemalloc.start()
    X = np.ones((batch_size, n_in)); H = X @ W; A = np.tanh(H)   # passe avant
    peak = tracemalloc.get_traced_memory()[1] / 2**20
    tracemalloc.stop(); del X, H, A
    return peak


def import_check():
    """Importe le service dans un processus neuf où seuls les paquets déclarés dans requirements.txt existent."""
    declared = {re.split(r"[<>=!~ ]", l.strip())[0].lower() for l in (REPO / "requirements.txt").read_text().splitlines()
                if l.strip() and not l.startswith("#")}
    if "scikit-learn" in declared: declared.add("scipy")           # dépendance transitive
    blocked = {mod for pkg, mod in KNOWN.items() if pkg not in declared}
    guard = (
        "import sys, importlib.abc\n"
        f"BLOCKED = {sorted(blocked)!r}\n"
        "class G(importlib.abc.MetaPathFinder):\n"
        "    def find_spec(self, name, path, target=None):\n"
        "        if name.split('.')[0] in BLOCKED:\n"
        "            raise ModuleNotFoundError(f\"No module named '{name.split('.')[0]}'\", name=name.split('.')[0])\n"
        "sys.meta_path.insert(0, G())\n"
        "sys.dont_write_bytecode = True\n"
        "import src.api\n")
    p = subprocess.run([sys.executable, "-c", guard], cwd=REPO, capture_output=True, text=True)
    return None if p.returncode == 0 else p.stderr.strip().splitlines()[-1]


def flaky_check(n_runs=10):
    mod = importlib.import_module("tests.test_api")
    out = []
    for name in sorted(n for n in dir(mod) if n.startswith("test_")):
        fails = 0
        for run in range(n_runs):
            random.seed(run)
            try: getattr(mod, name)()
            except Exception: fails += 1
        if fails: out.append((name, fails))
    return out


def alert(check, service, text, **metrics):
    return dict(check=check, service=service, severity="ERROR", text=text, metrics=metrics)


if mode == "init":
    from src import preprocess
    X = raw_data()
    np.save(OBS / "reference_features.npy", preprocess.build_features(X))
    json.dump({"p95_ms": p95_latency_ms(preprocess.build_features, X)}, open(STATE, "w"))
    print(json.dumps({"alerts": [], "metrics": json.load(open(STATE))})); sys.exit(0)

base = json.load(open(STATE))
alerts, metrics = [], {}

msg = import_check()
if msg:
    alerts.append(alert("import", "ci", f"{msg} at step import-check (run {RUN_ID})"))

try:
    from src import preprocess
    X = raw_data()
    cur = p95_latency_ms(preprocess.build_features, X); metrics["p95_ms"] = round(cur, 3)
    if cur > max(1.5 * base["p95_ms"], base["p95_ms"] + 0.3):
        pct = round((cur / base["p95_ms"] - 1) * 100)
        alerts.append(alert("latency", "api-prod", f"p95 latency up {pct}% ({base['p95_ms']:.2f}ms -> {cur:.2f}ms) on api-prod", pct=pct))
    ref, now = np.load(OBS / "reference_features.npy"), preprocess.build_features(X)
    d = min(ref.shape[1], now.shape[1])
    worst = max(psi(ref[:, j], now[:, j]) for j in range(d)); metrics["psi"] = round(worst, 3)
    if worst > PSI_THRESHOLD:
        alerts.append(alert("drift", "feature-store", f"Data drift detected: PSI={worst:.2f} on model input features (threshold {PSI_THRESHOLD})", psi=worst))
except ImportError:
    pass                                                    # déjà signalé par import_check

bs = int(re.search(r"batch_size:\s*(\d+)", (REPO / "configs/train.yaml").read_text()).group(1))
peak = peak_mib(bs); metrics["peak_mib"] = round(peak, 2)
if peak > MEM_LIMIT_MIB:
    alerts.append(alert("memory", "trainer", f"OOMKilled: container 'trainer' exceeded {MEM_LIMIT_MIB:g}MiB memory limit (peak {peak:.1f}MiB)", peak=peak))

for name, fails in flaky_check():
    kind = "intermittently" if fails < 10 else "consistently"
    alerts.append(alert("flaky", "ci", f"pytest: tests/test_api.py::{name} FAILED {kind} ({fails} of 10 runs)", fails=fails))

print(json.dumps({"alerts": alerts, "metrics": metrics}))
