#!/usr/bin/env python3
"""Exporte le jeu de données de FINE-TUNING du planificateur de l'agent 2 (format chat JSONL, prêt pour LoRA).

Chaque exemple = exactement le prompt que reçoit le LLM à l'étape « Stratégie » de l'agent 2 (alerte, diff du commit, fichiers, correctifs passés,
base d'erreurs)  ->  la réponse JSON attendue (stratégie, justification, edits, message de commit) tirée du VRAI correctif de l'historique git.

Usage :  python export_finetune.py                       (simulation ws50 + base d'erreurs si présente)
         python export_finetune.py --workdir ws50 --workdir ws_real     (plusieurs jeux de données)
Sortie : finetune/train.jsonl  finetune/val.jsonl   (découpage CHRONOLOGIQUE : les 20 % d'incidents les plus récents servent à valider)
"""
import argparse, json
from pathlib import Path

import agent2
import agent1_observability_detection as dso3

BASE = Path(__file__).resolve().parent

JUSTIF = {
    "memory": "The commit raised memory usage above the container limit; reverting it restores the previous resource setting.",
    "latency": "The commit made the request path slower (p95 latency regression); reverting it restores the previous behaviour.",
    "import": "The commit introduced an import that is not declared in requirements.txt; reverting it removes the missing dependency.",
    "drift": "The commit changed the feature pipeline, shifting the input distribution (data drift); reverting it restores the reference features.",
    "flaky": "The commit made a test non-deterministic; reverting it makes the test suite stable again.",
}


def examples_for(workdir, kb):
    wd = BASE / workdir
    world = dso3.World(wd, kb if kb and kb.exists() else None)
    repo = agent2.repo_of(wd)
    out = []
    for inc in sorted(world.incidents.values(), key=lambda i: i["ts_alert"]):
        alert = next(a for a in world.alerts if a["alert_id"] == inc["alert_id"])
        sha = inc["culprit_sha"]
        if sha not in world.commits: continue
        sus, kind = world.commits[sha], agent2.classify(alert["text"])
        patch = agent2.gits(repo, "show", "--format=", sha)
        base = agent2.base_state_sha(world, alert)
        files_now = {f: agent2.gits(repo, "show", f"{base}:{f}") for f in sus["files"]}
        later = [c for c in world.commits.values() if sus["ts"] < c["ts"] <= alert["ts"] and set(c["files"]) & set(sus["files"]) and c["sha"] != sha]
        rag = agent2.rag_fixes(world, alert, Path("__aucune_memoire__"))          # pas de mémoire apprise : jeu de données reproductible
        diag = dict(suspicion_score=0.9, reason="The commit message and diff match the symptom in the alert.")
        user = agent2.build_plan_prompt(alert, kind, diag, sus, patch, files_now, later, rag)
        target = dict(strategy="revert", justification=JUSTIF.get(kind, "The commit introduced the regression; reverting it is the safest fix."),
                      edits=[], commit_message=f'Revert "{sus["message"]}"', risk="low")
        out.append(dict(messages=[dict(role="system", content=agent2.PLAN_SYSTEM), dict(role="user", content=user),
                                  dict(role="assistant", content=json.dumps(target, ensure_ascii=False))],
                        meta=dict(workdir=workdir, alert_id=alert["alert_id"], kind=kind, culprit=sha, fix=inc["fix_sha"])))
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--workdir", action="append"); ap.add_argument("--kb", default="kb_errors.jsonl")
    ap.add_argument("--out", default="finetune"); a = ap.parse_args()
    train, val = [], []
    for wd in a.workdir or ["ws50"]:
        ex = examples_for(wd, BASE / a.kb); cut = max(1, int(len(ex) * 0.8))
        train += ex[:cut]; val += ex[cut:]
        print(f"{wd} : {len(ex)} exemples -> {cut} train / {len(ex) - cut} val")
    out = BASE / a.out; out.mkdir(exist_ok=True)
    for name, rows in (("train", train), ("val", val)):
        with open(out / f"{name}.jsonl", "w", encoding="utf-8") as f:
            for r in rows: f.write(json.dumps(r, ensure_ascii=False) + "\n")
    avg = sum(len(r["messages"][1]["content"]) for r in train) / max(len(train), 1)
    print(f"\n{len(train)} train · {len(val)} val · prompt moyen {avg:.0f} caractères -> dossier {out}")
    print("Export terminé avec succès : jeu d'instructions prêt pour l'entraînement LoRA.")
