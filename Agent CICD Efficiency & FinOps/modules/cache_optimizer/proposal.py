"""Construit l'OptimizationProposal (patch_cache) d'un workflow."""
from pathlib import Path
from schemas import OptimizationProposal, ProposalType, ExpectedGain
from .analyzer import analyze_and_patch, diff, is_valid


def propose(repo: str, path: str, text: str, timeout_min: int | None = None) -> OptimizationProposal | None:
    findings, patched = analyze_and_patch(text, apply=True, timeout_min=timeout_min)
    applied = [f for f in findings if f.applied]
    if not applied or not is_valid(patched):
        return None
    notes = sorted({f.risk_note for f in applied if f.risk_note})
    # risque : base 0.20 + 0.25 si un patch peut échouer selon le dépôt (lockfile/requirements) + 0.10 si comportement modifié
    risk = 0.20 + (0.25 if any("échoue" in n or "lockfile" in n for n in notes) else 0.0) \
        + (0.10 if any(f.rule == "concurrency_missing" for f in applied) else 0.0)
    return OptimizationProposal(
        proposal_type=ProposalType.PATCH_CACHE,
        payload={"repo": repo, "workflow_path": path,
                 "applied_fixes": [{"rule": f.rule, "job": f.job, "message": f.message} for f in applied],
                 "not_applied": [{"rule": f.rule, "job": f.job, "message": f.message, "note": f.risk_note}
                                 for f in findings if not f.applied],
                 "risk_notes": notes, "diff": diff(text, patched, path), "patched_yaml": patched,
                 "gain_estimate": "non mesuré (règles déterministes ; gain réel à mesurer par exécution A/B)"},
        expected_gain=ExpectedGain(),
        confidence=0.9 if len(applied) == len(findings) or applied else 0.7, risk=round(min(risk, 1.0), 2),
        evidence=[f"workflow:{repo}:{path}"] + [f"rule:{f.rule}" for f in applied])


if __name__ == "__main__":
    import argparse, json, sys
    from pathlib import Path

    ap = argparse.ArgumentParser(description="M5 Cache Optimizer - Propose patches for GitHub Actions workflows")
    ap.add_argument("--file", type=str, required=True, help="Chemin vers le fichier workflow YAML")
    ap.add_argument("--repo", type=str, default="local/repo", help="Nom du dépôt (owner/repo)")
    ap.add_argument("--timeout-min", type=int, default=None, help="Valeur de timeout en minutes à insérer si manquant")
    ap.add_argument("--out", type=str, default=None, help="Chemin où écrire le JSON de l'OptimizationProposal")
    ap.add_argument("--patch-out", type=str, default=None, help="Chemin où écrire le fichier YAML patché")
    args = ap.parse_args()

    p = Path(args.file)
    if not p.exists():
        print(f"Erreur: fichier {p} introuvable", file=sys.stderr)
        sys.exit(1)

    text = p.read_text(encoding="utf-8", errors="ignore")
    proposal = propose(repo=args.repo, path=p.name, text=text, timeout_min=args.timeout_min)

    if not proposal:
        print(json.dumps({"status": "no_changes_needed", "message": "Aucun patch de cache requis ou workflow déjà optimal."}, indent=2))
        sys.exit(0)

    proposal_json = proposal.model_dump_json(indent=2)
    print(proposal_json)

    if args.out:
        Path(args.out).write_text(proposal_json, encoding="utf-8")
        print(f"\n[Info] Proposition sauvegardée dans {args.out}", file=sys.stderr)

    if args.patch_out:
        Path(args.patch_out).write_text(proposal.payload["patched_yaml"], encoding="utf-8")
        print(f"[Info] YAML patché sauvegardé dans {args.patch_out}", file=sys.stderr)



def propose_cache_optimization(workflow_path: str, repo: str = "local/repo", timeout_min: int | None = None) -> OptimizationProposal | None:
    p = Path(workflow_path)
    if not p.exists():
        return None
    text = p.read_text(encoding="utf-8", errors="ignore")
    return propose(repo=repo, path=str(p), text=text, timeout_min=timeout_min)
