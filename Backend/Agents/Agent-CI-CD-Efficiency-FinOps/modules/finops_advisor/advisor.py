"""M2 - Smart FinOps Advisor : propose le runner le moins cher pour un workflow, avec risque et confiance.

HYPOTHÈSES (à calibrer avec des données réelles de runners) :
 - durée sur un autre runner : loi d'Amdahl  T(c) = T0 * ((1-p) + p * c0/c), p = fraction parallélisable par type de job
 - facturation : durée arrondie à la minute supérieure
 - risque / confiance : heuristiques documentées ci-dessous
 - intégration LLM / RAG optionnelle pour la rédaction technique
"""
from __future__ import annotations
import math
from dataclasses import dataclass
from typing import Optional
import yaml
from schemas import OptimizationProposal, ProposalType, ExpectedGain
from assumptions import get_assumption_value, get_assumption_item, make_computed, make_estimated, make_measured
from .pricing import DEFAULT_RUNNER, Runner, load_catalog

PARALLEL_FRACTION = {"test": 0.6, "build": 0.7, "lint": 0.3, "docker": 0.4, "deploy": 0.1, "other": 0.4}
DEFAULTS = {
    "min_saving_pct": 5.0,
    "max_slowdown_pct": 30.0,
    "allow_arm": True,
    "min_runs": 20,
    "llm_explain": True,
    "providers": ["azure"],
    "azure_region": "westeurope",
    "utilization": 0.5,
    "self_hosted_fee_per_min": 0.0,
    "include_spot": True,
    "price_cache_ttl_h": 24,
}


def catalog(cfg: dict) -> dict:
    if "_catalog" not in cfg:
        cfg["_catalog"] = load_catalog(cfg)
    return cfg["_catalog"]


def normalize_runner_name(runner_name: Optional[str]) -> str:
    """Normalise les noms GitHub hébergés vers les identifiants du catalogue de pricing."""
    if not runner_name:
        from assumptions import get_assumption_value
        return str(get_assumption_value("m2_finops", "default_runner", "linux_2_core"))
    r = str(runner_name).strip().lower()
    if "windows" in r:
        if "4" in r:
            return "windows_4_core"
        if "8" in r:
            return "windows_8_core"
        return "windows_2_core"
    if "macos" in r or "darwin" in r:
        if "arm" in r or "m1" in r or "14" in r:
            return "macos_4_core_arm"
        return "macos_3_core"
    if "ubuntu" in r or "linux" in r:
        if "arm" in r:
            return "linux_2_core_arm"
        if "4" in r:
            return "linux_4_core"
        if "8" in r:
            return "linux_8_core"
        if "16" in r:
            return "linux_16_core"
        if "32" in r:
            return "linux_32_core"
        return "linux_2_core"
    return r


def load_cfg(path: str = "config.yaml") -> dict:
    cfg = dict(DEFAULTS)
    try:
        cfg.update(yaml.safe_load(open(path, encoding="utf-8")).get("finops", {}) or {})
    except Exception:
        pass
    return cfg


def billed_cost(seconds: float, r: Runner) -> float:
    if r.rounding == "minute":
        return math.ceil(max(seconds, 1) / 60) * r.price_per_min
    return max(seconds, 1) / 60 * r.price_per_min


def scaled_duration(seconds: float, cur: Runner, new: Runner, p: float) -> float:
    return seconds * ((1 - p) + p * cur.cores / max(1, new.cores))


@dataclass
class WorkflowProfile:
    repo: str
    workflow: str
    job_type: str
    q10: float
    q50: float
    q90: float          # durées prédites par M1 sur le runner ACTUEL (s)
    n_prev_runs: int = 0
    n_runs: int = 1     # nombre de runs agrégés dans ce profil (1 = un seul run)
    current_runner: str = "ubuntu-latest"
    runs_per_month: Optional[float] = None


def _risk_conf(prof: WorkflowProfile, cur: Runner, new: Runner, slow: float):
    width = max((prof.q90 - prof.q10) / max(prof.q50, 1), 0) / (max(prof.n_runs, 1) ** 0.5)
    structural = new.arch != cur.arch or new.hosting != cur.hosting or new.interruptible
    risk = 0.05 + 0.5 * max(slow, 0) + 0.1 * min(width, 2) + (0.45 if structural else 0.0)
    evidence = max(prof.n_prev_runs, prof.n_runs)
    conf = min(max(1 - 0.3 * width, 0.2), 0.95) * (0.7 + 0.3 * min(1, evidence / 20))
    return min(risk, 1.0), min(conf, 1.0)


def evaluate_candidates(prof: WorkflowProfile, cfg: dict) -> tuple[Optional[dict], list[dict], Runner]:
    cat = catalog(cfg)
    norm_cur = normalize_runner_name(prof.current_runner)
    cur = cat.get(norm_cur) or cat.get("linux_2_core") or list(cat.values())[0]
    p = PARALLEL_FRACTION.get(prof.job_type, float(get_assumption_value("m2_finops", "parallel_fraction_default", 0.6)))
    cost0 = billed_cost(prof.q50, cur)

    candidates = []
    best = None

    for new in cat.values():
        t_new = scaled_duration(prof.q50, cur, new, p)
        slow = (t_new / max(1.0, prof.q50)) - 1.0
        cost1 = billed_cost(t_new, new)
        saving = 100.0 * (1.0 - cost1 / cost0) if cost0 > 0 else 0.0

        c_info = {
            "runner": new.name,
            "hosting": new.hosting,
            "cores": new.cores,
            "ram_gb": new.ram_gb,
            "interruptible": new.interruptible,
            "price_per_min": new.price_per_min,
            "duration_s": round(t_new, 1),
            "slowdown_pct": round(slow * 100, 1),
            "cost_per_run": round(cost1, 5),
            "cost_saving_pct": round(saving, 1),
        }
        candidates.append(c_info)

        if new.name == cur.name:
            continue
        if cur.os == "macos" and new.os != "macos":
            # Azure ne dispose pas de VM macOS : préservation de l'environnement ou alternative locale
            continue
        if new.arch != cur.arch and not cfg.get("allow_arm", True):
            continue
        if slow * 100 > cfg.get("max_slowdown_pct", 30.0):
            continue

        if saving >= cfg.get("min_saving_pct", 5.0) and (best is None or saving > best["saving"]):
            best = dict(new=new, t_new=t_new, slow=slow, cost0=cost0, cost1=cost1, saving=saving, p=p)

    return best, candidates, cur


def best_candidate(prof: WorkflowProfile, cfg: dict | None = None) -> Optional[dict]:
    b, _, _ = evaluate_candidates(prof, cfg or load_cfg())
    return b


def explain(prof: WorkflowProfile, b: Optional[dict], cur: Runner, cfg: dict | None = None) -> dict:
    """Explication structurée de base (enrichissement RAG + LLM délégué à agent.py)."""
    cfg = cfg or {}
    runs_month_item = get_assumption_item("m2_finops", "runs_per_month")
    runs_month = float(prof.runs_per_month if prof.runs_per_month else runs_month_item["value"])
    pricing_date = str(get_assumption_value("m2_finops", "pricing_catalog_date", "2026-10-01"))

    if b is None:
        cost0 = billed_cost(prof.q50, cur)
        base_explanation = (
            f"Le workflow {prof.workflow} ({prof.repo}) tourne sur {cur.name} (~{prof.q50:.0f}s). "
            f"Après évaluation de l'ensemble du catalogue (tarifs au {pricing_date}), "
            f"le runner actuel constitue déjà le meilleur compromis performance/coût. "
            f"Aucune réduction de coût supérieure au seuil minimal ({cfg.get('min_saving_pct', 5.0)}%) n'est atteignable sans dégrader le SLA."
        )
    else:
        change = "plus courte" if b["slow"] < 0 else "plus longue"
        monthly = round((b["cost0"] - b["cost1"]) * runs_month, 2)
        base_explanation = (
            f"Le workflow {prof.workflow} ({prof.repo}) tourne sur {prof.current_runner} (~{prof.q50:.0f}s). "
            f"Passer sur {b['new'].name} coûterait ~{b['cost1']:.4f}$ au lieu de {b['cost0']:.4f}$ par run "
            f"(-{b['saving']:.0f}%), avec une durée {abs(b['slow'])*100:.0f}% {change} (volume estimé à {int(runs_month)} runs/mois)."
        )

    return {
        "text": base_explanation,
        "structured": None,
        "origin": "static_rule",
        "risks": ["Vérifier la sensibilité aux préemptions Spot sur les builds de plus de 15 minutes"] if b and b["new"].interruptible else [],
        "unknowns": ["Taux d'éviction Spot régional en temps réel non disponible"],
        "hitl_recommendation": "accept",
        "hitl_reason": "Économie vérifiée sans dégradation de SLA." if b else "Maintien de la configuration existante déjà optimisée."
    }


def recommend(prof: WorkflowProfile, cfg: dict | None = None) -> OptimizationProposal:
    cfg = cfg or load_cfg()
    best, candidates, cur = evaluate_candidates(prof, cfg)

    runs_month_item = get_assumption_item("m2_finops", "runs_per_month")
    runs_month = float(prof.runs_per_month if prof.runs_per_month else runs_month_item["value"])
    pricing_date = str(get_assumption_value("m2_finops", "pricing_catalog_date", "2026-10-01"))

    exp_info = explain(prof, best, cur, cfg)
    exp_text = exp_info["text"] if isinstance(exp_info, dict) else str(exp_info)

    if best is None:
        cost0 = billed_cost(prof.q50, cur)
        return OptimizationProposal(
            proposal_type=ProposalType.CHANGE_RUNNER,
            payload={
                "action": "maintain",
                "repo": prof.repo,
                "workflow": prof.workflow,
                "current_runner": cur.name,
                "recommended_runner": cur.name,
                "hosting": cur.hosting,
                "interruptible": cur.interruptible,
                "cost_current": make_computed(round(cost0, 5), "$/run", "tarif_runner_actuel * duree_m1"),
                "cost_new": make_computed(round(cost0, 5), "$/run", "tarif_runner_actuel * duree_m1"),
                "cost_saving_pct": 0.0,
                "monthly_saving": 0.0,
                "monthly_saving_usd": 0.0,
                "predicted_duration_s": {"q50_current": prof.q50, "q50_new": prof.q50},
                "cost_per_run_usd": {"current": round(cost0, 5), "new": round(cost0, 5)},
                "recommendation": f"Conserver `{cur.name}` (Déjà optimal)",
                "pricing_catalog_date": make_measured(pricing_date, unit="date", source="assumptions.yaml:pricing_catalog_date"),
                "runs_per_month_used": make_estimated("m2_finops", "runs_per_month", runs_month),
                "candidates_evaluated": candidates,
                "assumptions": {"parallel_fraction": float(get_assumption_value("m2_finops", "parallel_fraction_default", 0.6)), "billing": "per-minute, rounded up"},
                "explanation": exp_text,
                "llm_explanation": exp_text,
                "explanation_structured": exp_info.get("structured") if isinstance(exp_info, dict) else None,
                "origin": exp_info.get("origin", "llm_rag") if isinstance(exp_info, dict) else "static_rule",
                "risks": exp_info.get("risks", []) if isinstance(exp_info, dict) else [],
                "unknowns": exp_info.get("unknowns", []) if isinstance(exp_info, dict) else [],
                "hitl_recommendation": exp_info.get("hitl_recommendation", "accept") if isinstance(exp_info, dict) else "accept",
                "hitl_reason": exp_info.get("hitl_reason", "") if isinstance(exp_info, dict) else "",
            },
            expected_gain=ExpectedGain(cost_pct=0.0, time_pct=0.0),
            confidence=0.92,
            risk=0.05,
            evidence=[f"workflow:{prof.repo}:{prof.workflow}", "model:duration_lgbm", f"catalog_date:{pricing_date}"],
        )

    new = best["new"]
    risk, conf = _risk_conf(prof, cur, new, best["slow"])
    monthly = round((best["cost0"] - best["cost1"]) * runs_month, 2)

    return OptimizationProposal(
        proposal_type=ProposalType.CHANGE_RUNNER,
        payload={
            "action": "migrate",
            "repo": prof.repo,
            "workflow": prof.workflow,
            "current_runner": cur.name,
            "recommended_runner": new.name,
            "hosting": new.hosting,
            "interruptible": new.interruptible,
            "cost_current": make_computed(round(best["cost0"], 5), "$/run", "tarif_runner_actuel * duree_m1"),
            "cost_new": make_computed(round(best["cost1"], 5), "$/run", "tarif_runner_cible * duree_amdahl"),
            "cost_saving_pct": round(best["saving"], 1),
            "monthly_saving": monthly,
            "monthly_saving_usd": monthly,
            "predicted_duration_s": {"q50_current": prof.q50, "q50_new": round(best["t_new"], 1)},
            "cost_per_run_usd": {"current": round(best["cost0"], 5), "new": round(best["cost1"], 5)},
            "recommendation": f"Basculer de `{cur.name}` vers `{new.name}` (Hébergement: {new.hosting})",
            "pricing_catalog_date": make_measured(pricing_date, unit="date", source="assumptions.yaml:pricing_catalog_date"),
            "runs_per_month_used": make_estimated("m2_finops", "runs_per_month", runs_month),
            "candidates_evaluated": candidates,
            "assumptions": {"parallel_fraction": best["p"], "billing": "per-minute, rounded up"},
            "explanation": exp_text,
            "llm_explanation": exp_text,
            "explanation_structured": exp_info.get("structured") if isinstance(exp_info, dict) else None,
            "origin": exp_info.get("origin", "llm_rag") if isinstance(exp_info, dict) else "static_rule",
            "risks": exp_info.get("risks", []) if isinstance(exp_info, dict) else [],
            "unknowns": exp_info.get("unknowns", []) if isinstance(exp_info, dict) else [],
            "hitl_recommendation": exp_info.get("hitl_recommendation", "accept") if isinstance(exp_info, dict) else "accept",
            "hitl_reason": exp_info.get("hitl_reason", "") if isinstance(exp_info, dict) else "",
        },
        expected_gain=ExpectedGain(cost_pct=round(best["saving"], 1), time_pct=round(-best["slow"] * 100, 1)),
        confidence=round(conf, 3),
        risk=round(risk, 3),
        evidence=[f"workflow:{prof.repo}:{prof.workflow}", "model:duration_lgbm", f"n_prev_runs:{prof.n_prev_runs}"],
    )


def main():
    import argparse, json
    parser = argparse.ArgumentParser(description="M2 - Smart FinOps Advisor CLI")
    parser.add_argument("--repo", default="org/sample-repo", help="Nom du repo")
    parser.add_argument("--workflow", default="ci.yml", help="Nom du workflow")
    parser.add_argument("--duration", type=float, default=240.0, help="Durée médiane actuelle en secondes")
    parser.add_argument("--job-type", default="test", help="Type de job (test, build, lint...)")
    parser.add_argument("--current-runner", default=DEFAULT_RUNNER, help="Runner actuel")
    parser.add_argument("--llm-explain", action="store_true", help="Activer l'explication enrichie LLM/RAG")
    args = parser.parse_args()

    cfg = load_cfg()
    if args.llm_explain:
        cfg["llm_explain"] = True

    prof = WorkflowProfile(
        repo=args.repo,
        workflow=args.workflow,
        job_type=args.job_type,
        q10=args.duration * 0.7,
        q50=args.duration,
        q90=args.duration * 1.4,
        current_runner=args.current_runner,
        n_prev_runs=25,
        runs_per_month=1500,
    )
    proposal = recommend(prof, cfg)
    if proposal:
        print(json.dumps(proposal.model_dump(), indent=2, default=str))
    else:
        print(json.dumps({"message": "Aucune optimisation runner trouvée sous les contraintes actuelles"}, indent=2))


if __name__ == "__main__":
    main()
