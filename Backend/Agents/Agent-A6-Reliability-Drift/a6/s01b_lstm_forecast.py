"""A6-S01 (niveau DL) — Prévision de la latence p95 par LSTM, comparée à la baseline OLS.

INPUT  : 24 h de p95 minute par minute (1 440 points) avec 4 épisodes passés de fuite mémoire
         (la latence monte puis chute au redémarrage), + l'épisode en cours ; SLO 300 ms, horizon 15 min
CODE   : LSTM (PyTorch) « direct » : les 30 dernières minutes → p95 dans 15 min
           normalisation (moyenne/écart-type du train) → LSTM(1→32, 1 couche) → Linear(32→1), perte MSE, Adam
         Repli sans PyTorch : MLPRegressor scikit-learn (réseau dense 64-32) sur la même fenêtre.
         Backtest honnête : modèles entraînés AVANT l'épisode n°4, testés sur cet épisode (jamais vu)
           → MAE LSTM vs MAE OLS (s01_slo_forecast) sur les MÊMES origines de prévision
         if/else : le modèle retenu est celui qui a le plus petit MAE ; prévision ≥ SLO → SLO_BREACH_LIKELY
OUTPUT : EarlyWarning + tableau de comparaison des modèles

Pourquoi un LSTM ? Il peut apprendre la FORME d'un épisode déjà vu (montée progressive) à partir de
l'historique, là où l'OLS ne voit que la dernière heure. Mais il ne gagne que si le backtest le prouve.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import statsmodels.api as sm

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import OUT, AgentMessage, banner, save  # noqa: E402
from a6.s01_slo_forecast import HORIZON, LAGS, MIN_WINDOWS, SLO_MS  # noqa: E402

LOOKBACK = 30
DL_NAME_TORCH, DL_NAME_MLP = "LSTM (DL)", "MLP (DL, repli)"
SEED = 0
EPISODES = [(200, 80), (560, 70), (900, 90), (1250, 75)]   # (début, durée) des fuites mémoire passées
CURRENT = 1400                                             # épisode en cours (non terminé)
N = 1440

try:
    import torch
    from torch import nn
    HAS_TORCH = True
except ImportError:
    HAS_TORCH = False
DL_NAME = DL_NAME_TORCH if HAS_TORCH else DL_NAME_MLP


def make_day(seed: int = 4) -> np.ndarray:
    r = np.random.default_rng(seed)
    t = np.arange(N)
    y = 180 + 15 * np.sin(2 * np.pi * t / N) + r.normal(0, 5, N)
    for start, dur in EPISODES + [(CURRENT, N - CURRENT)]:
        seg = np.arange(start, min(start + dur, N))
        y[seg] += (seg - start) * 2.2                     # montée de ~2,2 ms/min puis redémarrage
    return y


def make_xy(y: np.ndarray, end: int):
    """Fenêtres (30 dernières valeurs) → valeur à +15 min, cibles < end (pas de fuite)."""
    idx = np.arange(LOOKBACK - 1, end - HORIZON)
    X = np.stack([y[i - LOOKBACK + 1:i + 1] for i in idx])
    return X, y[idx + HORIZON]


class DLForecaster:
    def __init__(self) -> None:
        self.backend = "PyTorch LSTM(32)" if HAS_TORCH else "sklearn MLPRegressor(64,32) (repli sans PyTorch)"

    def fit(self, y: np.ndarray, end: int, epochs: int = 80):
        X, t = make_xy(y, end)
        self.mu, self.sd = float(y[:end].mean()), float(y[:end].std())
        Xn, tn = (X - self.mu) / self.sd, (t - self.mu) / self.sd
        if HAS_TORCH:
            torch.manual_seed(SEED)
            self.lstm = nn.LSTM(1, 32, batch_first=True)
            self.head = nn.Linear(32, 1)
            params = list(self.lstm.parameters()) + list(self.head.parameters())
            opt = torch.optim.Adam(params, lr=5e-3)
            Xt = torch.tensor(Xn, dtype=torch.float32).unsqueeze(-1)
            tt = torch.tensor(tn, dtype=torch.float32).unsqueeze(-1)
            g = torch.Generator().manual_seed(SEED)
            for _ in range(epochs):
                for b in torch.randperm(len(Xt), generator=g).split(64):
                    opt.zero_grad()
                    out, _ = self.lstm(Xt[b])
                    loss = nn.functional.mse_loss(self.head(out[:, -1]), tt[b])
                    loss.backward()
                    opt.step()
        else:
            from sklearn.neural_network import MLPRegressor
            self.mlp = MLPRegressor(hidden_layer_sizes=(64, 32), max_iter=2000, early_stopping=True,
                                    random_state=SEED).fit(Xn, tn)
        return self

    def predict_at(self, y: np.ndarray, origins: np.ndarray) -> np.ndarray:
        X = (np.stack([y[i - LOOKBACK + 1:i + 1] for i in origins]) - self.mu) / self.sd
        if HAS_TORCH:
            with torch.no_grad():
                out, _ = self.lstm(torch.tensor(X, dtype=torch.float32).unsqueeze(-1))
                p = self.head(out[:, -1]).squeeze(-1).numpy()
        else:
            p = self.mlp.predict(X)
        return p * self.sd + self.mu


def ols_at(y: np.ndarray, origin: int) -> tuple[float, float]:
    """Même OLS que s01_slo_forecast (60 dernières paires connues à l'origine)."""
    t = np.arange(max(LAGS), origin - HORIZON + 1)
    X = sm.add_constant(np.column_stack([y[t - l] for l in LAGS] + [t]), has_constant="add")
    X, target = X[-MIN_WINDOWS:], y[t + HORIZON][-MIN_WINDOWS:]
    res = sm.OLS(target, X).fit()
    x_now = np.array([[1.0] + [y[origin - l] for l in LAGS] + [origin]])
    f = res.get_prediction(x_now).summary_frame(alpha=0.05)
    return float(f["mean"].iloc[0]), float(f["obs_ci_upper"].iloc[0])


def run(service: str = "prediction-api", y: np.ndarray | None = None) -> tuple[AgentMessage, np.ndarray, "DLForecaster"]:
    y = make_day() if y is None else y
    ep_start, ep_dur = EPISODES[-1]
    # ── backtest : entraîné avant l'épisode 4, testé sur l'épisode 4 (montée + redémarrage) ──
    origins = np.arange(ep_start - 20, ep_start + ep_dur + 10)
    dl = DLForecaster().fit(y, end=ep_start - 20)
    truth = y[origins + HORIZON]
    mae_dl = float(np.mean(np.abs(dl.predict_at(y, origins) - truth)))
    mae_ols = float(np.mean(np.abs(np.array([ols_at(y, o)[0] for o in origins]) - truth)))
    mae_naive = float(np.mean(np.abs(y[origins] - truth)))          # « demain = aujourd'hui »
    board = {DL_NAME: round(mae_dl, 1), "OLS lags+tendance": round(mae_ols, 1), "naïf (valeur actuelle)": round(mae_naive, 1)}
    best = min(board, key=board.get)

    # ── prévision réelle à t = maintenant (modèle DL ré-entraîné sur tout l'historique connu) ──
    now = N - 1
    dl_full = DLForecaster().fit(y, end=N)
    f_dl = float(dl_full.predict_at(y, np.array([now]))[0])
    f_ols, up_ols = ols_at(y, now)
    chosen = f_dl if best == DL_NAME else f_ols
    status = "SLO_BREACH_LIKELY" if chosen >= SLO_MS else ("SLO_RISK" if up_ols >= SLO_MS else "OK")
    return AgentMessage(
        source_agent="A6", idea_id="A6-S01", message_type="EarlyWarning", input_id=service, status=status,
        model=f"{dl.backend} lookback={LOOKBACK} horizon={HORIZON} vs OLS — sélection par MAE de backtest",
        payload={"current_p95_ms": round(float(y[now]), 1), "slo_p95_ms": SLO_MS, "horizon_min": HORIZON,
                 "backtest": {"episode_test": f"minutes {ep_start}–{ep_start + ep_dur} (jamais vu à l'entraînement)",
                              "n_origins": int(len(origins)), "mae_ms": board, "best_model": best},
                 "forecast_dl_ms": round(f_dl, 1), "forecast_ols_ms": round(f_ols, 1),
                 "forecast_ols_upper95_ms": round(up_ols, 1), "decision_model": best,
                 "action": "aucune — alerte vers l'orchestrateur"}), y, dl_full


def plot(y, msg) -> Path:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    p = msg.payload
    fig, ax = plt.subplots(figsize=(11, 3.2))
    ax.plot(y, color="#4a5568", lw=0.9, label="p95 observé (24 h)")
    ax.axhline(SLO_MS, color="#c53030", ls="--", lw=1, label="SLO 300 ms")
    for i, (s, d) in enumerate(EPISODES[:-1]):
        ax.axvspan(s, s + d, color="#dd6b20", alpha=0.12, label="épisodes d'entraînement" if i == 0 else None)
    ax.axvspan(*map(int, p["backtest"]["episode_test"].split()[1].split("–")), color="#2b6cb0", alpha=0.12,
               label="épisode de test (backtest)")
    ax.scatter([N - 1 + HORIZON], [p["forecast_dl_ms"]], color="#2b6cb0", zorder=5, label="prévision DL +15 min")
    ax.scatter([N - 1 + HORIZON], [p["forecast_ols_ms"]], color="#718096", marker="s", zorder=5, label="prévision OLS +15 min")
    ax.set_xlabel("minutes")
    ax.set_ylabel("latence p95 (ms)")
    mae = " · ".join(f"{k} {v} ms" for k, v in sorted(p["backtest"]["mae_ms"].items(), key=lambda kv: kv[1]))
    ax.set_title(f"Erreur moyenne (MAE) sur l'épisode de test : {mae}", fontsize=9)
    ax.legend(fontsize=7, loc="upper left", ncol=3)
    fig.tight_layout()
    path = OUT / "A6-S01_lstm.png"
    fig.savefig(path, dpi=130)
    plt.close(fig)
    return path


def main() -> dict:
    banner("A6-S01 (DL) · LSTM vs OLS pour prévoir la violation du SLO")
    m, y, _ = run()
    save(m, "A6-S01-DL_prediction-api")
    p = m.payload
    print(f"Modèle DL : {m.model}")
    print(f"Backtest sur {p['backtest']['episode_test']} ({p['backtest']['n_origins']} prévisions) — MAE :")
    for k, v in sorted(p["backtest"]["mae_ms"].items(), key=lambda kv: kv[1]):
        print(f"   {k:<24}{v} ms{'   ← retenu' if k == p['decision_model'] else ''}")
    print(f"\nMaintenant : p95 = {p['current_p95_ms']} ms → dans 15 min : DL {p['forecast_dl_ms']} ms · "
          f"OLS {p['forecast_ols_ms']} ms (borne {p['forecast_ols_upper95_ms']})\n   → {m.status}")
    print(f"Graphique : {plot(y, m)}")
    return {"dl": m}


if __name__ == "__main__":
    main()
