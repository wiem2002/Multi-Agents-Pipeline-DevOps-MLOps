#!/usr/bin/env python3
"""DSO 3 — corrélation commit -> production (RAG + LLM + prompt engineering), appliquée à la simulation.

Lit : le dépôt git (messages, fichiers, diffs réels) + obs/events.jsonl (déploiements, alertes) + obs/incidents.json (post-mortems).
LLM : Claude si ANTHROPIC_API_KEY est défini, sinon un stub déterministe (hors ligne).
"""
import argparse, json, math, os, random, re, subprocess, sys, time, hashlib
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
import numpy as np
from pydantic import BaseModel, Field, ValidationError
from sklearn.feature_extraction.text import TfidfVectorizer

CFG = dict(window_hours=24, top_k=None, top_m=2, top_kb=2, kb_path=None, w_mem=0.5, n_samples=3, temperature=0.4, llm_model="claude-sonnet-4-6")
FMT = "%Y-%m-%dT%H:%M:%SZ"
ts_of = lambda s: datetime.strptime(s, FMT)


# ------------------------------------------------------------------ 1. données réelles (git + événements)
def git(repo, *a):
    return subprocess.run(["git", *a], cwd=repo, capture_output=True, text=True, check=True).stdout

def load_world(work):
    obs = work / "obs"
    repo = Path((obs / "repo_path.txt").read_text().strip()) if (obs / "repo_path.txt").exists() else work / "mlservice"   # dépôt réel (mine_reverts.py) ou simulé
    events = [json.loads(l) for l in (obs / "events.jsonl").read_text().splitlines()]
    commits = {}
    for e in events:
        if e["kind"] != "deployment": continue
        sha = e["commit"]
        diff = git(repo, "show", "--format=", "--unified=0", sha)
        lines = [l for l in diff.splitlines() if l and l[0] in "+-" and not l.startswith(("+++", "---"))]
        commits[sha] = dict(sha=sha, ts=ts_of(e["ts"]), message=e["payload"], diff="\n".join(lines)[:20000],
                            files=git(repo, "show", "--format=", "--name-only", sha).split()[:40],
                            author=git(repo, "show", "-s", "--format=%an", sha).strip())
    alerts = [dict(alert_id=e["alert_id"], ts=ts_of(e["ts"]), service=e["service"], text=e["payload"])
              for e in events if e["kind"] == "alert"]
    incidents = {i["alert_id"]: i for i in json.load(open(obs / "incidents.json"))}
    return commits, alerts, incidents


# ------------------------------------------------------------------ 2. traçabilité + fenêtre temporelle
def candidates(commits, alert):
    lo = alert["ts"] - timedelta(hours=CFG["window_hours"])
    out = [dict(c, minutes_before=int((alert["ts"] - c["ts"]).total_seconds() // 60))
           for c in commits.values() if lo <= c["ts"] <= alert["ts"]]
    return sorted(out, key=lambda c: c["ts"])


# ------------------------------------------------------------------ 3. embeddings + base vectorielle
doc = lambda c: f"{c['message']} | files: {', '.join(c['files'])} | {c['diff']}"

class Embedder:
    def __init__(self, corpus):
        self.backend = "tfidf"
        try:
            from sentence_transformers import SentenceTransformer
            self.m, self.backend = SentenceTransformer("BAAI/bge-small-en-v1.5"), "bge-small-en-v1.5"
        except Exception:
            self.v = TfidfVectorizer(token_pattern=r"[A-Za-z_][A-Za-z0-9_\.\-]+", ngram_range=(1, 2), sublinear_tf=True).fit(corpus)
    def encode(self, texts):
        X = self.v.transform(texts).toarray() if self.backend == "tfidf" else self.m.encode(list(texts), normalize_embeddings=True)
        n = np.linalg.norm(X, axis=1, keepdims=True); n[n == 0] = 1
        return X / n


# ------------------------------------------------------------------ 4. RAG
class World:
    def __init__(self, work, kb_path=None):
        self.commits, self.alerts, self.incidents = load_world(work)
        self.kb = [json.loads(l) for l in open(kb_path, encoding="utf-8")] if kb_path and Path(kb_path).exists() else []
        kb_text = [f"{e['signature']} {e['question']}" for e in self.kb]
        self.emb = Embedder([doc(c) for c in self.commits.values()] + [a["text"] for a in self.alerts] + kb_text)
        self.vec = dict(zip(self.commits, self.emb.encode([doc(c) for c in self.commits.values()])))
        self.kb_vec = self.emb.encode(kb_text) if self.kb else None

    def kb_search(self, alert, k=None):
        """Base d'erreurs EXTERNE (Stack Exchange) : que signifie ce type d'erreur, quel correctif en général ? Indépendante de la simulation."""
        if not self.kb: return []
        S = self.kb_vec @ self.emb.encode([alert["text"]])[0]
        return [(self.kb[j], float(S[j])) for j in np.argsort(-S)[:k or CFG["top_kb"]] if S[j] > 0]

    def memory(self, alert):
        """Incidents déjà RÉSOLUS avant l'alerte : seul historique légitimement connu (pas de fuite de vérité terrain)."""
        past = [i for i in self.incidents.values() if ts_of(i["ts_fix"]) < alert["ts"]]
        if not past: return []
        texts = {a["alert_id"]: a["text"] for a in self.alerts}
        S = self.emb.encode([texts[i["alert_id"]] for i in past]) @ self.emb.encode([alert["text"]])[0]
        best = [j for j in np.argsort(-S)[:CFG["top_m"]] if S[j] > 0.05]      # on n'injecte pas d'incidents sans rapport avec l'alerte
        if not best: return []
        return [(dict(incident=past[j]["incident"], alert=texts[past[j]["alert_id"]], commit=self.commits[past[j]["culprit_sha"]],
                      fix=f"Reverted: {past[j]['root_cause']}"), float(S[j])) for j in best]

    def retrieve(self, alert, top_k=None, use_memory=True):
        """Renvoie (candidats pour le prompt, mémoire RAG, classement par similarité).
        top_k=None : TOUS les candidats de la fenêtre vont au LLM (le RAG n'est qu'un contexte, jamais un filtre)."""
        cands = candidates(self.commits, alert)
        V = np.vstack([self.vec[c["sha"]] for c in cands])
        s_alert = V @ self.emb.encode([alert["text"]])[0]
        mem = self.memory(alert) if use_memory else []
        s_mem = np.zeros(len(cands))
        if mem:
            M = self.emb.encode([doc(m["commit"]) for m, _ in mem]); w = np.array([s for _, s in mem])
            s_mem = ((V @ M.T) * w).max(axis=1)
        score = (1 - CFG["w_mem"]) * s_alert + CFG["w_mem"] * s_mem if mem else s_alert
        order = np.argsort(-score)
        ranked = [dict(cands[i], retrieval_score=float(score[i])) for i in order]
        k = top_k or CFG["top_k"]
        kept = sorted(ranked[:k] if k else ranked, key=lambda c: c["ts"])      # plafond optionnel (dépôts réels), ordre chronologique
        return kept, mem, ranked


# ------------------------------------------------------------------ 5. prompt engineering
class Suspect(BaseModel):
    sha: str
    score: float = Field(ge=0, le=1)
    reason: str

class Diagnosis(BaseModel):
    reasoning: str
    suspects: list[Suspect]
    confidence: float = Field(ge=0, le=1)

SCHEMA = """Output schema:
{"reasoning": str, "suspects": [{"sha": str, "score": float, "reason": str}], "confidence": float}"""
ROLE = "You are a senior SRE doing root-cause analysis on a CI/CD + MLOps pipeline.\nYou receive one ALERT, optional GENERAL KNOWLEDGE, SIMILAR PAST INCIDENTS (may be empty) and CANDIDATE COMMITS deployed before the alert.\nRank the candidate commits by how likely each one caused the alert.\n\n"
RULES = """Rules:
- Use ONLY the material provided. Never invent a commit SHA; every SHA in your answer must come from the candidates.
- Link the symptom in the alert to a code path changed in the diff. A commit is suspicious when its diff changes behaviour related to the symptom.
- Commits that only touch docs, README, CI config, comments, formatting, labels or pure renames are unlikely causes.
- A revert commit undoes an earlier change; it is not a new cause unless its diff matches the symptom.
- Deployment time matters, but a later unrelated commit is not more suspicious than an earlier related one.
- Use similar past incidents as evidence of recurring failure patterns, not as proof.
- GENERAL KNOWLEDGE entries come from other projects: use them only to understand what the error usually means and which kind of change usually causes it. Never take a SHA from them.
- Scores are in [0, 1] and do not need to sum to 1. If no commit is plausible, give low scores and low confidence.
- Reason first (max 3 sentences), then rank. Answer with ONE JSON object and nothing else.

Output schema:
{"reasoning": str, "suspects": [{"sha": str, "score": float, "reason": str}], "confidence": float}
"""
EXAMPLES = """Example 1
ALERT: GPU out of memory in container 'trainer' during epoch 1
CANDIDATES: aaa1111 "perf: raise num_workers 2 -> 16, batch_size 32 -> 96" (configs/train.yaml); bbb2222 "docs: fix typo in README" (README.md)
ANSWER: {"reasoning": "An OOM during training points to memory-related settings. aaa1111 triples batch_size and multiplies workers, which raises memory use. bbb2222 only changes documentation.", "suspects": [{"sha": "aaa1111", "score": 0.93, "reason": "batch_size and num_workers increase memory footprint"}, {"sha": "bbb2222", "score": 0.02, "reason": "documentation only"}], "confidence": 0.9}

Example 2
ALERT: pytest: tests/test_cache.py::test_ttl failed (run 12)
CANDIDATES: ccc3333 "refactor: rename cache keys" (src/cache.py, rename only); ddd4444 "chore: bump black to 24.3" (requirements-dev.txt)
ANSWER: {"reasoning": "The failing test targets cache TTL. ccc3333 touches the cache module but is a pure rename. ddd4444 changes a formatter unrelated to runtime behaviour. Evidence is weak for both.", "suspects": [{"sha": "ccc3333", "score": 0.35, "reason": "touches cache code, but rename only"}, {"sha": "ddd4444", "score": 0.08, "reason": "formatter bump"}], "confidence": 0.35}"""

# Variantes de prompt comparées (ablation) : on mesure ce que chaque technique apporte
PROMPTS = {
    "P0_zero_shot": "Rank the candidate commits by likelihood of having caused the alert. Answer with ONE JSON object and nothing else.\n" + SCHEMA,
    "P1_role_rules": ROLE + RULES.split("Output schema")[0] + SCHEMA,
    "P2_fewshot": ROLE + RULES + "\n" + EXAMPLES,          # prompt complet = rôle + règles + schéma + 2 exemples
    "P3_chain_of_thought": ROLE + RULES + "\nChain of Thought Steps:\nStep 1: Symptom & Component Analysis.\nStep 2: Candidate diff inspection against symptom.\nStep 3: Elimination of cosmetic/doc changes.\nStep 4: Final probabilistic scoring.\n\n" + EXAMPLES,
    "P4_opentelemetry_observability": ROLE + "\nOpenTelemetry Rules: Correlate trace spans and metric threshold violations with Git diffs.\n" + RULES + "\n" + EXAMPLES,
}
CFG["prompt"] = "P2_fewshot"
def system_prompt(): return PROMPTS[CFG["prompt"]]

def user_prompt(alert, cands, memory, kb=(), max_diff=500):
    p = [f"ALERT: {alert['text']}", f"SERVICE: {alert['service']}", f"ALERT_TIME: {alert['ts']:%Y-%m-%d %H:%M}", ""]
    if kb:
        p.append("GENERAL KNOWLEDGE (external Q&A about similar errors):")
        for e, sim in kb:
            p += [f"### KNOWLEDGE (similarity {sim:.2f}, category {e['category']})", f"problem: {e['question']}", f"explanation_and_fix: {e['explanation_and_fix'][:400]}"]
        p.append("")
    p.append("SIMILAR PAST INCIDENTS:" if memory else "SIMILAR PAST INCIDENTS: none")
    for m, s in memory:
        c = m["commit"]
        p += [f"### PAST INCIDENT {m['incident']} (similarity {s:.2f})", f"alert: {m['alert']}", f"culprit_message: {c['message']}",
              f"culprit_files: {', '.join(c['files'])}", f"culprit_diff: {c['diff'][:max_diff]}", f"fix: {m['fix']}"]
    p += ["", "CANDIDATE COMMITS:"]
    for c in cands:
        p += [f"### COMMIT {c['sha']}", f"deployed: {c['minutes_before']} min before alert", f"message: {c['message']}",
              f"files: {', '.join(c['files'])}", "diff:", c["diff"][:max_diff]]
    return "\n".join(p + ["", "Return the JSON object now."])


# ------------------------------------------------------------------ 6. LLM (Claude ou stub) + validation + self-consistency
SYMPTOM_AREAS = [(r"ModuleNotFound|ImportError", r"requirements"), (r"latency|p9\d", r"src/preprocess"),
                 (r"OOM|memory", r"configs/"), (r"drift|PSI", r"src/preprocess"), (r"FAILED|pytest", r"tests/")]
SEMANTIC = [(r"ModuleNotFound|ImportError", r"^-\s*(numpy|scikit)"), (r"latency|p9\d", r"for \w+ in|\[\["),
            (r"OOM|memory", r"batch_size|num_workers"), (r"drift|PSI", r"clip\(|min\(axis|max\(axis"), (r"FAILED|pytest", r"random|sleep")]
COSMETIC = re.compile(r"README|architecture|LABEL|bump|style pass|_helper_|gitignore|checkout|logging|learning_rate|test_extra", re.I)
tok = lambda s: {w for w in re.findall(r"[a-z_]{4,}", s.lower())}

def stub_llm(system, user, temperature=0.0):
    """Imite un LLM : connaissances générales symptôme->zone de code, lecture sémantique du diff, mémoire, bruit à T>0."""
    alert = re.search(r"ALERT: ([^\n]+)", user).group(1)
    mem_files = [set(f.split(", ")) for f in re.findall(r"culprit_files: ([^\n]+)", user)]
    blocks = re.findall(r"### COMMIT (\w+)\ndeployed: (\d+) min[^\n]*\nmessage: ([^\n]+)\nfiles: ([^\n]+)\ndiff:\n(.*?)(?=\n### COMMIT|\n\nReturn)", user, re.S)
    out = []
    for sha, mins, msg, files, diff in blocks:
        s, why = 0.05, []
        for ra, rf in SYMPTOM_AREAS:
            if re.search(ra, alert, re.I) and re.search(rf, files): s += 0.3; why.append("symptom matches the changed area")
        for ra, rd in SEMANTIC:
            if re.search(ra, alert, re.I) and re.search(rd, diff, re.M): s += 0.35; why.append("diff changes behaviour related to the symptom")
        if any(set(files.split(", ")) & mf for mf in mem_files): s += 0.15; why.append("same files as a past incident culprit")
        if COSMETIC.search(msg + " " + diff): s -= 0.3; why.append("cosmetic or unrelated change")
        if msg.startswith("Revert"): s -= 0.1; why.append("revert of an earlier change")
        s += 0.03 * math.exp(-int(mins) / 120) + (random.gauss(0, 0.10 * temperature / 0.4) if temperature > 0 else 0)
        out.append((sha, float(np.clip(s, 0.01, 0.99)), "; ".join(why) or "no clear link"))
    out.sort(key=lambda x: -x[1]); top = out[0] if out else ("", 0, "")
    raw = json.dumps({"reasoning": f"Best match is {top[0]}: {top[2]}.", "confidence": round(top[1], 2),
                      "suspects": [{"sha": a, "score": round(b, 2), "reason": c} for a, b, c in out[:5]]})
    return "Sure! " + raw[:-1] if temperature > 0 and random.random() < 0.05 else raw   # 5 % de JSON cassé

def detect_backend():
    if os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"): return "gemini"
    return "claude" if os.getenv("ANTHROPIC_API_KEY") else "stub"
BACKEND = detect_backend()
DEFAULT_MODEL = {"claude": "claude-sonnet-4-6", "gemini": "gemini-3.5-flash", "stub": "stub"}
_gemini_client = None
MODELS_SERVED = set()      # modèle(s) réellement utilisé(s) par l'API (peut différer du nom demandé si c'est un alias)

class QuotaStop(BaseException):
    """Arrêt volontaire : quota journalier atteint ou limite --max-calls. Les réponses déjà obtenues sont dans le cache."""
_cache = None
def _cache_key(system, user):
    return hashlib.sha256(f"{BACKEND}|{CFG['llm_model']}|{system}|{user}".encode()).hexdigest()

def call_llm(system, user, temperature=0.0):
    """Appel LLM avec : cache disque (réponses déterministes, pour reprendre un run interrompu sans repayer), pause anti-limite de débit, et arrêt net si l'API ne répond plus."""
    global _cache
    path = CFG.get("cache_path")
    if path and BACKEND != "stub" and temperature == 0:
        if _cache is None:
            _cache = {}
            if Path(path).exists():
                for l in open(path, encoding="utf-8"):
                    try: e = json.loads(l); _cache[e["k"]] = e["v"]
                    except json.JSONDecodeError: pass
        k = _cache_key(system, user)
        if k in _cache: stats["cache_hits"] += 1; return _cache[k]
    else: k = None
    if CFG.get("sleep") and BACKEND != "stub": time.sleep(CFG["sleep"])
    text = _call_backend(system, user, temperature)
    if text:
        stats["consecutive_fail"] = 0
        if k:
            _cache[k] = text
            with open(path, "a", encoding="utf-8") as f: f.write(json.dumps(dict(k=k, v=text), ensure_ascii=False) + "\n")
    else:
        stats["failed_calls"] += 1; stats["consecutive_fail"] += 1
        if stats["consecutive_fail"] >= 3:
            raise SystemExit("\nARRÊT : l'API ne répond plus (surcharge 503 ou quota 429 dépassé), 3 appels de suite ont échoué.\n"
                             "Les réponses déjà obtenues sont sauvegardées : relancez EXACTEMENT la même commande plus tard (ou avec un autre modèle : voir test_gemini.py)\n"
                             "et elle reprendra là où elle s'est arrêtée, sans repayer les appels déjà faits.")
    return text

def explain_api_error(e):
    """Résumé lisible d'une erreur Gemini : quel quota exactement, et combien de temps attendre."""
    msg = str(e).replace("\n", " ")
    ids = sorted(set(re.findall(r"quotaId['\": ]+([A-Za-z0-9_\-]+)", msg)))
    delay = re.search(r"retryDelay['\": ]+([0-9.]+s)", msg)
    kind = ("PAR JOUR" if any("PerDay" in i for i in ids) else "PAR MINUTE" if any("PerMinute" in i for i in ids) else "")
    lim0 = " | limite = 0 pour ce modèle sur votre offre" if re.search(r"limit['\": ]+0\b", msg) else ""
    return f"{msg[:100]} ... quota: {', '.join(ids) or 'inconnu'} {('(' + kind + ')') if kind else ''}{lim0}" + (f" | attente conseillée {delay.group(1)}" if delay else "")

def _call_backend(system, user, temperature):
    if BACKEND == "claude":
        import anthropic
        r = anthropic.Anthropic().messages.create(model=CFG["llm_model"], max_tokens=1200, temperature=temperature,
                                                  system=system, messages=[{"role": "user", "content": user}])
        return r.content[0].text
    if BACKEND == "gemini":
        global _gemini_client
        from google import genai
        from google.genai import types
        if _gemini_client is None: _gemini_client = genai.Client(api_key=os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"))
        cfg = types.GenerateContentConfig(system_instruction=system, temperature=temperature, max_output_tokens=4096,
                                          response_mime_type="application/json")
        for attempt in range(5):                                                    # nouvel essai (attente 5, 10, 20, 40 s) si surcharge / limite de débit
            if CFG.get("max_calls") and stats["api_requests"] >= CFG["max_calls"]: raise QuotaStop(f"limite --max-calls {CFG['max_calls']} atteinte")
            stats["api_requests"] += 1
            try:
                r = _gemini_client.models.generate_content(model=CFG["llm_model"], contents=user, config=cfg)
                MODELS_SERVED.add(getattr(r, "model_version", None) or CFG["llm_model"]); return r.text or ""
            except Exception as e:
                stats["api_errors"] += 1
                if "PerDay" in str(e):                                              # quota journalier : réessayer ne sert à rien
                    wait = re.search(r"retry in ([0-9hms.]+)", str(e))
                    raise QuotaStop("quota JOURNALIER Gemini atteint" + (f" (se réinitialise dans ~{wait.group(1)[:8]})" if wait else ""))
                if attempt == 4: print(f"  ! erreur API Gemini : {explain_api_error(e)}"); return ""
                time.sleep(5 * 2 ** attempt)
    return stub_llm(system, user, temperature)

stats = defaultdict(int)
def diagnose(alert, cands, memory, temperature=0.0, retries=2, kb=()):
    user, valid = user_prompt(alert, cands, memory, kb), {c["sha"] for c in cands}
    for _ in range(retries + 1):
        stats["calls"] += 1
        m = re.search(r"\{.*\}", call_llm(system_prompt(), user, temperature), re.S)
        try: d = Diagnosis.model_validate(json.loads(m.group(0))); break
        except (AttributeError, json.JSONDecodeError, ValidationError): stats["invalid_json"] += 1
    else: stats["no_answer"] += 1; return None
    kept = [s for s in d.suspects if s.sha in valid]
    stats["suspects"] += len(d.suspects); stats["invented_sha"] += len(d.suspects) - len(kept)
    d.suspects = sorted(kept, key=lambda s: -s.score)
    return d

def self_consistency(alert, cands, memory, kb=()):
    runs = [d for d in (diagnose(alert, cands, memory, CFG["temperature"], kb=kb) for _ in range(CFG["n_samples"])) if d]
    if not runs: return None
    agg = defaultdict(lambda: dict(scores=[], top1=0, reason=""))
    for d in runs:
        for rank, s in enumerate(d.suspects):
            a = agg[s.sha]; a["scores"].append(s.score); a["reason"] = a["reason"] or s.reason; a["top1"] += rank == 0
    ranked = sorted(({"sha": k, "score": round(0.7 * np.mean(v["scores"]) * len(v["scores"]) / len(runs) + 0.3 * v["top1"] / len(runs), 3),
                      "agreement": round(v["top1"] / len(runs), 2), "reason": v["reason"]} for k, v in agg.items()), key=lambda r: -r["score"])
    return dict(suspects=ranked, confidence=ranked[0]["score"], reasoning=runs[0].reasoning)


# ------------------------------------------------------------------ 7. évaluation
RISK = {"requirements": .7, "Dockerfile": .7, "configs/": .7, ".github/": .5, "src/": .6, "tests/": .4, "docs/": .1, "README": .1, ".gitignore": .1}
def manual_rank(world, alert):
    def s(c):
        risk = max([v for k, v in RISK.items() if any(f.startswith(k) for f in c["files"])] or [0.3])
        return 0.5 * math.exp(-c["minutes_before"] / 180) + 0.3 * risk + 0.2 * min((c["diff"].count("\n") + 1) / 10, 1)
    return [c["sha"] for c in sorted(candidates(world.commits, alert), key=s, reverse=True)]

def last_commit_rank(world, alert): return [c["sha"] for c in sorted(candidates(world.commits, alert), key=lambda c: -c["ts"].timestamp())]
def rag_rank(world, alert): return [c["sha"] for c in world.retrieve(alert)[2]]
def _llm(world, alert, use_mem, use_kb, sc=False):
    top, mem, ranked = world.retrieve(alert, use_memory=use_mem)
    kb = world.kb_search(alert) if use_kb else []
    if sc:
        r = self_consistency(alert, top, mem, kb); return [x["sha"] for x in r["suspects"]] if r else []
    d = diagnose(alert, top, mem, kb=kb); return [x.sha for x in d.suspects] if d else []

def llm_norag_rank(world, alert):
    cands = candidates(world.commits, alert)
    if CFG["top_k"] and len(cands) > CFG["top_k"]: cands = cands[-CFG["top_k"]:]           # sans RAG : on ne peut garder que les plus récents
    d = diagnose(alert, cands, []); return [x.sha for x in d.suspects] if d else []
def llm_mem_rank(world, alert): return _llm(world, alert, True, False)
def llm_kb_rank(world, alert): return _llm(world, alert, False, True)
def llm_both_rank(world, alert): return _llm(world, alert, True, True)
def llm_both_sc_rank(world, alert): return _llm(world, alert, True, True, sc=True)

METHODS = {"A1. Dernier commit avant l'alerte": last_commit_rank, "A2. Baseline manuelle (heuristique)": manual_rank,
           "B. RAG seul (similarité)": rag_rank, "C. LLM seul (sans RAG)": llm_norag_rank,
           "D1. LLM + mémoire d'incidents": llm_mem_rank, "D2. LLM + base d'erreurs (KB)": llm_kb_rank,
           "D3. LLM + mémoire + KB": llm_both_rank, "E. D3 + self-consistency": llm_both_sc_rank}

def bootstrap_ci(x, f, n=2000, seed=0):
    rng = np.random.default_rng(seed); x = np.asarray(x)
    v = [f(x[rng.integers(0, len(x), len(x))]) for _ in range(n)]
    return float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))

def main():
    global BACKEND
    if hasattr(sys.stdout, "reconfigure"): sys.stdout.reconfigure(encoding="utf-8")      # accents corrects quand la sortie est redirigée vers un fichier
    ap = argparse.ArgumentParser(); ap.add_argument("--workdir", default="sim_workspace"); ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--window-hours", type=int, default=CFG["window_hours"], help="fenêtre de candidats (24 h simulation ; 72 h pour les dépôts réels)")
    ap.add_argument("--max-candidates", type=int, default=0, help="plafond de commits envoyés au LLM (0 = tous ; ex. 40 pour un dépôt réel). Le RAG choisit les plus pertinents")
    ap.add_argument("--backend", default="auto", choices=["auto", "stub", "claude", "gemini"], help="auto = Gemini si GEMINI_API_KEY, sinon Claude si ANTHROPIC_API_KEY, sinon stub")
    ap.add_argument("--model", default="", help="nom du modèle (défaut : gemini-3.5-flash pour Gemini). Liste : client.models.list()")
    ap.add_argument("--sleep", type=float, default=0.0, help="pause en secondes entre appels LLM (ex: 4 pour une offre gratuite limitée en débit)")
    ap.add_argument("--n-eval", type=int, default=0, help="n'évaluer que les N derniers incidents (0 = tous). La mémoire utilise quand même les incidents précédents")
    ap.add_argument("--max-calls", type=int, default=0, help="s'arrêter proprement après N requêtes API réelles (ex: 18 pour une offre gratuite à 20 requêtes/jour). Relancer la même commande reprend via le cache")
    ap.add_argument("--kb", default="", help="chemin de kb_errors.jsonl (base d'erreurs externe)"); ap.add_argument("--prompt", default=CFG["prompt"], choices=PROMPTS); ap.add_argument("--only", default="", help="sous-chaîne pour filtrer les méthodes, ex: C,D")
    a = ap.parse_args(); CFG["prompt"] = a.prompt; BACKEND = detect_backend() if a.backend == "auto" else a.backend; CFG["llm_model"] = a.model or DEFAULT_MODEL[BACKEND]; CFG["sleep"] = a.sleep; CFG["max_calls"] = a.max_calls; CFG["cache_path"] = str(Path(a.workdir).resolve() / "obs" / f"llm_cache_{BACKEND}.jsonl"); CFG["window_hours"] = a.window_hours; CFG["top_k"] = a.max_candidates or None; random.seed(a.seed); work = Path(a.workdir).resolve()
    W = World(work, a.kb or None)
    print(f"Backend LLM : {BACKEND} ({CFG['llm_model']}) | embeddings : {W.emb.backend} | {len(W.commits)} commits | {len(W.alerts)} alertes | base d'erreurs : {len(W.kb)} entrées\n")

    eval_alerts = [(al, W.incidents[al["alert_id"]]) for al in W.alerts]
    if a.n_eval: eval_alerts = eval_alerts[-a.n_eval:]
    n_cand = [len(candidates(W.commits, al)) for al, _ in eval_alerts]
    print(f"Candidats par alerte (fenêtre {CFG['window_hours']} h) : moy {np.mean(n_cand):.1f}, min {min(n_cand)}, max {max(n_cand)}")
    print("Rappel de la fenêtre :", f"{np.mean([i['culprit_sha'] in {c['sha'] for c in candidates(W.commits, al)} for al, i in eval_alerts]):.0%}")
    print("Rappel du plafond RAG :", f"{np.mean([i['culprit_sha'] in {c['sha'] for c in W.retrieve(al)[0]} for al, i in eval_alerts]):.0%}\n")

    sel = {m: f for m, f in METHODS.items() if not a.only or m.split(".")[0] in a.only.split(",")}
    ranks = {m: [] for m in sel}

    def show(ranks, provisional=False):
        n = min(len(r) for r in ranks.values())
        print(f"Prompt : {CFG['prompt']}" + (f"   *** PROVISOIRE : {n} incidents terminés sur {len(eval_alerts)} ***" if provisional else "") +
              f"\n{'Méthode':36s} top1 [IC95%]       top3  MRR   rangs du coupable (99 = absent)")
        out = {}
        for m, r in ranks.items():
            r = np.array(r[:n]); lo, hi = bootstrap_ci(r, lambda x: (x == 1).mean())
            out[m] = dict(top1=float((r == 1).mean()), top1_ci=[lo, hi], top3=float((r <= 3).mean()), mrr=float((1 / r).mean()), ranks=[int(x) for x in r])
            print(f"{m:36s} {out[m]['top1']:.2f} [{lo:.2f}-{hi:.2f}]  {out[m]['top3']:.2f}  {out[m]['mrr']:.2f}  {out[m]['ranks'] if len(r) <= 12 else '(' + str(len(r)) + ' incidents)'}")
        return out

    stopped = None
    try:
        for al, inc in eval_alerts:
            for m, fn in sel.items():
                r = fn(W, al); ranks[m].append(r.index(inc["culprit_sha"]) + 1 if inc["culprit_sha"] in r else 99)
    except QuotaStop as e:
        stopped = str(e)
    res = show(ranks, provisional=bool(stopped)) if min(len(r) for r in ranks.values()) else {}
    if stopped:
        done = min(len(r) for r in ranks.values())
        print(f"\n⏸  ARRÊT PROPRE : {stopped}.\n   Progression : {done}/{len(eval_alerts)} incidents terminés pour toutes les méthodes ({stats['api_requests']} requêtes API utilisées).\n"
              f"   Les réponses obtenues sont sauvegardées dans {CFG['cache_path']}.\n   Relancez EXACTEMENT la même commande plus tard : elle reprendra sans refaire les appels déjà faits.")
        if MODELS_SERVED: print(f"   Modèle réellement servi : {', '.join(sorted(MODELS_SERVED))}")
        return
    print(f"\nAppels LLM : {stats['calls']} | JSON invalides : {stats['invalid_json']} | SHA inventés : {stats['invented_sha']}/{stats['suspects']} | erreurs API : {stats['api_errors']} | repris du cache : {stats['cache_hits']}")
    if MODELS_SERVED: print(f"Modèle réellement servi par l'API : {', '.join(sorted(MODELS_SERVED))}   (à citer dans le rapport)")
    if stats["no_answer"]: print(f"⚠ {stats['no_answer']} réponses LLM inexploitables (comptées comme ratées, rang 99) : les chiffres sous-estiment le modèle.")

    if a.only: return                                                  # test ciblé : pas d'exemple détaillé (économise des appels)
    al, inc = eval_alerts[-3]                                         # exemple détaillé
    top, mem, _ = W.retrieve(al); r = self_consistency(al, top, mem, W.kb_search(al))
    if not r: print("\n(exemple détaillé indisponible : le LLM n'a pas répondu)"); return
    best = r["suspects"][0]; c = W.commits[best["sha"]]
    route = "automatique" if best["score"] >= .85 else "approbation humaine" if best["score"] >= .5 else "escalade avec ticket"
    print(f"\n{'=' * 78}\nEXEMPLE {al['alert_id']} [{al['ts']:%Y-%m-%d %H:%M}] {al['text']}\n\nTIMELINE")
    for x in candidates(W.commits, al):
        print(f"  {x['ts']:%m-%d %H:%M} {x['sha']} {x['message'][:52]:52s}{'  <-- suspect n°1' if x['sha'] == best['sha'] else ''}")
    print("\nDIFF DU COMMIT SUSPECT\n" + "\n".join("  " + l for l in c["diff"].splitlines()[:6]))
    out = dict(alert_id=al["alert_id"], suspect_commit=best["sha"], author=c["author"], suspicion_score=best["score"], agreement=best["agreement"],
               reason=best["reason"], top3=[s["sha"] for s in r["suspects"][:3]], routing_hint=route, ground_truth_ok=best["sha"] == inc["culprit_sha"])
    print("\nJSON POUR L'AGENT DÉCISION\n" + json.dumps(out, indent=2))
    json.dump(dict(backend=BACKEND, prompt=CFG["prompt"], kb_entries=len(W.kb), n_incidents=len(eval_alerts), metrics=res, example=out), open(work / "obs" / "dso3_results.json", "w"), indent=1)

if __name__ == "__main__":
    main()
