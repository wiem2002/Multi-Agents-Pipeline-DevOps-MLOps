"""Pipeline : sources brutes -> data/processed/{train,val,test}.parquet
Usage : python -m ingestion.build_dataset --travis data/raw/travistorrent.csv \
            --ghalogs data/raw/ghalogs.parquet --github data/raw/github_api/*.jsonl"""
import argparse, json, glob
from pathlib import Path
import pandas as pd
from . import travistorrent, ghalogs, github_jsonl, runs_csv
from .cleaning import clean, add_features, time_split


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs-csv", help="CSV 12 colonnes dérivé de GHALogs"); ap.add_argument("--travis"); ap.add_argument("--ghalogs"); ap.add_argument("--github", nargs="*", default=[])
    ap.add_argument("--nrows", type=int, default=None, help="limiter TravisTorrent pour tester")
    ap.add_argument("--out", default="data/processed")
    a = ap.parse_args()

    frames = []
    if a.runs_csv: frames.append(runs_csv.load(a.runs_csv, a.nrows))
    if a.travis: frames.append(travistorrent.load(a.travis, a.nrows))
    if a.ghalogs: frames.append(ghalogs.load(a.ghalogs))
    for pattern in a.github:
        for f in glob.glob(pattern): frames.append(github_jsonl.load(f))
    if not frames: raise SystemExit("Aucune source fournie")

    raw = pd.concat(frames, ignore_index=True)
    report: dict = {}
    df = add_features(clean(raw, report))
    train, val, test = time_split(df)

    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    for name, part in (("train", train), ("val", val), ("test", test)):
        part.drop(columns=["runner_labels"]).to_parquet(out / f"{name}.parquet", index=False)
    report.update(train=len(train), val=len(val), test=len(test),
                  by_source=df["source"].value_counts().to_dict(),
                  by_job_type=df["job_type"].value_counts().to_dict())
    (out / "report.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()