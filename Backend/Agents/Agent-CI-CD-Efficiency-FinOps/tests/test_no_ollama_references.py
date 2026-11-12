"""test_no_ollama_references.py : vérifie l'absence absolue de toute référence à Ollama ou 11434.

Conforme à la consigne :
  'Retire Ollama de tout le projet : client, appels HTTP vers 11434, variables .env (LLM_MODEL, OLLAMA_URL),
   scripts de démarrage, /health, Modelfile, documentation. Aucune mention restante.'
"""
from __future__ import annotations

import os
import re
from pathlib import Path
import pytest

SKIP_DIRS = {
    "node_modules",
    ".venv",
    "venv",
    ".git",
    "dist",
    "build",
    "__pycache__",
    ".pytest_cache",
    "data",
    "outputs",
}

PATTERN = re.compile(r"ollama|11434", re.IGNORECASE)


def test_no_ollama_references():
    """Grep sur l'ensemble de l'agent A7 et des fichiers clés du projet pour vérifier 0 occurrence."""
    a7_root = Path(__file__).resolve().parent.parent
    project_root = a7_root.parents[2]

    targets = [a7_root, project_root / ".env", project_root / "start_all.ps1", project_root / "PROGRESS.md"]
    found = []

    for target in targets:
        if not target.exists():
            continue
        if target.is_file():
            files_to_check = [target]
        else:
            files_to_check = []
            for root, dirs, files in os.walk(target):
                dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS]
                if any(s in root.lower().split(os.sep) for s in SKIP_DIRS):
                    continue
                for f in files:
                    if f.endswith((".py", ".yaml", ".yml", ".env", ".md", ".sh", ".ps1", ".bat", ".json")):
                        # Ignorer ce fichier de test lui-même
                        if f == "test_no_ollama_references.py":
                            continue
                        files_to_check.append(Path(root) / f)

        for fpath in files_to_check:
            try:
                content = fpath.read_text(encoding="utf-8", errors="ignore")
                for i, line in enumerate(content.splitlines(), 1):
                    if PATTERN.search(line):
                        found.append(f"{fpath}:{i} -> {line.strip()}")
            except Exception:
                pass

    assert not found, f"Des références à Ollama ou au port 11434 ont été trouvées :\n" + "\n".join(found)
