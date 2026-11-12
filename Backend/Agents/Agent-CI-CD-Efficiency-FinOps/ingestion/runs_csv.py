"""Chargeur du CSV dérivé de GHALogs runs.json (12 colonnes).
Colonnes attendues : tr_build_id, repository_name, workflow_path, git_branch, event, gh_is_pr,
run_attempt, num_jobs, total_logs_size, duration_seconds, tr_status, is_failed
Colonne OPTIONNELLE (recommandée) : run_started_at  (ou created_at / timestamp)."""
from __future__ import annotations
import warnings
import pandas as pd
from .ghalogs import infer_job_type

TIME_CANDIDATES = ("run_started_at", "created_at", "started_at", "timestamp")


def load(path: str, nrows: int | None = None) -> pd.DataFrame:
    df = pd.read_csv(path, nrows=nrows, low_memory=False)
    out = pd.DataFrame(index=df.index)
    out["source"] = "ghalogs"
    out["run_id"] = df["tr_build_id"].astype(str)
    out["repo"] = df["repository_name"].astype(str).str.lower()
    out["workflow_path"] = df.get("workflow_path")
    out["job_type"] = df["workflow_path"].map(infer_job_type) if "workflow_path" in df else "other"
    out["branch"] = df.get("git_branch")
    out["event"] = df.get("event")
    out["is_pr"] = pd.to_numeric(df.get("gh_is_pr", 0), errors="coerce").fillna(0).astype(int).astype(bool)
    out["run_attempt"] = pd.to_numeric(df.get("run_attempt", 1), errors="coerce").fillna(1).astype(int)
    out["num_jobs"] = pd.to_numeric(df.get("num_jobs", 0), errors="coerce").fillna(0).astype(int)
    out["logs_size_bytes"] = pd.to_numeric(df.get("total_logs_size", 0), errors="coerce")  # connu APRÈS le run : ne pas utiliser comme feature
    out["duration_s"] = pd.to_numeric(df["duration_seconds"], errors="coerce")
    out["status"] = df["tr_status"].astype(str).str.lower().map(
        {"success": "success", "failure": "failure", "failed": "failure"}).fillna("other")

    tcol = next((c for c in TIME_CANDIDATES if c in df), None)
    if tcol:
        out["started_at"] = pd.to_datetime(df[tcol], errors="coerce", utc=True)
    else:
        warnings.warn("Pas de colonne de date : ordre chronologique approximé via tr_build_id "
                      "(les IDs de runs GitHub croissent avec le temps). 'hour' et 'weekday' seront FAUSSES : "
                      "ne les utilisez pas comme features.")
        rank = pd.to_numeric(df["tr_build_id"], errors="coerce").rank(method="first")
        out["started_at"] = pd.Timestamp("2020-01-01", tz="UTC") + pd.to_timedelta(rank, unit="min")
    for c in ("commit_size", "files_changed", "src_files", "test_files", "doc_files"):
        out[c] = 0
    for c in ("language", "tests_run", "tests_failed", "runner_os"):
        out[c] = None
    out["runner_labels"] = [[] for _ in range(len(out))]
    return out
