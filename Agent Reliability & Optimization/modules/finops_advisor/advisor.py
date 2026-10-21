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
from .pricing import DEFAULT_RUNNER, Runner, load_catalog

PARALLEL_FRACTION = {"test": 0.6, "build": 0.7, "lint": 0.3, "docker": 0.4, "deploy": 0.1, "other": 0.4}
DEFAULTS = {"min_saving_pct": 10.0, "max_slowdown_pct": 30.0, "allow_arm": True,
            "default_runner": DEFAULT_RUNNER, "min_runs": 20, "llm_explain": False,
            "providers": ["azure"], "azure_region": "westeurope", "utilization": 0.5,
            "self_hosted_fee_per_min": 0.0, "include_spot": True, "price_cache_ttl_h": 24}


def catalog(cfg: dict) -> dict:
    if "_catalog" not in cfg:
        cfg["_catalog"] = load_catalog(cfg)
    return cfg["_catalog"]


def load_cfg(path: str = "config.yaml") -> dict:
    cfg = dict(DEFAULTS)
    try:
        cfg.update(yaml.safe_load(open(path, encoding="utf-8")).get("finops", {}) or {})
    except FileNotFoundError:
        pass
    return cfg


def billed_cost(seconds: float, r: Runner) -> float:
    if r.rounding == "minute":
        return math.ceil(max(seconds, 1) / 60) * r.price_per_min
    return max(seconds, 1) / 60 * r.price_per_min


def scaled_duration(seconds: float, cur: Runner, new: Runner, p: float) -> float:
    return seconds * ((1 - p) + p * cur.cores / new.cores)


@dataclass
class WorkflowProfile:
    repo: str
    workflow: str
    job_type: str
    q10: float; q50: float; q90: float          # durées prédites par M1 sur le runner ACTUEL (s)
    n_prev_runs: int = 0
    n_runs: int = 1                             # nombre de runs agrégés dans ce profil (1 = un seul run)
    current_runner: str = DEFAULT_RUNNER
    runs_per_month: Optional[float] = None


def _risk_conf(prof: WorkflowProfile, cur: Runner, new: Runner, slow: float):
    """Risque et confiance (HEURISTIQUES à calibrer).
    - la largeur de l'intervalle est celle d'UN run ; pour un profil agrégé sur n runs on la divise par sqrt(n)
      (la décision porte sur le coût moyen, dont l'incertitude est plus faible)
    - tout changement d'architecture (ARM), d'hébergement (VM auto-hébergée) ou de type interruptible (Spot)
      est 'structurel' : compatibilité/infrastructure non vérifiées -> risque plancher > 0.40 -> validation humaine"""
    width = max((prof.q90 - prof.q10) / max(prof.q50, 1), 0) / (max(prof.n_runs, 1) ** 0.5)
    structural = new.arch != cur.arch or new.hosting != cur.hosting or new.interruptible
    risk = 0.05 + 0.5 * max(slow, 0) + 0.1 * min(width, 2) + (0.45 if structural else 0.0)
    evidence = max(prof.n_prev_runs, prof.n_runs)
    conf = min(max(1 - 0.3 * width, 0.2), 0.95) * (0.7 + 0.3 * min(1, evidence / 20))
    return min(risk, 1.0), min(conf, 1.0)


def best_candidate(prof: WorkflowProfile, cfg: dict):
    cat = catalog(cfg)
    cur = cat[prof.current_runner]
    p = PARALLEL_FRACTION.get(prof.job_type, 0.4)
    cost0 = billed_cost(prof.q50, cur)
    best = None
    for new in cat.values():
        if new.name == cur.name or (new.arch != cur.arch and not cfg["allow_arm"]):
            continue
        t_new = scaled_duration(prof.q50, cur, new, p)
        slow = t_new / prof.q50 - 1
        if slow * 100 > cfg["max_slowdown_pct"]:
            continue
        cost1 = billed_cost(t_new, new)
        saving = 100 * (1 - cost1 / cost0) if cost0 else 0
        if saving >= cfg["min_saving_pct"] and (best is None or saving > best["saving"]):
            best = dict(new=new, t_new=t_new, slow=slow, cost0=cost0, cost1=cost1, saving=saving, p=p)
    return best


def explain(prof: WorkflowProfile, b: dict, cfg: dict | None = None) -> str:
    """Explication template ou enrichie par le LLM (si cfg['llm_explain'] est actif)."""
    cfg = cfg or {}
    change = "plus courte" if b["slow"] < 0 else "plus longue"
    base_explanation = (
        f"Le workflow {prof.workflow} ({prof.repo}) tourne sur {prof.current_runner} (~{prof.q50:.0f}s). "
        f"Passer sur {b['new'].name} coûterait ~{b['cost1']:.4f}$ au lieu de {b['cost0']:.4f}$ par run "
        f"(-{b['saving']:.0f}%), avec une durée {abs(b['slow'])*100:.0f}% {change}."
    )
    if cfg.get("llm_explain", False):
        try:
            from llm.client import LLMClient
            from llm.prompts import build_finops_prompt
            from llm.rag import KnowledgeRetriever
            
            rag = KnowledgeRetriever()
            snips = rag.retrieve("finops runner amdahl cost", top_k=1)
            rag_text = snips[0].content if snips else ""
            
            client = LLMClient()
            rec_dict = {
                "recommended_runner": b["new"].name,
                "hosting": b["new"].hosting,
                "cost_saving_pct": round(b["saving"], 1),
                "slowdown_pct": round(b["slow"] * 100, 1),
            }
            prompt = build_finops_prompt(prof.repo, prof.workflow, prof.current_runner, prof.q50, rec_dict, rag_text)
            llm_text = client.complete(prompt)
            if llm_text and len(llm_text.strip()) > 20:
                return f"{base_explanation}\n[Analyse LLM/RAG] : {llm_text.strip()}"
        except Exception:
            pass
    return base_explanation


def recommend(prof: WorkflowProfile, cfg: dict | None = None) -> Optional[OptimizationProposal]:
    cfg = cfg or load_cfg()
    b = best_candidate(prof, cfg)
    if b is None:
        return None
    cur, new = catalog(cfg)[prof.current_runner], b["new"]
    risk, conf = _risk_conf(prof, cur, new, b["slow"])
    monthly = None
    if prof.runs_per_month:
        monthly = round((b["cost0"] - b["cost1"]) * prof.runs_per_month, 2)
    return OptimizationProposal(
        proposal_type=ProposalType.CHANGE_RUNNER,
        payload={"repo": prof.repo, "workflow": prof.workflow, "current_runner": cur.name,
                 "recommended_runner": new.name, "hosting": new.hosting, "interruptible": new.interruptible,
                 "predicted_duration_s": {"q50_current": prof.q50, "q50_new": round(b["t_new"], 1)},
                 "cost_per_run_usd": {"current": round(b["cost0"], 5), "new": round(b["cost1"], 5)},
                 "monthly_saving_usd": monthly,
                 "assumptions": {"parallel_fraction": b["p"], "billing": "per-minute, rounded up"},
                 "explanation": explain(prof, b, cfg)},
        expected_gain=ExpectedGain(cost_pct=round(b["saving"], 1), time_pct=round(-b["slow"] * 100, 1)),
        confidence=round(conf, 3), risk=round(risk, 3),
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
