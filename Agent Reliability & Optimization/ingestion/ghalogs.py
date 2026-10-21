"""Chargeur générique GHALogs (parquet / csv / jsonl) avec mapping de colonnes configurable.
Inspectez d'abord votre fichier : df.columns, puis ajustez MAPPING."""
from __future__ import annotations
from pathlib import Path
import pandas as pd

MAPPING = {            # colonne du dataset  ->  colonne unifiée
    "run_id": "run_id", "repository": "repo", "job_name": "job_name",
    "head_branch": "branch", "event": "event", "conclusion": "status",
    "run_started_at": "started_at", "duration": "duration_s",
}


def _read(path: str) -> pd.DataFrame:
    p = Path(path)
    if p.suffix == ".parquet": return pd.read_parquet(p)
    if p.suffix == ".csv": return pd.read_csv(p, low_memory=False)
    return pd.read_json(p, lines=True)


def infer_job_type(name: str) -> str:
    n = str(name).lower()
    for key, t in (("docker", "docker"), ("lint", "lint"), ("deploy", "deploy"), ("release", "deploy"),
                   ("test", "test"), ("pytest", "test"), ("build", "build"), ("compile", "build")):
        if key in n: return t
    return "other"


def load(path: str, mapping: dict | None = None) -> pd.DataFrame:
    df = _read(path).rename(columns=mapping or MAPPING)
    for c in ("commit_size", "files_changed", "src_files", "test_files", "doc_files"):
        if c not in df: df[c] = 0
    df["source"] = "ghalogs"
    df["run_id"] = df["run_id"].astype(str)
    df["job_type"] = df.get("job_name", pd.Series("", index=df.index)).map(infer_job_type)
    df["status"] = df["status"].astype(str).str.lower().map(
        {"success": "success", "failure": "failure", "cancelled": "cancelled"}).fillna("other")
    df["started_at"] = pd.to_datetime(df["started_at"], errors="coerce", utc=True)
    df["duration_s"] = pd.to_numeric(df["duration_s"], errors="coerce")
    df["is_pr"] = df.get("event", "").astype(str).eq("pull_request")
    for c in ("language", "tests_run", "tests_failed", "runner_os", "branch", "event"):
        if c not in df: df[c] = None
    df["runner_labels"] = [[] for _ in range(len(df))]
    return df