"""Applique l'analyseur à tous les workflows téléchargés : prévalence par catégorie, propositions et répartition.
Usage : python -m modules.cache_optimizer.corpus
Timeout proposé = 1.5 x durée P99 mesurée du workflow (arrondi à 5 min, 10 min minimum, 360 max), si >= 10 runs."""
import json, math
from collections import Counter
from pathlib import Path
import pandas as pd
from .analyzer import analyze_and_patch
from .proposal import propose

W, MODELS, CSV = Path("data/raw/workflows"), Path("data/models"), Path("data/raw/travistorrent.csv")
CACHE_RULES = {"python_cache_missing", "node_cache_missing", "java_cache_missing", "docker_cache_missing",
               "old_cache_action", "static_cache_key"}
COST_RULES = {"concurrency_missing", "timeout_missing"}


def timeout_hints() -> dict:
    if not CSV.exists():
        return {"wf": {}, "fn": {}}
    d = pd.read_csv(CSV, usecols=["repository_name", "workflow_path", "duration_seconds"]).dropna()
    d["filename"] = d["workflow_path"].astype(str).str.split("/").str[-1].str.lower()

    # 1. Spécifique au couple (repo, workflow_path) si >= 3 runs
    g_wf = d.groupby(["repository_name", "workflow_path"])["duration_seconds"].agg(
        n="size", p99=lambda s: s.quantile(0.99)
    )
    wf_hints = {k: int(min(max(math.ceil(v * 1.5 / 60 / 5) * 5, 10), 360))
                for k, v in g_wf[g_wf["n"] >= 3]["p99"].items()}

    # 2. Repli par nom de fichier global si >= 10 runs (ex: ci.yml, test.yml, build.yml)
    g_fn = d.groupby("filename")["duration_seconds"].agg(
        n="size", p99=lambda s: s.quantile(0.99)
    )
    fn_hints = {k: int(min(max(math.ceil(v * 1.5 / 60 / 5) * 5, 10), 360))
                for k, v in g_fn[g_fn["n"] >= 10]["p99"].items()}

    return {"wf": wf_hints, "fn": fn_hints}


def main():
    idx = json.loads((W / "index.json").read_text())
    hints = timeout_hints()
    big = sum(e["runs"] >= 3 for e in idx)
    print(f"[diag] workflows indexés: {len(idx)} dont >= 3 runs: {big} | hints wf: {len(hints['wf'])}, hints fn: {len(hints['fn'])}")
    by_rule, cache_wf, cost_wf, n_ok, props, fixsets, with_hint = Counter(), 0, 0, 0, [], Counter(), 0
    for e in idx:
        text = (W / e["file"]).read_text(encoding="utf-8", errors="ignore")
        try:
            findings, _ = analyze_and_patch(text, apply=False)
        except Exception:
            continue
        n_ok += 1
        rules = {f.rule for f in findings}
        for r in rules: by_rule[r] += 1
        cache_wf += bool(rules & CACHE_RULES); cost_wf += bool(rules & COST_RULES)
        fn_name = Path(e["path"]).name.lower()
        t = hints["wf"].get((e["repo"], e["path"])) or hints["fn"].get(fn_name)
        with_hint += t is not None
        p = propose(e["repo"], e["path"], text, timeout_min=t)
        if p:
            props.append(p)
            fixsets["+".join(sorted({x["rule"] for x in p.payload["applied_fixes"]}))] += 1
    auto = [p for p in props if p.is_auto_executable()]
    rep = {"workflows_analyzed": n_ok,
           "with_cache_related_issue": cache_wf, "with_cache_related_issue_pct": round(100 * cache_wf / max(n_ok, 1), 1),
           "with_cost_related_issue(concurrency/timeout)": cost_wf,
           "workflows_by_rule": dict(by_rule.most_common()),
           "timeout_hint_available_for": with_hint,
           "patch_proposals": len(props), "auto_executable(=draft PR)": len(auto),
           "mean_risk": round(sum(p.risk for p in props) / max(len(props), 1), 3),
           "proposals_by_applied_fixes": dict(fixsets.most_common(10)),
           "note": "workflows téléchargés = versions ACTUELLES (biais de survie) ; gain de temps non mesuré"}
    MODELS.mkdir(parents=True, exist_ok=True)
    (MODELS / "cache_corpus_report.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False))
    print(json.dumps(rep, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
