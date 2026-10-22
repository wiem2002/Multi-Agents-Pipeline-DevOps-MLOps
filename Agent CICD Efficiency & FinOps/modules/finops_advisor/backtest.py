"""Backtest de M2 : choisit un runner par groupe de workflows (profil prédit par M1), puis recalcule le coût
avec les durées RÉELLES (hypothèses d'Amdahl). Les workflows Windows/macOS sont exclus (runner Linux inapplicable).
Usage :
  python -m modules.finops_advisor.backtest                  # scénario selon config.yaml
  python -m modules.finops_advisor.backtest --sweep          # compare plusieurs scénarios
  python -m modules.finops_advisor.backtest --no-azure       # GitHub-hosted seulement (scénario conservateur)"""
import argparse, copy, json, re
from pathlib import Path
import joblib, numpy as np, pandas as pd
from modules.duration_predictor.train import prepare
from .advisor import WorkflowProfile, recommend, load_cfg, catalog, billed_cost, scaled_duration, PARALLEL_FRACTION

DATA, MODELS = Path("data/processed"), Path("data/models")
NON_LINUX = re.compile(r"windows|macos|osx|\bwin\b|mac[-_.]", re.I)


def pct(num, den):
    return float(100 * (1 - num / den)) if den else 0.0


def evaluate(te: pd.DataFrame, keys: list, group_by: str, cfg: dict) -> tuple[dict, pd.DataFrame]:
    cat = catalog(cfg)
    cur = cat[cfg["default_runner"]]
    rows, skipped, n_auto = [], 0, 0
    for gk, g in te.groupby(keys):
        repo, wf = ("(tous dépôts)", gk if isinstance(gk, str) else gk[0]) if group_by != "workflow" else gk
        if len(g) < cfg["min_runs"]:
            continue
        if NON_LINUX.search(str(wf)):
            skipped += 1; continue
        prof = WorkflowProfile(repo, wf, g["job_type"].mode().iat[0], *g[["q10", "q50", "q90"]].median(),
                               n_prev_runs=int(g["n_prev_runs"].median()), n_runs=len(g), current_runner=cur.name)
        prop = recommend(prof, cfg)
        d = g["duration_s"].values
        c0 = sum(billed_cost(x, cur) for x in d)
        if prop is None:
            rows.append((repo, wf, len(g), c0, c0, d.sum(), d.sum(), None, None, None)); continue
        new = cat[prop.payload["recommended_runner"]]
        p = PARALLEL_FRACTION.get(prof.job_type, 0.4)
        d2 = np.array([scaled_duration(x, cur, new, p) for x in d])
        c1 = sum(billed_cost(x, new) for x in d2)
        auto = prop.is_auto_executable(); n_auto += auto
        rows.append((repo, wf, len(g), c0, c1, d.sum(), d2.sum(), new.name, auto, prop.risk))
    df = pd.DataFrame(rows, columns=["repo", "workflow", "n_runs", "cost_before", "cost_after",
                                     "time_before_s", "time_after_s", "runner", "auto", "risk"])
    ch = df[df["runner"].notna()]
    rep = {"groups_evaluated": int(len(df)), "groups_skipped_non_linux": skipped,
           "groups_with_proposal": int(len(ch)), "auto_executable": int(n_auto),
           "cost_saving_pct_total": pct(df["cost_after"].sum(), df["cost_before"].sum()),
           "time_change_pct_on_changed": float(100 * (ch["time_after_s"].sum() / ch["time_before_s"].sum() - 1)) if len(ch) else 0.0,
           "mean_risk": float(ch["risk"].mean()) if len(ch) else None,
           "recommended_runners": ch["runner"].value_counts().to_dict()}
    return rep, ch


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--group-by", choices=["filename", "workflow", "job_type"], default="filename")
    ap.add_argument("--min-runs", type=int, default=None)
    ap.add_argument("--sweep", action="store_true", help="compare plusieurs scénarios de prix")
    ap.add_argument("--no-azure", action="store_true"); ap.add_argument("--no-spot", action="store_true")
    ap.add_argument("--utilization", type=float, default=None)
    a = ap.parse_args()
    cfg = load_cfg()
    if a.min_runs is not None: cfg["min_runs"] = a.min_runs
    if a.no_azure: cfg["providers"] = []
    if a.no_spot: cfg["include_spot"] = False
    if a.utilization: cfg["utilization"] = a.utilization

    art = joblib.load(MODELS / "duration_lgbm.joblib")
    te = pd.read_parquet(DATA / "test.parquet").reset_index(drop=True)
    X, _, _ = prepare(te, art["wf_vocab"], art["cat_levels"])
    te[["q10", "q50", "q90"]] = np.sort(np.expm1(np.column_stack([art["models"][q].predict(X) for q in (0.1, 0.5, 0.9)])), axis=1)
    te["workflow_path"] = te["workflow_path"].fillna("unknown")
    if "filename" not in te:
        te["filename"] = te["workflow_path"].astype(str).str.split("/").str[-1].str.lower()
    keys = {"filename": ["filename"], "workflow": ["repo", "workflow_path"], "job_type": ["job_type"]}[a.group_by]
    sizes = te.groupby(keys).size()
    print(f"Groupes ({a.group_by}) dans le test : {len(sizes)} | taille max : {sizes.max()} | médiane : {sizes.median():.0f} "
          f"| groupes >= {cfg['min_runs']} runs : {(sizes >= cfg['min_runs']).sum()}")
    if (sizes >= cfg["min_runs"]).sum() == 0:
        raise SystemExit("Aucun groupe assez gros. Essayez --group-by filename ou job_type.")

    if a.sweep:
        scen = {"github_only": dict(providers=[]),
                "github_no_arm": dict(providers=[], allow_arm=False),
                **{f"azure_ondemand_u{u}": dict(providers=["azure"], include_spot=False, utilization=u) for u in (0.2, 0.5, 0.8)},
                "azure_spot_u0.5": dict(providers=["azure"], include_spot=True, utilization=0.5)}
        out = {}
        for name, ov in scen.items():
            c = {k: v for k, v in copy.deepcopy(cfg).items() if k != "_catalog"}; c.update(ov)
            rep, _ = evaluate(te, keys, a.group_by, c); out[name] = rep
            print(f"{name:22s} saving {rep['cost_saving_pct_total']:6.1f}% | time {rep['time_change_pct_on_changed']:+5.1f}% "
                  f"| groupes modifiés {rep['groups_with_proposal']:3d} | auto {rep['auto_executable']:3d} | {rep['recommended_runners']}")
        (MODELS / "finops_sweep.json").write_text(json.dumps(out, indent=2))
    else:
        rep, ch = evaluate(te, keys, a.group_by, cfg)
        rep["assumptions"] = f"Amdahl, runner actuel = {cfg['default_runner']}, providers = {cfg['providers']}, utilization = {cfg['utilization']}"
        (MODELS / "finops_backtest.json").write_text(json.dumps(rep, indent=2))
        print(json.dumps(rep, indent=2))
        print(ch.assign(saved_usd=ch.cost_before - ch.cost_after).sort_values("saved_usd", ascending=False)
              .head(8)[["workflow", "n_runs", "runner", "saved_usd"]].to_string(index=False))


if __name__ == "__main__":
    main()