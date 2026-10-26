"""Outils communs à toutes les démos AgentDeploy (A2 & A6).

Chaque démo renvoie un AgentMessage : le contrat JSON commun que
l'orchestrateur consomme (schema_version, agent, statut, modèle, provenance).
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "outputs"
OUT.mkdir(exist_ok=True)

# Windows : la console VS Code / PowerShell n'est pas toujours en UTF-8 → emojis et « → » en erreur.
import sys as _sys  # noqa: E402
for _s in (_sys.stdout, _sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def load_dotenv(path: Path = ROOT / ".env") -> None:
    """Charge les variables du fichier .env (clé API…) sans dépendance externe. Ne remplace pas
    une variable déjà définie dans le terminal. Le fichier .env ne doit JAMAIS être commité (cf. .gitignore)."""
    import os
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_dotenv()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class AgentMessage(BaseModel):
    """Enveloppe commune publiée vers l'orchestrateur."""

    schema_version: str = "1.0"
    source_agent: str            # "A2" ou "A6"
    idea_id: str                 # ex. "A2-S04"
    message_type: str            # DiagnosisReport, DriftReport, EarlyWarning...
    input_id: str                # identifiant de l'entrée (incident, service, fenêtre)
    status: str                  # statut structuré (jamais une action)
    model: str                   # nom/version du modèle ou de la méthode
    computed_at: str = Field(default_factory=utc_now)
    data_provenance: str = "SYNTHETIC_FIXTURE"   # honnêteté : données simulées
    payload: dict[str, Any]


def save(msg: AgentMessage, name: str) -> Path:
    path = OUT / f"{name}.json"
    path.write_text(json.dumps(msg.model_dump(), indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def banner(title: str) -> None:
    line = "═" * 78
    print(f"\n{line}\n  {title}\n{line}")


def show(label: str, obj: Any, max_chars: int = 1800) -> None:
    text = obj if isinstance(obj, str) else json.dumps(obj, indent=2, ensure_ascii=False, default=str)
    if len(text) > max_chars:
        text = text[:max_chars] + "\n  … (tronqué, voir outputs/)"
    print(f"\n▶ {label}\n{text}")
