from pathlib import Path
from schemas import OptimizationProposal, ProposalType, ExpectedGain
from .analyzer import analyze_and_patch, diff, is_valid


def propose(repo: str, path: str, text: str) -> OptimizationProposal | None:
    findings, patched = analyze_and_patch(text, apply=True)
    applied = [f for f in findings if f.applied]
    if not applied or not is_valid(text, patched):
        return None
    # risque : 0.20 + 0.25 image de base changée + 0.10 couches réordonnées
    risk = 0.20 + (0.25 if any(f.rule == "base_not_slim" for f in applied) else 0.0) \
        + (0.10 if any(f.rule == "copy_before_deps" for f in applied) else 0.0)
    return OptimizationProposal(
        proposal_type=ProposalType.PATCH_DOCKERFILE,
        payload={"repo": repo, "dockerfile": path,
                 "applied_fixes": [{"rule": f.rule, "message": f.message} for f in applied],
                 "not_applied": [{"rule": f.rule, "message": f.message, "note": f.risk_note} for f in findings if not f.applied],
                 "risk_notes": sorted({f.risk_note for f in applied if f.risk_note}),
                 "diff": diff(text, patched, path), "patched_dockerfile": patched,
                 "gain_estimate": "non mesuré ici : utiliser modules.docker_optimizer.measure (docker requis)"},
        expected_gain=ExpectedGain(), confidence=0.9, risk=round(min(risk, 1.0), 2),
        evidence=[f"dockerfile:{repo}:{path}"] + [f"rule:{f.rule}" for f in applied])


if __name__ == "__main__":
    import argparse, json, sys
    from pathlib import Path

    ap = argparse.ArgumentParser(description="M4 Docker Optimizer - Propose patches for Dockerfiles")
    ap.add_argument("--file", type=str, required=True, help="Chemin vers le Dockerfile")
    ap.add_argument("--repo", type=str, default="local/repo", help="Nom du dépôt (owner/repo)")
    ap.add_argument("--out", type=str, default=None, help="Chemin où écrire le JSON de l'OptimizationProposal")
    ap.add_argument("--patch-out", type=str, default=None, help="Chemin où écrire le Dockerfile patché")
    args = ap.parse_args()

    p = Path(args.file)
    if not p.exists():
        print(f"Erreur: fichier {p} introuvable", file=sys.stderr)
        sys.exit(1)

    text = p.read_text(encoding="utf-8", errors="ignore")
    proposal = propose(repo=args.repo, path=p.name, text=text)

    if not proposal:
        print(json.dumps({"status": "no_changes_needed", "message": "Aucun patch Dockerfile requis ou Dockerfile déjà optimal."}, indent=2))
        sys.exit(0)

    proposal_json = proposal.model_dump_json(indent=2)
    print(proposal_json)

    if args.out:
        Path(args.out).write_text(proposal_json, encoding="utf-8")
        print(f"\n[Info] Proposition sauvegardée dans {args.out}", file=sys.stderr)

    if args.patch_out:
        Path(args.patch_out).write_text(proposal.payload["patched_dockerfile"], encoding="utf-8")
        print(f"[Info] Dockerfile patché sauvegardé dans {args.patch_out}", file=sys.stderr)



def propose_docker_optimization(dockerfile_path: str, repo: str = "local/repo") -> OptimizationProposal | None:
    p = Path(dockerfile_path)
    if not p.exists():
        return None
    text = p.read_text(encoding="utf-8", errors="ignore")
    return propose(repo=repo, path=str(p), text=text)
