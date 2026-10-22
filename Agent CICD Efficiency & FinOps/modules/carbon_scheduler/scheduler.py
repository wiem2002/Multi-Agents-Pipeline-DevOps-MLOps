"""M6 - Carbon-aware scheduler : 'run now' ou 'delay to HH:MM' selon l'urgence et la prévision d'intensité carbone.

HYPOTHÈSES (à documenter dans le rapport) :
 - énergie d'un job = coeurs x watts_par_coeur x durée x PUE (valeurs par défaut = ordre de grandeur, à vérifier)
 - l'intensité est celle du réseau choisi (ici GB), pas forcément celle du datacenter réel
 - risque et confiance : heuristiques (la confiance baisse avec le délai car la prévision se dégrade)"""
from __future__ import annotations
from datetime import datetime, timezone
import numpy as np, yaml
from schemas import OptimizationProposal, ProposalType, ExpectedGain
from .intensity import Series, SLOT

DEFAULTS = {"max_delay_h": {"critical": 0, "normal": 6, "low": 24}, "min_saving_pct": 10.0,
            "watts_per_core": 3.0, "pue": 1.2, "urgency_mix": {"critical": 0.2, "normal": 0.5, "low": 0.3},
            "forecast_horizon_h": 48}


def load_cfg(path: str = "config.yaml") -> dict:
    cfg = dict(DEFAULTS)
    try:
        cfg.update(yaml.safe_load(open(path, encoding="utf-8")).get("carbon", {}) or {})
    except FileNotFoundError:
        pass
    return cfg


def energy_kwh(duration_s: float, cores: int, cfg: dict) -> float:
    return cores * cfg["watts_per_core"] * duration_s / 3600 / 1000 * cfg["pue"]


def candidates(t_now: float, max_delay_s: float) -> np.ndarray:
    """Démarrage immédiat + chaque début de tranche de 30 min dans la fenêtre autorisée."""
    first = int(t_now // SLOT) + 1
    later = [k * SLOT for k in range(first, first + int(max_delay_s // SLOT) + 1) if k * SLOT - t_now <= max_delay_s]
    return np.array([t_now] + later, dtype=float)


def decide(now: datetime, duration_s: float, cores: int, urgency: str, fc: Series, cfg: dict) -> dict:
    t_now = now.timestamp()
    c = candidates(t_now, cfg["max_delay_h"].get(urgency, 0) * 3600)
    ends = c + duration_s
    ok = (c >= fc.t0) & (ends <= fc.end)
    if not ok[0]:
        return {"decision": "run_now", "reason": "pas de prévision couvrant ce job"}
    c, ends = c[ok], ends[ok]
    avg = fc.avg(c, ends)
    i = int(np.argmin(avg))
    kwh = energy_kwh(duration_s, cores, cfg)
    saving = 100 * (avg[0] - avg[i]) / avg[0]
    out = {"decision": "run_now", "I_now": float(avg[0]), "energy_kwh": kwh, "start": t_now}
    if i > 0 and saving >= cfg["min_saving_pct"]:
        out.update(decision="delay", start=float(c[i]), delay_s=float(c[i] - t_now), I_best=float(avg[i]),
                   saving_pct=float(saving), co2_now_g=float(kwh * avg[0]), co2_best_g=float(kwh * avg[i]))
    return out


def propose(now: datetime, duration_s: float, cores: int, urgency: str, fc: Series, cfg: dict | None = None,
            job_id: str = "") -> OptimizationProposal | None:
    cfg = cfg or load_cfg()
    d = decide(now, duration_s, cores, urgency, fc, cfg)
    if d["decision"] != "delay":
        return None
    delay_h = d["delay_s"] / 3600
    run_at = datetime.fromtimestamp(d["start"], tz=timezone.utc)
    risk = 0.05 + 0.3 * delay_h / 24 + (0.05 if urgency == "normal" else 0.0)
    conf = min(max(0.95 - 0.012 * delay_h, 0.3), 0.95)
    saved = d["co2_now_g"] - d["co2_best_g"]
    return OptimizationProposal(
        proposal_type=ProposalType.DELAY_JOB,
        payload={"job_id": job_id, "decision": "delay", "urgency": urgency, "run_at": run_at.isoformat(),
                 "delay_minutes": round(d["delay_s"] / 60), "predicted_duration_s": duration_s,
                 "intensity_gco2_per_kwh": {"now": round(d["I_now"], 1), "best": round(d["I_best"], 1)},
                 "energy_kwh": round(d["energy_kwh"], 5),
                 "co2_g": {"now": round(d["co2_now_g"], 3), "best": round(d["co2_best_g"], 3)},
                 "assumptions": {"watts_per_core": cfg["watts_per_core"], "pue": cfg["pue"], "grid": "GB (NESO)"},
                 "explanation": (f"Job {urgency} : démarrer à {run_at:%H:%M} UTC (+{d['delay_s']/3600:.1f} h) au lieu de "
                                 f"maintenant réduit l'intensité de {d['I_now']:.0f} à {d['I_best']:.0f} gCO2/kWh "
                                 f"(-{d['saving_pct']:.0f}%, ~{saved:.2f} g CO2 évités).")},
        expected_gain=ExpectedGain(co2_g=round(saved, 3)),
        confidence=round(conf, 3), risk=round(risk, 3),
        evidence=["api:uk_carbon_intensity", f"delay_h:{delay_h:.1f}"])


if __name__ == "__main__":
    import argparse, json, sys
    from .intensity import fetch_forecast_48h, to_series

    ap = argparse.ArgumentParser(description="M6 Carbon Scheduler - Planifier les jobs CI aux créneaux bas carbone")
    ap.add_argument("--duration", type=float, default=900.0, help="Durée prévue du job en secondes (ex: 900 pour 15 min)")
    ap.add_argument("--cores", type=int, default=2, help="Nombre de cœurs CPU alloués au job (défaut: 2)")
    ap.add_argument("--urgency", type=str, choices=["critical", "normal", "low"], default="normal",
                    help="Niveau d'urgence : critical (0h max), normal (6h max), low (24h max)")
    ap.add_argument("--job-id", type=str, default="job-sample-1", help="Identifiant du job")
    ap.add_argument("--config", type=str, default="config.yaml", help="Chemin du fichier config.yaml")
    ap.add_argument("--out", type=str, default=None, help="Chemin où enregistrer le JSON de proposition")
    args = ap.parse_args()

    cfg = load_cfg(args.config)
    now = datetime.now(timezone.utc)
    df_fc = fetch_forecast_48h(now)
    fc_series = to_series(df_fc, "forecast")

    proposal = propose(
        now=now,
        duration_s=args.duration,
        cores=args.cores,
        urgency=args.urgency,
        fc=fc_series,
        cfg=cfg,
        job_id=args.job_id
    )

    if not proposal:
        res = {
            "status": "run_now",
            "job_id": args.job_id,
            "urgency": args.urgency,
            "decision": "run_now",
            "message": f"Démarrage immédiat optimal (pas de gain carbone >= {cfg['min_saving_pct']}% trouvé dans la fenêtre de {cfg['max_delay_h'].get(args.urgency, 0)}h)."
        }
        print(json.dumps(res, indent=2, ensure_ascii=False))
        sys.exit(0)

    proposal_json = proposal.model_dump_json(indent=2)
    print(proposal_json)

    if args.out:
        from pathlib import Path
        Path(args.out).write_text(proposal_json, encoding="utf-8")
        print(f"\n[Info] Proposition sauvegardée dans {args.out}", file=sys.stderr)


def schedule_job(
    duration_s: float = 900.0,
    cores: int = 2,
    urgency: str = "low",
    job_id: str = "job-sample",
    config_path: str = "config.yaml"
) -> OptimizationProposal | None:
    from .intensity import fetch_forecast_48h, to_series
    cfg = load_cfg(config_path)
    now = datetime.now(timezone.utc)
    df_fc = fetch_forecast_48h(now)
    fc_series = to_series(df_fc, "forecast")
    return propose(now=now, duration_s=duration_s, cores=cores, urgency=urgency, fc=fc_series, cfg=cfg, job_id=job_id)
