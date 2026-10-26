"""A6-S01 — Prévision de violation de SLO (régression OLS statsmodels avec lags + tendance).

INPUT  : série p95 de latence par minute, seuil SLO (300 ms), horizon (15 min)
CODE   : modèle "direct" OLS :  p95(t+15) = β0 + β1·p95(t) + β2·p95(t-5) + β3·t  + ε
         entraîné UNIQUEMENT sur le passé, prévision + intervalle de prédiction 95 % (statsmodels)
         if/else : historique < MIN_WINDOWS → INSUFFICIENT_HISTORY ;
                   borne haute ≥ SLO → SLO_RISK ; sinon OK
OUTPUT : EarlyWarning {prévision, borne haute, horizon, MAE backtest, statut}

Pourquoi OLS ? Baseline interprétable (coefficients lisibles), rapide, avec intervalle d'incertitude.
Prophet / ARIMA / LSTM seulement s'ils battent cette baseline sur un backtest.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import statsmodels.api as sm

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import OUT, AgentMessage, banner, save  # noqa: E402

SLO_MS = 300
HORIZON = 15        # minutes
LAGS = (0, 5)       # p95(t) et p95(t-5)
MIN_WINDOWS = 60    # au moins 1 h d'historique minute par minute


def make_series(kind: str, n: int = 180, seed: int = 1) -> np.ndarray:
    """Séries SYNTHÉTIQUES : 'stable' autour de 180 ms ; 'degrading' = dérive lente (fuite mémoire)."""
    rng = np.random.default_rng(seed)
    base = 180 + 8 * np.sin(np.arange(n) / 15) + rng.normal(0, 6, n)
    if kind == "degrading":
        base += np.where(np.arange(n) > 140, (np.arange(n) - 140) * 2.2, 0)
    return base


def design(y: np.ndarray, h: int = HORIZON):
    """Construit X (features passées) et cible y(t+h) sans fuite du futur."""
    start = max(LAGS)
    t = np.arange(start, len(y) - h)
    X = np.column_stack([y[t - l] for l in LAGS] + [t])
    return sm.add_constant(X, has_constant="add"), y[t + h], t


def forecast(y: np.ndarray, service: str = "prediction-api") -> AgentMessage:
    model_name = f"statsmodels OLS direct h={HORIZON}min, features p95(t), p95(t-5), trend; PI 95%"
    if len(y) < MIN_WINDOWS + HORIZON:                                         # ── if/else n°1
        return AgentMessage(source_agent="A6", idea_id="A6-S01", message_type="EarlyWarning", input_id=service,
                            status="INSUFFICIENT_HISTORY", model=model_name,
                            payload={"n_points": int(len(y)), "required": MIN_WINDOWS + HORIZON})

    # Entraîner sur la fenêtre récente (60 dernières paires connues) pour suivre la tendance
    X, target, t = design(y)
    X, target = X[-MIN_WINDOWS:], target[-MIN_WINDOWS:]
    res = sm.OLS(target, X).fit()

    # backtest honnête : on ré-entraîne sans les 15 derniers points et on les prédit
    bt = sm.OLS(target[:-HORIZON], X[:-HORIZON]).fit()
    mae = float(np.mean(np.abs(bt.predict(X[-HORIZON:]) - target[-HORIZON:])))

    # prévision pour t_now + 15 min
    now = len(y) - 1
    x_now = np.array([[1.0] + [y[now - l] for l in LAGS] + [now]])
    pred = res.get_prediction(x_now).summary_frame(alpha=0.05)
    mean, upper = float(pred["mean"].iloc[0]), float(pred["obs_ci_upper"].iloc[0])

    status = "SLO_RISK" if upper >= SLO_MS else "OK"                            # ── if/else n°2
    if mean >= SLO_MS:
        status = "SLO_BREACH_LIKELY"
    return AgentMessage(
        source_agent="A6", idea_id="A6-S01", message_type="EarlyWarning", input_id=service, status=status,
        model=model_name,
        payload={"slo_p95_ms": SLO_MS, "horizon_min": HORIZON, "current_p95_ms": round(float(y[-1]), 1),
                 "forecast_p95_ms": round(mean, 1), "forecast_upper95_ms": round(upper, 1),
                 "coefficients": {k: round(float(v), 3) for k, v in
                                  zip(["const", "p95(t)", "p95(t-5)", "trend"], res.params)},
                 "r2": round(float(res.rsquared), 3), "backtest_mae_ms": round(mae, 1),
                 "action": "aucune — alerte transmise à l'orchestrateur (A4 décide)",
                 "limits": "intervalle OLS valide si résidus ~ indépendants ; pas une « panne certaine »"})


def plot(series: dict[str, np.ndarray], msgs: dict[str, AgentMessage]) -> Path:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(1, 2, figsize=(11, 3.4), sharey=True)
    for ax, (k, y) in zip(axes, series.items()):
        p = msgs[k].payload
        ax.plot(y, color="#4a5568", lw=1.2, label="p95 observé")
        ax.axhline(SLO_MS, color="#c53030", ls="--", lw=1, label="SLO 300 ms")
        x_f = len(y) - 1 + HORIZON
        ax.errorbar([x_f], [p["forecast_p95_ms"]], yerr=[[0], [p["forecast_upper95_ms"] - p["forecast_p95_ms"]]],
                    fmt="o", color="#2b6cb0", capsize=4, label="prévision +15 min (borne 95 %)")
        ax.set_title(f"{k} → {msgs[k].status}", fontsize=10)
        ax.set_xlabel("minutes")
    axes[0].set_ylabel("latence p95 (ms)")
    axes[0].legend(fontsize=7, loc="upper left")
    fig.tight_layout()
    path = OUT / "A6-S01_forecast.png"
    fig.savefig(path, dpi=130)
    plt.close(fig)
    return path


def main() -> dict:
    banner("A6-S01 · Prévision de violation SLO (OLS + intervalle de prédiction)")
    series = {"stable": make_series("stable"), "degrading": make_series("degrading")}
    out = {}
    for k, y in series.items():
        m = forecast(y)
        save(m, f"A6-S01_{k}")
        p = m.payload
        print(f"\n[{k}] p95 actuel={p['current_p95_ms']} ms → prévu à +15 min = {p['forecast_p95_ms']} ms "
              f"(borne haute 95 % = {p['forecast_upper95_ms']}) | MAE backtest={p['backtest_mae_ms']} ms\n   → {m.status}")
        out[k] = m
    short = forecast(make_series("stable", n=40))
    print(f"\n[historique 40 min] → {short.status}")
    out["short"] = short
    print(f"\nGraphique : {plot(series, out)}")
    return out


if __name__ == "__main__":
    main()
