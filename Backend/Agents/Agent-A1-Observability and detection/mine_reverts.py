#!/usr/bin/env python3
"""Transforme un VRAI dépôt git en incidents pour dso3.py, à partir des commits "Revert".

Principe : un revert = un développeur annule un commit parce qu'il a cassé quelque chose.
  coupable  = le commit annulé (son SHA est écrit dans le message : "This reverts commit <sha>")
  alerte    = le texte du revert, NETTOYÉ de tout ce qui nomme le commit annulé (anti-fuite)
  candidats = les commits déployés dans la fenêtre avant l'alerte (calculés par dso3.py)

Usage : python mine_reverts.py --repo C:/Users/ousse/scikit-learn --out ws_sklearn [--window-hours 72] [--limit 60]
Puis  : python dso3.py --workdir ws_sklearn --window-hours 72 --kb kb_errors.jsonl
"""
import argparse, json, re, subprocess
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

FMT = "%Y-%m-%dT%H:%M:%SZ"
SHA = re.compile(r"\b[0-9a-f]{7,40}\b")
# Un vrai symptôme (casse, plantage, instabilité...) et non une raison de process ("pushed to master par erreur")
SYMPTOM = re.compile(r"break|broke|fail|error|crash|segfault|instab|inconsist|regress|slow|memory|overflow|underflow|nan\b|bug|"
                     r"doesn.?t work|does not work|not work|problem|issue|wrong|incorrect|deadlock|hang|leak|timeout|platform|older|compat|needs? further testing", re.I)
CODE_EXT = re.compile(r"\.(py|pyx|pxd|pyi|c|cc|cpp|h|hpp|rs|go|js|ts|tsx|java|rb|cu)$")
TOKENS = lambda s: {w for w in re.findall(r"[a-z_][a-z0-9_]{3,}", s.lower())}
STOP = {"revert", "reverts", "reverted", "reverting", "this", "that", "with", "from", "back", "because", "commit", "commits"}


def git(repo, *a):
    return subprocess.run(["git", *a], cwd=repo, capture_output=True, text=True, encoding="utf-8", errors="replace").stdout


def utc(epoch): return datetime.fromtimestamp(int(epoch), tz=timezone.utc)


def clean_alert(revert_msg: str, culprit_subject: str) -> str:
    """Texte d'alerte = ce que dit le revert, sans citer le commit annulé (sinon le système trouverait la réponse dans la question)."""
    lines = [l for l in revert_msg.splitlines()
             if not re.match(r"\s*(This reverts commit|Co-authored-by|Signed-off-by|Reviewed-by|git-svn-id)", l, re.I)]
    t = " ".join(lines)
    t = re.sub(r'Revert\s+"[^"]*"', "", t)                                     # titre cité du commit annulé
    t = t.replace(culprit_subject, "")
    t = re.sub(r"\(?#\d+\)?", "", t)                                           # numéros de PR / issues
    t = SHA.sub("", t)
    t = re.sub(r"^\W*(reverts?|reverted|reverting)\b[:\s]*", "", t.strip(), flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" .:-")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True); ap.add_argument("--out", default="ws_real")
    ap.add_argument("--window-hours", type=int, default=72, help="le coupable doit être déployé au plus N heures avant le revert")
    ap.add_argument("--max-overlap", type=float, default=0.5, help="rejette l'incident si l'alerte recopie trop le commit coupable (fuite)")
    ap.add_argument("--min-alert-chars", type=int, default=25, help="rejette si le revert n'explique aucun symptôme")
    ap.add_argument("--exclude-dirs", default="doc,docs,.github,build_tools,benchmarks,asv_benchmarks,examples,maint_tools")
    ap.add_argument("--no-symptom-filter", action="store_true", help="garde aussi les reverts dont le texte ne décrit aucun symptôme")
    ap.add_argument("--limit", type=int, default=0, help="garde les N incidents les plus récents (0 = tous)")
    a = ap.parse_args()
    repo, out = Path(a.repo).resolve(), Path(a.out); (out / "obs").mkdir(parents=True, exist_ok=True)
    excl = tuple(d.strip() + "/" for d in a.exclude_dirs.split(",") if d.strip())

    # tous les commits non-merge (date du commit = date de fusion pour les squash-merges GitHub)
    allc = []
    for l in git(repo, "log", "--no-merges", "--format=%H\t%ct\t%s").splitlines():
        h, ct, s = l.split("\t", 2); allc.append((h, utc(ct), s))
    when = {h: t for h, t, _ in allc}
    print(f"{len(allc)} commits dans le dépôt")

    drop = Counter(); kept = []
    for l in git(repo, "log", "--no-merges", "--grep=This reverts commit", "--format=%H").splitlines():
        msg = git(repo, "show", "-s", "--format=%B", l)
        m = re.search(r"This reverts commit ([0-9a-f]{7,40})", msg)
        if not m: drop["pas de SHA"] += 1; continue
        cul = git(repo, "rev-parse", "--verify", "-q", m.group(1) + "^{commit}").strip()
        if not cul or cul not in when: drop["coupable introuvable"] += 1; continue
        dt = when[l] - when[cul]
        if not (timedelta(0) < dt <= timedelta(hours=a.window_hours)): drop[f"revert > {a.window_hours} h après"] += 1; continue
        files = git(repo, "show", "--format=", "--name-only", cul).split()
        code = [f for f in files if CODE_EXT.search(f) and not f.startswith(excl)]
        if not code: drop["coupable sans code (doc/CI)"] += 1; continue
        c_subj = git(repo, "show", "-s", "--format=%s", cul).strip()
        text = clean_alert(msg, c_subj)
        if len(text) < a.min_alert_chars: drop["revert sans explication"] += 1; continue
        if not a.no_symptom_filter and not SYMPTOM.search(text): drop["texte sans symptôme (erreur de process)"] += 1; continue
        ta, tc = TOKENS(text) - STOP, TOKENS(c_subj) | TOKENS(" ".join(files))
        overlap = len(ta & tc) / max(1, len(ta))
        if overlap > a.max_overlap: drop["alerte recopie le coupable (fuite)"] += 1; continue
        kept.append(dict(fix=l, culprit=cul, text=text, root_cause=c_subj, overlap=round(overlap, 2)))
    print(f"reverts trouvés : {len(kept) + sum(drop.values())} | gardés : {len(kept)}")
    for k, v in drop.most_common(): print(f"   écartés - {k} : {v}")
    kept.sort(key=lambda k: when[k["fix"]])
    if a.limit: kept = kept[-a.limit:]
    if not kept: raise SystemExit("aucun incident exploitable")

    # incidents + alertes (l'alerte tombe 1 min AVANT le commit de revert : le correctif n'est jamais candidat)
    events, incidents = [], []
    for i, k in enumerate(kept):
        t_alert = when[k["fix"]] - timedelta(minutes=1); aid = f"ALR-{i + 1:03d}"
        events.append(dict(source="git_revert", kind="alert", severity="ERROR", payload=k["text"], service=repo.name, alert_id=aid, ts=t_alert.strftime(FMT)))
        incidents.append(dict(incident=i, type="revert", culprit_sha=k["culprit"], alert_id=aid, fix_sha=k["fix"],
                              ts_culprit=when[k["culprit"]].strftime(FMT), ts_alert=t_alert.strftime(FMT), ts_fix=when[k["fix"]].strftime(FMT),
                              root_cause=k["root_cause"], alert_text_overlap=k["overlap"]))
    # déploiements : uniquement les commits tombant dans une fenêtre d'alerte (sinon des milliers de `git show` inutiles)
    win = timedelta(hours=a.window_hours + 1)
    spans = [(datetime.strptime(e["ts"], FMT).replace(tzinfo=timezone.utc) - win, datetime.strptime(e["ts"], FMT).replace(tzinfo=timezone.utc)) for e in events]
    for h, t, s in allc:
        if any(lo <= t <= hi for lo, hi in spans):
            events.append(dict(source="git", kind="deployment", severity="INFO", payload=s, commit=h, ts=t.strftime(FMT)))
    events.sort(key=lambda e: (e["ts"], e["kind"] != "deployment"))
    (out / "obs" / "events.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\n")
    json.dump(incidents, open(out / "obs" / "incidents.json", "w"), indent=1)
    (out / "obs" / "repo_path.txt").write_text(str(repo))
    nd = sum(e["kind"] == "deployment" for e in events)
    print(f"\n{len(incidents)} incidents réels | {nd} commits déployés | écrit dans {out}/obs/")
    print("exemple d'alerte :", incidents[-1]["alert_id"], "->", kept[-1]["text"][:140])


if __name__ == "__main__":
    main()
