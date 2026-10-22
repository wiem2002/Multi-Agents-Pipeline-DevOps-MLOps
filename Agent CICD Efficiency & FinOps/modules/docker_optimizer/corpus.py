"""Prévalence des problèmes sur les Dockerfiles téléchargés.  Usage : python -m modules.docker_optimizer.corpus"""
import json
from collections import Counter
from pathlib import Path
from .analyzer import analyze_and_patch
from .proposal import propose

D, MODELS = Path("data/raw/dockerfiles"), Path("data/models")


def main():
    idx = json.loads((D / "index.json").read_text())
    by_rule, n_ok, n_with, props, sets = Counter(), 0, 0, [], Counter()
    for e in idx:
        text = (D / e["file"]).read_text(encoding="utf-8", errors="ignore")
        try:
            findings, _ = analyze_and_patch(text, apply=False)
        except Exception:
            continue
        n_ok += 1; n_with += bool(findings)
        for r in {f.rule for f in findings}: by_rule[r] += 1
        p = propose(e["repo"], e["path"], text)
        if p:
            props.append(p); sets["+".join(sorted({x["rule"] for x in p.payload["applied_fixes"]}))] += 1
    rep = {"dockerfiles_analyzed": n_ok, "with_any_finding": n_with,
           "dockerfiles_by_rule": dict(by_rule.most_common()),
           "patch_proposals": len(props), "auto_executable(=draft PR)": sum(p.is_auto_executable() for p in props),
           "mean_risk": round(sum(p.risk for p in props) / max(len(props), 1), 3),
           "proposals_by_applied_fixes": dict(sets.most_common(8)),
           "note": "Dockerfiles racine ACTUELS (biais de survie) ; tailles/temps non mesurés ici"}
    MODELS.mkdir(parents=True, exist_ok=True)
    (MODELS / "docker_corpus_report.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False))
    print(json.dumps(rep, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
