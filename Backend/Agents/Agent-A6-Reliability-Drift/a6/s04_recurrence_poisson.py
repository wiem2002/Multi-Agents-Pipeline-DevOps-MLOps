"""A6-S04 — Risque de récurrence d'incidents (baseline Poisson + backtest Brier).

INPUT  : historique horodaté d'incidents (service, catégorie), horizon = 7 jours
CODE   : « incident similaire » = même service + même catégorie
         λ = nb d'incidents similaires sur les 30 derniers jours / 30         (taux par jour, sans futur)
         P(au moins 1 récurrence en 7 j) = 1 − exp(−7·λ)                      (loi de Poisson)
         contrôle d'hypothèse : indice de dispersion variance/moyenne des comptes hebdo (≈1 si Poisson)
         backtest : on rejoue chaque semaine passée → Brier score vs. baseline « taux global »
         if/else : historique < 30 j → NO_ESTIMATE ; < 2 incidents → LOW_EVIDENCE ; dispersion > 2 → avertissement
OUTPUT : IncidentRecurrenceRisk {risk_7d, λ, incidents sources, hypothèse, Brier}
"""
from __future__ import annotations

import math
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import AgentMessage, banner, save  # noqa: E402

HORIZON_D = 7
LOOKBACK_D = 30
MIN_INCIDENTS = 2


def make_history(seed: int = 8) -> list[dict]:
    """Historique SYNTHÉTIQUE sur 180 jours.
    prediction-api/DEPENDENCY : rare pendant 120 j puis fréquent (changement de régime : nouveau process de build)
    fraud-api/INFRA : rare et stable ; ranking-api/DATA : modéré et stable."""
    r = np.random.default_rng(seed)
    start, hist, k = date(2026, 4, 18), [], 0
    regimes = {("prediction-api", "DEPENDENCY"): lambda d: 0.02 if d < 120 else 0.12,
               ("fraud-api", "INFRA"): lambda d: 0.012,
               ("ranking-api", "DATA"): lambda d: 0.03}
    for (svc, cat), rate in regimes.items():
        for d in range(180):
            for _ in range(r.poisson(rate(d))):
                k += 1
                hist.append({"id": f"INC-{k:03d}", "date": (start + timedelta(d)).isoformat(),
                             "service": svc, "category": cat})
    return sorted(hist, key=lambda x: x["date"])


def _rate(dates: list[date], ref: date) -> tuple[float, list[int]]:
    recent = [i for i, d in enumerate(dates) if ref - timedelta(LOOKBACK_D) < d <= ref]
    return len(recent) / LOOKBACK_D, recent


def backtest_brier(dates: list[date], first: date, last: date) -> tuple[float | None, float | None]:
    """Rejoue l'estimateur chaque semaine (sans fuite) et compare à l'observé."""
    preds, base, obs, ref = [], [], [], first + timedelta(LOOKBACK_D)
    while ref + timedelta(HORIZON_D) <= last:
        lam, _ = _rate(dates, ref)
        preds.append(1 - math.exp(-HORIZON_D * lam))
        # baseline : taux moyen sur TOUT le passé connu à cette date (fenêtre expansive, sans futur)
        lam_all = sum(d <= ref for d in dates) / max(1, (ref - first).days)
        base.append(1 - math.exp(-HORIZON_D * lam_all))
        obs.append(int(any(ref < d <= ref + timedelta(HORIZON_D) for d in dates)))
        ref += timedelta(HORIZON_D)
    if not preds:
        return None, None
    p, o, clim = np.array(preds), np.array(obs), np.array(base)
    return float(np.mean((p - o) ** 2)), float(np.mean((clim - o) ** 2))


def recurrence_risk(history: list[dict], service: str, category: str, today: date) -> AgentMessage:
    model = f"Poisson stationnaire λ = n/{LOOKBACK_D} j ; P = 1 − exp(−{HORIZON_D}λ) ; backtest Brier hebdo"
    key = f"{service}/{category}"
    all_dates = [date.fromisoformat(h["date"]) for h in history]
    if not all_dates or (today - min(all_dates)).days < LOOKBACK_D:              # ── if/else n°1
        return AgentMessage(source_agent="A6", idea_id="A6-S04", message_type="IncidentRecurrenceRisk",
                            input_id=key, status="NO_ESTIMATE", model=model,
                            payload={"reason": f"moins de {LOOKBACK_D} jours d'historique"})
    sim = [h for h in history if h["service"] == service and h["category"] == category]
    dates = [date.fromisoformat(h["date"]) for h in sim]
    lam, recent_idx = _rate(dates, today)
    risk = 1 - math.exp(-HORIZON_D * lam)

    weekly = np.bincount([(d - min(all_dates)).days // 7 for d in dates],
                         minlength=(today - min(all_dates)).days // 7 + 1) if dates else np.zeros(1)
    dispersion = float(weekly.var() / weekly.mean()) if weekly.mean() > 0 else None
    brier, brier_base = backtest_brier(dates, min(all_dates), today)

    if len(recent_idx) < MIN_INCIDENTS:                                         # ── if/else n°2
        status = "LOW_EVIDENCE"
    elif risk >= 0.5:
        status = "HIGH_RECURRENCE_RISK"
    else:
        status = "MODERATE_RECURRENCE_RISK" if risk >= 0.2 else "LOW_RECURRENCE_RISK"
    warnings = []
    if dispersion and dispersion > 2:                                           # ── if/else n°3
        warnings.append(f"surdispersion {dispersion:.1f} : incidents groupés en épisodes, Poisson discutable")
    return AgentMessage(
        source_agent="A6", idea_id="A6-S04", message_type="IncidentRecurrenceRisk", input_id=key,
        status=status, model=model,
        payload={"horizon_days": HORIZON_D, "similar_last_30d": len(recent_idx),
                 "source_incidents": [sim[i]["id"] for i in recent_idx],
                 "lambda_per_day": round(lam, 4), "risk_7d": round(risk, 3),
                 "dispersion_index": round(dispersion, 2) if dispersion else None,
                 "backtest_brier": round(brier, 3) if brier is not None else None,
                 "backtest_brier_baseline": round(brier_base, 3) if brier_base is not None else None,
                 "assumption": "POISSON_STATIONARY", "warnings": warnings,
                 "suggestion": "revue de stabilité" if status == "HIGH_RECURRENCE_RISK" else None})


def main() -> dict:
    banner("A6-S04 · Risque de récurrence (Poisson)")
    hist, today = make_history(), date(2026, 10, 15)
    print(f"Historique synthétique : {len(hist)} incidents sur 180 jours")
    out = {}
    for svc, cat in [("prediction-api", "DEPENDENCY"), ("fraud-api", "INFRA"), ("ranking-api", "DATA")]:
        m = recurrence_risk(hist, svc, cat, today)
        save(m, f"A6-S04_{svc}_{cat}")
        p = m.payload
        print(f"\n[{svc}/{cat}] {p['similar_last_30d']} incidents similaires en 30 j → λ={p['lambda_per_day']}/j "
              f"→ P(récurrence 7 j) = {p['risk_7d']:.0%}\n   Brier backtest = {p['backtest_brier']} "
              f"(baseline {p['backtest_brier_baseline']}) | dispersion = {p['dispersion_index']}\n   → {m.status} {p['warnings']}")
        out[f"{svc}/{cat}"] = m
    young = recurrence_risk(hist[:3], "prediction-api", "DEPENDENCY", date(2026, 4, 30))
    print(f"\n[historique de 12 jours] → {young.status}")
    print("\nVérification à la main : 3 incidents en 30 j → λ = 0,1/j → 1 − e^(−0,7) = "
          f"{1 - math.exp(-0.7):.3f}")
    out["young"] = young
    return out


if __name__ == "__main__":
    main()
