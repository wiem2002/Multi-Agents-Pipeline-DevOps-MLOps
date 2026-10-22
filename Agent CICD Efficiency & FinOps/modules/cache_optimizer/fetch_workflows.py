"""Télécharge les vrais fichiers de workflow des (dépôt, workflow) les plus fréquents de votre CSV.
Usage : python -m modules.cache_optimizer.fetch_workflows --top 300
Source : raw.githubusercontent.com (fichiers publics). Affiche les codes HTTP reçus pour comprendre les échecs :
404 = dépôt/fichier supprimé ou déplacé depuis (on télécharge la version ACTUELLE), 429/403 = limitation de débit."""
import argparse, json, time
from collections import Counter
from pathlib import Path
import httpx, pandas as pd

OUT = Path("data/raw/workflows")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="data/raw/travistorrent.csv"); ap.add_argument("--top", type=int, default=300)
    ap.add_argument("--sleep", type=float, default=0.3)
    a = ap.parse_args()
    df = pd.read_csv(a.csv, usecols=["repository_name", "workflow_path"]).dropna()
    df = df[df["workflow_path"].str.contains(r"\.github/workflows/.+\.ya?ml$", regex=True)]
    top = df.value_counts().head(a.top).reset_index(name="runs")
    OUT.mkdir(parents=True, exist_ok=True)
    idx, status = [], Counter()
    with httpx.Client(timeout=20, follow_redirects=True) as c:
        for _, r in top.iterrows():
            url = f"https://raw.githubusercontent.com/{r.repository_name}/HEAD/{r.workflow_path}"
            resp = None
            for attempt in range(3):
                try:
                    resp = c.get(url)
                except httpx.HTTPError:
                    if attempt == 2:
                        status["erreur réseau"] += 1; break
                    time.sleep(2 * (attempt + 1)); continue
                if resp.status_code in (403, 429):
                    status[resp.status_code] += 1; time.sleep(5 * (attempt + 1)); continue
                break
            if resp is not None and resp.status_code != 429 and resp.status_code != 403:
                status[resp.status_code] += 1
            if resp is not None and resp.status_code == 200:
                fn = f"{r.repository_name.replace('/', '__')}__{Path(r.workflow_path).name}"
                (OUT / fn).write_text(resp.text, encoding="utf-8")
                idx.append({"repo": r.repository_name, "path": r.workflow_path, "file": fn, "runs": int(r.runs)})
            time.sleep(a.sleep)
    (OUT / "index.json").write_text(json.dumps(idx, indent=1))
    print(f"{len(idx)}/{len(top)} workflows téléchargés dans {OUT}")
    print("codes HTTP reçus :", dict(status))


if __name__ == "__main__":
    main()
