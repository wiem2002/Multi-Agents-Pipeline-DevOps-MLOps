"""
evaluate.py : évaluation reproductible de l'agent A7 (M1, M3, M6)

Chaque chiffre publié doit venir de results.json produit par ce script.

Usage :
  python evaluate.py selftest                          # vérifie le script sur données synthétiques
  python evaluate.py m1 --csv runs.csv --out results.json
  python evaluate.py m3 --json mutants.json --out results.json
  python evaluate.py m6 --json m6_output.json

Formats d'entrée
  M1 CSV  : colonnes  timestamp, duration_s, q10, q50, q90  (prédictions déjà calculées sur le jeu de TEST)
  M3 JSON : [{"mutant_id": "m1", "failing_tests": ["tests/test_a.py::t1"], "selected_tests": ["tests/test_a.py::t1"]}, ...]
            failing_tests = tests qui échouent quand on lance TOUTE la suite sur le mutant
            selected_tests = tests choisis par M3 pour le même commit/mutant
            (les mutants peuvent venir de mutmut, cosmic-ray ou d'injections manuelles)
  M6 JSON : {"window": "Immédiat", "delay_min": 1146, "initial_gco2_kwh": 180, "target_gco2_kwh": 65,
             "co2_saved_g": 0, "duration_s": 228, "power_kw": 0.05}

Dépendances : numpy, pandas
"""
from __future__ import annotations

import argparse
import json
import math
import sys

import numpy as np
import pandas as pd

RNG_SEED = 42


# =========================================================================== #
# M1 : régression quantile (pinball, couverture, bootstrap)
# =========================================================================== #
def pinball_loss(y: np.ndarray, pred: np.ndarray, tau: float) -> float:
    diff = y - pred
    return float(np.mean(np.maximum(tau * diff, (tau - 1) * diff)))


def temporal_split(df: pd.DataFrame, train=0.7, val=0.15):
    """Split temporel strict : le passé entraîne, le futur teste. Jamais de mélange aléatoire."""
    df = df.sort_values("timestamp").reset_index(drop=True)
    n = len(df)
    i, j = int(n * train), int(n * (train + val))
    return df.iloc[:i], df.iloc[i:j], df.iloc[j:]


def block_bootstrap_ci(values: np.ndarray, stat=np.mean, n_boot=2000, block=50, alpha=0.05):
    """IC bootstrap par blocs (respecte l'autocorrélation temporelle des runs CI)."""
    rng = np.random.default_rng(RNG_SEED)
    n = len(values)
    block = min(block, n)
    n_blocks = math.ceil(n / block)
    stats = []
    for _ in range(n_boot):
        starts = rng.integers(0, n - block + 1, size=n_blocks)
        sample = np.concatenate([values[s:s + block] for s in starts])[:n]
        stats.append(stat(sample))
    lo, hi = np.percentile(stats, [100 * alpha / 2, 100 * (1 - alpha / 2)])
    return float(stat(values)), float(lo), float(hi)


def evaluate_m1(df: pd.DataFrame, train_df: pd.DataFrame | None = None) -> dict:
    df = df.sort_values("timestamp").reset_index(drop=True)
    y = df["duration_s"].to_numpy(float)
    q10, q50, q90 = (df[c].to_numpy(float) for c in ("q10", "q50", "q90"))

    abs_err = np.abs(y - q50)
    covered = ((y >= q10) & (y <= q90)).astype(float)
    width = q90 - q10
    ape = abs_err / np.maximum(y, 1e-9)

    res = {
        "n_test": int(len(df)),
        "mae_q50_s": block_bootstrap_ci(abs_err),
        "median_ae_s": float(np.median(abs_err)),
        "median_ape": float(np.median(ape)),
        "coverage_q10_q90": block_bootstrap_ci(covered),
        "target_coverage": 0.80,
        "mean_interval_width_s": block_bootstrap_ci(width),
        "pinball": {
            "q10": pinball_loss(y, q10, 0.1),
            "q50": pinball_loss(y, q50, 0.5),
            "q90": pinball_loss(y, q90, 0.9),
        },
    }
    # baseline : médiane historique (calculée sur le TRAIN si fourni, sinon sur le test = optimiste)
    ref = train_df["duration_s"].to_numpy(float) if train_df is not None else y
    base = float(np.median(ref))
    base_pinball_q50 = pinball_loss(y, np.full_like(y, base), 0.5)
    res["baseline_median_s"] = base
    res["baseline_pinball_q50"] = base_pinball_q50
    res["gain_vs_baseline"] = 1 - res["pinball"]["q50"] / base_pinball_q50
    res["baseline_from_train"] = train_df is not None
    return res


# =========================================================================== #
# M3 : recall de détection des échecs sur mutants
# =========================================================================== #
def wilson_ci(k: int, n: int, z: float = 1.96):
    """Intervalle de Wilson pour une proportion (adapté aux petits effectifs et aux valeurs proches de 100 %)."""
    if n == 0:
        return (float("nan"),) * 3
    p = k / n
    denom = 1 + z ** 2 / n
    centre = (p + z ** 2 / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z ** 2 / (4 * n ** 2)) / denom
    return p, max(0.0, centre - half), min(1.0, centre + half)


def evaluate_m3(mutants: list[dict]) -> dict:
    # on ne garde que les mutants "tués" par la suite complète : sinon le recall n'a pas de sens
    killed = [m for m in mutants if m["failing_tests"]]
    detected = [m for m in killed if set(m["failing_tests"]) & set(m["selected_tests"])]
    missed = [m["mutant_id"] for m in killed if m not in detected]

    # recall au niveau test : parmi tous les tests qui échouent, combien sont sélectionnés
    tot_fail = sum(len(m["failing_tests"]) for m in killed)
    sel_fail = sum(len(set(m["failing_tests"]) & set(m["selected_tests"])) for m in killed)

    # réduction du volume : part de tests sélectionnés par rapport à la suite (si fournie)
    ratios = [len(m["selected_tests"]) / m["suite_size"] for m in mutants if m.get("suite_size")]

    r_mut = wilson_ci(len(detected), len(killed))
    r_test = wilson_ci(sel_fail, tot_fail)
    return {
        "mutants_total": len(mutants),
        "mutants_killed_by_full_suite": len(killed),
        "mutants_detected_by_tia": len(detected),
        "recall_mutant": {"value": r_mut[0], "ci95": [r_mut[1], r_mut[2]],
                          "counts": f"{len(detected)}/{len(killed)}"},
        "recall_test_level": {"value": r_test[0], "ci95": [r_test[1], r_test[2]],
                              "counts": f"{sel_fail}/{tot_fail}"},
        "false_negative_rate": 1 - r_mut[0] if killed else None,
        "missed_mutants": missed,
        "mean_selection_ratio": float(np.mean(ratios)) if ratios else None,
        "note": "Un recall élevé avec une sélection trop large est trivial : à lire avec mean_selection_ratio.",
    }


# =========================================================================== #
# M6 : contrôle de cohérence (fenêtre, délai, CO2)
# =========================================================================== #
MIN_GAIN_G = 1.0          # en dessous de 1 g de CO2, retarder un job n'a aucun intérêt
MAX_DELAY_MIN = 24 * 60   # un job CI ne doit pas attendre plus de 24 h


def check_m6(out: dict) -> dict:
    """Retourne les problèmes détectés ET une version corrigée de la sortie de M6."""
    issues, fixed = [], dict(out)
    init, tgt = out.get("initial_gco2_kwh"), out.get("target_gco2_kwh")
    delay = out.get("delay_min", 0)
    window = str(out.get("window", "")).lower()
    energy_kwh = out.get("duration_s", 0) / 3600 * out.get("power_kw", 0)
    expected_g = max(0.0, (init - tgt) * energy_kwh) if init is not None and tgt is not None else None
    fixed["expected_co2_saved_g"] = None if expected_g is None else round(expected_g, 3)

    if window in ("immédiat", "immediat", "immediate", "now") and delay > 0:
        issues.append(f"Fenêtre 'Immédiat' mais délai {delay} min : contradiction.")
    if expected_g is not None and abs(expected_g - out.get("co2_saved_g", 0)) > max(0.05 * expected_g, 0.01):
        issues.append(f"CO2 affiché {out.get('co2_saved_g')} g différent du calcul {expected_g:.3f} g.")
    if init is not None and tgt is not None and tgt >= init and delay > 0:
        issues.append("Intensité cible >= intensité initiale : aucun intérêt à retarder.")
    if expected_g is not None and expected_g < MIN_GAIN_G and delay > 0:
        issues.append(f"Gain attendu {expected_g:.3f} g < seuil {MIN_GAIN_G} g : retard injustifié.")
    if delay > MAX_DELAY_MIN:
        issues.append(f"Délai {delay} min > plafond {MAX_DELAY_MIN} min.")

    # correction : on n'attend que si le gain est réel
    if any("injustifié" in i or "aucun intérêt" in i or "contradiction" in i or "plafond" in i for i in issues):
        fixed.update(delay_min=0, window="Immédiat", status="no_benefit",
                     reason="Gain CO2 négligeable : exécution immédiate")
    fixed["issues"] = issues
    fixed["consistent"] = not issues
    return fixed


# =========================================================================== #
# Auto-test et CLI
# =========================================================================== #
def selftest() -> None:
    rng = np.random.default_rng(RNG_SEED)
    # M1 : durées log-normales, quantiles théoriques => couverture attendue ~ 80 %
    n = 4000
    y = rng.lognormal(5.5, 0.9, n)
    q = lambda z: np.exp(5.5 + 0.9 * z)
    df = pd.DataFrame({"timestamp": np.arange(n), "duration_s": y,
                       "q10": q(-1.2816), "q50": q(0.0), "q90": q(1.2816)})
    r1 = evaluate_m1(df, train_df=df.iloc[:1000])
    assert 0.77 < r1["coverage_q10_q90"][0] < 0.83, r1["coverage_q10_q90"]
    assert r1["gain_vs_baseline"] >= -0.01  # le quantile théorique ne doit pas être pire que la médiane

    # M3 : 2 mutants détectés sur 3
    muts = [
        {"mutant_id": "a", "failing_tests": ["t1"], "selected_tests": ["t1", "t2"], "suite_size": 10},
        {"mutant_id": "b", "failing_tests": ["t3"], "selected_tests": ["t1"], "suite_size": 10},
        {"mutant_id": "c", "failing_tests": ["t4", "t5"], "selected_tests": ["t5"], "suite_size": 10},
        {"mutant_id": "d", "failing_tests": [], "selected_tests": ["t1"], "suite_size": 10},  # survivant, ignoré
    ]
    r3 = evaluate_m3(muts)
    assert r3["recall_mutant"]["counts"] == "2/3" and r3["missed_mutants"] == ["b"], r3

    # M6 : le cas réellement affiché dans l'interface
    r6 = check_m6({"window": "Immédiat", "delay_min": 1146, "initial_gco2_kwh": 180,
                   "target_gco2_kwh": 65, "co2_saved_g": 0, "duration_s": 228, "power_kw": 0.05})
    assert not r6["consistent"] and r6["delay_min"] == 0 and r6["status"] == "no_benefit", r6
    print("selftest OK : M1, M3 et M6 vérifiés")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("task", choices=["selftest", "m1", "m3", "m6"])
    ap.add_argument("--csv")
    ap.add_argument("--json")
    ap.add_argument("--out", default="results.json")
    a = ap.parse_args()

    if a.task == "selftest":
        return selftest()
    if a.task == "m1":
        df = pd.read_csv(a.csv)
        train, _, test = temporal_split(df.rename(columns=str))
        res = {"m1": evaluate_m1(test, train_df=train)}
    elif a.task == "m3":
        res = {"m3": evaluate_m3(json.load(open(a.json, encoding="utf-8")))}
    else:
        res = {"m6": check_m6(json.load(open(a.json, encoding="utf-8")))}

    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(res, f, indent=2, ensure_ascii=False)
    print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    sys.exit(main())
