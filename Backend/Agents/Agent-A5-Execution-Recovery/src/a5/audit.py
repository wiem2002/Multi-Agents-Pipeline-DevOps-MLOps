"""Traçabilité S10 (minimal) : reçu, masquage des secrets, outbox durable, faux BO05.

A5 **émet** ; BO05 **conserve** (D-015). Le reçu est écrit dans l'outbox SQLite
**avant** toute tentative de publication : une panne d'audit ne perd jamais la
trace d'une décision (``audit_status=PENDING``, EV-029). La publication est
idempotente par ``receipt_id`` (une opération = un reçu, D-026 §7).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Protocol

from a5.schemas import (
    ActionReceipt,
    ActionResult,
    ApprovedAction,
    AuditStatus,
    ContractModel,
    IdStr,
)
from a5.store import SqliteStateStore

__all__ = [
    "AuditAck",
    "AuditConflictError",
    "AuditSink",
    "AuditUnavailableError",
    "JsonlAuditSink",
    "build_receipt",
    "deliver",
    "flush_outbox",
    "receipt_id",
    "redact_params",
]

_log = logging.getLogger(__name__)

_SENSITIVE_MARKERS = (
    "token", "secret", "password", "passwd", "pwd", "key", "auth", "credential",
    "bearer", "cookie", "session", "private", "cert",
)
_SECRET_VALUE = re.compile(r"(?i)\bbearer\s|\bbasic\s|AKIA[0-9A-Z]{16}|-----BEGIN|\beyJ[\w-]{8,}")
"""Formes de valeurs secrètes reconnues même sous un nom anodin (jeton HTTP, clé AWS, PEM, JWT)."""
_MASK = "***"
_AUDIT_FILE = "bo05_audit.jsonl"


class AuditAck(ContractModel):
    """Accusé de réception de BO05."""

    audit_ref: IdStr


class AuditUnavailableError(Exception):
    """BO05 indisponible."""


class AuditConflictError(Exception):
    """Clé de publication déjà utilisée pour un reçu **différent** (jamais acquitté à tort)."""


class AuditSink(Protocol):
    """Port vers BO05 : publication idempotente par clé ; lève si indisponible."""

    def publish_once(self, receipt: ActionReceipt, key: str) -> AuditAck: ...


def _is_sensitive(name: str, value: object) -> bool:
    lowered = name.lower()
    if any(marker in lowered for marker in _SENSITIVE_MARKERS):
        return True
    return isinstance(value, str) and _SECRET_VALUE.search(value) is not None


def redact_params(params: Mapping[str, object]) -> dict[str, object]:
    """Copie des paramètres où toute clé sensible, ou valeur à forme de secret, est masquée."""
    return {k: (_MASK if _is_sensitive(k, v) else v) for k, v in params.items()}


def receipt_id(operation_id: str) -> str:
    """Identifiant du reçu d'une opération (clé de publication)."""
    return f"RCPT-{operation_id}"


def build_receipt(action: ApprovedAction, result: ActionResult, operation_id: str, payload_hash: str) -> ActionReceipt:
    """Reçu immuable : qui a autorisé, quoi, sur quelle cible, avec quel effet. Lève ``ValueError`` si incomplet."""
    del operation_id  # l'identifiant d'opération est porté par receipt_id / l'outbox
    return ActionReceipt(
        action_id=action.action_id,
        incident_id=action.incident_id,
        target=action.target,
        approval_ref=action.approval_ref,
        payload_hash=payload_hash,
        params_redacted=redact_params(action.params),
        evidence_ids=result.evidence_ids,
        before_revision=result.before_revision,
        after_revision=result.after_revision,
        status=result.status,
        reason_code=result.reason_code,
        timestamp=result.timestamp,
    )


class JsonlAuditSink:
    """Faux BO05 : fichier JSONL append-only, dédoublonné par clé (aucun réseau)."""

    def __init__(self, directory: Path, available: bool = True) -> None:
        self._file = Path(directory) / _AUDIT_FILE
        self.available = available
        self._lock = threading.Lock()

    def _published(self) -> dict[str, tuple[str, str | None]]:
        """Clés déjà publiées → (audit_ref, empreinte) ; une ligne corrompue est ignorée, pas bloquante."""
        if not self._file.exists():
            return {}
        published: dict[str, tuple[str, str | None]] = {}
        for line in self._file.read_text(encoding="utf-8").splitlines():
            try:
                entry = json.loads(line)
                published[entry["key"]] = (entry["audit_ref"], entry.get("digest"))
            except (ValueError, KeyError, TypeError):
                _log.warning("ligne d'audit illisible ignorée")
        return published

    def publish_once(self, receipt: ActionReceipt, key: str) -> AuditAck:
        if not self.available:
            raise AuditUnavailableError("BO05 indisponible (simulé)")
        body = receipt.model_dump(mode="json")
        digest = hashlib.sha256(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()
        with self._lock:
            published = self._published()
            if key in published:
                ref, known = published[key]
                if known != digest:
                    raise AuditConflictError("clé de publication déjà utilisée pour un autre reçu")
                return AuditAck(audit_ref=ref)
            ref = f"AUD-{len(published) + 1:04d}"
            line = json.dumps({"key": key, "audit_ref": ref, "digest": digest, "receipt": body}, ensure_ascii=False)
            with self._file.open("a", encoding="utf-8", newline="\n") as fh:
                fh.write(line + "\n")
            return AuditAck(audit_ref=ref)


def deliver(
    store: SqliteStateStore,
    sink: AuditSink,
    receipt: ActionReceipt,
    rid: str,
    operation_id: str,
    now: datetime,
) -> tuple[AuditStatus, str | None]:
    """Outbox d'abord, publication ensuite ; toute panne de BO05 donne ``PENDING`` (jamais d'exception)."""
    store.outbox_append(rid, operation_id, receipt.model_dump_json(), now)
    try:
        ack = sink.publish_once(receipt, rid)
    except Exception as exc:  # noqa: BLE001 - une panne d'audit ne doit ni bloquer ni perdre la trace
        _log.warning("publication d'audit en échec (%s) : reçu %s conservé dans l'outbox", type(exc).__name__, rid)
        store.outbox_record_attempt(rid)
        return AuditStatus.PENDING, None
    store.outbox_mark_delivered(rid, ack.audit_ref, now)
    return AuditStatus.DELIVERED, ack.audit_ref


def flush_outbox(store: SqliteStateStore, sink: AuditSink, now: datetime) -> int:
    """Republie les reçus en attente (idempotent) ; renvoie le nombre livré."""
    delivered = 0
    for rid, payload in store.outbox_pending():
        receipt = ActionReceipt.model_validate_json(payload)
        try:
            ack = sink.publish_once(receipt, rid)
        except Exception:  # noqa: BLE001 - reste en attente
            store.outbox_record_attempt(rid)
            continue
        store.outbox_mark_delivered(rid, ack.audit_ref, now)
        delivered += 1
    return delivered
