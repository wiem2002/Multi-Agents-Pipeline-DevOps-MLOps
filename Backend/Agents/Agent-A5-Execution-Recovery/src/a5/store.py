"""``SqliteStateStore`` : état durable d'A5 (S02 idempotence, S06 verrous, S10 outbox).

Garanties (D-005, D-014, D-015, D-026) :

- ``idempotency_keys.key`` est une **clé primaire** : une seule réservation gagne,
  même entre processus ; même clé + autre hash → ``Conflict`` ;
- chaque écriture passe par ``BEGIN IMMEDIATE`` (sérialisation des écrivains) ;
- les verrous ne sont jamais supprimés : le jeton de fencing est **monotone** ;
- l'outbox d'audit est append-only (une ligne par reçu, livrée ou non).

Une connexion par thread ; ``close()`` les ferme toutes (fichiers libérés sous Windows).
"""

from __future__ import annotations

import sqlite3
import threading
import weakref
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from types import TracebackType
from typing import Self

from a5.schemas import (
    SAGA_STEP_TRANSITIONS,
    ActionResult,
    ApprovedAction,
    OperationStatus,
    SagaStepRecord,
    SagaStepStatus,
    Target,
    is_allowed_transition,
)

__all__ = [
    "Conflict",
    "Existing",
    "InvalidTransitionError",
    "KeyRecord",
    "KeyState",
    "KeyStateError",
    "Reserved",
    "SqliteStateStore",
    "StoreClosedError",
    "target_key",
]


def target_key(target: Target) -> str:
    """Clé de verrou d'une cible : ``env/namespace/deployment``."""
    return f"{target.env}/{target.namespace}/{target.deployment}"


class KeyState(StrEnum):
    """État d'une clé d'idempotence."""

    RESERVED = "RESERVED"
    COMPLETED = "COMPLETED"
    UNKNOWN = "UNKNOWN"


class InvalidTransitionError(Exception):
    """Transition interdite par la machine à états, ou statut courant inattendu."""


class KeyStateError(Exception):
    """Opération sur une clé d'idempotence dans un état incompatible."""


class StoreClosedError(Exception):
    """Le magasin a été fermé : plus aucune lecture ni écriture."""


@dataclass(frozen=True)
class KeyRecord:
    """Contenu d'une clé d'idempotence."""

    key: str
    payload_hash: str
    state: KeyState
    operation_id: str
    result: ActionResult | None


@dataclass(frozen=True)
class Reserved:
    """La réservation a été créée pour ``operation_id``."""

    operation_id: str


@dataclass(frozen=True)
class Existing:
    """La clé existe déjà avec le même hash de payload."""

    record: KeyRecord


@dataclass(frozen=True)
class Conflict:
    """La clé existe déjà avec un **autre** hash de payload (``KEY_CONFLICT``)."""

    record: KeyRecord


_STATUSES = ", ".join(f"'{s.value}'" for s in OperationStatus)
_STEP_STATUSES = ", ".join(f"'{s.value}'" for s in SagaStepStatus)

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS operations (
    operation_id    TEXT PRIMARY KEY,
    action_id       TEXT NOT NULL,
    incident_id     TEXT NOT NULL,
    idempotency_key TEXT NOT NULL,
    payload_hash    TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ({_STATUSES})),
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS operation_events (
    operation_id TEXT NOT NULL REFERENCES operations(operation_id),
    seq          INTEGER NOT NULL,
    from_status  TEXT NOT NULL CHECK (from_status IN ({_STATUSES})),
    to_status    TEXT NOT NULL CHECK (to_status IN ({_STATUSES})),
    at           TEXT NOT NULL,
    UNIQUE (operation_id, seq)
);
CREATE TABLE IF NOT EXISTS idempotency_keys (
    key          TEXT PRIMARY KEY,
    payload_hash TEXT NOT NULL,
    state        TEXT NOT NULL CHECK (state IN ('RESERVED', 'COMPLETED', 'UNKNOWN')),
    operation_id TEXT NOT NULL REFERENCES operations(operation_id),
    result_json  TEXT,
    updated_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS locks (
    target_key    TEXT PRIMARY KEY,
    owner         TEXT,
    fencing_token INTEGER NOT NULL CHECK (fencing_token >= 1),
    expires_at    TEXT
);
CREATE TABLE IF NOT EXISTS audit_outbox (
    receipt_id   TEXT PRIMARY KEY,
    operation_id TEXT NOT NULL REFERENCES operations(operation_id),
    payload_json TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    delivered_at TEXT,
    audit_ref    TEXT,
    attempts     INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS steps (
    operation_id      TEXT NOT NULL REFERENCES operations(operation_id),
    step_no           INTEGER NOT NULL CHECK (step_no >= 1),
    name              TEXT NOT NULL,
    status            TEXT NOT NULL CHECK (status IN ({_STEP_STATUSES})),
    rv_before         TEXT NOT NULL,
    rv_after          TEXT,
    generation_before INTEGER,
    updated_at        TEXT NOT NULL,
    UNIQUE (operation_id, step_no)
);
CREATE TABLE IF NOT EXISTS stop_requests (
    operation_id TEXT PRIMARY KEY REFERENCES operations(operation_id),
    stop_ref     TEXT NOT NULL,
    requested_by TEXT NOT NULL,
    state        TEXT NOT NULL CHECK (state IN ('REQUESTED', 'HONORED', 'NOT_HONORED')),
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS circuit_events (
    family_key   TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    outcome      TEXT NOT NULL CHECK (outcome IN ('FAILURE', 'SUCCESS')),
    at           TEXT NOT NULL,
    UNIQUE (family_key, operation_id, outcome)
);
CREATE INDEX IF NOT EXISTS circuit_events_family_at ON circuit_events(family_key, at);
CREATE TABLE IF NOT EXISTS circuits (
    family_key TEXT PRIMARY KEY,
    state      TEXT NOT NULL CHECK (state IN ('CLOSED', 'OPEN', 'HALF_OPEN')),
    opened_at  TEXT,
    reset_at   TEXT,
    trial_op   TEXT,
    trial_at   TEXT
);
"""


def _ts(dt: datetime) -> str:
    """Horodatage ISO 8601 **UTC, format fixe** (microsecondes) : les comparaisons textuelles SQL sont sûres.

    Un datetime naïf est refusé ; tout fuseau est converti en UTC (revue base de données, D-037).
    """
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("datetime naïf refusé par le magasin d'état")
    return dt.astimezone(UTC).isoformat(timespec="microseconds")


def _parse_ts(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value is not None else None


def _opt_ts(value: datetime | None) -> str | None:
    return _ts(value) if value is not None else None


class SqliteStateStore:
    """Magasin d'état SQLite (mono-hôte ; PostgreSQL si multi-workers, D-011)."""

    def __init__(self, db_path: Path) -> None:
        self._path = Path(db_path)
        self._local = threading.local()
        self._all: list[sqlite3.Connection] = []
        self._all_lock = threading.Lock()
        self._closed = False
        self._conn().executescript(_SCHEMA)

    # ------------------------------------------------------------------ connexions
    def _conn(self) -> sqlite3.Connection:
        """Connexion du thread courant (créée à la demande) ; ``StoreClosedError`` après ``close()``."""
        if self._closed:
            raise StoreClosedError("magasin d'état fermé")
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self._path, isolation_level=None, check_same_thread=False, timeout=5.0)
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA foreign_keys = ON")
            self._local.conn = conn
            with self._all_lock:
                self._all.append(conn)
            # Thread terminé et collecté → sa connexion est fermée (pas de fuite de descripteurs).
            weakref.finalize(threading.current_thread(), self._release, conn)
        return conn

    def _release(self, conn: sqlite3.Connection) -> None:
        with self._all_lock:
            if conn in self._all:
                self._all.remove(conn)
        conn.close()

    @property
    def open_connections(self) -> int:
        """Nombre de connexions encore ouvertes (diagnostic et tests)."""
        with self._all_lock:
            return len(self._all)

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        """Transaction d'écriture sérialisée (``BEGIN IMMEDIATE``), annulée sur toute erreur, COMMIT compris."""
        conn = self._conn()
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise

    def close(self) -> None:
        """Ferme toutes les connexions (tous threads) ; toute utilisation ultérieure lève ``StoreClosedError``."""
        self._closed = True
        with self._all_lock:
            for conn in self._all:
                conn.close()
            self._all.clear()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        self.close()

    # ------------------------------------------------------------------ opérations
    def create_operation(self, action: ApprovedAction, payload_hash: str, now: datetime) -> str:
        """Crée une opération en ``RECEIVED`` ; identifiants séquentiels ``OP-000001``."""
        created = _ts(now)
        with self._write() as conn:
            (last,) = conn.execute(
                "SELECT COALESCE(MAX(CAST(substr(operation_id, 4) AS INTEGER)), 0) FROM operations"
            ).fetchone()
            operation_id = f"OP-{last + 1:06d}"
            conn.execute(
                "INSERT INTO operations(operation_id, action_id, incident_id, idempotency_key,"
                " payload_hash, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    operation_id,
                    action.action_id,
                    action.incident_id,
                    action.idempotency_key,
                    payload_hash,
                    OperationStatus.RECEIVED.value,
                    created,
                    created,
                ),
            )
        return operation_id

    def transition(
        self, operation_id: str, src: OperationStatus, dst: OperationStatus, now: datetime
    ) -> None:
        """Applique ``src → dst`` si la machine à états l'autorise et si le statut courant est ``src``."""
        if not is_allowed_transition(src, dst):
            raise InvalidTransitionError(f"transition interdite : {src} -> {dst}")
        with self._write() as conn:
            row = conn.execute("SELECT status FROM operations WHERE operation_id = ?", (operation_id,)).fetchone()
            if row is None or row[0] != src.value:
                raise InvalidTransitionError(f"statut courant différent de {src}")
            conn.execute(
                "UPDATE operations SET status = ?, updated_at = ? WHERE operation_id = ?",
                (dst.value, _ts(now), operation_id),
            )
            (seq,) = conn.execute(
                "SELECT COUNT(*) + 1 FROM operation_events WHERE operation_id = ?", (operation_id,)
            ).fetchone()
            conn.execute(
                "INSERT INTO operation_events(operation_id, seq, from_status, to_status, at) VALUES (?, ?, ?, ?, ?)",
                (operation_id, seq, src.value, dst.value, _ts(now)),
            )

    def get_status(self, operation_id: str) -> OperationStatus:
        row = self._conn().execute(
            "SELECT status FROM operations WHERE operation_id = ?", (operation_id,)
        ).fetchone()
        if row is None:
            raise KeyError(operation_id)
        return OperationStatus(row[0])

    def events(self, operation_id: str) -> list[tuple[OperationStatus, OperationStatus]]:
        rows = self._conn().execute(
            "SELECT from_status, to_status FROM operation_events WHERE operation_id = ? ORDER BY seq",
            (operation_id,),
        ).fetchall()
        return [(OperationStatus(a), OperationStatus(b)) for a, b in rows]

    # ------------------------------------------------------------------ idempotence
    @staticmethod
    def _record(row: tuple[str, str, str, str, str | None]) -> KeyRecord:
        key, payload_hash, state, operation_id, result_json = row
        result = ActionResult.model_validate_json(result_json) if result_json is not None else None
        return KeyRecord(key, payload_hash, KeyState(state), operation_id, result)

    def _select_key(self, conn: sqlite3.Connection, key: str) -> KeyRecord | None:
        row = conn.execute(
            "SELECT key, payload_hash, state, operation_id, result_json FROM idempotency_keys WHERE key = ?",
            (key,),
        ).fetchone()
        return self._record(row) if row is not None else None

    def lookup(self, key: str) -> KeyRecord | None:
        """Lecture seule d'une clé d'idempotence."""
        return self._select_key(self._conn(), key)

    def reserve(self, key: str, payload_hash: str, operation_id: str, now: datetime) -> Reserved | Existing | Conflict:
        """Réservation atomique : une seule opération gagne une clé donnée."""
        with self._write() as conn:
            cur = conn.execute(
                "INSERT INTO idempotency_keys(key, payload_hash, state, operation_id, result_json, updated_at)"
                " VALUES (?, ?, 'RESERVED', ?, NULL, ?) ON CONFLICT(key) DO NOTHING",
                (key, payload_hash, operation_id, _ts(now)),
            )
            if cur.rowcount == 1:
                return Reserved(operation_id)
            record = self._select_key(conn, key)
        if record is None:  # pragma: no cover - impossible : l'INSERT n'a été ignoré que parce que la clé existe
            raise KeyStateError("clé d'idempotence introuvable après conflit")
        return Existing(record) if record.payload_hash == payload_hash else Conflict(record)

    def _finish(self, key: str, operation_id: str, result: ActionResult, state: KeyState) -> None:
        with self._write() as conn:
            cur = conn.execute(
                "UPDATE idempotency_keys SET state = ?, result_json = ?, updated_at = ?"
                " WHERE key = ? AND operation_id = ? AND state = 'RESERVED'",
                (state.value, result.model_dump_json(), _ts(result.timestamp), key, operation_id),
            )
            if cur.rowcount != 1:
                raise KeyStateError("clé non réservée par cette opération")

    def complete(self, key: str, operation_id: str, result: ActionResult) -> None:
        """``RESERVED → COMPLETED`` avec le résultat final (rejoué tel quel sur doublon)."""
        self._finish(key, operation_id, result, KeyState.COMPLETED)

    def mark_unknown(self, key: str, operation_id: str, result: ActionResult) -> None:
        """``RESERVED → UNKNOWN`` : effet incertain, à réconcilier avant toute relance (D-006)."""
        self._finish(key, operation_id, result, KeyState.UNKNOWN)

    def settle_unknown(self, key: str, operation_id: str, result: ActionResult, state: KeyState) -> None:
        """Clé ``UNKNOWN`` après réconciliation (B08) : ``COMPLETED``, ou ``UNKNOWN`` avec le nouveau résultat."""
        if state is KeyState.RESERVED:
            raise ValueError("une clé réconciliée ne redevient jamais RESERVED")
        with self._write() as conn:
            cur = conn.execute(
                "UPDATE idempotency_keys SET state = ?, result_json = ?, updated_at = ?"
                " WHERE key = ? AND operation_id = ? AND state = 'UNKNOWN'",
                (state.value, result.model_dump_json(), _ts(result.timestamp), key, operation_id),
            )
            if cur.rowcount != 1:
                raise KeyStateError("clé non UNKNOWN pour cette opération")

    def resume_count(self, operation_id: str) -> int:
        """Nombre de reprises déjà tentées (événements ``RECONCILING → RUNNING``) pour une opération."""
        (count,) = self._conn().execute(
            "SELECT COUNT(*) FROM operation_events WHERE operation_id = ? AND from_status = ? AND to_status = ?",
            (operation_id, OperationStatus.RECONCILING.value, OperationStatus.RUNNING.value),
        ).fetchone()
        return int(count)

    def abandon(self, key: str, operation_id: str) -> None:
        """Libère une réservation (refus après réservation, D-018) ; jamais une clé terminée."""
        with self._write() as conn:
            conn.execute(
                "DELETE FROM idempotency_keys WHERE key = ? AND operation_id = ? AND state = 'RESERVED'",
                (key, operation_id),
            )

    # ------------------------------------------------------------------ journal de saga (S09)
    def step_start(
        self,
        operation_id: str,
        step_no: int,
        name: str,
        *,
        rv_before: str,
        generation_before: int | None,
        now: datetime,
    ) -> None:
        """Checkpoint ``STARTED`` **avant** la mutation ; une étape ``UNCERTAIN`` est relancée (reprise B08)."""
        with self._write() as conn:
            row = conn.execute(
                "SELECT status FROM steps WHERE operation_id = ? AND step_no = ?", (operation_id, step_no)
            ).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO steps(operation_id, step_no, name, status, rv_before, rv_after, generation_before,"
                    " updated_at) VALUES (?, ?, ?, ?, ?, NULL, ?, ?)",
                    (operation_id, step_no, name, SagaStepStatus.STARTED.value, rv_before, generation_before, _ts(now)),
                )
            elif row[0] == SagaStepStatus.UNCERTAIN.value:
                conn.execute(
                    "UPDATE steps SET status = ?, name = ?, rv_before = ?, rv_after = NULL, generation_before = ?,"
                    " updated_at = ? WHERE operation_id = ? AND step_no = ?",
                    (SagaStepStatus.STARTED.value, name, rv_before, generation_before, _ts(now), operation_id, step_no),
                )
            else:
                raise KeyStateError(f"étape {step_no} déjà {row[0]} : relance interdite")

    def step_finish(
        self,
        operation_id: str,
        step_no: int,
        status: SagaStepStatus,
        *,
        rv_after: str | None = None,
        now: datetime,
    ) -> None:
        """Clôt une étape selon ``SAGA_STEP_TRANSITIONS`` (``STARTED`` passe par ``step_start``)."""
        with self._write() as conn:
            row = conn.execute(
                "SELECT status FROM steps WHERE operation_id = ? AND step_no = ?", (operation_id, step_no)
            ).fetchone()
            if row is None:
                raise KeyStateError(f"étape {step_no} absente du journal")
            src = SagaStepStatus(row[0])
            if status is SagaStepStatus.STARTED or status not in SAGA_STEP_TRANSITIONS[src]:
                raise KeyStateError(f"transition d'étape interdite : {src} -> {status}")
            cur = conn.execute(
                "UPDATE steps SET status = ?, rv_after = COALESCE(?, rv_after), updated_at = ?"
                " WHERE operation_id = ? AND step_no = ? AND status = ?",
                (status.value, rv_after, _ts(now), operation_id, step_no, src.value),
            )
            if cur.rowcount != 1:  # garde SQL : défense en profondeur hors verrou d'écriture
                raise KeyStateError("étape modifiée entre la lecture et l'écriture")

    def steps(self, operation_id: str) -> tuple[SagaStepRecord, ...]:
        """Journal des étapes d'une opération, par numéro d'étape."""
        rows = self._conn().execute(
            "SELECT step_no, name, status, rv_before, rv_after, generation_before FROM steps"
            " WHERE operation_id = ? ORDER BY step_no",
            (operation_id,),
        ).fetchall()
        return tuple(
            SagaStepRecord(
                step_no=no, name=name, status=SagaStepStatus(status), rv_before=rv_before, rv_after=rv_after,
                generation_before=generation,
            )
            for no, name, status, rv_before, rv_after, generation in rows
        )

    # ------------------------------------------------------------------ arrêt d'urgence (B05)
    def request_stop(self, operation_id: str, stop_ref: str, requested_by: str, now: datetime) -> bool:
        """Enregistre une demande d'arrêt ; la première gagne (idempotent). ``True`` si elle a été créée."""
        with self._write() as conn:
            cur = conn.execute(
                "INSERT INTO stop_requests(operation_id, stop_ref, requested_by, state, created_at, updated_at)"
                " VALUES (?, ?, ?, 'REQUESTED', ?, ?) ON CONFLICT(operation_id) DO NOTHING",
                (operation_id, stop_ref, requested_by, _ts(now), _ts(now)),
            )
            return cur.rowcount == 1

    def stop_state(self, operation_id: str) -> str | None:
        row = self._conn().execute(
            "SELECT state FROM stop_requests WHERE operation_id = ?", (operation_id,)
        ).fetchone()
        return row[0] if row is not None else None

    def settle_stop(self, operation_id: str, state: str, now: datetime) -> None:
        """``REQUESTED → HONORED | NOT_HONORED`` ; un état final n'est jamais modifié."""
        if state not in ("HONORED", "NOT_HONORED"):
            raise ValueError("état d'arrêt final inconnu")
        with self._write() as conn:
            conn.execute(
                "UPDATE stop_requests SET state = ?, updated_at = ? WHERE operation_id = ? AND state = 'REQUESTED'",
                (state, _ts(now), operation_id),
            )

    # ------------------------------------------------------------------ coupe-circuit (B03)
    def circuit_row(self, family: str) -> tuple[str, datetime | None, datetime | None, str | None] | None:
        row = self._conn().execute(
            "SELECT state, opened_at, reset_at, trial_op FROM circuits WHERE family_key = ?", (family,)
        ).fetchone()
        if row is None:
            return None
        state, opened_at, reset_at, trial_op = row
        return state, _parse_ts(opened_at), _parse_ts(reset_at), trial_op

    def circuit_failures(self, family: str, window_start: datetime, reset_at: datetime | None) -> int:
        """Échecs de la famille dans la fenêtre (``at > window_start``) et depuis la dernière fermeture."""
        (count,) = self._conn().execute(
            "SELECT COUNT(*) FROM circuit_events WHERE family_key = ? AND outcome = 'FAILURE' AND at > ?"
            " AND (? IS NULL OR at >= ?)",
            (family, _ts(window_start), _opt_ts(reset_at), _opt_ts(reset_at)),
        ).fetchone()
        return int(count)

    def circuit_admit(
        self, family: str, operation_id: str, now: datetime, cooldown: timedelta, trial_lease: timedelta | None = None
    ) -> bool:
        """``True`` = refusé. OPEN refroidi → HALF_OPEN avec **un** essai (transaction sérialisée).

        L'essai a un bail d'un cooldown : un essai qui ne rend jamais compte (crash) n'immobilise pas la famille.
        """
        with self._write() as conn:
            row = conn.execute(
                "SELECT state, opened_at, trial_at FROM circuits WHERE family_key = ?", (family,)
            ).fetchone()
            if row is None or row[0] == "CLOSED":
                return False
            if row[0] == "HALF_OPEN":
                trial_at = _parse_ts(row[2])
                if trial_at is not None and now < trial_at + (trial_lease or cooldown):
                    return True
            else:
                opened_at = _parse_ts(row[1])
                if opened_at is None or now < opened_at + cooldown:
                    return True
            conn.execute(
                "UPDATE circuits SET state = 'HALF_OPEN', trial_op = ?, trial_at = ? WHERE family_key = ?",
                (operation_id, _ts(now), family),
            )
            return False

    def operation_action_id(self, operation_id: str) -> str | None:
        """``action_id`` d'une opération (lien d'une demande d'arrêt avec son action, B05)."""
        row = self._conn().execute(
            "SELECT action_id FROM operations WHERE operation_id = ?", (operation_id,)
        ).fetchone()
        return row[0] if row is not None else None

    def circuit_record(
        self, family: str, operation_id: str, outcome: str, now: datetime, threshold: int, window_start: datetime
    ) -> None:
        """Enregistre une issue ; ouvre (seuil atteint) ou conclut l'essai HALF_OPEN."""
        with self._write() as conn:
            # Purge : les événements hors fenêtre ne comptent plus (croissance bornée).
            conn.execute(
                "DELETE FROM circuit_events WHERE family_key = ? AND at <= ?", (family, _ts(window_start))
            )
            # Une opération compte une seule fois par issue (rejeu, réconciliation de la même opération).
            conn.execute(
                "INSERT INTO circuit_events(family_key, operation_id, outcome, at) VALUES (?, ?, ?, ?)"
                " ON CONFLICT(family_key, operation_id, outcome) DO NOTHING",
                (family, operation_id, outcome, _ts(now)),
            )
            row = conn.execute(
                "SELECT state, reset_at, trial_op FROM circuits WHERE family_key = ?", (family,)
            ).fetchone()
            if row is not None and row[0] == "HALF_OPEN":
                if row[2] != operation_id:
                    return
                if outcome == "SUCCESS":
                    conn.execute(
                        "UPDATE circuits SET state = 'CLOSED', opened_at = NULL, reset_at = ?, trial_op = NULL"
                        " WHERE family_key = ?",
                        (_ts(now), family),
                    )
                else:
                    conn.execute(
                        "UPDATE circuits SET state = 'OPEN', opened_at = ?, trial_op = NULL WHERE family_key = ?",
                        (_ts(now), family),
                    )
                return
            if outcome != "FAILURE" or (row is not None and row[0] == "OPEN"):
                return
            reset_at = row[1] if row is not None else None
            (count,) = conn.execute(
                "SELECT COUNT(*) FROM circuit_events WHERE family_key = ? AND outcome = 'FAILURE' AND at > ?"
                " AND (? IS NULL OR at >= ?)",
                (family, _ts(window_start), reset_at, reset_at),
            ).fetchone()
            if count >= threshold:
                conn.execute(
                    "INSERT INTO circuits(family_key, state, opened_at, reset_at, trial_op) VALUES (?, 'OPEN', ?, NULL, NULL)"
                    " ON CONFLICT(family_key) DO UPDATE SET state = 'OPEN', opened_at = excluded.opened_at,"
                    " trial_op = NULL",
                    (family, _ts(now)),
                )

    def circuit_release(self, family: str, operation_id: str) -> None:
        """Essai HALF_OPEN qui n'a pas atteint RUNNING : retour à OPEN, ``opened_at`` inchangé."""
        with self._write() as conn:
            conn.execute(
                "UPDATE circuits SET state = 'OPEN', trial_op = NULL"
                " WHERE family_key = ? AND state = 'HALF_OPEN' AND trial_op = ?",
                (family, operation_id),
            )

    # ------------------------------------------------------------------ verrous
    def acquire_lock(self, target_key: str, owner: str, ttl_s: int, now: datetime) -> int | None:
        """Prend le verrou si libre ou expiré ; renvoie un jeton strictement croissant, sinon ``None``."""
        expires = _ts(now + timedelta(seconds=ttl_s))
        with self._write() as conn:
            row = conn.execute(
                "SELECT owner, fencing_token, expires_at FROM locks WHERE target_key = ?", (target_key,)
            ).fetchone()
            if row is None:
                token = 1
                conn.execute(
                    "INSERT INTO locks(target_key, owner, fencing_token, expires_at) VALUES (?, ?, ?, ?)",
                    (target_key, owner, token, expires),
                )
                return token
            held_by, last_token, expires_at = row
            if held_by is not None and expires_at is not None and datetime.fromisoformat(expires_at) > now:
                return None
            token = last_token + 1
            conn.execute(
                "UPDATE locks SET owner = ?, fencing_token = ?, expires_at = ? WHERE target_key = ?",
                (owner, token, expires, target_key),
            )
            return token

    def release_lock(self, target_key: str, owner: str, token: int) -> bool:
        """Libère le verrou seulement pour son détenteur et son jeton courant."""
        with self._write() as conn:
            cur = conn.execute(
                "UPDATE locks SET owner = NULL, expires_at = NULL"
                " WHERE target_key = ? AND owner = ? AND fencing_token = ?",
                (target_key, owner, token),
            )
            return cur.rowcount == 1

    def check_token(self, target_key: str, token: int, now: datetime) -> bool:
        """Vrai si ``token`` est le jeton courant d'un verrou tenu et non expiré."""
        _ts(now)  # refuse un datetime naïf
        row = self._conn().execute(
            "SELECT owner, fencing_token, expires_at FROM locks WHERE target_key = ?", (target_key,)
        ).fetchone()
        if row is None:
            return False
        held_by, current, expires_at = row
        return (
            held_by is not None
            and current == token
            and expires_at is not None
            and datetime.fromisoformat(expires_at) > now
        )

    # ------------------------------------------------------------------ outbox d'audit
    def outbox_append(self, receipt_id: str, operation_id: str, payload_json: str, now: datetime) -> bool:
        """Ajoute un reçu à l'outbox ; ``False`` s'il y est déjà (livré ou non)."""
        with self._write() as conn:
            cur = conn.execute(
                "INSERT INTO audit_outbox(receipt_id, operation_id, payload_json, created_at)"
                " VALUES (?, ?, ?, ?) ON CONFLICT(receipt_id) DO NOTHING",
                (receipt_id, operation_id, payload_json, _ts(now)),
            )
            return cur.rowcount == 1

    def outbox_pending(self) -> list[tuple[str, str]]:
        rows = self._conn().execute(
            "SELECT receipt_id, payload_json FROM audit_outbox WHERE delivered_at IS NULL ORDER BY rowid"
        ).fetchall()
        return [(rid, payload) for rid, payload in rows]

    def outbox_mark_delivered(self, receipt_id: str, audit_ref: str, now: datetime) -> None:
        with self._write() as conn:
            conn.execute(
                "UPDATE audit_outbox SET delivered_at = ?, audit_ref = ?, attempts = attempts + 1"
                " WHERE receipt_id = ? AND delivered_at IS NULL",
                (_ts(now), audit_ref, receipt_id),
            )

    def outbox_record_attempt(self, receipt_id: str) -> None:
        with self._write() as conn:
            conn.execute("UPDATE audit_outbox SET attempts = attempts + 1 WHERE receipt_id = ?", (receipt_id,))
