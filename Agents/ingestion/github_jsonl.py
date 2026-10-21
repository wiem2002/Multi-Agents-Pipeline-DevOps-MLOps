"""Convertit le JSONL produit par github_api.py vers le schéma unifié."""
import pandas as pd
from .ghalogs import infer_job_type


def load(path: str) -> pd.DataFrame:
    df = pd.read_json(path, lines=True)
    df["source"] = "github_api"
    df["run_id"] = df["run_id"].astype(str)
    df["job_type"] = df["job_name"].map(infer_job_type)
    df["status"] = df["conclusion"].map({"success": "success", "failure": "failure", "cancelled": "cancelled"}).fillna("other")
    df["started_at"] = pd.to_datetime(df["started_at"], utc=True)
    df["is_pr"] = df["event"].eq("pull_request")
    df["runner_os"] = df["labels"].map(lambda l: next((x for x in l if x.lower().startswith(("ubuntu", "windows", "macos"))), None))
    df["runner_labels"] = df["labels"]
    for c in ("commit_size", "files_changed", "test_files", "doc_files"):
        if c not in df: df[c] = 0
    df["src_files"] = (df["files_changed"] - df["test_files"] - df["doc_files"]).clip(lower=0)
    for c in ("language", "tests_run", "tests_failed"):
        df[c] = None
    df["workflow_path"] = df.get("workflow", pd.Series("unknown", index=df.index)).fillna("unknown")
    df["run_attempt"] = 1
    df["num_jobs"] = 1
    df["logs_size_bytes"] = None
    return df