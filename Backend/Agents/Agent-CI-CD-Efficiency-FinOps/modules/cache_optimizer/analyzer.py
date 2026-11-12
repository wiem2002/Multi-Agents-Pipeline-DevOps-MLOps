"""M5 - Cache & dependency optimizer : analyse statique d'un workflow GitHub Actions + patch YAML (ruamel : commentaires conservés).

Règles (déterministes) : cache manquant pour pip/npm/yarn/pnpm/maven/gradle, cache Docker (gha) manquant, actions/cache obsolète,
'concurrency' manquant (PR), 'timeout-minutes' manquant, filtre 'paths' absent (information seulement).
Chaque patch peut échouer dans certains dépôts (ex. cache pip sans requirements.txt) : c'est signalé dans 'risk_notes'."""
from __future__ import annotations
import difflib, io, re
from dataclasses import dataclass, field
from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap

_yaml = YAML(typ="rt"); _yaml.preserve_quotes = True; _yaml.width = 4096; _yaml.indent(mapping=2, sequence=2, offset=0)


@dataclass
class Finding:
    rule: str
    job: str
    message: str
    applied: bool = False
    risk_note: str = ""


def _triggers(doc) -> set:
    on = doc.get("on")
    if isinstance(on, str): return {on}
    if isinstance(on, (list, tuple)): return set(on)
    return set(on.keys()) if on else set()


def _runs(job) -> str:
    return "\n".join(str(s.get("run", "")) for s in (job.get("steps") or []) if hasattr(s, "get"))


def _uses(step) -> str:
    return str(step.get("uses", "")) if hasattr(step, "get") else ""


def _with(step) -> CommentedMap:
    if "with" not in step or step["with"] is None:
        step["with"] = CommentedMap()
    return step["with"]


def analyze_and_patch(text: str, apply: bool = True, timeout_min: int | None = None):
    """Retourne (findings, texte_patché). Si apply=False, le texte est inchangé."""
    doc = _yaml.load(text)
    out: list[Finding] = []
    if not hasattr(doc, "get") or not isinstance(doc.get("jobs"), dict):
        return out, text
    trig = _triggers(doc)

    for jname, job in doc["jobs"].items():
        if not hasattr(job, "get"):
            continue
        steps = job.get("steps") or []
        runs = _runs(job)
        uses_all = [_uses(s) for s in steps]
        cache_paths = " ".join(str((st.get("with") or {}).get("path", "")).lower() for st in steps
                               if _uses(st).startswith("actions/cache"))
        uses_uv = any(x.startswith("astral-sh/setup-uv@") for x in uses_all)
        for s in steps:
            u = _uses(s)
            if not u:
                continue
            w = s.get("with") or {}
            # --- Python
            if (u.startswith("actions/setup-python@") and "cache" not in w and not uses_uv and "pip" not in cache_paths
                    and re.search(r"pip3? install|poetry|pipenv", runs)):
                mgr = "poetry" if "poetry" in runs else "pipenv" if "pipenv" in runs else "pip"
                m = re.search(r"-r\s+([\w./-]+\.txt)", runs)
                note = "" if m or mgr != "pip" else "échoue si aucun requirements.txt/pyproject.toml n'existe"
                f = Finding("python_cache_missing", jname, f"setup-python sans cache ({mgr})", False, note)
                before = steps[:steps.index(s)]
                prior = "\n".join(str(x.get("run", "")) + " " + _uses(x) for x in before if hasattr(x, "get"))
                if mgr in ("poetry", "pipenv") and mgr not in prior:
                    f.message += f" ({mgr} doit être installé avant setup-python : patch non appliqué)"
                elif apply:
                    _with(s)["cache"] = mgr
                    if m and mgr == "pip": _with(s)["cache-dependency-path"] = m.group(1)
                    f.applied = True
                out.append(f)
            # --- Node
            elif (u.startswith("actions/setup-node@") and "cache" not in w and not re.search(r"npm|node_modules|yarn|pnpm", cache_paths)
                  and re.search(r"npm (ci|install)|yarn|pnpm", runs)):
                mgr = "pnpm" if "pnpm" in runs else "yarn" if "yarn" in runs else "npm"
                f = Finding("node_cache_missing", jname, f"setup-node sans cache ({mgr})", False, "nécessite un lockfile")
                if mgr == "pnpm" and not any(x.startswith("pnpm/action-setup@") for x in uses_all[:steps.index(s)]):
                    f.message += " (pnpm/action-setup doit précéder setup-node : patch non appliqué)"
                elif apply:
                    _with(s)["cache"] = mgr; f.applied = True
                out.append(f)
            # --- Java
            elif (u.startswith("actions/setup-java@") and "cache" not in w and not re.search(r"\.m2|\.gradle", cache_paths)
                  and re.search(r"mvn|gradle", runs)):
                mgr = "gradle" if "gradle" in runs else "maven"
                f = Finding("java_cache_missing", jname, f"setup-java sans cache ({mgr})")
                if apply: _with(s)["cache"] = mgr; f.applied = True
                out.append(f)
            # --- Docker
            elif u.startswith("docker/build-push-action@") and "cache-from" not in w:
                has_buildx = any(x.startswith("docker/setup-buildx-action@") for x in uses_all)
                f = Finding("docker_cache_missing", jname, "build-push-action sans cache-from/cache-to",
                            risk_note="" if has_buildx else "setup-buildx-action absent : ajouter ce step d'abord (patch non appliqué)")
                if apply and has_buildx:
                    _with(s)["cache-from"] = "type=gha"; _with(s)["cache-to"] = "type=gha,mode=max"; f.applied = True
                out.append(f)
            # --- actions/cache obsolète / clé statique
            elif u.startswith("actions/cache@"):
                if re.match(r"actions/cache@v[12]$", u):
                    f = Finding("old_cache_action", jname, f"{u} obsolète")
                    if apply: s["uses"] = "actions/cache@v4"; f.applied = True
                    out.append(f)
                key = str(w.get("key", ""))
                if "hashFiles" not in key and "${{" not in key:
                    out.append(Finding("static_cache_key", jname, f"clé de cache statique « {key} » : le cache ne sera jamais invalidé"))
        if "timeout-minutes" not in job and "uses" not in job:
            f = Finding("timeout_missing", jname, "pas de timeout-minutes (défaut GitHub : 360 min)")
            if apply and timeout_min:
                job["timeout-minutes"] = int(timeout_min); f.applied = True
            out.append(f)

    if "pull_request" in trig and "concurrency" not in doc:
        f = Finding("concurrency_missing", "(workflow)", "pas de concurrency : les anciens runs de PR ne sont pas annulés",
                    risk_note="annule les runs de PR en cours à chaque nouveau push (les pushes ne sont jamais annulés)")
        if apply:
            c = CommentedMap(); c["group"] = "${{ github.workflow }}-${{ github.event.pull_request.number || github.sha }}"
            c["cancel-in-progress"] = "${{ github.event_name == 'pull_request' }}"
            keys = list(doc.keys()); doc.insert(keys.index("on") + 1 if "on" in keys else 1, "concurrency", c)
            f.applied = True
        out.append(f)
    on = doc.get("on")
    if isinstance(on, dict) and ({"push", "pull_request"} & set(on)) and not any(
            isinstance(on[k], dict) and ("paths" in on[k] or "paths-ignore" in on[k]) for k in ("push", "pull_request") if k in on):
        out.append(Finding("paths_filter_missing", "(workflow)", "aucun filtre paths/paths-ignore (information : non patché, "
                           "risque de checks obligatoires bloqués)"))
    if not apply:
        return out, text
    buf = io.StringIO(); _yaml.dump(doc, buf)
    return out, buf.getvalue()


def diff(a: str, b: str, name: str = "workflow.yml") -> str:
    return "".join(difflib.unified_diff(a.splitlines(True), b.splitlines(True), f"a/{name}", f"b/{name}"))


def is_valid(text: str) -> bool:
    try:
        d = _yaml.load(text); return hasattr(d, "get") and "jobs" in d
    except Exception:
        return False
