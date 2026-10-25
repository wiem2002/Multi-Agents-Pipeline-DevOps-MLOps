"""A6-S02 — Alerte précoce sur drift (PSI + Wasserstein + détecteur ML par classifieur).

INPUT  : features de référence (jeu d'entraînement) et features de production (fenêtre récente)
CODE   : par feature —
           PSI  = Σ (p_prod − p_ref) · ln(p_prod / p_ref)   sur 10 bins fixés par quantiles de la RÉFÉRENCE
           W1   = scipy.stats.wasserstein_distance(ref, prod) / écart-type(ref)   (normalisé, sans unité)
         if/else : n < MIN_SAMPLES → INSUFFICIENT_SAMPLES ; PSI > 0.2 ou W1n > 0.25 → DRIFT_SUSPECTED ; sinon STABLE
         + test de fausses alertes : 200 tirages sous stabilité → taux de faux positifs mesuré
         + NIVEAU ML — « classifier two-sample test » (drift multivarié) :
           un RandomForest apprend à distinguer référence (0) et production (1).
           AUC ≈ 0,5 → indiscernables (pas de drift) ; AUC > 0,60 → DRIFT_SUSPECTED
           l'importance par permutation dit QUELLES variables trahissent le drift (lien avec S06)
           avantage : voit aussi les changements de CORRÉLATION entre variables, invisibles au PSI
OUTPUT : DriftReport {par feature : PSI, W1, statut ; features classées par contribution}

PSI = déplacement de proportions (lecture métier classique : <0.1 stable, 0.1–0.25 modéré, >0.25 fort).
W1  = « combien de masse déplacer et de combien », dans l'unité de la variable.
Data drift ≠ baisse de précision : il faut les labels (ou un proxy) pour conclure à une dégradation.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from scipy.stats import wasserstein_distance

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import OUT, AgentMessage, banner, save  # noqa: E402

N_BINS = 10
PSI_TAU = 0.20
W1_TAU = 0.25        # en écarts-types de la référence
MIN_SAMPLES = 200
EPS = 1e-4


def psi(ref: np.ndarray, prod: np.ndarray, n_bins: int = N_BINS) -> float:
    edges = np.unique(np.quantile(ref, np.linspace(0, 1, n_bins + 1)))
    edges[0], edges[-1] = -np.inf, np.inf                  # bins fixés sur la référence
    p_ref = np.histogram(ref, edges)[0] / len(ref)
    p_prod = np.histogram(prod, edges)[0] / len(prod)
    p_ref, p_prod = np.clip(p_ref, EPS, None), np.clip(p_prod, EPS, None)
    return float(np.sum((p_prod - p_ref) * np.log(p_prod / p_ref)))


def w1_norm(ref: np.ndarray, prod: np.ndarray) -> float:
    return float(wasserstein_distance(ref, prod) / (np.std(ref) + 1e-9))


def drift_report(ref: dict[str, np.ndarray], prod: dict[str, np.ndarray], window: str) -> AgentMessage:
    model = f"PSI ({N_BINS} bins quantiles réf.) + Wasserstein-1 normalisé (scipy) · PSI_TAU={PSI_TAU}, W1_TAU={W1_TAU}"
    n = min(min(len(v) for v in ref.values()), min(len(v) for v in prod.values()))
    if n < MIN_SAMPLES:                                                         # ── if/else n°1
        return AgentMessage(source_agent="A6", idea_id="A6-S02", message_type="DriftReport", input_id=window,
                            status="INSUFFICIENT_SAMPLES", model=model,
                            payload={"n_min": int(n), "required": MIN_SAMPLES})
    feats = []
    for f in ref:
        if f not in prod:
            feats.append({"feature": f, "status": "MISSING_IN_PROD"})
            continue
        p, w = psi(ref[f], prod[f]), w1_norm(ref[f], prod[f])
        st = "DRIFT_SUSPECTED" if (p > PSI_TAU or w > W1_TAU) else "STABLE"     # ── if/else n°2
        feats.append({"feature": f, "psi": round(p, 3), "w1_norm": round(w, 3), "status": st,
                      "ref_mean": round(float(ref[f].mean()), 2), "prod_mean": round(float(prod[f].mean()), 2)})
    feats.sort(key=lambda d: d.get("psi", 99), reverse=True)                    # classement des contributeurs
    drifted = [d["feature"] for d in feats if d["status"] != "STABLE"]
    return AgentMessage(
        source_agent="A6", idea_id="A6-S02", message_type="DriftReport", input_id=window,
        status="DRIFT_SUSPECTED" if drifted else "STABLE", model=model,
        payload={"n_ref": int(min(len(v) for v in ref.values())), "n_prod": int(min(len(v) for v in prod.values())),
                 "drifted_features": drifted, "features": feats,
                 "action": "aucun réentraînement automatique — signal envoyé à l'orchestrateur",
                 "limits": "data drift ≠ concept drift ; confirmer la performance avec des labels retardés avant tout réentraînement"})


AUC_TAU = 0.60


def classifier_drift(ref: dict[str, np.ndarray], prod: dict[str, np.ndarray], window: str,
                     seed: int = 0) -> AgentMessage:
    """ML : drift multivarié par classifieur (RandomForest, AUC en validation croisée 5 plis)."""
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.inspection import permutation_importance
    from sklearn.model_selection import StratifiedKFold, cross_val_predict, train_test_split
    from sklearn.metrics import roc_auc_score
    feats = list(ref)
    n = min(len(next(iter(ref.values()))), len(next(iter(prod.values()))))
    model = f"RandomForestClassifier(200) ref-vs-prod, AUC CV-5, permutation importance · AUC_TAU={AUC_TAU}"
    if n < MIN_SAMPLES:
        return AgentMessage(source_agent="A6", idea_id="A6-S02", message_type="DriftReport", input_id=window,
                            status="INSUFFICIENT_SAMPLES", model=model, payload={"n_min": int(n)})
    rng = np.random.default_rng(seed)                     # échantillons équilibrés
    r_idx = rng.choice(len(ref[feats[0]]), n, replace=False)
    p_idx = rng.choice(len(prod[feats[0]]), n, replace=False)
    X = np.vstack([np.column_stack([ref[f][r_idx] for f in feats]),
                   np.column_stack([prod[f][p_idx] for f in feats])])
    y = np.r_[np.zeros(n), np.ones(n)]
    clf = RandomForestClassifier(n_estimators=200, min_samples_leaf=20, random_state=seed, n_jobs=-1)
    proba = cross_val_predict(clf, X, y, cv=StratifiedKFold(5, shuffle=True, random_state=seed),
                              method="predict_proba")[:, 1]
    auc = float(roc_auc_score(y, proba))
    Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=0.3, stratify=y, random_state=seed)
    clf.fit(Xtr, ytr)
    imp = permutation_importance(clf, Xte, yte, scoring="roc_auc", n_repeats=5, random_state=seed)
    ranking = sorted(({"feature": f, "auc_drop": round(float(m), 3)} for f, m in zip(feats, imp.importances_mean)),
                     key=lambda d: -d["auc_drop"])
    status = "DRIFT_SUSPECTED" if auc > AUC_TAU else "STABLE"
    return AgentMessage(source_agent="A6", idea_id="A6-S02", message_type="DriftReport", input_id=window,
                        status=status, model=model,
                        payload={"auc_ref_vs_prod": round(auc, 3), "n_per_class": int(n),
                                 "feature_importance": ranking,
                                 "reading": "AUC 0.5 = indiscernable ; 1.0 = totalement différent"})


def make_corr_drift(seed: int = 11, n_ref=5000, n_prod=2000):
    """Drift INVISIBLE au PSI : chaque variable garde sa distribution, mais la corrélation change
    (fraude : les gros paniers viennent désormais de comptes très récents)."""
    r = np.random.default_rng(seed)
    def draw(n, rho):
        z = r.multivariate_normal([0, 0], [[1, rho], [rho, 1]], n)
        return {"basket_amount": np.exp(3.6 + 0.5 * z[:, 0]), "account_age_days": 400 + 150 * z[:, 1],
                "sessions_7d": r.poisson(4, n).astype(float)}
    return draw(n_ref, 0.6), draw(n_prod, -0.6)


def make_data(seed: int, n_ref=5000, n_prod=2000, drift=False):
    """Données SYNTHÉTIQUES d'un modèle de churn. Drift = nouveau canal d'acquisition (clients plus jeunes, paniers plus gros)."""
    r = np.random.default_rng(seed)
    ref = {"age": r.normal(42, 11, n_ref), "basket_amount": r.lognormal(3.6, 0.5, n_ref),
           "sessions_7d": r.poisson(4, n_ref).astype(float)}
    prod = {"age": r.normal(34 if drift else 42, 11, n_prod),
            "basket_amount": r.lognormal(3.9 if drift else 3.6, 0.5, n_prod),
            "sessions_7d": r.poisson(4, n_prod).astype(float)}
    return ref, prod


def false_alarm_rate(trials: int = 200) -> float:
    """Calibration des seuils : sous stabilité, combien de fois alerte-t-on à tort ?"""
    alarms = sum(drift_report(*make_data(1000 + i), window="stable").status != "STABLE" for i in range(trials))
    return alarms / trials


def plot(ref, prod, msg) -> Path:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(1, 3, figsize=(11, 3))
    for ax, d in zip(axes, sorted(msg.payload["features"], key=lambda x: x["feature"])):
        f = d["feature"]
        bins = np.histogram_bin_edges(np.concatenate([ref[f], prod[f]]), 30)
        ax.hist(ref[f], bins, density=True, alpha=.55, color="#718096", label="référence")
        ax.hist(prod[f], bins, density=True, alpha=.55, color="#dd6b20", label="production")
        ax.set_title(f"{f}\nPSI={d['psi']} · W1n={d['w1_norm']} → {d['status']}", fontsize=9)
    axes[0].legend(fontsize=7)
    fig.tight_layout()
    path = OUT / "A6-S02_drift.png"
    fig.savefig(path, dpi=130)
    plt.close(fig)
    return path


def main() -> dict:
    banner("A6-S02 · Drift : PSI + Wasserstein")
    out = {}
    for name, drift in [("stable", False), ("new_channel", True)]:
        ref, prod = make_data(7, drift=drift)
        m = drift_report(ref, prod, window=f"2026-10-15/{name}")
        save(m, f"A6-S02_{name}")
        print(f"\n[{name}] → {m.status}")
        for d in m.payload["features"]:
            print(f"   {d['feature']:<14} PSI={d['psi']:<6} W1n={d['w1_norm']:<6} "
                  f"moy. {d['ref_mean']} → {d['prod_mean']}  {d['status']}")
        out[name] = m
        if drift:
            print(f"   graphique : {plot(ref, prod, m)}")
    # ── NIVEAU ML : classifieur référence-vs-production ──
    print("\n— Détecteur ML (RandomForest « classifier two-sample test ») —")
    for name, (ref, prod) in [("stable", make_data(7)), ("new_channel", make_data(7, drift=True)),
                              ("corr_change", make_corr_drift())]:
        m = classifier_drift(ref, prod, window=f"2026-10-15/{name}")
        save(m, f"A6-S02-ML_{name}")
        top = ", ".join(f"{d['feature']} ({d['auc_drop']})" for d in m.payload["feature_importance"][:2])
        print(f"[{name}] AUC = {m.payload['auc_ref_vs_prod']} → {m.status} · variables qui trahissent : {top}")
        out[f"ml_{name}"] = m
    ref, prod = make_corr_drift()
    psi_only = drift_report(ref, prod, "corr_change")
    print(f"   ↳ sur 'corr_change', PSI/W1 seuls disent : {psi_only.status} "
          f"(max PSI = {max(d['psi'] for d in psi_only.payload['features'])}) → seul le modèle ML voit ce drift")
    out["psi_on_corr_change"] = psi_only

    small = drift_report(*make_data(3, n_prod=50), window="small")
    print(f"\n[50 observations seulement] → {small.status}")
    fa = false_alarm_rate()
    print(f"\nTest de fausses alertes : 200 fenêtres sans drift → taux d'alerte à tort = {fa:.1%}")
    out["small"], out["false_alarm_rate"] = small, fa
    return out


if __name__ == "__main__":
    main()
