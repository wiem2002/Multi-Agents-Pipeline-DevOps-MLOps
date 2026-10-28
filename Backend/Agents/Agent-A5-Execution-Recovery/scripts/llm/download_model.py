"""Télécharge le modèle de base Qwen3-0.6B depuis Hugging Face dans ``D:\\A5\\models`` (D-039).

Usage (PowerShell, depuis D:\\A5) : ``.venv\\Scripts\\python scripts\\llm\\download_model.py``
Tout reste dans le projet (cache compris) ; ``models/`` est ignoré par git.
"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODELS = ROOT / "models"
REPO_ID = "Qwen/Qwen3-0.6B"
REVISION = "c1899de289a04d12100db370d81485cdf75e47ca"
"""Commit épinglé (relevé le 2026-10-16) : le dépôt amont peut changer, pas nous."""
ALLOW = ["*.safetensors", "*.json", "merges.txt", "vocab.json", "LICENSE", "README.md"]
"""Jamais de poids pickle (``*.bin``) : safetensors et fichiers de configuration seulement."""


def main() -> None:
    os.environ.setdefault("HF_HOME", str(MODELS / ".hf-cache"))
    from huggingface_hub import snapshot_download  # import après HF_HOME

    target = MODELS / REPO_ID.split("/")[1]
    path = snapshot_download(repo_id=REPO_ID, revision=REVISION, local_dir=str(target), allow_patterns=ALLOW)
    print(f"Modèle téléchargé : {path} (révision {REVISION})")
    import hashlib  # empreintes consignées pour l'audit

    for file in sorted(Path(path).glob("*.safetensors")):
        print(f"SHA-256 {file.name} : {hashlib.sha256(file.read_bytes()).hexdigest()}")


if __name__ == "__main__":
    main()
