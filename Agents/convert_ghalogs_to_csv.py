import json
from pathlib import Path
from datetime import datetime
import pandas as pd

RAW_DIR = Path("data/raw")
INPUT_FILE = RAW_DIR / "runs.json"
OUTPUT_FILE = RAW_DIR / "travistorrent.csv"

SAMPLE_SIZE = 150000

print(f"--> Lecture en flux depuis : {INPUT_FILE}")
records = []

with open(INPUT_FILE, mode="r", encoding="utf-8") as f:
    for count, line in enumerate(f):
        if count >= SAMPLE_SIZE:
            break
        
        line = line.strip()
        if not line:
            continue
            
        try:
            doc = json.loads(line)
        except json.JSONDecodeError:
            continue

        # Les métadonnées GitHub Actions sont imbriquées dans 'metadata'
        meta = doc.get("metadata", {})
        if not meta or not isinstance(meta, dict):
            continue

        # Extraction du résultat (conclusion)
        conclusion = str(meta.get("conclusion") or "").strip().lower()

        # Calcul de la durée d'exécution
        created_at_str = meta.get("created_at") or meta.get("run_started_at")
        updated_at_str = meta.get("updated_at")
        duration_seconds = None

        if created_at_str and updated_at_str:
            try:
                t_start = datetime.fromisoformat(str(created_at_str).replace("Z", "+00:00"))
                t_end = datetime.fromisoformat(str(updated_at_str).replace("Z", "+00:00"))
                duration_seconds = max(0, int((t_end - t_start).total_seconds()))
            except Exception:
                duration_seconds = None

        jobs = meta.get("jobs", []) or []
        num_jobs = len(jobs) if isinstance(jobs, list) else 0

        records.append({
            "tr_build_id": meta.get("id", doc.get("run_number")),
            "repository_name": doc.get("repository_name"),
            "workflow_path": doc.get("workflow_path"),
            "git_branch": meta.get("head_branch"),
            "event": meta.get("event"),
            "gh_is_pr": int(meta.get("event") == "pull_request"),
            "run_attempt": doc.get("run_attempt", 1),
            "num_jobs": num_jobs,
            "total_logs_size": doc.get("total_logs_size", 0),
            "duration_seconds": duration_seconds,
            "tr_status": conclusion
        })

df = pd.DataFrame(records)
print(f"--> Total brut extrait : {len(df)} lignes.")

print("\nStatuts bruts rencontrés :")
print(df["tr_status"].value_counts(dropna=False).head(10))

# Nettoyage : conserver uniquement les exécutions terminées avec succès ou échec
df_clean = df[df["tr_status"].isin(["success", "failure"])].copy()

# Encodage de la variable cible : 1 = failure, 0 = success
df_clean["is_failed"] = (df_clean["tr_status"] == "failure").astype(int)

# Sauvegarde
df_clean.to_csv(OUTPUT_FILE, index=False)

print(f"\n--> Fichier généré avec succès : {OUTPUT_FILE}")
print(f"--> Dimensions finales : {df_clean.shape}")
print("\nRépartition finale de la cible :")
print(df_clean["tr_status"].value_counts(normalize=True).round(3))