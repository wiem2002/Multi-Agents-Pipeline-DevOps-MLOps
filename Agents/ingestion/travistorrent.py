"""Chargeur TravisTorrent (CSV officiel) -> schéma unifié.
Les noms de colonnes sont ceux de la doc TravisTorrent ; adaptez COLS si votre version diffère."""
from __future__ import annotations
import pandas as pd

COLS = {
    "run_id": "tr_build_id", "repo": "gh_project_name", "is_pr": "gh_is_pr",
    "language": "gh_lang", "status": "tr_status", "duration_s": "tr_duration",
    "started_at": "gh_build_started_at", "branch": "branch",
    "src_churn": "git_diff_src_churn", "test_churn": "git_diff_test_churn",
    "added": "gh_diff_files_added", "deleted": "gh_diff_files_deleted",
    "modified": "gh_diff_files_modified", "src_files": "gh_diff_src_files",
    "doc_files": "gh_diff_doc_files", "tests_run": "tr_log_num_tests_run",
    "tests_failed": "tr_log_num_tests_failed",
}
STATUS_MAP = {"passed": "success", "failed": "failure", "errored": "failure", "canceled": "cancelled"}


def load(path: str, nrows: int | None = None) -> pd.DataFrame:
    usecols = lambda c: c in set(COLS.values())
    df = pd.read_csv(path, usecols=usecols, nrows=nrows, low_memory=False)
    g = lambda k: df[COLS[k]] if COLS[k] in df else pd.Series(0, index=df.index)
    out = pd.DataFrame({
        "source": "travistorrent",
        "run_id": g("run_id").astype(str),
        "repo": g("repo").astype(str).str.replace("@", "/", n=1),
        "job_type": "test",
        "branch": None, "event": None,
        "is_pr": g("is_pr").astype(str).str.lower().isin(["true", "1"]),
        "language": g("language"),
        "status": g("status").map(STATUS_MAP).fillna("other"),
        "started_at": pd.to_datetime(g("started_at"), errors="coerce", utc=True),
        "duration_s": pd.to_numeric(g("duration_s"), errors="coerce"),
        "commit_size": pd.to_numeric(g("src_churn"), errors="coerce").fillna(0)
                       + pd.to_numeric(g("test_churn"), errors="coerce").fillna(0),
        "files_changed": sum(pd.to_numeric(g(k), errors="coerce").fillna(0) for k in ("added", "deleted", "modified")),
        "src_files": pd.to_numeric(g("src_files"), errors="coerce").fillna(0),
        "test_files": 0,
        "doc_files": pd.to_numeric(g("doc_files"), errors="coerce").fillna(0),
        "tests_run": pd.to_numeric(g("tests_run"), errors="coerce"),
        "tests_failed": pd.to_numeric(g("tests_failed"), errors="coerce"),
        "runner_os": None, "runner_labels": [[] for _ in range(len(df))],
    })
    return out