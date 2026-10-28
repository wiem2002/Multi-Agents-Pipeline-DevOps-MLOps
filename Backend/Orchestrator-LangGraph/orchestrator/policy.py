"""Service Policy/HITL (D-043) : transforme une décision **humaine** en ``ApprovedAction`` vérifiable.

- ``approve`` : après le clic humain, construit l'``ApprovedAction`` (contrat A5 validé), tire un
  ``approval_ref`` imprévisible et enregistre le ``payload_hash`` exact ; idempotent par proposition.
- ``verify`` (appelé par A5 via HTTP) : ``VALID`` seulement si la référence existe, n'est ni rejetée
  ni révoquée ni expirée, et si action, incident, clé d'idempotence **et** empreinte du payload sont
  identiques à ce qui a été approuvé. Toute modification après approbation → ``REVOKED``.
- Aucun droit d'arrêt (B05) n'est émis pour l'instant : ``verify_stop`` répond ``UNKNOWN_REF``.

Persistance SQLite (une connexion par opération, verrou d'écriture) : une approbation survit au
redémarrage de l'orchestrateur.
"""

from __future__ import annotations

import json
import re
import secrets
import sqlite3
import threading
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from a5.clock import Clock
from a5.schemas import parse_approved_action, payload_hash

from orchestrator.planner import Proposal

__all__ = ["REVIEWER_PATTERN", "PolicyStore"]

REVIEWER_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._@-]{0,63}$"
"""Identifiant d'approbateur : motif unique partagé par l'API, le nœud HITL et Policy."""
_APPROVER = re.compile(REVIEWER_PATTERN)
_SCHEMA = """
CREATE TABLE IF NOT EXISTS decisions (
    proposal_id     TEXT PRIMARY KEY,
    status          TEXT NOT NULL CHECK (status IN ('APPROVED', 'REJECTED', 'REVOKED')),
    approval_ref    TEXT UNIQUE,
    action_id       TEXT,
    incident_id     TEXT NOT NULL,
    idempotency_key TEXT,
    payload_hash    TEXT,
    action_json     TEXT,
    approver        TEXT NOT NULL,
    comment         TEXT NOT NULL DEFAULT '',
    decided_at      TEXT NOT NULL,
    expires_at      TEXT
);
CREATE TABLE IF NOT EXISTS executions (
    flow_id      TEXT PRIMARY KEY,
    incident_id  TEXT NOT NULL,
    outcome      TEXT NOT NULL,
    before_rev   TEXT,
    after_rev    TEXT,
    recorded_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS executions_by_incident ON executions (incident_id);
"""


def _iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


def _approver(value: object) -> str:
    if not isinstance(value, str) or not _APPROVER.fullmatch(value):
        raise ValueError("identifiant d'approbateur invalide")
    return value


class PolicyStore:
    """Décisions HITL et autorisations liées au payload (SQLite)."""

    def __init__(self, db_path: Path, clock: Clock, *, ttl_s: int = 900) -> None:
        if isinstance(ttl_s, bool) or not isinstance(ttl_s, int) or not 0 < ttl_s <= 3600:
            raise ValueError("ttl_s doit être un entier dans ]0, 3600]")
        self._path = Path(db_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._clock = clock
        self._ttl = ttl_s
        self._lock = threading.Lock()
        with closing(self._connect()) as conn, conn:
            conn.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._path, timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")  # verify (lecture, A5) concurrent d'approve (écriture)
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _row(self, conn: sqlite3.Connection, proposal_id: str) -> sqlite3.Row | None:
        return conn.execute("SELECT * FROM decisions WHERE proposal_id = ?", (proposal_id,)).fetchone()

    # ------------------------------------------------------------------ décisions humaines
    def approve(self, proposal: Proposal, *, approver: str) -> dict[str, Any]:
        """Émet l'``ApprovedAction`` (JSON) ; rejouer la même proposition (même flux) → même autorisation.

        L'identifiant de proposition est propre au flux (planner) : un nouveau flux obtient toujours une
        nouvelle autorisation, jamais une ancienne expirée.
        """
        who = _approver(approver)
        action_id = f"ACT-{proposal.proposal_id.removeprefix('PROP-')}"
        if len(action_id) > 100:
            raise ValueError("identifiant d'action trop long")
        with self._lock, closing(self._connect()) as conn, conn:
            row = self._row(conn, proposal.proposal_id)
            if row is not None:
                if row["status"] != "APPROVED":
                    raise PermissionError(f"proposition déjà {row['status']}")
                return json.loads(row["action_json"])
            now = self._clock.now()
            expires = now + timedelta(seconds=self._ttl)
            raw = {
                "schema_version": "1.0",
                "incident_id": proposal.incident_id,
                "action_id": action_id,
                "action_type": proposal.action_type,
                "target": proposal.target,
                "approval_ref": f"AUTH-{secrets.token_hex(16).upper()}",
                "approval_expires_at": _iso(expires),
                "expected_current_revision": proposal.expected_current_revision,
                "idempotency_key": action_id,
                "max_duration_s": proposal.max_duration_s,
                "rollback_revision": proposal.rollback_revision,
                "rollback_digest": proposal.rollback_digest,
                "playbook_id": proposal.playbook_id,
                "scope": proposal.scope,
                "expected_uid": proposal.expected_uid,
                "expected_resource_version": proposal.expected_resource_version,
                "slo_targets": proposal.slo_targets,
            }
            approved = parse_approved_action(raw)  # contrat A5 strict : refuse toute proposition non conforme
            action = approved.model_dump(mode="json", exclude_defaults=True)
            conn.execute(
                "INSERT INTO decisions (proposal_id, status, approval_ref, action_id, incident_id, idempotency_key,"
                " payload_hash, action_json, approver, decided_at, expires_at)"
                " VALUES (?, 'APPROVED', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    proposal.proposal_id,
                    approved.approval_ref,
                    approved.action_id,
                    approved.incident_id,
                    approved.idempotency_key,
                    payload_hash(approved),
                    json.dumps(action, sort_keys=True),
                    who,
                    _iso(now),
                    _iso(expires),
                ),
            )
            return action

    def reject(self, proposal: Proposal, *, approver: str, comment: str) -> None:
        """Rejet humain ; définitif (une proposition rejetée ne peut plus être approuvée)."""
        who = _approver(approver)
        with self._lock, closing(self._connect()) as conn, conn:
            row = self._row(conn, proposal.proposal_id)
            if row is not None:
                if row["status"] == "REJECTED":
                    return
                raise PermissionError(f"proposition déjà {row['status']}")
            conn.execute(
                "INSERT INTO decisions (proposal_id, status, incident_id, approver, comment, decided_at)"
                " VALUES (?, 'REJECTED', ?, ?, ?, ?)",
                (proposal.proposal_id, proposal.incident_id, who, str(comment)[:500], _iso(self._clock.now())),
            )

    def revoke(self, approval_ref: str) -> bool:
        """Révocation d'une autorisation encore valide (A5 la verra à sa prochaine vérification)."""
        with self._lock, closing(self._connect()) as conn, conn:
            cur = conn.execute(
                "UPDATE decisions SET status = 'REVOKED' WHERE approval_ref = ? AND status = 'APPROVED'",
                (approval_ref,),
            )
            return cur.rowcount == 1

    def decision_of(self, proposal_id: str) -> str | None:
        with closing(self._connect()) as conn:
            row = self._row(conn, proposal_id)
        return None if row is None else str(row["status"])

    def list_decisions(self) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT proposal_id, status, approval_ref, action_id, incident_id, approver, comment,"
                " decided_at, expires_at FROM decisions ORDER BY decided_at DESC LIMIT 100"
            ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ registre des actions appliquées
    def record_execution(
        self, *, flow_id: str, incident_id: str, outcome: str, before_rev: str | None, after_rev: str | None
    ) -> None:
        """Note qu'une action a (peut-être) modifié la cible pour cet incident ; idempotent par flux."""
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute(
                "INSERT OR REPLACE INTO executions (flow_id, incident_id, outcome, before_rev, after_rev, recorded_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (flow_id, incident_id, outcome[:64], before_rev, after_rev, _iso(self._clock.now())),
            )

    def executions_for(self, incident_id: str) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT flow_id, outcome, before_rev, after_rev, recorded_at FROM executions"
                " WHERE incident_id = ? ORDER BY recorded_at, rowid",
                (incident_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ vérifications (appelées par A5)
    def verify(
        self, *, approval_ref: str, action_id: str, incident_id: str, idempotency_key: str, payload_hash: str
    ) -> str:
        """``VALID`` · ``REVOKED`` · ``UNKNOWN_REF`` (jamais d'exception pour une entrée bien typée)."""
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM decisions WHERE approval_ref = ?", (approval_ref,)).fetchone()
        if row is None:
            return "UNKNOWN_REF"
        if row["status"] != "APPROVED":
            return "REVOKED"
        bound = (row["action_id"], row["incident_id"], row["idempotency_key"], row["payload_hash"])
        if bound != (action_id, incident_id, idempotency_key, payload_hash):
            return "REVOKED"
        if self._clock.now() >= datetime.fromisoformat(row["expires_at"]):
            return "REVOKED"
        return "VALID"

    def verify_stop(self, *, stop_ref: str, action_id: str, idempotency_key: str, requested_by: str) -> str:
        """Aucun droit d'arrêt n'est émis par ce service (B05 non branché) : toujours ``UNKNOWN_REF``."""
        del stop_ref, action_id, idempotency_key, requested_by  # signature du port, inutilisés tant que B05 est absent
        return "UNKNOWN_REF"
