"""Nettoyage + features historiques (sans fuite de données)."""
from __future__ import annotations
import numpy as np
import pandas as pd
from pydantic import ValidationError
from schemas import CIRunRecord

MIN_DURATION_S = 5
MAX_DURATION_S = 6 * 3600          # limite GitHub Actions : 6 h / job


def clean(df: pd.DataFrame, report: dict | None = None) -> pd.DataFrame:
    report = report if report is not None else {}
    n0 = len(df); report["input"] = n0

    df = df.drop_duplicates(subset=["source", "run_id", "repo"])
    report["after_dedup"] = len(df)

    df = df.dropna(subset=["started_at", "duration_s", "repo"])
    df = df[df["status"].isin(["success", "failure"])]          # on ignore cancelled/other
    df = df[(df["duration_s"] >= MIN_DURATION_S) & (df["duration_s"] <= MAX_DURATION_S)]
    report["after_basic_filters"] = len(df)

    # outliers : écrête au P99.5 par (source, job_type) plutôt que de supprimer
    cap = df.groupby(["source", "job_type"])["duration_s"].transform(lambda s: s.quantile(0.995))
    report["capped"] = int((df["duration_s"] > cap).sum())
    df["duration_s"] = np.minimum(df["duration_s"], cap)

    for c in ("commit_size", "files_changed", "src_files", "test_files", "doc_files"):
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0).clip(lower=0).astype(int)
    df["branch"] = df["branch"].fillna("unknown")

    # validation Pydantic ligne par ligne (rejets comptés)
    valid_idx, rejected = [], 0
    for idx, row in df.iterrows():
        try:
            rec = {k: (v if isinstance(v, (list, tuple)) else (None if pd.isna(v) else v))
                   for k, v in row.to_dict().items()}
            for k in ("tests_run", "tests_failed"):
                if rec.get(k) is not None: rec[k] = int(rec[k])
            rec = {k: v for k, v in rec.items() if v is not None}   # les défauts Pydantic s'appliquent
            CIRunRecord.model_validate(rec); valid_idx.append(idx)
        except (ValidationError, ValueError, TypeError):
            rejected += 1
    df = df.loc[valid_idx]
    report["rejected_by_pydantic"] = rejected
    report["output"] = len(df)
    return df.sort_values("started_at").reset_index(drop=True)


def add_features(df: pd.DataFrame, window: int = 20) -> pd.DataFrame:
    """hour, weekday, hist_mean_duration (moyenne glissante des runs PRÉCÉDENTS : shift(1) évite la fuite)."""
    df = df.sort_values("started_at").copy()
    df["hour"] = df["started_at"].dt.hour
    df["weekday"] = df["started_at"].dt.weekday
    keys = ["repo", "workflow_path"] if "workflow_path" in df else ["repo", "job_type"]
    df["workflow_path"] = df["workflow_path"].fillna("unknown") if "workflow_path" in df else None
    grp = df.groupby(keys)["duration_s"]
    df["hist_mean_duration"] = grp.transform(lambda s: s.shift(1).rolling(window, min_periods=1).mean())
    df["hist_std_duration"] = grp.transform(lambda s: s.shift(1).rolling(window, min_periods=2).std())
    df["hist_fail_rate"] = df.groupby(keys)["status"].transform(
        lambda s: s.eq("failure").astype(float).shift(1).rolling(window, min_periods=1).mean())
    df["hist_median_duration"] = grp.transform(lambda s: s.shift(1).rolling(window, min_periods=1).median())
    df["lag1_duration"] = grp.shift(1)
    df["lag2_duration"] = grp.shift(2)
    df["n_prev_runs"] = grp.cumcount()
    # historique de repli, vectorisé et sans fuite (runs précédents uniquement, df trié par date)
    df["filename"] = df["workflow_path"].fillna("unknown").astype(str).str.split("/").str[-1].str.lower() \
        if "workflow_path" in df else "unknown"
    for name, key in (("repo", ["repo"]), ("fname", ["filename"])):
        g = df.groupby(key)["duration_s"]
        cnt = g.cumcount()
        mean = (g.cumsum() - df["duration_s"]) / cnt.replace(0, np.nan)
        df[f"{name}_hist_mean"] = mean
        df[f"{name}_n_prev"] = cnt
    # premier run d'un couple : médiane globale du job_type
    med = df.groupby("job_type")["duration_s"].transform("median")
    df["hist_mean_duration"] = (df["hist_mean_duration"].fillna(df["repo_hist_mean"])
                                .fillna(df["fname_hist_mean"]).fillna(med))
    df["repo_hist_mean"] = df["repo_hist_mean"].fillna(df["fname_hist_mean"]).fillna(med)
    df["fname_hist_mean"] = df["fname_hist_mean"].fillna(med)
    df["hist_std_duration"] = df["hist_std_duration"].fillna(0)
    df["hist_fail_rate"] = df["hist_fail_rate"].fillna(0)
    df["hist_median_duration"] = df["hist_median_duration"].fillna(df["hist_mean_duration"])
    df["lag1_duration"] = df["lag1_duration"].fillna(df["hist_mean_duration"])
    df["lag2_duration"] = df["lag2_duration"].fillna(df["lag1_duration"])
    return df


def time_split(df: pd.DataFrame, train=0.7, val=0.15):
    """Découpage chronologique (jamais aléatoire pour des séries temporelles)."""
    n = len(df); a, b = int(n * train), int(n * (train + val))
    return df.iloc[:a], df.iloc[a:b], df.iloc[b:]