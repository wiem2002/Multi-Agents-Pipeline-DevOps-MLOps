"""Mémoire LONGUE DURÉE des agents, persistée entre deux exécutions (fichiers JSONL lisibles).

Trois niveaux de mémoire dans AgentDeploy :
  1. mémoire de travail  : la conversation + le registre de preuves (EvidenceLedger) d'UN épisode ;
  2. mémoire épisodique  : les incidents passés VALIDÉS (ChromaDB, A2-S02) + les évaluations passées d'A6 ;
  3. mémoire procédurale : runbooks / politiques / postmortems (RAG, agentkit.rag).

Ce module rend le niveau 2 PERSISTANT, avec une règle de gouvernance simple :
  • A2 publie un diagnostic → il entre dans la file `pending_reviews.jsonl` (NON validé) ;
  • un humain le valide (`python run_agents.py review --validate INC-042 --resolution "..."`)
    → il rejoint `validated_incidents.jsonl`, que la mémoire ChromaDB d'A2 ET la récurrence d'A6
    relisent au prochain lancement. Un diagnostic non validé n'est JAMAIS réutilisé comme précédent ;
  • A6 journalise chaque évaluation acceptée dans `a6_assessments.jsonl` (tendance d'un service).

Dossier : ./memory (ou la variable d'environnement AGENTDEPLOY_MEMORY_DIR — les tests et le benchmark
utilisent un dossier temporaire pour rester reproductibles).
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def memory_dir() -> Path:
    d = Path(os.getenv("AGENTDEPLOY_MEMORY_DIR") or ROOT / "memory")
    d.mkdir(parents=True, exist_ok=True)
    return d


def _read(name: str) -> list[dict]:
    p = memory_dir() / name
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return out


def _append(name: str, row: dict) -> None:
    with open(memory_dir() / name, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _rewrite(name: str, rows: list[dict]) -> None:
    (memory_dir() / name).write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ── A2 : diagnostics en attente de validation humaine ──────────────────────────────────────
def add_pending(entry: dict) -> None:
    """Un diagnostic publié par A2 (remplace une éventuelle entrée en attente du même incident)."""
    rows = [r for r in _read("pending_reviews.jsonl") if r["incident_id"] != entry["incident_id"]]
    rows.append(entry | {"submitted_at": now(), "validated": False})
    _rewrite("pending_reviews.jsonl", rows)


def pending() -> list[dict]:
    return _read("pending_reviews.jsonl")


def validate(incident_id: str, resolution: str, reviewer: str = "humain", category: str | None = None) -> dict:
    """HITL : un humain confirme le diagnostic → il devient un précédent réutilisable."""
    rows = pending()
    hit = next((r for r in rows if r["incident_id"] == incident_id), None)
    if hit is None:
        raise KeyError(f"aucun diagnostic en attente pour {incident_id}")
    entry = {"incident_id": incident_id, "service": hit["service"], "category": category or hit["category"],
             "date": hit.get("date"), "summary": hit["summary"], "resolution": resolution, "validated": True,
             "validated_by": reviewer, "validated_at": now(), "source": "A2 + validation humaine"}
    kept = [r for r in validated() if r["incident_id"] != incident_id]
    _rewrite("validated_incidents.jsonl", kept + [entry])
    _rewrite("pending_reviews.jsonl", [r for r in rows if r["incident_id"] != incident_id])
    return entry


def reject(incident_id: str, reason: str, reviewer: str = "humain") -> dict:
    rows = pending()
    hit = next((r for r in rows if r["incident_id"] == incident_id), None)
    if hit is None:
        raise KeyError(f"aucun diagnostic en attente pour {incident_id}")
    _append("rejected_diagnoses.jsonl", hit | {"rejected_by": reviewer, "reason": reason, "rejected_at": now()})
    _rewrite("pending_reviews.jsonl", [r for r in rows if r["incident_id"] != incident_id])
    return hit


def validated() -> list[dict]:
    return _read("validated_incidents.jsonl")


def add_validated(entry: dict) -> None:
    """Reçoit un incident déjà validé ailleurs (ex. A6 sur un autre ordinateur, via POST /incidents)."""
    kept = [r for r in validated() if r["incident_id"] != entry["incident_id"]]
    _rewrite("validated_incidents.jsonl", kept + [entry | {"validated": True, "received_at": now()}])


def review_cli(validate_id: str | None = None, reject_id: str | None = None, resolution: str | None = None,
               reason: str | None = None, reviewer: str = "humain") -> None:
    """`python run_agents.py review` : la file des diagnostics A2 à valider (human-in-the-loop de la mémoire)."""
    if validate_id:
        e = validate(validate_id, resolution or "résolution non précisée", reviewer=reviewer)
        print(f"✓ {validate_id} VALIDÉ par {reviewer} → ajouté à la mémoire d'incidents ({memory_dir() / 'validated_incidents.jsonl'})")
        print(f"   catégorie {e['category']} · résolution : {e['resolution']}")
        try:                                            # A6 distant (autre ordinateur) : best effort
            from agentkit.remote import RemoteIncidentSink
            sink = RemoteIncidentSink()
            if sink.url:
                sink.append({"id": e["incident_id"], "date": e["date"], "service": e["service"],
                             "category": e["category"], "validated": True, "summary": e["summary"],
                             "resolution": e["resolution"]})
                print(f"   → transmis à A6 ({sink.url}) pour l'estimation de récurrence")
        except Exception as exc:  # noqa: BLE001
            print(f"   (A6 non joignable : {exc.__class__.__name__})")
        return
    if reject_id:
        reject(reject_id, reason or "diagnostic jugé incorrect", reviewer=reviewer)
        print(f"✗ {reject_id} REJETÉ par {reviewer} : il ne sera jamais réutilisé comme précédent")
        return
    rows = pending()
    print(f"Mémoire : {memory_dir()}")
    print(f"Diagnostics en attente de validation humaine : {len(rows)}")
    for r in rows:
        print(f"   • {r['incident_id']:<9} {r['service']:<16} {r['category']:<11} {r['summary'][:90]}")
    print(f"Incidents validés (réutilisés par A2 et A6) : {len(validated())}")
    if rows:
        print('\nValider : python run_agents.py review --validate INC-042 --resolution "image reconstruite avec '
              'scikit-learn épinglé"\nRejeter : python run_agents.py review --reject INC-042 --reason "cause erronée"')


# ── A6 : historique des évaluations ────────────────────────────────────────────────────────
def record_assessment(row: dict) -> None:
    _append("a6_assessments.jsonl", row | {"recorded_at": now()})


def assessments(service: str | None = None) -> list[dict]:
    rows = _read("a6_assessments.jsonl")
    return [r for r in rows if service is None or r.get("service") == service]
