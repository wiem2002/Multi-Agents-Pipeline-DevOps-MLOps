"""Générateur d'incidents SYNTHÉTIQUES pour A2 (avec vérité terrain) — sert au fine-tuning et au benchmark.

Chaque scénario = AnomalyEvent (A1) + magasin de preuves horodatées + fenêtre de 300 lignes de logs
cohérente (les LOG-xxx du magasin sont de vraies lignes de la fenêtre) + vérité terrain :
    status ∈ {DIAGNOSIS_PROPOSED, HUMAN_REVIEW, INSUFFICIENT_EVIDENCE}, cause_type, key_evidence.

Familles : DEPENDENCY_CONFLICT, RESOURCE_EXHAUSTION, CODE_REGRESSION, DATA_ISSUE (connues du catalogue
de règles v3) + CONFIG_ERROR (famille ABSENTE du catalogue v3 : teste la généralisation d'un cerveau LLM)
+ AMBIGUOUS (deux causes plausibles → revue humaine attendue) + NO_EVIDENCE.
Des preuves leurres (déploiement trop ancien, métrique normale, log lent) sont ajoutées au hasard.
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta

from a2.fixtures import _normal_lines

SERVICES = ["prediction-api", "fraud-api", "ranking-api", "reco-batch"]
MODELS = {"prediction-api": "churn-xgb", "fraud-api": "fraud-lgbm", "ranking-api": "ranking-lambdamart",
          "reco-batch": "reco-als"}
KNOWN_FAMILIES = ["DEPENDENCY_CONFLICT", "RESOURCE_EXHAUSTION", "CODE_REGRESSION", "DATA_ISSUE"]


def _ts(t0: datetime, minutes: float) -> str:
    return (t0 + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


class _Ids:
    def __init__(self, rng: random.Random) -> None:
        self.rng, self.used = rng, set()

    def new(self, prefix: str) -> str:
        while True:
            i = f"{prefix}-{self.rng.randint(100, 999)}"
            if i not in self.used:
                self.used.add(i)
                return i


# ── variantes par famille : (preuves non-log, lignes de log injectées) ───────────────────────
def _dependency(rng, svc, model):
    v = dict(old=rng.choice(["1.1.3", "1.2.2"]), new=rng.choice(["1.4.2", "1.5.2"]),
             mod=rng.choice(["sklearn.ensemble._gb_losses", "sklearn.tree._classes",
                             "sklearn.ensemble._hist_gradient_boosting.loss"]))
    d = rng.randint(100, 999)
    variant = rng.choice(["sklearn_unpickle", "pandas_api", "pydantic_v2"])
    if variant == "sklearn_unpickle":
        events = [("deploy", -rng.randint(10, 18), f"Deployment D-{d} commit {rng.getrandbits(24):06x}: requirements.txt scikit-learn=={v['old']} -> scikit-learn>=1.3"),
                  ("ci", -rng.randint(22, 35), f"RUN-{d - 3} docker build: Successfully installed scikit-learn-{v['new']} numpy-2.1.1"),
                  ("mlflow", -2880, f"MLflow run {rng.randint(5, 40)} model {model} trained with scikit-learn=={v['old']}")]
        logs = [f"ERROR Worker failed to boot: ModuleNotFoundError: No module named '{v['mod']}'",
                f"WARNING InconsistentVersionWarning: Trying to unpickle estimator from version {v['old']} when using version {v['new']}"]
    elif variant == "pandas_api":
        events = [("deploy", -rng.randint(8, 16), f"Deployment D-{d} commit {rng.getrandbits(24):06x}: requirements.txt pandas==2.0.3 -> pandas==2.2.3")]
        logs = ["ERROR ImportError: cannot import name 'is_categorical' from 'pandas.api.types'"]
    else:
        events = [("deploy", -rng.randint(8, 16), f"Deployment D-{d} commit {rng.getrandbits(24):06x}: requirements.txt pydantic==1.10.13 -> pydantic>=2.0"),
                  ("ci", -rng.randint(20, 30), f"RUN-{d - 2} docker build: Successfully installed pydantic-2.8.2")]
        logs = ["ERROR Worker failed to boot: ImportError: cannot import name 'BaseSettings' from 'pydantic'"]
    return variant, events, logs


def _resource(rng, svc, model):
    d = rng.randint(100, 999)
    variant = rng.choice(["oomkilled_batch", "oomkilled_model"])
    if variant == "oomkilled_batch":
        b0 = rng.choice([128, 256])
        events = [("deploy", -rng.randint(10, 20), f"Deployment D-{d} config change: batch_size {b0} -> {b0 * 4}"),
                  ("metric", -rng.randint(3, 8), f"container memory usage {rng.randint(96, 99)}% of limit")]
    else:
        events = [("deploy", -rng.randint(10, 20), f"Deployment D-{d} config change: model {model} v{rng.randint(14, 20)} size 180MB -> 1.4GB loaded per worker"),
                  ("metric", -rng.randint(3, 8), f"container memory usage {rng.randint(96, 99)}% of limit")]
    logs = [f"ERROR worker {rng.randint(1, 6)} Killed: container exceeded memory limit (OOMKilled)"]
    return variant, events, logs


def _code(rng, svc, model):
    d = rng.randint(100, 999)
    fn = rng.choice(["build_features", "score_batch", "postprocess"])
    variant = rng.choice(["typeerror", "attributeerror"])
    if variant == "typeerror":
        events = [("deploy", -rng.randint(8, 16), f"Deployment D-{d} commit {rng.getrandbits(24):06x}: refactor {fn} signature (rename window -> lookback)")]
        logs = [f"ERROR TypeError: {fn}() got an unexpected keyword argument 'window'"]
    else:
        events = [("deploy", -rng.randint(8, 16), f"Deployment D-{d} commit {rng.getrandbits(24):06x}: lazy model loading in {fn}")]
        logs = [f"ERROR AttributeError: 'NoneType' object has no attribute 'predict_proba' in {fn}()"]
    return variant, events, logs


def _data(rng, svc, model):
    variant = rng.choice(["feature_mismatch", "nan_new_source"])
    if variant == "feature_mismatch":
        n = rng.choice([33, 41, 57])
        events = [("data", -rng.randint(15, 40), f"feature-store schema v{rng.randint(10, 30)} published: column 'tenure_days' removed from {model} feature view")]
        logs = [f"ERROR ValueError: X has {n} features, but model is expecting {n + 1} features"]
    else:
        col = rng.choice(["income", "device", "country"])
        events = [("data", -rng.randint(15, 40), f"New upstream CRM export ingested into feature-store ({rng.randint(20, 90)}k rows)")]
        logs = [f"ERROR ValueError: Input X contains NaN in column '{col}'"]
    return variant, events, logs


def _config(rng, svc, model):
    r = rng.randint(10, 99)
    variant = rng.choice(["missing_env", "bad_model_path", "settings_validation"])
    if variant == "missing_env":
        events = [("config", -rng.randint(8, 16), f"Helm release {svc} r{r}: values updated (env MODEL_URI removed from deployment template)")]
        logs = ["ERROR Worker failed to boot: KeyError: 'MODEL_URI'"]
    elif variant == "bad_model_path":
        events = [("config", -rng.randint(8, 16), f"ConfigMap {svc}-config r{r}: MODEL_VERSION 14 -> 15")]
        logs = [f"ERROR FileNotFoundError: [Errno 2] No such file or directory: '/models/{model}/v15/model.pkl'"]
    else:
        events = [("config", -rng.randint(8, 16), f"Secret {svc}-env r{r} rotated: REDIS_URL key renamed to REDIS_DSN")]
        logs = ["ERROR pydantic_core.ValidationError: 1 validation error for Settings REDIS_URL Field required"]
    return variant, events, logs


FAMILY_FN = {"DEPENDENCY_CONFLICT": _dependency, "RESOURCE_EXHAUSTION": _resource, "CODE_REGRESSION": _code,
             "DATA_ISSUE": _data, "CONFIG_ERROR": _config}
PREFIX = {"deploy": "DEP", "ci": "CI", "mlflow": "MLF", "metric": "MET", "data": "DATA", "config": "CFG"}


def generate(seed: int, family: str | None = None, families: list[str] | None = None,
             service: str | None = None, incident_id: str | None = None) -> dict:
    rng = random.Random(seed)
    ids = _Ids(rng)
    families = families or KNOWN_FAMILIES + ["CONFIG_ERROR", "AMBIGUOUS", "NO_EVIDENCE"]
    family = family or rng.choice(families)
    svc = service or rng.choice(SERVICES)
    model = MODELS[svc]
    t0 = datetime(2026, 10, rng.randint(1, 19), rng.randint(8, 20), rng.choice([0, 15, 30, 45]))
    iid = incident_id or f"INC-{rng.randint(100, 999)}"
    signal = rng.choice(["error_rate_5xx", "error_rate_5xx", "pod_restarts"])
    value, base = (round(rng.uniform(0.05, 0.4), 2), 0.002) if signal == "error_rate_5xx" else (rng.randint(8, 30), 0)
    event = {"incident_id": iid, "service_id": svc, "detected_at": _ts(t0, 0), "signal": signal, "value": value,
             "baseline": base, "severity": rng.choice(["SEV2", "SEV2", "SEV3"]),
             "environment": rng.choice(["prod", "staging"])}
    if family == "NO_EVIDENCE":
        return {"anomaly_event": event, "evidence": [], "log_window": [],
                "truth": {"status": "INSUFFICIENT_EVIDENCE", "cause_type": None, "key_evidence": [],
                          "family": family, "variant": "none"}}

    parts = [family] if family != "AMBIGUOUS" else rng.sample(["RESOURCE_EXHAUSTION", "DEPENDENCY_CONFLICT"], 2)
    evidence, key, inject, variants = [], {}, [], []
    for fam in parts:
        variant, events, logs = FAMILY_FN[fam](rng, svc, model)
        variants.append(variant)
        for src, minutes, text in events:
            eid = ids.new(PREFIX[src])
            evidence.append({"id": eid, "ts": _ts(t0, minutes), "source": src, "text": text})
            key.setdefault(fam, []).append(eid)
        for text in logs:
            inject.append((fam, text, -rng.randint(3, 11)))
    # conséquences visibles (indices, pas des causes)
    consequences = [f"ERROR request_id={rng.randint(10000, 99999)} POST /predict status=503 upstream worker unavailable"]
    # leurres
    decoys = []
    if rng.random() < 0.6:
        decoys.append(("deploy", -rng.randint(200, 400), f"Deployment D-{rng.randint(100, 999)} commit {rng.getrandbits(24):06x}: update README and dashboards"))
    if rng.random() < 0.6:
        decoys.append(("metric", -rng.randint(2, 9), f"node memory usage {rng.randint(55, 68)}% (normal range 55-70%)"))
    for src, minutes, text in decoys:
        evidence.append({"id": ids.new(PREFIX[src]), "ts": _ts(t0, minutes), "source": src, "text": text})

    # fenêtre de logs : 300 lignes normales + lignes injectées (chaque erreur répétée 2-3 fois)
    lines = _normal_lines(rng, 300)
    positions = sorted(rng.sample(range(80, 260), len(inject) * 3 + len(consequences) * 2))
    plan = []
    for fam, text, minutes in inject:
        plan += [(fam, text, minutes)] * rng.randint(2, 3)
    plan += [(None, c, -rng.randint(2, 8)) for c in consequences for _ in range(2)]
    rng.shuffle(plan)
    for pos, (fam, text, minutes) in zip(positions, plan):
        lines.insert(pos, text)
    window = [{"id": f"LOG-{i + 1:03d}", "message": m} for i, m in enumerate(lines)]
    first_pos = {}
    for rec in window:
        first_pos.setdefault(rec["message"], rec["id"])
    for fam, text, minutes in inject:
        lid = first_pos[text]
        if not any(e["id"] == lid for e in evidence):
            evidence.append({"id": lid, "ts": _ts(t0, minutes), "source": "log", "text": text})
            key.setdefault(fam, []).append(lid)
    for c in consequences:
        lid = first_pos[c]
        evidence.append({"id": lid, "ts": _ts(t0, -rng.randint(2, 8)), "source": "log", "text": c})
    rng.shuffle(evidence)
    on_demand = _on_demand(parts, rng, ids, t0, svc)

    if family == "AMBIGUOUS":
        truth = {"status": "HUMAN_REVIEW", "cause_type": None, "candidates": parts,
                 "key_evidence": sorted(i for v in key.values() for i in v)}
    else:
        truth = {"status": "DIAGNOSIS_PROPOSED", "cause_type": family, "key_evidence": sorted(key[family])}
    truth |= {"family": family, "variant": "+".join(variants)}
    return {"anomaly_event": event, "evidence": evidence, "log_window": window, "on_demand": on_demand, "truth": truth}


def _on_demand(parts, rng, ids, t0, svc) -> dict:
    """Idée B02 : preuves accessibles en LECTURE SEULE si l'agent les demande (non poussées par A1).
    Pour un incident à deux causes réelles (AMBIGUOUS), chaque cause reçoit des preuves de force égale :
    la collecte ne doit PAS faire disparaître l'ambiguïté."""
    ts = _ts(t0, -1)
    od: dict[str, list] = {}

    def add(check, prefix, source, text):
        od.setdefault(check, []).append({"id": ids.new(prefix), "ts": ts, "source": source, "text": text})
    for fam in parts:
        if fam == "DEPENDENCY_CONFLICT":
            add("image_packages", "PKG", "ci", f"image {svc} pip freeze: library versions differ from the training "
                                               f"environment logged in MLflow (pip resolved a newer major version)")
            add("worker_error_split", "EVT", "log", "ERROR boot split: all workers fail at import time "
                                                    "(cannot import name / ModuleNotFoundError) before serving")
        elif fam == "RESOURCE_EXHAUSTION":
            add("pod_events", "EVT", "log", f"ERROR Pod events {svc}: worker Killed: container exceeded memory limit "
                                            f"(OOMKilled) x{rng.randint(4, 9)} in 20 min")
            add("memory_history", "MET", "metric", f"jump after the change: memory usage {rng.randint(95, 99)}% of "
                                                   f"limit (was {rng.randint(55, 65)}% the previous week)")
        elif fam == "CODE_REGRESSION":
            add("code_diff", "GIT", "deploy", "git show of the last deployment: refactor changed a function signature; "
                                              "callers not updated")
            add("worker_error_split", "EVT", "log", "ERROR TypeError / AttributeError only on the request path, "
                                                    "all workers boot normally")
        elif fam == "DATA_ISSUE":
            add("feature_schema_diff", "SCH", "data", "served feature view differs from training schema: column "
                                                      "removed or NaN in a feature since the last ingestion")
        elif fam == "CONFIG_ERROR":
            add("config_diff", "DIFF", "config", "Helm values / ConfigMap / Secret diff: a key used at startup was "
                                                 "removed or renamed (rotated) just before the incident")
    if rng.random() < 0.5:                                  # source sans rien de décisif
        add("pod_events" if "pod_events" not in od else "memory_history", "EVT", "metric",
            "no restart or eviction event besides the incident window (no change in node health)")
    return od


def generate_set(n: int, seed0: int, families: list[str] | None = None, balanced: bool = True) -> list[dict]:
    fams = families or KNOWN_FAMILIES + ["CONFIG_ERROR", "AMBIGUOUS", "NO_EVIDENCE"]
    out, seen = [], set()
    i = 0
    while len(out) < n:
        fam = fams[len(out) % len(fams)] if balanced else None
        sc = generate(seed0 + i, family=fam, families=fams)
        i += 1
        if sc["anomaly_event"]["incident_id"] in seen:
            continue
        seen.add(sc["anomaly_event"]["incident_id"])
        out.append(sc)
    return out


if __name__ == "__main__":
    import json
    sc = generate(3, "CONFIG_ERROR")
    print(json.dumps({k: v for k, v in sc.items() if k != "log_window"}, indent=1, ensure_ascii=False))
