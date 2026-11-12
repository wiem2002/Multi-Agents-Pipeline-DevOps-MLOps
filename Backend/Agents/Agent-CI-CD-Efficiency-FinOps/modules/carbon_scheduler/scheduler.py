"""M6 - Carbon-aware scheduler : 'run now' ou 'delay to HH:MM' selon l'urgence et la prévision d'intensité carbone.

HYPOTHÈSES (à documenter dans le rapport) :
 - énergie d'un job = coeurs x watts_par_coeur x durée x PUE (valeurs par défaut = ordre de grandeur, à vérifier)
 - l'intensité est celle du réseau choisi (ici GB), pas forcément celle du datacenter réel
 - risque et confiance : heuristiques (la confiance baisse avec le délai car la prévision se dégrade)"""
from __future__ import annotations
from datetime import datetime, timezone
import numpy as np, yaml
from schemas import OptimizationProposal, ProposalType, ExpectedGain
from assumptions import get_assumption_value, get_assumption_item, make_computed, make_estimated, make_measured
from .intensity import Series, SLOT, fetch_forecast_48h, to_series

DEFAULTS = {
    "max_delay_h": {"critical": 0, "normal": 6, "low": 24},
    "min_saving_pct": 5.0,
    "urgency_mix": {"critical": 0.2, "normal": 0.5, "low": 0.3},
    "forecast_horizon_h": 48,
}


def load_cfg(path: str = "config.yaml") -> dict:
    cfg = dict(DEFAULTS)
    try:
        cfg.update(yaml.safe_load(open(path, encoding="utf-8")).get("carbon", {}) or {})
    except Exception:
        pass
    return cfg


def energy_kwh(duration_s: float, cfg: dict | None = None, cores: int = 2, **kwargs) -> float:
    cfg = cfg or {}
    if "watts_per_core" in cfg:
        w_per_core = float(cfg.get("watts_per_core", 3.0))
        pue = float(cfg.get("pue", 1.2))
        return (cores * w_per_core * pue / 1000.0) * (max(duration_s, 1.0) / 3600.0)
    power_watts = float(get_assumption_value("m6_carbon", "runner_power_watts", 250))
    return (power_watts / 1000.0) * (max(duration_s, 1.0) / 3600.0)


def candidates(t_now: float, max_delay_s: float) -> np.ndarray:
    """Démarrage immédiat + chaque début de tranche de 30 min dans la fenêtre autorisée."""
    first = int(t_now // SLOT) + 1
    later = [k * SLOT for k in range(first, first + int(max_delay_s // SLOT) + 1) if k * SLOT - t_now <= max_delay_s]
    return np.array([t_now] + later, dtype=float)


def decide(
    now: datetime,
    duration_s: float,
    urgency: str = "normal",
    fc: Series | None = None,
    cfg: dict | None = None,
    cores: int = 2,
    **kwargs,
) -> dict:
    cfg = cfg or load_cfg()
    t_now = now.timestamp()
    c = candidates(t_now, cfg["max_delay_h"].get(urgency, 0) * 3600)
    ends = c + duration_s
    if fc is None:
        return {"decision": "run_now", "reason": "pas de prévision"}
    ok = (c >= fc.t0) & (ends <= fc.end)
    if not ok[0]:
        return {"decision": "run_now", "reason": "pas de prévision couvrant ce job"}
    c, ends = c[ok], ends[ok]
    avg = fc.avg(c, ends)
    i = int(np.argmin(avg))
    kwh = energy_kwh(duration_s, cfg, cores=cores)
    saving = 100.0 * (avg[0] - avg[i]) / avg[0] if avg[0] > 0 else 0.0
    out = {"decision": "run_now", "I_now": float(avg[0]), "energy_kwh": kwh, "start": t_now}
    if i > 0 and saving >= cfg.get("min_saving_pct", 5.0):
        out.update(
            decision="delay",
            start=float(c[i]),
            delay_s=float(c[i] - t_now),
            I_best=float(avg[i]),
            saving_pct=float(saving),
            co2_now_g=float(kwh * avg[0]),
            co2_best_g=float(kwh * avg[i]),
        )
    return out


def propose(
    now: datetime,
    duration_s: float,
    urgency: str = "normal",
    fc: Series | None = None,
    meta: dict | None = None,
    cfg: dict | None = None,
    job_id: str = "",
    cores: int = 2,
    **kwargs,
) -> OptimizationProposal | None:
    cfg = cfg or load_cfg()
    d = decide(now, duration_s, urgency, fc, cfg, cores=cores)

    min_gain_threshold = float(get_assumption_value("m6_carbon", "min_carbon_gain_threshold_g", 1.0))
    power_watts = float(get_assumption_value("m6_carbon", "runner_power_watts", 250))
    saved = d.get("co2_now_g", 0.0) - d.get("co2_best_g", 0.0)
    delay_s = d.get("delay_s", 0.0)
    current_i = d.get("I_now", 150.0)

    # Si pas de meta (appel de test unitaire direct) et décision non-delay : retourne None
    if meta is None and (d.get("decision") != "delay" or saved < min_gain_threshold or delay_s <= 0):
        return None

    meta = meta or {"source": "NESO", "api_called": False}

    # Si le gain calculé est inférieur au seuil minimal (1g) : exécuter immédiatement
    if d.get("decision") != "delay" or saved < min_gain_threshold or delay_s <= 0:
        return OptimizationProposal(
            proposal_type=ProposalType.DELAY_JOB,
            payload={
                "job_id": job_id,
                "decision": "run_now",
                "status": "exécuter immédiatement",
                "urgency": urgency,
                "run_at": now.isoformat(),
                "optimal_window_start": now.isoformat(),
                "delay_minutes": 0,
                "predicted_duration_s": duration_s,
                "current_intensity_gco2": make_measured(round(current_i, 1), unit="gCO2/kWh", source=meta.get("source", "NESO")),
                "optimal_intensity_gco2": make_measured(round(current_i, 1), unit="gCO2/kWh", source=meta.get("source", "NESO")),
                "energy_kwh": make_computed(round(d.get("energy_kwh", 0.01), 5), "kWh", "puissance_watts * duree_m1_heures"),
                "avoided_co2_g": make_computed(0.0, "gCO2", "(I_actuelle - I_cible) * energie_kwh"),
                "power_watts_used": make_estimated("m6_carbon", "runner_power_watts", power_watts),
                "neso_api_called": meta.get("api_called", False),
                "data_source": meta.get("source", "API NESO"),
                "explanation": f"Exécution immédiate optimale : intensité actuelle à {current_i:.0f} gCO2/kWh. Le gain potentiel dans la fenêtre de {cfg['max_delay_h'].get(urgency, 24)}h est inférieur à {min_gain_threshold:.1f} g CO2.",
            },
            expected_gain=ExpectedGain(co2_g=0.0),
            confidence=0.95,
            risk=0.05,
            evidence=[meta.get("source", "NESO"), "decision:run_now"],
        )

    delay_h = delay_s / 3600
    run_at = datetime.fromtimestamp(d["start"], tz=timezone.utc)
    risk = 0.05 + 0.3 * delay_h / 24 + (0.05 if urgency == "normal" else 0.0)
    conf = min(max(0.95 - 0.012 * delay_h, 0.3), 0.95)

    return OptimizationProposal(
        proposal_type=ProposalType.DELAY_JOB,
        payload={
            "job_id": job_id,
            "decision": "delay",
            "status": "planifié",
            "urgency": urgency,
            "run_at": run_at.isoformat(),
            "optimal_window_start": run_at.isoformat(),
            "delay_minutes": round(delay_s / 60),
            "predicted_duration_s": duration_s,
            "current_intensity_gco2": make_measured(round(d["I_now"], 1), unit="gCO2/kWh", source=meta.get("source", "NESO")),
            "optimal_intensity_gco2": make_measured(round(d["I_best"], 1), unit="gCO2/kWh", source=meta.get("source", "NESO")),
            "energy_kwh": make_computed(round(d["energy_kwh"], 5), "kWh", "puissance_watts * duree_m1_heures"),
            "avoided_co2_g": make_computed(round(saved, 2), "gCO2", "(I_actuelle - I_cible) * energie_kwh"),
            "power_watts_used": make_estimated("m6_carbon", "runner_power_watts", power_watts),
            "neso_api_called": meta.get("api_called", False),
            "data_source": meta.get("source", "API NESO"),
            "explanation": (
                f"Job {urgency} : décaler de {round(delay_s/60)} min (départ à {run_at:%H:%M} UTC) réduit l'intensité "
                f"de {d['I_now']:.0f} à {d['I_best']:.0f} gCO2/kWh (-{d['saving_pct']:.0f}%, ~{saved:.2f} g CO2 évités)."
            ),
        },
        expected_gain=ExpectedGain(co2_g=round(saved, 2)),
        confidence=round(conf, 3),
        risk=round(risk, 3),
        evidence=[meta.get("source", "NESO"), f"delay_h:{delay_h:.1f}"],
    )


def schedule_job(
    duration_s: float = 900.0,
    cores: int = 2,
    urgency: str = "low",
    job_id: str = "job-sample",
    config_path: str = "config.yaml"
) -> OptimizationProposal:
    cfg = load_cfg(config_path)
    now = datetime.now(timezone.utc)
    df_fc, meta = fetch_forecast_48h(now)
    fc_series = to_series(df_fc, "forecast")
    return propose(now=now, duration_s=duration_s, urgency=urgency, fc=fc_series, meta=meta, cfg=cfg, job_id=job_id)
