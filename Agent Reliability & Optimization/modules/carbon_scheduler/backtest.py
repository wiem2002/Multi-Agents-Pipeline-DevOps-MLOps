"""Backtest de M6 : simule des jobs soumis à des instants aléatoires, décide avec la PRÉVISION, mesure avec l'ACTUEL.
Usage :  python -m modules.carbon_scheduler.backtest --days 14 --jobs 3000
         python -m modules.carbon_scheduler.backtest --synthetic     (hors ligne, données fictives)
Limites : urgences et heures de soumission simulées (vos données n'ont pas de dates) ; la 'forecast' historique
de l'API est la dernière prévision stockée, pas forcément celle émise 24-48 h avant."""
import argparse, json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import numpy as np, pandas as pd
from . import intensity as it
from .scheduler import load_cfg, decide, candidates, energy_kwh

MODELS = Path("data/models")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=14); ap.add_argument("--jobs", type=int, default=3000)
    ap.add_argument("--cores", type=int, default=2); ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--synthetic", action="store_true")
    a = ap.parse_args()
    cfg, rng = load_cfg(), np.random.default_rng(a.seed)

    end = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
    start = end - timedelta(days=a.days)
    df = it.synthetic(start, a.days, a.seed) if a.synthetic else it.fetch_range(start, end)
    fc, ac = it.to_series(df, "forecast"), it.to_series(df.assign(actual=df["actual"].fillna(df["forecast"])), "actual")
    fc_mae = float(np.mean(np.abs(df["forecast"] - df["actual"].fillna(df["forecast"]))))

    p = Path("data/processed/test.parquet")
    durs = pd.read_parquet(p)["duration_s"].values if p.exists() else rng.lognormal(6, 1, 5000)
    horizon = (cfg["forecast_horizon_h"] * 3600)
    t_lo, t_hi = fc.t0, fc.end - horizon                       # il faut de la place pour retarder + exécuter
    if t_hi <= t_lo:
        raise SystemExit("Période trop courte : augmentez --days")
    urg = rng.choice(list(cfg["urgency_mix"]), a.jobs, p=list(cfg["urgency_mix"].values()))
    rows = []
    for u in urg:
        t = rng.uniform(t_lo, t_hi); dur = float(rng.choice(durs))
        now = datetime.fromtimestamp(t, tz=timezone.utc)
        d = decide(now, dur, a.cores, u, fc, cfg)
        kwh = energy_kwh(dur, a.cores, cfg)
        base = kwh * float(ac.avg(t, t + dur))
        sched = kwh * float(ac.avg(d["start"], d["start"] + dur))
        c = candidates(t, cfg["max_delay_h"][u] * 3600); c = c[c + dur <= ac.end]
        oracle = kwh * float(ac.avg(c, c + dur).min())
        rows.append((u, d["decision"] == "delay", d.get("delay_s", 0) / 3600, base, sched, oracle))
    r = pd.DataFrame(rows, columns=["urgency", "delayed", "delay_h", "base", "sched", "oracle"])
    dl = r[r["delayed"]]
    rep = {"jobs": len(r), "share_delayed": float(r["delayed"].mean()),
           "mean_delay_h_when_delayed": float(dl["delay_h"].mean()) if len(dl) else 0.0,
           "co2_baseline_g": float(r["base"].sum()), "co2_scheduled_g": float(r["sched"].sum()),
           "co2_saving_pct": float(100 * (1 - r["sched"].sum() / r["base"].sum())),
           "oracle_saving_pct": float(100 * (1 - r["oracle"].sum() / r["base"].sum())),
           "delays_that_really_saved_pct": float(100 * (dl["sched"] < dl["base"]).mean()) if len(dl) else 0.0,
           "forecast_MAE_gco2_per_kwh": fc_mae,
           "by_urgency": {k: {"n": int(len(g)), "delayed_share": float(g["delayed"].mean()),
                              "saving_pct": float(100 * (1 - g["sched"].sum() / g["base"].sum()))} for k, g in r.groupby("urgency")},
           "data": "SYNTHETIC (fictives)" if a.synthetic else "NESO Carbon Intensity (GB)",
           "assumptions": f"{a.cores} coeurs, {cfg['watts_per_core']} W/coeur, PUE {cfg['pue']}, urgences simulées {cfg['urgency_mix']}"}
    MODELS.mkdir(parents=True, exist_ok=True)
    (MODELS / "carbon_backtest.json").write_text(json.dumps(rep, indent=2))
    print(json.dumps(rep, indent=2))


if __name__ == "__main__":
    main()