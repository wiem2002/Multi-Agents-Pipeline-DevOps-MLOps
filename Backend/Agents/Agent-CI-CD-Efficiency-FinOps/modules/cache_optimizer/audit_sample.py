"""Audit manuel de la PRÉCISION des règles de cache de M5.
1) python -m modules.cache_optimizer.audit_sample --n 40      -> data/models/audit_sample.csv (échantillon stratifié par règle)
2) ouvrez le CSV (Excel), cliquez sur 'url', et remplissez la colonne 'verdict' : TP (vrai problème) ou FP (faux positif)
3) python -m modules.cache_optimizer.audit_sample --score     -> précision globale et par règle"""
import argparse, json, random
from pathlib import Path
import pandas as pd
from .analyzer import analyze_and_patch
from .corpus import CACHE_RULES, W

OUT = Path("data/models/audit_sample.csv")


def make(n: int, seed: int):
    rows = []
    for e in json.loads((W / "index.json").read_text()):
        text = (W / e["file"]).read_text(encoding="utf-8", errors="ignore")
        try:
            findings, _ = analyze_and_patch(text, apply=False)
        except Exception:
            continue
        for f in findings:
            if f.rule in CACHE_RULES:
                rows.append({"rule": f.rule, "repo": e["repo"], "path": e["path"], "job": f.job, "message": f.message,
                             "url": f"https://github.com/{e['repo']}/blob/HEAD/{e['path']}", "verdict": "", "comment": ""})
    df = pd.DataFrame(rows)
    per = max(3, n // max(df["rule"].nunique(), 1))
    sample = pd.concat([g.sample(min(len(g), per), random_state=seed) for _, g in df.groupby("rule")])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    sample.to_csv(OUT, index=False, encoding="utf-8-sig")
    print(f"{len(sample)} cas écrits dans {OUT} (sur {len(df)} constats de cache)")


def score():
    df = pd.read_csv(OUT, encoding="utf-8-sig")
    df["verdict"] = df["verdict"].astype(str).str.strip().str.upper()
    d = df[df["verdict"].isin(["TP", "FP"])]
    if d.empty:
        raise SystemExit("Aucun verdict rempli (TP/FP).")
    print(f"cas jugés : {len(d)}/{len(df)} | précision globale : {100 * (d.verdict == 'TP').mean():.1f}%")
    print((d.groupby("rule")["verdict"].apply(lambda s: f"{100 * (s == 'TP').mean():.0f}% ({(s == 'TP').sum()}/{len(s)})")).to_string())


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--n", type=int, default=40); ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--score", action="store_true"); a = ap.parse_args()
    score() if a.score else make(a.n, a.seed)
