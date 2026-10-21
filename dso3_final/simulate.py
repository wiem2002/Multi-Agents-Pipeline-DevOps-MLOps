#!/usr/bin/env python3
"""Simulation réaliste d'un pipeline MLOps : vrai dépôt git, vrais commits, vraies pannes, vraie supervision.

Produit dans <workdir> :
  mlservice/            dépôt git (historique complet, dates simulées)
  obs/events.jsonl      flux d'événements unifié (déploiements + alertes)
  obs/incidents.json    post-mortems (cause réelle + correctif) = vérité terrain
"""
import argparse, json, os, random, re, shutil, subprocess, sys
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
AUTHORS = [("Amira Ben Salah", "amira@example.com"), ("Youssef Trabelsi", "youssef@example.com"),
           ("Sana Gharbi", "sana@example.com"), ("Karim Mejri", "karim@example.com"), ("Lina Chaabane", "lina@example.com")]

INITIAL = {
".gitignore": "__pycache__/\n*.pyc\n.pytest_cache/\n",
"README.md": "# mlservice\n\nScoring service (LogisticRegression) behind a small API.\n",
"Dockerfile": "FROM python:3.11-slim\nCOPY . /app\nRUN pip install -r /app/requirements.txt\nCMD [\"python\", \"-m\", \"src.api\"]\n",
".github/workflows/ci.yml": "name: ci\non: [push]\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: actions/checkout@v4\n      - run: pytest\n",
"requirements.txt": "# runtime\nnumpy>=1.26\nscikit-learn>=1.4\n\n# extras (managed by dependabot)\n# ---\n# end of core dependencies\n# appended below\n",
"configs/train.yaml": "# training configuration\nlearning_rate: 0.001\nmodel: logreg\nepochs: 5\nseed: 42\nbatch_size: 32\nnum_workers: 2\nlog_every: 10\ncheckpoint_dir: artifacts\n",
"src/__init__.py": "",
"src/preprocess.py": '''"""Feature preprocessing for the scoring service."""
import numpy as np


def standardize(X):
    mu = X.mean(axis=0)
    sd = X.std(axis=0) + 1e-9
    return (X - mu) / sd


def build_features(X):
    feats = standardize(X)
    feats = np.clip(feats, -5, 5)
    return feats
''',
"src/model.py": '''"""Model training and inference."""
from sklearn.linear_model import LogisticRegression

from .preprocess import build_features


def train(X, y):
    clf = LogisticRegression(max_iter=200)
    clf.fit(build_features(X), y)
    return clf


def predict(clf, X):
    return clf.predict_proba(build_features(X))[:, 1]
''',
"src/api.py": '''"""Scoring API entry point."""
from .model import predict


def score(clf, X):
    return predict(clf, X)
''',
"tests/__init__.py": "",
"tests/test_api.py": '''import numpy as np

from src import preprocess


def test_predict_shape():
    X = np.random.default_rng(0).normal(size=(8, 30))
    assert preprocess.build_features(X).shape == (8, 30)


# ------------------------------------------------------------
# generated tests are appended below this line
# ------------------------------------------------------------
''',
}


class Sim:
    def __init__(self, workdir, seed):
        self.work, self.rng = Path(workdir).resolve(), random.Random(seed)
        self.repo, self.obs = self.work / "mlservice", self.work / "obs"
        self.clock = datetime(2026, 9, 1, 9, 0)
        self.n = 0; self.alert_n = 0; self.run_id = 4000
        self.false_alerts = 0; self.incidents = []

    # ---- git ------------------------------------------------------------------------
    def git(self, *args, who=None):
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        if who:
            iso = self.clock.strftime("%Y-%m-%dT%H:%M:%S")
            env.update(GIT_AUTHOR_NAME=who[0], GIT_AUTHOR_EMAIL=who[1], GIT_COMMITTER_NAME=who[0],
                       GIT_COMMITTER_EMAIL=who[1], GIT_AUTHOR_DATE=iso, GIT_COMMITTER_DATE=iso)
        r = subprocess.run(["git", *args], cwd=self.repo, env=env, capture_output=True, text=True)
        if r.returncode: raise RuntimeError(f"git {' '.join(args)}\n{r.stdout}\n{r.stderr}")
        return r.stdout.strip()

    def commit(self, msg):
        who = self.rng.choice(AUTHORS)
        self.git("add", "-A"); self.git("commit", "-q", "-m", msg, who=who)
        return self.git("rev-parse", "HEAD")[:7]

    def revert(self, sha):
        self.git("revert", "--no-edit", sha, who=self.rng.choice(AUTHORS))
        return self.git("rev-parse", "HEAD")[:7]

    # ---- fichiers -------------------------------------------------------------------
    def write(self, path, text):
        p = self.repo / path; p.parent.mkdir(parents=True, exist_ok=True); p.write_text(text)

    def append(self, path, text):
        with (self.repo / path).open("a") as f: f.write(text)

    def sub(self, path, old, new):
        p = self.repo / path; s = p.read_text(); assert old in s, (path, old)
        p.write_text(s.replace(old, new, 1))

    # ---- événements -----------------------------------------------------------------
    def emit(self, **ev):
        ev["ts"] = self.clock.strftime("%Y-%m-%dT%H:%M:%SZ")
        with (self.obs / "events.jsonl").open("a") as f: f.write(json.dumps(ev) + "\n")

    def deploy(self, sha):
        self.clock += timedelta(minutes=self.rng.randint(2, 6))          # durée CI/CD
        msg = self.git("log", "-1", "--format=%s", sha)
        self.emit(source="github_actions", kind="deployment", severity="INFO", payload=msg, commit=sha)

    def monitor(self, *args):
        self.run_id += 1
        r = subprocess.run([sys.executable, str(HERE / "monitor.py"), *args[:1], str(self.repo), str(self.obs), str(self.run_id)],
                           cwd=self.repo, capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        if r.returncode: raise RuntimeError(r.stderr)
        return json.loads(r.stdout.strip().splitlines()[-1])

    # ---- commits bénins (bruit réaliste, y compris dans les mêmes fichiers que les pannes) ------
    def benign(self):
        self.n += 1; n = self.n
        ops = [
          ("docs: update README usage section", lambda: self.append("README.md", f"\n- Note {n}: updated usage example\n")),
          ("docs: add architecture notes", lambda: self.write(f"docs/architecture_{n}.md", f"# Architecture note {n}\nPreprocess -> model -> API.\n")),
          ("ci: bump actions/checkout", lambda: self.append(".github/workflows/ci.yml", f"# bump checkout {n}\n")),
          ("feat: add structured logging to API", lambda: self.append("src/api.py", f"\n\ndef _log_request_{n}(n_rows):\n    import logging\n    logging.getLogger('api').info('rows=%d', n_rows)\n")),
          ("refactor: extract helper in preprocessing", lambda: self.append("src/preprocess.py", f"\n\ndef _helper_{n}(x):\n    return x\n")),
          ("style: rename variables in preprocess helper", lambda: self.append("src/preprocess.py", f"\n# style pass {n}: naming only, no logic change\n")),
          ("chore: bump dependency versions", lambda: self.append("requirements.txt", f"{['pandas','scipy','joblib','pytest'][n % 4]}>=1.{n}\n")),
          ("perf: tune learning rate", lambda: self.sub_re("configs/train.yaml", r"learning_rate: [0-9.]+", f"learning_rate: {n / 10000:.4f}")),
          ("build: add label to Dockerfile", lambda: self.append("Dockerfile", f"LABEL build={n}\n")),
          ("test: add deterministic shape test", lambda: self.append("tests/test_api.py", f"\n\ndef test_extra_{n}():\n    assert preprocess.build_features(np.ones((4, 3))).shape == (4, 3)\n")),
          ("chore: update .gitignore", lambda: self.append(".gitignore", f"artifacts_{n}/\n")),
        ]
        msg, fn = self.rng.choice(ops); fn()
        return msg

    def sub_re(self, path, pattern, repl):
        p = self.repo / path; s = p.read_text(); new, k = re.subn(pattern, repl, s, count=1); assert k, (path, pattern)
        p.write_text(new)

    def benign_commit(self):
        self.clock += timedelta(minutes=self.rng.randint(25, 150))
        msg = self.benign(); sha = self.commit(msg); self.deploy(sha); return sha

    # ---- pannes (modifications ancrées, annulables par git revert) -----------------------
    def faults(self):
        P = "src/preprocess.py"
        t1 = '''def test_predict_timeout():
    import random, time
    t0 = time.time()
    time.sleep(random.uniform(0, 0.2))
    assert time.time() - t0 < 0.1


'''
        t2 = '''def test_cache_ttl():
    import random
    assert random.random() > 0.3


'''
        foot = "# ------------------------------------------------------------\n# generated tests are appended"
        return {
          "missing_dependency": [
            ("chore: cleanup unused requirements", lambda: self.sub("requirements.txt", "scikit-learn>=1.4\n", ""), "import"),
            ("build: slim down requirements", lambda: self.sub("requirements.txt", "numpy>=1.26\n", ""), "import")],
          "data_drift": [
            ("feat: switch feature scaling to min-max", lambda: self.sub(P, "    return (X - mu) / sd\n", "    return (X - X.min(axis=0)) / (X.max(axis=0) - X.min(axis=0) + 1e-9) * 10\n"), "drift"),
            ("feat: tighten outlier clipping", lambda: self.sub(P, "np.clip(feats, -5, 5)", "np.clip(feats, -0.5, 0.5)"), "drift")],
          "latency_regression": [
            ("refactor: per-row standardization", lambda: self.sub(P, "    feats = standardize(X)\n", "    feats = np.array([(row - X.mean(axis=0)) / (X.std(axis=0) + 1e-9) for row in X])\n"), "latency"),
            ("refactor: explicit clipping loop", lambda: self.sub(P, "    feats = np.clip(feats, -5, 5)\n", "    feats = np.array([[min(5, max(-5, v)) for v in row] for row in feats])\n"), "latency")],
          "oom": [
            ("perf: increase batch_size to 128", lambda: self.sub("configs/train.yaml", "batch_size: 32\n", "batch_size: 128\n"), "memory"),
            ("perf: raise batch size and workers", lambda: self.sub("configs/train.yaml", "batch_size: 32\nnum_workers: 2\n", "batch_size: 96\nnum_workers: 8\n"), "memory")],
          "flaky_test": [
            ("test: add timeout test for predict", lambda: self.sub("tests/test_api.py", foot, t1 + foot), "flaky"),
            ("test: add cache ttl test", lambda: self.sub("tests/test_api.py", foot, t2 + foot), "flaky")],
        }

    # ---- scénario complet -----------------------------------------------------------------
    def run(self, n_rounds=2):
        if self.work.exists(): shutil.rmtree(self.work)
        self.repo.mkdir(parents=True); self.obs.mkdir()
        self.git("init", "-q", "-b", "main")
        for path, text in INITIAL.items(): self.write(path, text)
        sha = self.commit("chore: initial commit of mlservice"); self.deploy(sha)
        self.monitor("init")
        for _ in range(6): self.benign_commit()
        assert not self.monitor("check")["alerts"], "faux positifs sur le code sain"

        faults = self.faults(); order = []
        for r in range(n_rounds):
            types = list(faults); self.rng.shuffle(types); order += [(t, r % 2) for t in types]
        for k, (ftype, variant) in enumerate(order):
            for _ in range(self.rng.randint(4, 8)): self.benign_commit()
            if self.monitor("check")["alerts"]:
                self.false_alerts += 1
            # ---- l'incident
            msg, apply_fault, expected = faults[ftype][variant]
            self.clock += timedelta(minutes=self.rng.randint(25, 150))
            apply_fault(); culprit = self.commit(msg); self.deploy(culprit); t_culprit = self.clock
            for _ in range(self.rng.randint(1, 3)):                     # commits déployés avant que l'alerte ne sorte
                self.clock += timedelta(minutes=self.rng.randint(8, 20)); sha = self.commit(self.benign()); self.deploy(sha)
            self.clock += timedelta(minutes=self.rng.randint(10, 30))
            res = self.monitor("check")
            hits = [a for a in res["alerts"] if a["check"] == expected]
            if not hits: raise RuntimeError(f"la panne {ftype} n'a pas déclenché l'alerte attendue ({expected}): {res}")
            self.alert_n += 1; alert_id = f"ALR-{self.alert_n:03d}"
            for a in hits:
                self.emit(source="monitor", kind="alert", severity=a["severity"], payload=a["text"], service=a["service"], alert_id=alert_id)
            t_alert = self.clock
            self.clock += timedelta(minutes=self.rng.randint(20, 60))   # temps de résolution
            fix = self.revert(culprit); self.deploy(fix)
            if self.monitor("check")["alerts"]: raise RuntimeError("le correctif n'a pas rétabli la santé")
            self.incidents.append(dict(incident=k, type=ftype, culprit_sha=culprit, alert_id=alert_id, fix_sha=fix,
                                       ts_culprit=t_culprit.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                       ts_alert=t_alert.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                       ts_fix=self.clock.strftime("%Y-%m-%dT%H:%M:%SZ"), root_cause=msg))
            print(f"  incident {k:2d} {ftype:19s} culprit={culprit} alert={alert_id}  {hits[0]['text'][:70]}")
        json.dump(self.incidents, open(self.obs / "incidents.json", "w"), indent=1)
        n_commits = int(self.git("rev-list", "--count", "HEAD"))
        print(f"\nSimulation terminée : {n_commits} commits, {len(self.incidents)} incidents, {self.false_alerts} fausses alertes.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--workdir", default="sim_workspace")
    ap.add_argument("--seed", type=int, default=7); ap.add_argument("--rounds", type=int, default=2)
    a = ap.parse_args(); Sim(a.workdir, a.seed).run(a.rounds)
