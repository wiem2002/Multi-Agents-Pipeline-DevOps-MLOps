#!/usr/bin/env python3
"""DSO 3 — Agent 2 : CORRECTION.  Prend la sortie de l'agent 1 et produit un correctif VÉRIFIÉ (il ne modifie jamais le vrai dépôt).

Étapes : 1 garde-fou · 2 compréhension · 3 RAG correctifs · 4 stratégie (LLM) · 5 vérification en bac à sable
         · 6 sécurité · 7 livraison + apprentissage.
Idées clés :
  * vérification exécutable : on REPRODUIT l'alerte sur le code à l'heure de l'alerte, on applique le correctif, on relance les vrais contrôles ;
  * confirmation causale : si l'annulation du commit suspect ne fait pas disparaître l'alerte, ce n'est pas lui -> suspect suivant de l'agent 1 ;
  * auto-réparation : correctif ciblé raté -> le LLM reçoit le résultat des contrôles ; sinon repli sur le revert (gratuit) ;
  * mémoire qui apprend : chaque correctif vérifié est réutilisé comme exemple (RAG) pour les incidents suivants.

Usage CLI (évaluation sans LLM) : python agent2.py --eval --n 5 [--workdir ws50]
"""
import argparse, difflib, io, json, os, re, shutil, subprocess, sys, tempfile, zipfile
from datetime import datetime, timedelta
from pathlib import Path

import dso3

BASE = Path(__file__).resolve().parent

KINDS = {  # ordre important : le premier motif qui correspond gagne ; la clé = nom du contrôle de monitor.py
    "import": (r"ModuleNotFound|ImportError|No module named", "Dépendance manquante"),
    "memory": (r"OOM|out of memory|memory limit|MemoryError", "Mémoire (OOM)"),
    "drift": (r"drift|PSI", "Dérive des données"),
    "flaky": (r"FAILED|flaky|intermittent", "Test instable"),
    "latency": (r"latency|p95|slow", "Latence"),
}
FORBIDDEN = ("secret.env", ".env", ".git/", ".github/", "id_rsa")
MAX_CHANGED_LINES = 60


def repo_of(work):
    """Dépôt git analysé : celui de repo_path.txt (dépôt réel) sinon work/mlservice (simulation)."""
    obs = Path(work) / "obs"
    return Path((obs / "repo_path.txt").read_text().strip()) if (obs / "repo_path.txt").exists() else Path(work) / "mlservice"


def classify(text):
    for k, (rx, _) in KINDS.items():
        if re.search(rx, text, re.I): return k
    return "unknown"


kind_label = lambda k: KINDS.get(k, (None, "Inconnu"))[1]


# ----------------------------------------------------------------------------- git / bac à sable
def gitb(repo, *a, input=None):
    """git en octets (pas de conversion de fins de ligne sous Windows)."""
    return subprocess.run(["git", *a], cwd=repo, capture_output=True, input=input)


def gits(repo, *a):
    return gitb(repo, *a).stdout.decode("utf-8", "replace")


def base_state_sha(world, alert):
    """Dernier commit déployé à l'heure de l'alerte = le code qui tournait quand la panne est apparue."""
    ok = [c for c in world.commits.values() if c["ts"] <= alert["ts"]] or list(world.commits.values())
    return max(ok, key=lambda c: c["ts"])["sha"]


def extract_state(repo, sha, dest):
    z = gitb(repo, "archive", "--format=zip", sha)
    if z.returncode: raise RuntimeError(z.stderr.decode("utf-8", "replace"))
    zipfile.ZipFile(io.BytesIO(z.stdout)).extractall(dest)


def run_monitor(sandbox, obs, run_id="a2"):
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}              # jamais de .pyc périmé dans le bac à sable
    p = subprocess.run([sys.executable, str(BASE / "monitor.py"), "check", str(sandbox), str(obs), run_id],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, env=env)
    lines = [l for l in p.stdout.strip().splitlines() if l.startswith("{")]
    if not lines: return dict(alerts=[], metrics={}, error=(p.stderr or "pas de sortie")[-300:])
    return json.loads(lines[-1])


def checks_of(res): return {a["check"] for a in res.get("alerts", [])}


def _norm(b): return b.replace(b"\r\n", b"\n")


def _three_way(cur, after, before):
    """Annule les changements du commit dans un fichier qui a évolué depuis (fusion à 3 voies : base = après le commit, autre = avant).
    `git merge-file` travaille sur des fichiers explicites : il ne dépend pas du dossier courant (contrairement à `git apply`)."""
    d = Path(tempfile.mkdtemp(prefix="mf_"))
    try:
        for name, b in (("cur", cur), ("base", after), ("other", before)): (d / name).write_bytes(_norm(b))
        r = subprocess.run(["git", "merge-file", "-p", "--quiet", "cur", "base", "other"], cwd=d, capture_output=True)
        if r.returncode != 0: return None                      # conflit (>0) ou erreur (<0)
        return r.stdout.replace(b"\n", b"\r\n") if b"\r\n" in cur else r.stdout
    finally:
        shutil.rmtree(d, ignore_errors=True)


def apply_revert(sandbox, repo, sha):
    """Annule le commit, fichier par fichier, avec les contenus EXACTS du dépôt (pas de `git apply` : il peut répondre « succès » sans rien modifier
    quand le dossier de test est dans un dépôt git). Insensible aux fins de ligne Windows/Linux. Vérifie qu'au moins un fichier a vraiment changé."""
    names = [f for f in gits(repo, "show", "--format=", "--name-only", sha).split() if f]
    if not names: return False, "le commit ne modifie aucun fichier"
    writes = []
    for f in names:
        p = safe_path(sandbox, f)
        if p is None: return False, f"chemin hors dépôt : {f}"
        after, before = gitb(repo, "show", f"{sha}:{f}"), gitb(repo, "show", f"{sha}^:{f}")
        a_ok, b_ok = after.returncode == 0, before.returncode == 0
        cur = p.read_bytes() if p.is_file() else None
        crlf = cur is not None and b"\r\n" in cur
        if not a_ok:                                            # le commit a supprimé ce fichier : on le restaure
            if cur is not None: return False, f"{f} existe à nouveau : conflit"
            writes.append((p, before.stdout)); continue
        if cur is None: return False, f"{f} est absent du code à l'heure de l'alerte"
        if _norm(cur) == _norm(after.stdout):                   # inchangé depuis le commit : restauration directe
            new = None if not b_ok else (_norm(before.stdout).replace(b"\n", b"\r\n") if crlf else before.stdout)
        elif b_ok:                                              # modifié depuis : fusion à 3 voies
            new = _three_way(cur, after.stdout, before.stdout)
            if new is None: return False, f"{f} : conflit avec des commits ultérieurs (annulation automatique impossible)"
        else:
            return False, f"{f} créé par le commit puis modifié depuis : conflit"
        writes.append((p, new))
    changed = False
    for p, new in writes:
        old = p.read_bytes() if p.is_file() else None
        if new is None: p.unlink(missing_ok=True)
        else: p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(new)
        changed = changed or old != new
    return (True, "") if changed else (False, "l'annulation n'a modifié aucun fichier (déjà annulé ?)")


def safe_path(sandbox, rel):
    p = (Path(sandbox) / rel).resolve()
    return p if str(p).startswith(str(Path(sandbox).resolve())) and not rel.startswith(("/", "\\")) else None


def apply_edits(sandbox, edits):
    """Blocs chercher/remplacer : 'old' doit exister EXACTEMENT une fois (plus robuste qu'un diff écrit par un LLM)."""
    for e in edits:
        p = safe_path(sandbox, e["file"])
        if p is None or not p.is_file(): return False, f"fichier introuvable ou hors dépôt : {e['file']}"
        txt = p.read_bytes().decode("utf-8")
        n = txt.count(e["old"])
        if n != 1: return False, f"bloc 'old' trouvé {n} fois dans {e['file']} (il doit l'être exactement 1 fois)"
        p.write_bytes(txt.replace(e["old"], e["new"]).encode("utf-8"))
    return True, ""


def make_diff(base, work, files):
    out = []
    for f in sorted(set(files)):
        a, b = Path(base) / f, Path(work) / f
        ta = a.read_bytes().decode("utf-8", "replace").splitlines(keepends=True) if a.is_file() else []
        tb = b.read_bytes().decode("utf-8", "replace").splitlines(keepends=True) if b.is_file() else []
        out += difflib.unified_diff(ta, tb, f"a/{f}", f"b/{f}")
    return "".join(l if l.endswith("\n") else l + "\n" for l in out)


def changed_lines(diff):
    return sum(1 for l in diff.splitlines() if l[:1] in "+-" and not l.startswith(("+++", "---")))


# ----------------------------------------------------------------------------- RAG correctifs (étape 3)
def learned_path(obs): return Path(obs) / "agent2_memory.jsonl"


def load_learned(obs):
    p = learned_path(obs)
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()] if p.exists() else []


def rag_fixes(world, alert, obs):
    past = world.memory(alert) if alert["alert_id"] != "CUSTOM" else []
    kb = world.kb_search(alert)
    mem = [m for m in load_learned(obs) if m["alert_id"] != alert["alert_id"] and m.get("verified")]
    learned = []
    if mem:
        S = world.emb.encode([m["alert_text"] for m in mem]) @ world.emb.encode([alert["text"]])[0]
        learned = [(mem[j], float(S[j])) for j in S.argsort()[::-1][:2] if S[j] > 0.15]
    return dict(past=past, kb=kb, learned=learned)


# ----------------------------------------------------------------------------- stratégie (LLM, étape 4)
PLAN_SYSTEM = """You are a senior SRE fixing a production regression in an MLOps service.
You receive the ALERT, the FAILURE TYPE, the SUSPECT commit found by a diagnosis agent (full diff), the CURRENT content of the files it touched,
LATER commits touching the same files (revert may conflict), PAST FIXES from this project, and GENERAL KNOWLEDGE from other projects.
Choose ONE strategy:
- "revert": undo the suspect commit entirely. Safest when the commit only introduced the regression.
- "targeted": a minimal edit that removes the regression and keeps the commit's legitimate intent. Use it when the commit mixes useful changes, or when a revert would conflict with later commits.
Rules:
- Smallest possible change. Never touch secrets, CI files or files not shown. Never invent files or code that is not in CURRENT FILES.
- "edits" are search/replace blocks: {"file": relative path, "old": exact text that occurs EXACTLY ONCE in the current file, "new": replacement}. For "revert", edits must be [].
- GENERAL KNOWLEDGE entries come from other projects: use them to understand the usual fix, never copy code blindly.
Output JSON only: {"strategy": "revert"|"targeted", "justification": str, "edits": [{"file": str, "old": str, "new": str}], "commit_message": str, "risk": "low"|"medium"|"high"}"""


def build_plan_prompt(alert, kind, diag, sus, patch_txt, files_now, later, rag, feedback=None):
    p = [f"ALERT ({alert['ts']:%Y-%m-%d %H:%M}): {alert['text']}", f"FAILURE TYPE: {kind_label(kind)}",
         f"DIAGNOSIS AGENT SAYS (confidence {diag.get('suspicion_score', '?')}): {diag.get('reason', '')}",
         f"\nSUSPECT COMMIT {sus['sha']} by {sus['author']}: {sus['message']}\n{patch_txt[:6000]}", "\nCURRENT FILES:"]
    p += [f"--- {f}\n{t[:3000]}" for f, t in files_now.items()]
    p.append("\nLATER COMMITS TOUCHING THE SAME FILES: " + (", ".join(f"{c['sha']} ({c['message']})" for c in later) or "none"))
    p.append("\nPAST FIXES:")
    p += [f"- alert: {m['alert'][:120]} | culprit: {m['commit']['message']} | fix: {m['fix']}" for m, _ in rag["past"]]
    p += [f"- alert: {m['alert_text'][:120]} | strategy: {m['strategy']} | fix: {m['fix_summary']}" for m, _ in rag["learned"]]
    if not (rag["past"] or rag["learned"]): p.append("- none")
    p.append("\nGENERAL KNOWLEDGE (other projects):")
    p += [f"- Q: {e['question'][:150]} | A: {e['explanation_and_fix'][:500]}" for e, _ in rag["kb"]] or ["- none"]
    if feedback: p.append(f"\nFEEDBACK ON YOUR PREVIOUS ATTEMPT: {feedback}\nPropose a different, corrected plan.")
    return "\n".join(p)


def parse_plan(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    try: d = json.loads(m.group(0))
    except (AttributeError, json.JSONDecodeError): return None
    if d.get("strategy") not in ("revert", "targeted"): return None
    ed = [dict(file=str(e["file"]), old=str(e["old"]), new=str(e["new"])) for e in d.get("edits") or []
          if isinstance(e, dict) and {"file", "old", "new"} <= set(e)]
    if d["strategy"] == "targeted" and not ed: return None
    return dict(strategy=d["strategy"], justification=str(d.get("justification", "")), edits=ed,
                commit_message=str(d.get("commit_message", "")), risk=str(d.get("risk", "medium")))


def revert_plan(kind, sus, why):
    return dict(strategy="revert", edits=[], risk="low", justification=why,
                commit_message=f'Revert "{sus["message"]}"')


# ----------------------------------------------------------------------------- agent
def run_agent2(world, repo, obs, diag, approve=False, allow_llm=True, max_repairs=1, max_suspects=3, on_step=None):
    repo, obs = Path(repo), Path(obs)
    steps, tmp = [], Path(tempfile.mkdtemp(prefix="agent2_"))
    api0, hit0 = dso3.stats["api_requests"], dso3.stats["cache_hits"]
    use_llm = allow_llm and dso3.BACKEND != "stub"

    def emit(i, title, status, summary, **data):
        steps.append(dict(id=i, title=title, status=status, summary=summary, data=data))
        if on_step: on_step(steps)

    def finish(status, verdict, **kw):
        shutil.rmtree(tmp, ignore_errors=True)
        usage = dict(backend=dso3.BACKEND if use_llm else ("stub" if dso3.BACKEND == "stub" else "désactivé"),
                     llm_requests=dso3.stats["api_requests"] - api0, cache_hits=dso3.stats["cache_hits"] - hit0)
        return dict(status=status, verdict=verdict, steps=steps, usage=usage, **kw)

    # ---- 1. garde-fou
    route = diag["routing_hint"]
    if diag.get("alert_id") and diag["alert_id"] != "CUSTOM":
        alert = next(a for a in world.alerts if a["alert_id"] == diag["alert_id"])
    else:
        alert = dict(alert_id="CUSTOM", ts=max(c["ts"] for c in world.commits.values()) + timedelta(minutes=1), service="api", text=diag["alert_text"])
    if route == "escalade avec ticket":
        emit(1, "Garde-fou", "stop", f"Confiance trop faible ({diag['suspicion_score']:.0%}) : l'agent ne tente aucune correction.")
        return finish("ticket", "🔴 Escalade : ticket créé pour une analyse humaine.",
                      pr=dict(title=f"[Ticket] {alert['text'][:70]}", body=f"Diagnostic non fiable (confiance {diag['suspicion_score']:.0%}).\nSuspect : {diag['suspect_commit']} — {diag['message']}\nRaison : {diag['reason']}"))
    if route == "approbation humaine" and not approve:
        emit(1, "Garde-fou", "wait", f"Confiance moyenne ({diag['suspicion_score']:.0%}) : une personne doit valider avant de continuer.")
        return finish("waiting_approval", "🟠 En attente de votre validation.")
    emit(1, "Garde-fou", "ok", f"Confiance {diag['suspicion_score']:.0%} → " + ("correction automatique autorisée." if route == "automatique" else "validé par une personne."))

    kind = classify(alert["text"])
    base_sha = base_state_sha(world, alert)
    base_dir = tmp / "base"; extract_state(repo, base_sha, base_dir)
    before = run_monitor(base_dir, obs)
    reproduced = kind in checks_of(before)

    suspects = ([diag["suspect_commit"]] + [t["sha"] for t in diag["top3"] if t["sha"] != diag["suspect_commit"]])[:max_suspects]
    suspects = [s for s in suspects if s in world.commits]
    final = None
    for rank, sha in enumerate(suspects):
        sus = world.commits[sha]; tag = f" — commit {sha}" + (f" (suspect n°{rank + 1})" if rank else "")
        # ---- 2. compréhension
        patch = gitb(repo, "show", "--format=", sha).stdout
        patch_txt = patch.decode("utf-8", "replace")
        files = [f for f in sus["files"]]
        later = [c for c in world.commits.values() if c["ts"] > sus["ts"] and c["ts"] <= alert["ts"] and set(c["files"]) & set(files) and c["sha"] != sha]
        emit(2, "Compréhension" + tag, "ok", f"Panne : {kind_label(kind)} · {len(files)} fichier(s) · {changed_lines(patch_txt)} ligne(s) modifiée(s) · "
             + (f"⚠️ {len(later)} commit(s) ultérieur(s) sur les mêmes fichiers" if later else "aucun commit ultérieur sur ces fichiers"),
             files=files, diff=patch_txt, later=[c["sha"] for c in later])
        # ---- 3. RAG correctifs
        rag = rag_fixes(world, alert, obs)
        emit(3, "RAG correctifs" + tag, "ok", f"{len(rag['past'])} incident(s) passé(s) · {len(rag['learned'])} correctif(s) appris par l'agent · {len(rag['kb'])} cas Stack Exchange",
             past=[m["fix"] for m, _ in rag["past"]], learned=[m["fix_summary"] for m, _ in rag["learned"]], kb=[e["question"] for e, _ in rag["kb"]])
        # ---- 4 + 5. stratégie puis vérification (avec auto-réparation et repli sur le revert)
        files_now = {f: (base_dir / f).read_bytes().decode("utf-8", "replace") for f in files if (base_dir / f).is_file()}
        if use_llm and rank == 0:
            plan = parse_plan(dso3.call_llm(PLAN_SYSTEM, build_plan_prompt(alert, kind, diag, sus, patch_txt, files_now, later, rag)))
            src = "LLM" if plan else None
            if not plan: plan = revert_plan(kind, sus, "Réponse du LLM inexploitable : repli sur l'annulation du commit.")
        else:
            why = (f"Le commit {sha} introduit la régression « {kind_label(kind)} » : l'annuler est la correction la plus sûre."
                   + (" (LLM simulé)" if dso3.BACKEND == "stub" else " (LLM désactivé : correctif déterministe, gratuit)" if rank == 0 else " (suspect de repli : correctif déterministe)"))
            plan, src = revert_plan(kind, sus, why), "règles"
        emit(4, "Stratégie" + tag, "ok", f"{'🧠 LLM' if src == 'LLM' else '⚙️ ' + (src or 'règles')} → {plan['strategy'].upper()} · risque {plan['risk']}",
             justification=plan["justification"])

        tried, repairs, success = [], 0, None
        while True:
            work = tmp / f"work{rank}_{len(tried)}"; shutil.copytree(base_dir, work, ignore=shutil.ignore_patterns("__pycache__"))
            if plan["strategy"] == "revert": ok, err = apply_revert(work, repo, sha); touched = files
            else: ok, err = apply_edits(work, plan["edits"]); touched = [e["file"] for e in plan["edits"]]
            after = run_monitor(work, obs) if ok else None
            resolved = bool(ok and reproduced and kind not in checks_of(after) and checks_of(after) <= checks_of(before))
            diff = make_diff(base_dir, work, touched) if ok else ""
            tried.append(dict(strategy=plan["strategy"], ok=ok, err=err, resolved=resolved))
            ev = (f"{plan['strategy']} appliqué" if ok else f"échec d'application : {err}")
            if ok: ev += (" · ✅ alerte disparue, aucune nouvelle alerte" if resolved else " · ❌ l'alerte persiste ou une nouvelle est apparue" if reproduced else " · ⚠️ alerte non reproduite : vérification impossible")
            emit(5, "Vérification en bac à sable" + tag, "ok" if resolved else "warn",
                 f"Avant : {sorted(checks_of(before)) or 'aucune alerte'} → Après : {sorted(checks_of(after)) if ok else '—'} · {ev}",
                 before=before, after=after)
            if resolved:
                success = dict(plan=plan, diff=diff, after=after, files=touched, sha=sha); break
            if ok and not reproduced: break                                  # rien à confirmer : inutile d'insister
            if plan["strategy"] == "targeted" and use_llm and repairs < max_repairs:
                repairs += 1
                fb = err or f"Patch applied but checks after = {sorted(checks_of(after))} (alert kind '{kind}' must disappear, no new alerts)."
                new = parse_plan(dso3.call_llm(PLAN_SYSTEM, build_plan_prompt(alert, kind, diag, sus, patch_txt, files_now, later, rag, feedback=fb)))
                emit(4, "Auto-réparation" + tag, "warn", "Le LLM reçoit le résultat des contrôles et propose un nouveau correctif." if new else "Réponse inexploitable : repli sur le revert.")
                plan = new or revert_plan(kind, sus, "Repli : annulation du commit après échec du correctif ciblé.")
                continue
            if plan["strategy"] == "targeted" and not any(t["strategy"] == "revert" for t in tried):
                plan = revert_plan(kind, sus, "Repli : annulation du commit après échec du correctif ciblé.")
                emit(4, "Repli" + tag, "warn", "Le correctif ciblé a échoué : on tente l'annulation complète (gratuit).")
                continue
            break
        if success: final = success; break
        if reproduced and any(t["ok"] for t in tried):
            emit(5, "Confirmation causale" + tag, "warn", f"Annuler {sha} ne fait pas disparaître l'alerte : ce n'est probablement PAS la cause → suspect suivant de l'agent 1.")

    # ---- 6. sécurité
    if not final:
        emit(6, "Garde-fous de sécurité", "stop", "Aucun correctif vérifié : l'agent ne propose rien d'automatique.")
        evidence = "Alerte non reproduite en bac à sable (vérification impossible)." if not reproduced else f"Aucun des {len(suspects)} suspect(s) n'a résolu l'alerte une fois annulé."
        return finish("unverified", "❌ Aucun correctif vérifié : escalade humaine.", kind=kind, reproduced=reproduced,
                      pr=dict(title=f"[Ticket] {alert['text'][:70]}", body=f"{evidence}\nDiagnostic agent 1 : {diag['suspect_commit']} — {diag['reason']}"))
    diff = final["diff"]
    forb = [f for f in final["files"] if any(f == x or f.startswith(x) for x in FORBIDDEN)]
    guard = [("Aucun fichier sensible touché (secrets, CI)", not forb, ", ".join(forb)),
             (f"Patch petit (≤ {MAX_CHANGED_LINES} lignes)", changed_lines(diff) <= MAX_CHANGED_LINES, f"{changed_lines(diff)} ligne(s)"),
             ("Alerte reproduite puis résolue en bac à sable", True, ""),
             ("Aucune nouvelle alerte après correction", True, "")]
    guard_ok = all(g[1] for g in guard)
    emit(6, "Garde-fous de sécurité", "ok" if guard_ok else "warn", " · ".join(("✅ " if g[1] else "⚠️ ") + g[0] for g in guard))

    # ---- 7. livraison + apprentissage
    sus = world.commits[final["sha"]]; plan = final["plan"]
    fix_summary = f"{plan['strategy']} de « {sus['message']} »" if plan["strategy"] == "revert" else plan["justification"][:160]
    pr = dict(title=f"fix({kind}): {plan['commit_message'] or fix_summary}"[:100],
              body=(f"## Cause\n{kind_label(kind)} — commit `{final['sha']}` « {sus['message']} » ({sus['author']}).\n{diag['reason']}\n\n"
                    f"## Correctif ({plan['strategy']})\n{plan['justification']}\n\n"
                    f"## Vérification\nAlerte reproduite sur le code de l'heure de l'alerte, correctif appliqué, contrôles relancés : "
                    f"avant `{sorted(checks_of(before))}` → après `{sorted(checks_of(final['after']))}`.\n"
                    f"Métriques avant : `{before.get('metrics')}` · après : `{final['after'].get('metrics')}`\n\n## Risque\n{plan['risk']}"))
    learned = False
    if alert["alert_id"] != "CUSTOM":
        mem = [m for m in load_learned(obs) if m["alert_id"] != alert["alert_id"]]
        mem.append(dict(alert_id=alert["alert_id"], alert_text=alert["text"], failure_type=kind, strategy=plan["strategy"],
                        fix_summary=fix_summary, verified=True, culprit_message=sus["message"]))
        learned_path(obs).write_text("\n".join(json.dumps(m, ensure_ascii=False) for m in mem) + "\n", encoding="utf-8"); learned = True
        try:
            import db
            db.save_agent2_learning(
                alert_id=alert["alert_id"],
                alert_text=alert["text"],
                failure_type=kind,
                strategy=plan["strategy"],
                fix_summary=fix_summary,
                culprit_sha=final["sha"],
                culprit_message=sus["message"],
                diff_applied=diff,
                verified=True
            )
        except Exception:
            pass
    emit(7, "Livraison & apprentissage", "ok", "Patch + description de PR prêts · " + ("cas ajouté à la mémoire de l'agent." if learned else "alerte libre : rien mémorisé."))
    ready = guard_ok and route == "automatique"
    verdict = "✅ Correction vérifiée, prête à appliquer automatiquement." if ready else "🟠 Correction vérifiée : à faire relire avant application."
    return finish("ready" if ready else "needs_review", verdict, kind=kind, reproduced=reproduced, strategy=plan["strategy"], suspect_used=final["sha"],
                  rank_used=suspects.index(final["sha"]) + 1, diff=diff, before=before, after=final["after"], guard=guard, pr=pr, justification=plan["justification"], learned=learned)


# ----------------------------------------------------------------------------- évaluation sans LLM
def evaluate(world, repo, obs, n=5):
    """Pour N incidents : (a) l'alerte est-elle reproduite ? (b) annuler le VRAI coupable la résout-il ? (c) annuler un MAUVAIS commit est-il détecté (alerte qui persiste) ?
    La colonne « Détail » dit EXACTEMENT pourquoi quand quelque chose échoue."""
    repo, obs, rows, tmp = Path(repo), Path(obs), [], Path(tempfile.mkdtemp(prefix="agent2_eval_"))
    incs = list(world.incidents.values())[-n:] if n else list(world.incidents.values())
    for i in incs:
        a = next(x for x in world.alerts if x["alert_id"] == i["alert_id"]); kind = classify(a["text"])
        base = tmp / "base"; shutil.rmtree(base, ignore_errors=True); extract_state(repo, base_state_sha(world, a), base)
        before = run_monitor(base, obs); repro = kind in checks_of(before)

        def revert_resolves(sha):
            w = tmp / "w"; shutil.rmtree(w, ignore_errors=True); shutil.copytree(base, w, ignore=shutil.ignore_patterns("__pycache__"))
            ok, err = apply_revert(w, repo, sha)
            if not ok: return None, f"échec d'application : {err}"
            after = run_monitor(w, obs)
            if after.get("error"): return None, f"contrôles en erreur : {after['error']}"
            return kind not in checks_of(after), f"alertes après : {sorted(checks_of(after)) or 'aucune'}"
        good, why = revert_resolves(i["culprit_sha"])
        cands = [c for c in dso3.candidates(world.commits, a) if c["sha"] != i["culprit_sha"]]
        wrong, _ = revert_resolves(max(cands, key=lambda c: c["ts"])["sha"]) if cands else (None, "")
        rows.append({"Alerte": a["alert_id"], "Type": kind_label(kind), "Alerte reproduite": repro,
                     "Revert du vrai coupable résout": bool(good), "Revert d'un mauvais commit détecté": (None if wrong is None else not wrong),
                     "Détail (vrai coupable)": f"avant : {sorted(checks_of(before)) or 'aucune'} · {why}"})
    shutil.rmtree(tmp, ignore_errors=True)
    return rows


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--workdir", default="ws50"); ap.add_argument("--kb", default="kb_errors.jsonl")
    ap.add_argument("--eval", action="store_true"); ap.add_argument("--n", type=int, default=5)
    a = ap.parse_args(); wd = BASE / a.workdir; kb = BASE / a.kb
    w = dso3.World(wd, kb if kb.exists() else None)
    rows = evaluate(w, wd / "mlservice", wd / "obs", a.n)
    for r in rows: print(r)
    n = len(rows); f = lambda k: sum(1 for r in rows if r[k]) 
    print(f"\nReproduite {f('Alerte reproduite')}/{n} · revert du vrai coupable résout {f('Revert du vrai coupable résout')}/{n} · mauvais commit détecté {f('Revert d' + chr(39) + 'un mauvais commit détecté')}/{n}")
