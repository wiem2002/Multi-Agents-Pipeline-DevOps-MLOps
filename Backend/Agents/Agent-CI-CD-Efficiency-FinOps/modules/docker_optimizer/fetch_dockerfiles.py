"""Télécharge le Dockerfile racine des dépôts les plus actifs de votre CSV (si présent).
Usage : python -m modules.docker_optimizer.fetch_dockerfiles --top 1500"""
import argparse, json, time
from collections import Counter
from pathlib import Path
import httpx, pandas as pd

OUT = Path("data/raw/dockerfiles")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="data/raw/travistorrent.csv"); ap.add_argument("--top", type=int, default=1500)
    ap.add_argument("--sleep", type=float, default=0.3)
    a = ap.parse_args()
    repos = pd.read_csv(a.csv, usecols=["repository_name"])["repository_name"].dropna().value_counts().head(a.top)
    OUT.mkdir(parents=True, exist_ok=True)
    idx, status = [], Counter()
    with httpx.Client(timeout=20, follow_redirects=True) as c:
        for repo in repos.index:
            resp = None
            for attempt in range(3):
                try:
                    resp = c.get(f"https://raw.githubusercontent.com/{repo}/HEAD/Dockerfile")
                except httpx.HTTPError:
                    if attempt == 2: status["erreur réseau"] += 1
                    else: time.sleep(2 * (attempt + 1)); continue
                    break
                if resp.status_code in (403, 429):
                    status[resp.status_code] += 1; time.sleep(5 * (attempt + 1)); continue
                status[resp.status_code] += 1; break
            if resp is not None and resp.status_code == 200:
                fn = f"{repo.replace('/', '__')}__Dockerfile"
                (OUT / fn).write_text(resp.text, encoding="utf-8")
                idx.append({"repo": repo, "path": "Dockerfile", "file": fn})
            time.sleep(a.sleep)
    (OUT / "index.json").write_text(json.dumps(idx, indent=1))
    print(f"{len(idx)}/{len(repos)} Dockerfiles racine téléchargés dans {OUT}")
    print("codes HTTP reçus :", dict(status))


if __name__ == "__main__":
    main()
