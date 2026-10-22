"""M4 - Docker build optimizer : analyse statique d'un Dockerfile + patch (règles déterministes, style hadolint).
Règles patchées : ordre des couches (manifeste de dépendances copié AVANT le code), apt-get (--no-install-recommends + nettoyage),
pip --no-cache-dir, image de base 'slim'. Signalées seulement : tag latest/absent, multi-stage possible."""
from __future__ import annotations
import difflib, re
from dataclasses import dataclass


@dataclass
class Inst:
    kw: str
    text: str
    stage: int


@dataclass
class Finding:
    rule: str
    message: str
    applied: bool = False
    risk_note: str = ""


def parse(text: str) -> list[Inst]:
    lines, out, i, stage = text.splitlines(), [], 0, -1
    while i < len(lines):
        st = lines[i].strip()
        if not st or st.startswith("#"):
            out.append(Inst("", lines[i], stage)); i += 1; continue
        block = [lines[i]]
        while block[-1].rstrip().endswith("\\") and i + 1 < len(lines):
            i += 1; block.append(lines[i])
        kw = st.split(None, 1)[0].upper()
        stage += kw == "FROM"
        out.append(Inst(kw, "\n".join(block), stage)); i += 1
    return out


def render(insts: list[Inst]) -> str:
    return "\n".join(i.text for i in insts) + "\n"


def flat(i: Inst) -> str:
    return re.sub(r"\\\s*\n\s*", " ", i.text).strip()


DEP_PATTERNS = [  # (regex sur le RUN aplati, fonction -> liste de fichiers à copier d'abord)
    (r"pip3? install[^&|;]*?-r\s+([\w./-]+)", lambda m: [m.group(1)]),
    (r"\bnpm (?:ci|install)\s*(?:--[\w-]+\s*)*(?:&&|;|$)", lambda m: ["package.json", "package-lock.json*"]),
    (r"\byarn (?:install|--frozen-lockfile)", lambda m: ["package.json", "yarn.lock*"]),
    (r"\bpnpm install", lambda m: ["package.json", "pnpm-lock.yaml*"]),
    (r"\bgo mod download\b", lambda m: ["go.mod", "go.sum*"]),
]
NEEDS_SOURCE = re.compile(r"pip3? install[^&|;]*\s(?:-e\s+)?\.(?:\s|$)|setup\.py|pip3? install[^&|;]*-e\s")
NEUTRAL = {"", "ENV", "ARG", "WORKDIR", "LABEL", "EXPOSE"}
SYSTEM_PKG = re.compile(r"(?i)^RUN\s+(?:apt-get|apt|apk|yum|dnf|microdnf)\b")   # n'utilise pas le code applicatif


def analyze_and_patch(text: str, apply: bool = True):
    insts = parse(text)
    findings: list[Finding] = []
    aliases, n_from = set(), 0

    # ---- images de base
    for inst in insts:
        if inst.kw != "FROM":
            continue
        n_from += 1
        m = re.match(r"(?is)FROM\s+(?:--\S+\s+)?(\S+)(?:\s+AS\s+(\S+))?", flat(inst))
        if not m:
            continue
        image, alias = m.group(1), m.group(2)
        if alias: aliases.add(alias.lower())
        if image.lower() == "scratch" or "$" in image or image.lower() in aliases:
            continue
        name, _, tag = image.partition(":")
        if "@" in image:
            continue
        if not tag or tag == "latest":
            findings.append(Finding("base_untagged_or_latest", f"image de base « {image} » non épinglée (reproductibilité, cache)"))
        elif name in ("python", "node") and re.fullmatch(r"\d+(\.\d+){0,2}", tag):
            f = Finding("base_not_slim", f"{image} -> {image}-slim (image plus légère)",
                        risk_note="-slim peut manquer d'outils de compilation (gcc, headers)")
            if apply:
                inst.text = re.sub(rf"(?i)(FROM\s+(?:--\S+\s+)?){re.escape(image)}", rf"\g<1>{image}-slim", inst.text, count=1)
                f.applied = True
            findings.append(f)

    # ---- ordre des couches (par étape)
    for stage in sorted({i.stage for i in insts if i.stage >= 0}):
        idxs = [k for k, i in enumerate(insts) if i.stage == stage]
        workdir = "/"
        for pos, k in enumerate(idxs):
            inst = insts[k]
            if inst.kw == "WORKDIR":
                workdir = flat(inst).split(None, 1)[1].strip()
            if inst.kw != "COPY" or "--from=" in inst.text:
                continue
            toks = [t for t in flat(inst).split()[1:] if not t.startswith("--")]
            if len(toks) < 2 or toks[:-1] not in (["."], ["./"]):
                continue
            dest_ok = toks[-1] in (".", "./") or toks[-1].rstrip("/") == workdir.rstrip("/")
            for k2 in idxs[pos + 1:]:
                run = insts[k2]
                if run.kw != "RUN":
                    if run.kw not in NEUTRAL:
                        break
                    continue
                rf = flat(run)
                hit = next(((mm, fn) for pat, fn in DEP_PATTERNS if (mm := re.search(pat, rf))), None)
                if hit is None:
                    if SYSTEM_PKG.match(rf):
                        continue               # installation de paquets système : indépendante du code
                    break                      # autre RUN : on ne déplace pas (dépendance possible au code)
                files = hit[1](hit[0])
                f = Finding("copy_before_deps", f"COPY . avant l'installation des dépendances : toute modification du code "
                                                f"invalide le cache ({' '.join(files)})")
                unsafe = NEEDS_SOURCE.search(rf) or any(x.startswith("/") or "$" in x for x in files) or not dest_ok
                if unsafe:
                    f.risk_note = "patch non appliqué : l'installation dépend du code source ou chemins non standards"
                elif apply:
                    prep = Inst("COPY", f"COPY {' '.join(files)} ./", stage)
                    new = [x for x in insts if x is not inst]
                    kr = new.index(run)
                    insts[:] = new[:kr] + [prep, run, inst] + new[kr + 1:]
                    f.applied = True
                findings.append(f)
                break
            else:
                continue
            if any(f.rule == "copy_before_deps" for f in findings):
                break

    # ---- RUN : apt-get / pip
    pip_env = bool(re.search(r"PIP_NO_CACHE_DIR", text))
    for inst in insts:
        if inst.kw != "RUN" or inst.text.lstrip().upper().startswith("RUN ["):
            continue
        rf = flat(inst)
        if re.search(r"apt-get\s+(?:-\S+\s+)*install", rf):
            if "--no-install-recommends" not in rf:
                f = Finding("apt_recommends", "apt-get install sans --no-install-recommends (paquets inutiles dans l'image)")
                if apply:
                    inst.text = re.sub(r"(apt-get\s+(?:-\S+\s+)*install)", r"\1 --no-install-recommends", inst.text, count=1)
                    f.applied = True
                findings.append(f)
            if "/var/lib/apt/lists" not in rf:
                f = Finding("apt_no_cleanup", "pas de nettoyage de /var/lib/apt/lists dans la même couche (image plus lourde)")
                if apply:
                    inst.text = inst.text.rstrip() + " \\\n    && rm -rf /var/lib/apt/lists/*"; f.applied = True
                findings.append(f)
        if re.search(r"pip3?\s+install", rf) and "--no-cache-dir" not in rf and not pip_env and "--mount=type=cache" not in rf:
            f = Finding("pip_cache_dir", "pip install sans --no-cache-dir (cache pip embarqué dans l'image)")
            if apply:
                inst.text = re.sub(r"(pip3?\s+install)(?!\s+--no-cache-dir)", r"\1 --no-cache-dir", inst.text)
                f.applied = True
            findings.append(f)

    runs = " ".join(flat(i) for i in insts if i.kw == "RUN")
    if n_from == 1 and re.search(r"build-essential|\bgcc\b|g\+\+|\bcmake\b", runs):
        findings.append(Finding("multistage_possible", "outils de compilation dans l'image finale : un build multi-étapes réduirait la taille"))
    return findings, (render(insts) if apply else text)


def diff(a: str, b: str, name: str = "Dockerfile") -> str:
    return "".join(difflib.unified_diff(a.splitlines(True), b.splitlines(True), f"a/{name}", f"b/{name}"))


def is_valid(original: str, patched: str) -> bool:
    ok = {"FROM", "RUN", "CMD", "LABEL", "MAINTAINER", "EXPOSE", "ENV", "ADD", "COPY", "ENTRYPOINT", "VOLUME", "USER",
          "WORKDIR", "ARG", "ONBUILD", "STOPSIGNAL", "HEALTHCHECK", "SHELL", ""}
    a, b = parse(original), parse(patched)
    return all(i.kw in ok for i in b) and sum(i.kw == "FROM" for i in a) == sum(i.kw == "FROM" for i in b) \
        and [i.kw for i in b if i.kw in ("CMD", "ENTRYPOINT")] == [i.kw for i in a if i.kw in ("CMD", "ENTRYPOINT")]
