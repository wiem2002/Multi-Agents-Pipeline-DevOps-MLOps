"""A6-S03 — Prévision d'épuisement du budget d'erreur (calcul déterministe SRE, multi-fenêtres).

INPUT  : SLO de disponibilité (99,9 %), compteurs requêtes / erreurs 5xx sur 30 jours, 1 h et 5 min
CODE   : formules SRE (Google SRE Workbook) — aucun ML nécessaire :
           taux autorisé     = 1 − SLO                          (0,1 %)
           burn rate         = taux d'erreur observé / taux autorisé
           budget consommé   = erreurs_30j / (taux autorisé × requêtes_30j)
           temps restant     = budget restant × 30 j / burn rate(1 h)   ← SOUS HYPOTHÈSE de taux constant
         if/else : 0 requête → UNDEFINED ; burn 1h > 14.4 ET burn 5 min > 14.4 → PAGE (alerte rapide)
                   burn 1h > 1 → AT_RISK ; sinon OK
OUTPUT : ErrorBudgetReport {budget restant, burn rates, horizon d'épuisement conditionnel, statut}

Exemple exact du dossier : SLO 99,9 %, 40 erreurs / 10 000 requêtes = 0,4 % → burn rate = 0,4/0,1 = 4.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from common import AgentMessage, banner, save  # noqa: E402

SLO_WINDOW_DAYS = 30
FAST_BURN = 14.4     # seuil SRE : 2 % du budget mensuel consommé en 1 h


def burn_rate(errors: int, requests: int, slo: float) -> float | None:
    allowed = 1 - slo
    if requests <= 0 or allowed <= 0:
        return None
    return (errors / requests) / allowed


def error_budget(service: str, slo: float, win30: tuple[int, int], win1h: tuple[int, int],
                 win5m: tuple[int, int]) -> AgentMessage:
    model = "formules SRE déterministes : burn rate multi-fenêtres (5 min / 1 h / 30 j)"
    b30, b1h, b5m = (burn_rate(e, r, slo) for r, e in (win30, win1h, win5m))
    if None in (b30, b1h, b5m):                                                 # ── if/else n°1
        return AgentMessage(source_agent="A6", idea_id="A6-S03", message_type="ErrorBudgetReport",
                            input_id=service, status="UNDEFINED", model=model,
                            payload={"reason": "aucune requête dans une fenêtre ou SLO = 100 %"})
    req30, err30 = win30
    budget_total = (1 - slo) * req30                       # nb d'erreurs « autorisées » sur 30 j
    consumed = err30 / budget_total
    remaining = max(0.0, 1 - consumed)
    hours_left = (remaining * SLO_WINDOW_DAYS * 24 / b1h) if b1h > 0 else None

    if b1h > FAST_BURN and b5m > FAST_BURN:                                     # ── if/else n°2
        status = "PAGE"            # vraie urgence : les deux fenêtres brûlent vite
    elif b1h > 1:
        status = "AT_RISK"         # rythme actuel épuiserait le budget avant la fin de la fenêtre
    else:
        status = "OK"
    return AgentMessage(
        source_agent="A6", idea_id="A6-S03", message_type="ErrorBudgetReport", input_id=service,
        status=status, model=model,
        payload={"slo": slo, "allowed_error_rate": round(1 - slo, 5),
                 "burn_rate_5m": round(b5m, 2), "burn_rate_1h": round(b1h, 2), "burn_rate_30d": round(b30, 2),
                 "budget_errors_total_30d": int(budget_total), "budget_consumed_pct": round(100 * consumed, 1),
                 "budget_remaining_pct": round(100 * remaining, 1),
                 "hours_to_exhaustion_if_constant": round(hours_left, 1) if hours_left else None,
                 "assumption": "projection valable SEULEMENT si le taux d'erreur 1 h reste constant",
                 "caveat": "SLO de disponibilité (requêtes) ≠ SLO de latence p95 : ne pas mélanger les dénominateurs"})


SCENARIOS = {
    #                 (requêtes, erreurs) 30 j      1 h               5 min
    "healthy":       ((26_000_000, 9_000),         (36_000, 18),     (3_000, 1)),
    "dossier_example": ((26_000_000, 14_000),      (10_000, 40),     (850, 3)),     # 0,4 % → burn 4
    "fast_burn":     ((26_000_000, 21_000),        (36_000, 620),    (3_000, 70)),
    "no_traffic":    ((0, 0),                      (0, 0),           (0, 0)),
}


def main() -> dict:
    banner("A6-S03 · Budget d'erreur & burn rate (SLO 99,9 %)")
    out = {}
    for name, (w30, w1h, w5m) in SCENARIOS.items():
        m = error_budget("prediction-api", 0.999, w30, w1h, w5m)
        save(m, f"A6-S03_{name}")
        p = m.payload
        if m.status == "UNDEFINED":
            print(f"\n[{name}] → {m.status} ({p['reason']})")
        else:
            print(f"\n[{name}] burn 5 min={p['burn_rate_5m']} | burn 1 h={p['burn_rate_1h']} | "
                  f"budget consommé={p['budget_consumed_pct']} % | épuisement dans "
                  f"{p['hours_to_exhaustion_if_constant']} h (si constant)\n   → {m.status}")
        out[name] = m
    return out


if __name__ == "__main__":
    main()
