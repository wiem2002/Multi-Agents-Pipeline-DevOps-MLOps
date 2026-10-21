"""Système de mémoire multi-niveaux pour l'agent Optimizer BO07.

Composants de mémoire :
  1. Short-Term Memory (WorkingMemory) :
     - Mémoire de travail volatile du cycle d'analyse courant (contexte de la PR,
       fichiers modifiés, code AST, prédictions intermédiaires M1-M7).
  2. Episodic & Audit Memory (AuditMemory) :
     - Journal persistant des propositions émises (OptimizationProposal),
       avec statut de validation humaine (HITL : accepté, rejeté, modifié)
       et métriques d'impact réelles constatées.
  3. Semantic & Content Cache (SemanticCache) :
     - Mémoire d'évitement de calcul redondant (hash du contenu Dockerfile / YAML),
       permettant de retourner instantanément une proposition validée sans réévaluation.
"""
from __future__ import annotations
import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from schemas import OptimizationProposal


@dataclass
class WorkingMemory:
    """Mémoire à court terme du cycle d'inférence en cours."""
    session_id: str
    workflow_path: Optional[str] = None
    target_repo: Optional[str] = None
    current_runner: str = "linux_2_core"
    features_cache: Dict[str, Any] = field(default_factory=dict)
    active_proposals: List[OptimizationProposal] = field(default_factory=list)
    execution_trace: List[str] = field(default_factory=list)

    def log_step(self, step: str) -> None:
        ts = datetime.now(timezone.utc).strftime("%H:%M:%S")
        self.execution_trace.append(f"[{ts}] {step}")

    def clear(self) -> None:
        self.features_cache.clear()
        self.active_proposals.clear()
        self.execution_trace.clear()


class AuditMemory:
    """Mémoire épisodique persistante pour le suivi et l'apprentissage des retours HITL."""
    def __init__(self, storage_path: str = "data/cache/proposals_history.json"):
        self.storage_path = Path(storage_path)
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        self._history: List[Dict[str, Any]] = self._load()

    def _load(self) -> List[Dict[str, Any]]:
        if self.storage_path.exists():
            try:
                with open(self.storage_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                return []
        return []

    def save(self) -> None:
        with open(self.storage_path, "w", encoding="utf-8") as f:
            json.dump(self._history, f, indent=2, default=str)

    def record_proposal(self, proposal: OptimizationProposal, status: str = "pending") -> None:
        entry = {
            "event_id": proposal.event_id,
            "proposal_type": proposal.proposal_type.value,
            "confidence": proposal.confidence,
            "risk": proposal.risk,
            "expected_gain": proposal.expected_gain.model_dump(),
            "auto_executable": proposal.is_auto_executable(),
            "status": status,
            "timestamp": proposal.timestamp.isoformat(),
            "payload_summary": list(proposal.payload.keys()),
        }
        self._history.append(entry)
        self.save()

    def update_feedback(self, event_id: str, status: str, feedback_notes: str = "") -> bool:
        for item in self._history:
            if item.get("event_id") == event_id:
                item["status"] = status
                item["feedback_notes"] = feedback_notes
                item["reviewed_at"] = datetime.now(timezone.utc).isoformat()
                self.save()
                return True
        return False

    def list_history(self, limit: int = 10) -> List[Dict[str, Any]]:
        return self._history[-limit:]


class SemanticCache:
    """Cache de contenu pour éviter les réévaluations de fichiers ou configurations identiques."""
    def __init__(self, cache_dir: str = "data/cache/proposals_cache"):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def compute_hash(content: str) -> str:
        return hashlib.sha256(content.strip().encode("utf-8")).hexdigest()

    def get(self, content_hash: str) -> Optional[Dict[str, Any]]:
        path = self.cache_dir / f"{content_hash}.json"
        if path.exists():
            try:
                with open(path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                return None
        return None

    def put(self, content_hash: str, proposal_data: Dict[str, Any]) -> None:
        path = self.cache_dir / f"{content_hash}.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(proposal_data, f, indent=2, default=str)


class AgentMemory:
    """Interface unifiée de mémoire pour l'agent BO07."""
    def __init__(self, session_id: str = "default_session"):
        self.working = WorkingMemory(session_id=session_id)
        self.audit = AuditMemory()
        self.cache = SemanticCache()
