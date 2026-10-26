"""Génère les fixtures SYNTHÉTIQUES de l'agent A2 (aucune donnée de production).

Lancer :  python -m a2.fixtures   → écrit les fichiers dans a2/data/

Scénario fil rouge INC-042 :
  Le déploiement D-311 (commit abc123) passe `scikit-learn==1.2.2` à `scikit-learn>=1.3`.
  L'image Docker installe scikit-learn 1.5.2, mais le modèle MLflow a été entraîné avec 1.2.2.
  Au démarrage, prediction-api plante : ModuleNotFoundError sklearn.ensemble._gb_losses
  → taux d'erreur 5xx en hausse → A1 publie un AnomalyEvent.
"""
from __future__ import annotations

import csv
import json
import random
from datetime import datetime, timedelta
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
SEED = 42


def _ts(base: datetime, minutes: float) -> str:
    return (base + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


# ──────────────────────────────────────────────────────────────────────
# 1) Logs de service : historique "normal" + fenêtre d'incident (S05)
# ──────────────────────────────────────────────────────────────────────
def _session(rng: random.Random) -> list[str]:
    """Logs NORMAUX structurés en séquences (comme un vrai service) : c'est cet ordre que DeepLog apprend.
    requête : received → cache hit | (cache miss → feature-store fetch) → predict → status=200
    redémarrage de worker (rare) : Starting → model loaded → worker ready"""
    rid, uid, lat = rng.randint(10000, 99999), rng.randint(1, 5000), rng.randint(20, 140)
    r = rng.random()
    if r < 0.72:
        seq = [f"INFO request_id={rid} POST /predict received"]
        if rng.random() < 0.6:
            seq.append(f"DEBUG cache hit key=user:{uid}")
        else:
            seq += [f"DEBUG cache miss key=user:{uid}",
                    f"INFO feature-store fetch key=user:{uid} latency_ms={rng.randint(3, 30)}"]
        seq.append(f"INFO model=churn-xgb version=14 predict latency_ms={lat}")
        if lat > 130:
            seq.append(f"WARNING slow request request_id={rid} latency_ms={lat + rng.randint(300, 700)}")
        seq.append(f"INFO request_id={rid} POST /predict status=200 latency_ms={lat + 4}")
        return seq
    if r < 0.94:
        return [f"INFO GET /health status=200 latency_ms={rng.randint(1, 5)}"]
    if r < 0.985:
        return [f"INFO batch scored n={rng.randint(50, 500)} duration_ms={rng.randint(200, 900)}"]
    pid = rng.randint(1000, 9999)
    return [f"INFO Starting gunicorn worker pid={pid}",
            "INFO model=churn-xgb version=14 loaded features=34",
            f"INFO worker pid={pid} ready"]


def _normal_lines(rng: random.Random, n: int) -> list[str]:
    out: list[str] = []
    while len(out) < n:
        out += _session(rng)
    return out[:n]


def make_logs(rng: random.Random) -> tuple[list[str], dict[str, list[dict]]]:
    baseline = _normal_lines(rng, 3000)

    def window(rare_lines: list[tuple[int, str]], n=300):
        lines = _normal_lines(rng, n)
        for pos, msg in rare_lines:
            lines.insert(pos, msg)
        return [{"id": f"LOG-{i+1:03d}", "message": m} for i, m in enumerate(lines)]

    inc042 = window([
        (120, "INFO Starting gunicorn worker pid=4411"),
        (121, "ERROR Worker failed to boot: ModuleNotFoundError: No module named 'sklearn.ensemble._gb_losses'"),
        (122, "INFO Starting gunicorn worker pid=4412"),
        (123, "ERROR Worker failed to boot: ModuleNotFoundError: No module named 'sklearn.ensemble._gb_losses'"),
        (124, "ERROR request_id=55120 POST /predict status=503 upstream worker unavailable"),
        (126, "ERROR request_id=55121 POST /predict status=503 upstream worker unavailable"),
        # anomalie d'ORDRE uniquement : templates connus, mais boucle de redémarrage sans "ready"
        (150, "INFO Starting gunicorn worker pid=4413"),
        (151, "INFO Starting gunicorn worker pid=4414"),
        (180, "WARNING InconsistentVersionWarning: Trying to unpickle estimator from version 1.2.2 when using version 1.5.2"),
    ])
    inc086 = window([
        (200, "ERROR torch.cuda.OutOfMemoryError: CUDA out of memory. Tried to allocate 2048 MiB"),
        (201, "ERROR torch.cuda.OutOfMemoryError: CUDA out of memory. Tried to allocate 1024 MiB"),
        (202, "ERROR worker 3 Killed: container exceeded memory limit (OOMKilled)"),
    ])
    healthy = window([])
    return baseline, {"INC-042": inc042, "INC-086": inc086, "HEALTHY": healthy}


# ──────────────────────────────────────────────────────────────────────
# 2) Incidents + magasin de preuves (S01 / S03)
# ──────────────────────────────────────────────────────────────────────
def make_incidents() -> dict:
    t0 = datetime(2026, 10, 15, 11, 0, 0)          # détection A1 à 11:00Z
    return {
        "INC-042": {
            "anomaly_event": {"incident_id": "INC-042", "service_id": "prediction-api",
                              "detected_at": _ts(t0, 0), "signal": "error_rate_5xx",
                              "value": 0.31, "baseline": 0.002, "severity": "SEV2", "environment": "staging"},
            "evidence": [
                {"id": "DEP-311", "ts": _ts(t0, -14), "source": "deploy",
                 "text": "Deployment D-311 commit abc123: requirements.txt scikit-learn==1.2.2 -> scikit-learn>=1.3"},
                {"id": "CI-084", "ts": _ts(t0, -22), "source": "ci",
                 "text": "RUN-084 docker build: Successfully installed scikit-learn-1.5.2 numpy-2.1.1"},
                {"id": "MLF-12", "ts": _ts(t0, -2880), "source": "mlflow",
                 "text": "MLflow run 12 model churn-xgb v14 trained with scikit-learn==1.2.2"},
                {"id": "LOG-122", "ts": _ts(t0, -11), "source": "log",
                 "text": "ERROR Worker failed to boot: ModuleNotFoundError: No module named 'sklearn.ensemble._gb_losses'"},
                {"id": "LOG-181", "ts": _ts(t0, -9), "source": "log",
                 "text": "WARNING InconsistentVersionWarning: Trying to unpickle estimator from version 1.2.2 when using version 1.5.2"},
                {"id": "LOG-125", "ts": _ts(t0, -10), "source": "log",
                 "text": "ERROR request_id=55120 POST /predict status=503 upstream worker unavailable"},
                {"id": "MET-07", "ts": _ts(t0, -8), "source": "metric",
                 "text": "node memory usage 62% (normal range 55-70%)"},
            ],
            "expected_label": "DEPENDENCY",
        },
        "INC-085": {   # logs vides → INSUFFICIENT_EVIDENCE
            "anomaly_event": {"incident_id": "INC-085", "service_id": "ranking-api", "detected_at": _ts(t0, 60),
                              "signal": "latency_p95", "value": 410, "baseline": 180, "severity": "SEV3",
                              "environment": "staging"},
            "evidence": [],
        },
        "INC-087": {   # deux causes contradictoires → HUMAN_REVIEW
            "anomaly_event": {"incident_id": "INC-087", "service_id": "fraud-api", "detected_at": _ts(t0, 120),
                              "signal": "error_rate_5xx", "value": 0.12, "baseline": 0.003, "severity": "SEV2",
                              "environment": "prod"},
            "evidence": [
                {"id": "LOG-301", "ts": _ts(t0, 110), "source": "log",
                 "text": "ERROR worker 2 Killed: container exceeded memory limit (OOMKilled)"},
                {"id": "MET-31", "ts": _ts(t0, 112), "source": "metric",
                 "text": "container memory usage 98% of limit"},
                {"id": "DEP-402", "ts": _ts(t0, 105), "source": "deploy",
                 "text": "Deployment D-402 commit f00d42: requirements.txt pandas==2.0.3 -> pandas==2.2.3"},
                {"id": "LOG-305", "ts": _ts(t0, 114), "source": "log",
                 "text": "ERROR ImportError: cannot import name 'is_categorical' from 'pandas.api.types'"},
            ],
        },
    }


# ──────────────────────────────────────────────────────────────────────
# 3) Corpus étiqueté de logs CI (S04) — généré par gabarits, SYNTHÉTIQUE
# ──────────────────────────────────────────────────────────────────────
PKGS = ["numpy", "pandas", "scikit-learn", "torch", "xgboost", "mlflow", "fastapi", "pydantic", "scipy"]
COLS = ["age", "income", "tenure", "amount", "country", "device", "session_len"]
CI_NOISE = ["Step 4/9 : RUN pip install -r requirements.txt", "Run pytest -q", "Job train-model started on runner gha-12",
            "Step 7/9 : COPY models/ /app/models", "Run python train.py --config prod.yaml", ""]

CLASS_TEMPLATES = {
    "DEPENDENCY": [
        "ERROR: ResolutionImpossible: cannot install {p}=={v} because {p2} {v2} requires {p}<{v}",
        "ModuleNotFoundError: No module named '{p}'",
        "ImportError: cannot import name '{fn}' from '{p}'",
        "ERROR: No matching distribution found for {p}=={v}",
        "ERROR: {p} {v} requires Python <3.12 but the running Python is 3.12.4",
        "pip's dependency resolver: {p2} {v2} has requirement {p}>={v}, but you have {p} {v2}",
    ],
    "CODE": [
        "AssertionError: assert {n} == {m} in test_{fn}",
        "TypeError: {fn}() got an unexpected keyword argument '{c}'",
        "AttributeError: 'NoneType' object has no attribute '{fn}'",
        "KeyError: '{c}' raised in {fn}()",
        "SyntaxError: invalid syntax ({fn}.py, line {n})",
        "FAILED tests/test_{fn}.py::test_{c} - ValueError: invalid literal for int()",
    ],
    "DATA": [
        "ValueError: Input X contains NaN in column '{c}'",
        "SchemaError: column '{c}' expected int64 but got object",
        "Great Expectations validation failed: expect_column_values_to_not_be_null on '{c}'",
        "FileNotFoundError: data/raw/{c}_{n}.parquet not found",
        "ValueError: X has {n} features, but model is expecting {m} features",
        "ValueError: empty dataframe after filtering on '{c}'",
    ],
    "INFRA": [
        "torch.cuda.OutOfMemoryError: CUDA out of memory. Tried to allocate {n} MiB",
        "Killed: container exceeded memory limit (OOMKilled)",
        "ConnectTimeout: could not reach mlflow-server:5000 after {n}s",
        "Error response from daemon: no space left on device",
        "Pod train-{n} evicted: node was low on resource ephemeral-storage",
        "The runner has lost communication with the server",
    ],
}


def make_ci_corpus(rng: random.Random, per_class: int = 60) -> list[dict]:
    rows = []
    for label, temps in CLASS_TEMPLATES.items():
        for _ in range(per_class):
            t_idx = rng.randrange(len(temps))
            msg = temps[t_idx].format(
                p=rng.choice(PKGS), p2=rng.choice(PKGS), v=f"{rng.randint(0,3)}.{rng.randint(0,20)}",
                v2=f"{rng.randint(0,3)}.{rng.randint(0,20)}", fn=rng.choice(["predict", "fit", "load", "transform", "score"]),
                c=rng.choice(COLS), n=rng.randint(2, 4096), m=rng.randint(2, 64))
            # bruit de contexte partagé entre classes (rend la tâche moins triviale)
            text = " | ".join(x for x in [rng.choice(CI_NOISE), msg, rng.choice(CI_NOISE)] if x)
            rows.append({"text": text, "label": label, "template_id": f"{label}-{t_idx}"})
    rng.shuffle(rows)
    return rows


# ──────────────────────────────────────────────────────────────────────
# 4) Mémoire d'incidents historiques validés (S02)
# ──────────────────────────────────────────────────────────────────────
HISTORY = [
    ("CI-087", "prediction-api", "DEPENDENCY", True,
     "Model fails to load after image rebuild: ModuleNotFoundError sklearn private module when unpickling",
     "Model pickled with scikit-learn 1.0 loaded with 1.3. Fix: pin scikit-learn to the training version from MLflow, or retrain/re-export the model. Runbook RB-DEP-02."),
    ("INC-019", "fraud-api", "INFRA", True,
     "Pods restarting with OOMKilled during batch scoring",
     "Batch size too large for memory limit. Fix: lower batch size, raise limit after capacity review. Runbook RB-INF-04."),
    ("INC-023", "training-pipeline", "DATA", True,
     "Training job fails: Input X contains NaN after new upstream source",
     "New CRM export had empty income values. Fix: data contract + imputation step. Runbook RB-DATA-01."),
    ("INC-031", "prediction-api", "DEPENDENCY", True,
     "pip ResolutionImpossible numpy 2 incompatible with pinned pandas during docker build",
     "pandas 1.5 not compatible with numpy 2. Fix: upgrade pandas or pin numpy<2. Runbook RB-DEP-01."),
    ("INC-034", "ranking-api", "CODE", True,
     "TypeError unexpected keyword argument after refactor of feature builder",
     "Signature change not propagated. Fix: revert commit and add contract test. Runbook RB-CODE-03."),
    ("INC-040", "feature-store", "INFRA", True,
     "Timeouts to Redis feature store cause cascading 5xx on inference APIs",
     "Redis maxclients reached. Fix: connection pooling. Runbook RB-INF-07."),
    ("INC-044", "training-pipeline", "INFRA", True,
     "CUDA out of memory on GPU runner when training with larger image size",
     "Image size doubled in config. Fix: gradient accumulation or smaller batch. Runbook RB-INF-02."),
    ("INC-050", "prediction-api", "DATA", True,
     "X has 33 features but model expects 34 after feature removal",
     "Feature list drift between training and serving. Fix: shared feature schema. Runbook RB-DATA-03."),
    ("INC-051", "prediction-api", "DEPENDENCY", False,     # NON validé → ne doit pas être retourné
     "Draft: maybe sklearn issue? not investigated",
     "Unverified notes."),
    ("INC-055", "ci", "INFRA", True,
     "Docker build fails: no space left on device on self-hosted runner",
     "Docker cache not pruned. Fix: scheduled docker system prune. Runbook RB-INF-09."),
]


def write_all() -> None:
    rng = random.Random(SEED)
    DATA.mkdir(exist_ok=True)
    baseline, windows = make_logs(rng)
    (DATA / "service_logs_baseline.log").write_text("\n".join(baseline), encoding="utf-8")
    (DATA / "incident_log_windows.json").write_text(json.dumps(windows, indent=1), encoding="utf-8")
    (DATA / "incidents.json").write_text(json.dumps(make_incidents(), indent=2), encoding="utf-8")
    corpus = make_ci_corpus(rng)
    with open(DATA / "ci_failures_labeled.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["text", "label", "template_id"])
        w.writeheader()
        w.writerows(corpus)
    hist = [dict(zip(["incident_id", "service", "category", "validated", "summary", "resolution"], h)) for h in HISTORY]
    (DATA / "incident_history.json").write_text(json.dumps(hist, indent=2), encoding="utf-8")
    print(f"Fixtures A2 écrites dans {DATA}")


if __name__ == "__main__":
    write_all()
