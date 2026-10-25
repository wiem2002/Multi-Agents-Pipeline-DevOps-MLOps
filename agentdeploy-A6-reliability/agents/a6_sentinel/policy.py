"""Politiques déterministes A6 (miroir EXACT des documents POL-RISK-SCORING et POL-DEPLOY-GATE de la base RAG).

Le LLM lit ces politiques via `search_knowledge` et les applique ; le validateur recalcule le résultat ici
et refuse toute conclusion MOINS prudente (plancher de sécurité). Le LLM peut être plus prudent, jamais moins.
"""
from __future__ import annotations

LEVELS = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]
GATES = ["PROCEED", "PROCEED_WITH_GUARDRAILS", "HOLD"]
ALERT_STATUSES = {"SLO_RISK", "SLO_BREACH_LIKELY", "AT_RISK", "PAGE", "DRIFT_SUSPECTED", "HIGH_RECURRENCE_RISK",
                  "MODERATE_RECURRENCE_RISK", "CASCADE_SUSPECTED", "BLAST_RADIUS_CRITICAL",
                  "STALE_INPUT_RISK", "STALENESS_RISK", "RECOVERY_NOT_READY", "RECOVERY_DEGRADED"}


def signal_points(sig: dict) -> int:
    st = sig.get("status")
    if st == "PAGE":
        return 4
    if st == "SLO_BREACH_LIKELY":
        return 3
    if st == "CASCADE_SUSPECTED":
        return 3 if sig.get("business_critical_exposed") else 2
    if st in ("AT_RISK", "DRIFT_SUSPECTED", "HIGH_RECURRENCE_RISK", "STALE_INPUT_RISK", "RECOVERY_NOT_READY"):
        return 2
    if st in ("SLO_RISK", "MODERATE_RECURRENCE_RISK", "BLAST_RADIUS_CRITICAL", "STALENESS_RISK", "RECOVERY_DEGRADED"):
        return 1
    return 0


def risk_floor(signals: list[dict]) -> tuple[str, list[str]]:
    pts = [(signal_points(s), s["signal_id"]) for s in signals]
    top = max([p for p, _ in pts] or [0])
    level = {4: 3, 3: 2, 2: 1}.get(top, 0)
    strong = [sid for p, sid in pts if p >= 2]
    why = [f"{sid} = {p} pt" for p, sid in pts if p > 0]
    if len(strong) >= 3:
        level = min(3, level + 1)
        why.append(f"escalade : {len(strong)} signaux ≥ 2 pts")
    return LEVELS[level], why


def deploy_floor(signals: list[dict]) -> tuple[str, list[str]]:
    by = {s["kind"]: s for s in signals}
    why = []
    b, lat = by.get("error_budget"), by.get("latency")
    if b and b["status"] == "PAGE":
        why.append("budget d'erreur en PAGE")
    if b and b["status"] == "AT_RISK" and (b.get("budget_remaining_pct") or 100) < 25:
        why.append(f"budget AT_RISK avec {b.get('budget_remaining_pct')} % restant (< 25 %)")
    if lat and lat["status"] == "SLO_BREACH_LIKELY":
        why.append("violation du SLO de latence probable")
    if why:
        return "HOLD", why
    if b and b["status"] == "AT_RISK":
        why.append("budget AT_RISK")
    if lat and lat["status"] == "SLO_RISK":
        why.append("SLO_RISK sur la latence")
    for kind, st in (("drift", "DRIFT_SUSPECTED"), ("recurrence", "HIGH_RECURRENCE_RISK"),
                     ("freshness", "STALE_INPUT_RISK"), ("recovery", "RECOVERY_NOT_READY")):
        if by.get(kind, {}).get("status") == st:
            why.append(st)
    if by.get("cascade", {}).get("business_critical_exposed"):
        why.append("service business-critical exposé (> 0,5) dans le rayon d'impact")
    return ("PROCEED_WITH_GUARDRAILS", why) if why else ("PROCEED", ["aucun signal bloquant"])
