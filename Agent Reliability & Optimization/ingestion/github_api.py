"""Collecte des runs/jobs GitHub Actions via l'API REST."""
from __future__ import annotations
import json, os, time
from datetime import datetime
from pathlib import Path
import httpx
from dotenv import load_dotenv

load_dotenv()
API = "https://api.github.com"


class GitHubCollector:
    def __init__(self, token: str | None = None, out_dir: str = "data/raw/github_api"):
        token = token or os.getenv("GITHUB_TOKEN")
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        self.client = httpx.Client(base_url=API, headers=headers, timeout=30)
        self.out = Path(out_dir); self.out.mkdir(parents=True, exist_ok=True)

    def _get(self, url: str, **params):
        for attempt in range(5):
            r = self.client.get(url, params=params)
            if r.status_code in (403, 429) and r.headers.get("x-ratelimit-remaining") == "0":
                wait = max(int(r.headers.get("x-ratelimit-reset", 0)) - int(time.time()), 1)
                print(f"Rate limit atteinte, pause {wait}s"); time.sleep(min(wait, 3600)); continue
            if r.status_code >= 500:
                time.sleep(2 ** attempt); continue
            r.raise_for_status()
            return r.json()
        raise RuntimeError(f"Échec GET {url}")

    def runs(self, repo: str, max_runs: int = 500):
        """Liste des workflow runs terminés."""
        got, page = [], 1
        while len(got) < max_runs:
            data = self._get(f"/repos/{repo}/actions/runs", per_page=100, page=page, status="completed")
            batch = data.get("workflow_runs", [])
            if not batch:
                break
            got += batch; page += 1
        return got[:max_runs]

    def jobs(self, repo: str, run_id: int):
        return self._get(f"/repos/{repo}/actions/runs/{run_id}/jobs", per_page=100).get("jobs", [])

    def commit_stats(self, repo: str, sha: str) -> dict:
        c = self._get(f"/repos/{repo}/commits/{sha}")
        files = c.get("files", [])
        return {
            "commit_size": c.get("stats", {}).get("total", 0),
            "files_changed": len(files),
            "test_files": sum("test" in f["filename"].lower() for f in files),
            "doc_files": sum(f["filename"].lower().endswith((".md", ".rst", ".txt")) for f in files),
        }

    def collect(self, repo: str, max_runs: int = 300) -> Path:
        """Écrit un JSONL : 1 ligne = 1 job avec features du commit."""
        path = self.out / f"{repo.replace('/', '__')}.jsonl"
        stats_cache: dict[str, dict] = {}
        with path.open("w", encoding="utf-8") as f:
            for run in self.runs(repo, max_runs):
                sha = run["head_sha"]
                if sha not in stats_cache:
                    try:
                        stats_cache[sha] = self.commit_stats(repo, sha)
                    except httpx.HTTPError:
                        stats_cache[sha] = {}
                for job in self.jobs(repo, run["id"]):
                    if not (job.get("started_at") and job.get("completed_at")):
                        continue
                    dur = (datetime.fromisoformat(job["completed_at"].replace("Z", "+00:00"))
                           - datetime.fromisoformat(job["started_at"].replace("Z", "+00:00"))).total_seconds()
                    f.write(json.dumps({
                        "repo": repo, "run_id": str(job["id"]), "workflow": run["name"],
                        "job_name": job["name"], "branch": run["head_branch"], "event": run["event"],
                        "conclusion": job["conclusion"], "started_at": job["started_at"],
                        "duration_s": dur, "labels": job.get("labels", []),
                        "runner_name": job.get("runner_name"), **stats_cache[sha],
                    }) + "\n")
        print(f"{repo} -> {path}")
        return path


if __name__ == "__main__":
    import sys
    c = GitHubCollector()
    for r in sys.argv[1:] or ["pallets/flask"]:
        c.collect(r)