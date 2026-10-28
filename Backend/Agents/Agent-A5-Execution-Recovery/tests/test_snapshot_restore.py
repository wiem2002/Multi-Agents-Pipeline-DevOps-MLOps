"""B04 RESTORE_CONFIG depuis un snapshot, lot 6c : intégrité SHA-256, secrets jamais exposés — phase RED.

Un snapshot (``snapshot_ref``) doit avoir un SHA-256 égal à ``config_digest`` **avant** l'étape 1 de la saga :
sinon ``SNAPSHOT-CORRUPT`` (ou ``SNAPSHOT-NOT-FOUND``), ESCALATED / DENIED, zéro mutation, journal vide.
Le contenu du snapshot n'apparaît nulle part (résultat, outbox, fichier BO05, logs, aperçu, exceptions).

Décisions de test (ambiguïtés tranchées, à confirmer dans ``notes/decisions.md``) :
- snapshot introuvable : ESCALATED / DENIED (comme le corrompu), preuve ``SNAPSHOT-NOT-FOUND`` ;
- la lecture du snapshot n'est pas une mutation et n'est pas tentée sans ``snapshot_ref`` ;
- aperçu d'un snapshot introuvable : ``INVALID`` (detail non figé, mais jamais un contenu) ;
- ``SnapshotIntegrityError`` est définie dans ``a5.adapters.base`` (à côté des autres erreurs d'infrastructure).
"""

from __future__ import annotations

import base64
import hashlib
import logging
import sqlite3
from datetime import timedelta

import pytest
from conftest import CONFIG_TARGET, FixedJitter, restore_live

import a5.playbooks as playbooks
from a5.adapters.base import InfraPermanentError, SnapshotIntegrityError, TargetNotFoundError
from a5.adapters.mock import MockInfrastructureAdapter
from a5.fixtures import FIXTURE_NOW
from a5.schemas import OperationStatus, ReasonCode, RecoveryVerdict, payload_hash

OS = OperationStatus
RC = ReasonCode
RV = RecoveryVerdict
OP = "OP-000001"
REF = "SNAP-001"
SECRET = b'{"db_password": "hunter2"}'
BUDGET = {"max_duration_s": 300}


def digest(content: bytes) -> str:
    return "sha256:" + hashlib.sha256(content).hexdigest()


class CountingInfra(MockInfrastructureAdapter):
    """Mock qui compte les lectures de snapshot (aucune mutation n'est comptée par ce biais)."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.snapshot_reads: list[str] = []

    def read_snapshot(self, snapshot_ref):
        self.snapshot_reads.append(snapshot_ref)
        return super().read_snapshot(snapshot_ref)


def snap_env(make_restore_env, *, content=SECRET, stored=None, snapshots=None, **kw):
    """Env RESTORE_CONFIG dont ``config_digest`` = SHA-256 de ``content`` ; le snapshot stocké est ``stored``."""
    stored = content if stored is None else stored
    infra = CountingInfra(restore_live(), snapshots={REF: stored} if snapshots is None else snapshots)
    kw = {**BUDGET, "rng": FixedJitter(0.0), "infra": infra, "config_digest": digest(content), "snapshot_ref": REF, **kw}
    return make_restore_env(**kw)


def rows(env, sql):
    conn = sqlite3.connect(env.db_path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def all_exposed_text(env, result, caplog):
    """Tout ce qu'A5 a produit : résultat, outbox (livrée ou non), fichier BO05, journal des étapes, logs."""
    outbox = " ".join(p for (p,) in rows(env, "SELECT payload_json FROM audit_outbox"))
    audit = env.audit_file.read_text(encoding="utf-8") if env.audit_file.exists() else ""
    steps = repr(rows(env, "SELECT * FROM steps"))
    return " ".join([repr(result), result.model_dump_json(), outbox, audit, steps, caplog.text])


def forms(content: bytes) -> list[str]:
    return [content.decode(), content.hex(), base64.b64encode(content).decode(), "hunter2"]


# --------------------------------------------------------------------------
# Contrat
# --------------------------------------------------------------------------
def test_snapshot_ref_defaults_to_none(make_restore_action):
    assert make_restore_action().snapshot_ref is None


def test_snapshot_ref_is_accepted_when_well_formed(make_restore_action):
    assert make_restore_action(snapshot_ref=REF).snapshot_ref == REF


@pytest.mark.parametrize("bad", ["", " ", "-x", "a b", "x" * 200, "../etc/passwd", 12])
def test_snapshot_ref_rejects_malformed_values(make_restore_action, bad):
    with pytest.raises(ValueError):
        make_restore_action(snapshot_ref=bad)


def test_snapshot_ref_is_refused_on_other_action_types(make_action):
    with pytest.raises(ValueError):
        make_action(snapshot_ref=REF)


def test_the_payload_hash_covers_the_snapshot_ref(make_restore_action):
    assert payload_hash(make_restore_action(snapshot_ref="SNAP-001")) != payload_hash(
        make_restore_action(snapshot_ref="SNAP-002")
    )
    assert payload_hash(make_restore_action()) != payload_hash(make_restore_action(snapshot_ref=REF))


# --------------------------------------------------------------------------
# Mock : read_snapshot (lecture seule)
# --------------------------------------------------------------------------
def test_mock_read_snapshot_returns_the_bytes_without_mutating():
    infra = MockInfrastructureAdapter(restore_live(), snapshots={REF: SECRET})
    assert infra.read_snapshot(REF) == SECRET
    assert infra.mutations == 0
    assert infra.state == restore_live()


def test_mock_read_snapshot_unknown_ref_raises_target_not_found():
    infra = MockInfrastructureAdapter(restore_live(), snapshots={REF: SECRET})
    with pytest.raises(TargetNotFoundError):
        infra.read_snapshot("SNAP-404")


def test_mock_has_no_snapshot_by_default():
    with pytest.raises(TargetNotFoundError):
        MockInfrastructureAdapter(restore_live()).read_snapshot(REF)


def test_snapshot_integrity_error_is_a_permanent_error():
    assert issubclass(SnapshotIntegrityError, InfraPermanentError)


# --------------------------------------------------------------------------
# Snapshot sain : saga normale
# --------------------------------------------------------------------------
def test_healthy_snapshot_runs_the_normal_saga(make_restore_env):
    env = snap_env(make_restore_env)
    result = env.execute()
    assert (result.status, result.verdict, result.reason_code) == (OS.RECOVERED, RV.RECOVERED, None)
    assert env.infra.mutations == 2
    assert [r.method for r in env.infra.mutation_log] == ["apply_config", "restart_rollout"]
    assert env.infra.state.config_digest == digest(SECRET)
    assert env.infra.snapshot_reads.count(REF) >= 1


def test_without_snapshot_ref_the_snapshot_is_never_read(make_restore_env):
    infra = CountingInfra(restore_live(), snapshots={REF: SECRET})
    env = make_restore_env(infra=infra, rng=FixedJitter(0.0), **BUDGET)
    assert env.execute().status is OS.RECOVERED
    assert infra.snapshot_reads == []
    assert infra.mutations == 2


# --------------------------------------------------------------------------
# Négatifs : snapshot corrompu / introuvable -> refus avant toute mutation
# --------------------------------------------------------------------------
def test_corrupt_snapshot_is_escalated_and_denied_without_any_mutation(make_restore_env):
    env = snap_env(make_restore_env, stored=b'{"db_password": "tampered"}')
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.DENIED)
    assert "SNAPSHOT-CORRUPT" in result.evidence_ids
    assert result.verdict is not RV.RECOVERED
    assert env.infra.mutations == 0
    assert {"apply_config", "restart_rollout"}.isdisjoint(env.infra.calls)
    assert env.infra.state == restore_live()


def test_corrupt_snapshot_leaves_an_empty_saga_journal(make_restore_env):
    env = snap_env(make_restore_env, stored=b"tampered")
    env.execute()
    assert env.store.steps(OP) == ()
    assert rows(env, "SELECT COUNT(*) FROM steps") == [(0,)]


def test_corrupt_snapshot_releases_the_lock_and_stores_a_replayable_result(make_restore_env):
    env = snap_env(make_restore_env, stored=b"tampered")
    first = env.execute()
    assert rows(env, "SELECT COUNT(*) FROM locks WHERE owner IS NOT NULL") == [(0,)]
    assert env.execute() == first
    assert env.infra.mutations == 0


def test_corrupt_snapshot_is_detected_even_when_its_size_matches(make_restore_env):
    env = snap_env(make_restore_env, stored=SECRET.replace(b"hunter2", b"hunter3"))
    assert len(SECRET) == len(SECRET.replace(b"hunter2", b"hunter3"))
    assert "SNAPSHOT-CORRUPT" in env.execute().evidence_ids
    assert env.infra.mutations == 0


def test_empty_snapshot_is_corrupt(make_restore_env):
    env = snap_env(make_restore_env, stored=b"")
    result = env.execute()
    assert "SNAPSHOT-CORRUPT" in result.evidence_ids
    assert env.infra.mutations == 0


def test_missing_snapshot_is_escalated_without_any_mutation(make_restore_env):
    env = snap_env(make_restore_env, snapshots={})
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.DENIED)
    assert "SNAPSHOT-NOT-FOUND" in result.evidence_ids
    assert "SNAPSHOT-CORRUPT" not in result.evidence_ids
    assert env.infra.mutations == 0
    assert env.store.steps(OP) == ()


def test_the_approved_digest_must_match_not_the_default_config_target(make_restore_env):
    """Un snapshot valide pour CONFIG_TARGET n'est pas accepté pour un autre digest approuvé."""
    env = snap_env(make_restore_env, content=SECRET, stored=b"autre", config_digest=CONFIG_TARGET)
    assert "SNAPSHOT-CORRUPT" in env.execute().evidence_ids
    assert env.infra.mutations == 0


def test_playbook_raises_snapshot_integrity_error_before_any_write_and_without_content(make_restore_action):
    from a5.clock import FakeClock

    corrupt = b'{"db_password": "tampered"}'
    infra = MockInfrastructureAdapter(restore_live(), snapshots={REF: corrupt})
    action = make_restore_action(config_digest=digest(SECRET), snapshot_ref=REF)
    clock = FakeClock(FIXTURE_NOW)
    ctx = playbooks.PlaybookContext(
        clock=clock, metrics=None, deadline=FIXTURE_NOW + timedelta(seconds=60),
        lock_alive=lambda: True, journal=object(),
    )
    with pytest.raises(SnapshotIntegrityError) as caught:
        playbooks.get("restore_config").run(action, restore_live(), infra, 1, ctx=ctx)
    assert "tampered" not in str(caught.value) and "hunter" not in str(caught.value)
    assert infra.mutations == 0


# --------------------------------------------------------------------------
# Secrets : jamais exposés
# --------------------------------------------------------------------------
@pytest.mark.parametrize("scenario", ["healthy", "corrupt", "missing"])
def test_snapshot_content_never_appears_in_results_receipts_or_logs(make_restore_env, caplog, scenario):
    caplog.set_level(logging.DEBUG)
    kwargs = {
        "healthy": {},
        "corrupt": {"stored": SECRET + b" "},
        "missing": {"snapshots": {}},
    }[scenario]
    env = snap_env(make_restore_env, **kwargs)
    result = env.execute()
    text = all_exposed_text(env, result, caplog)
    for fragment in forms(SECRET) + forms(SECRET + b" "):
        assert fragment not in text, f"fragment de snapshot exposé : {fragment[:12]}"


def test_a_corrupt_stored_content_is_not_exposed_either(make_restore_env, caplog):
    caplog.set_level(logging.DEBUG)
    leaked = b'{"api_key": "sk-live-123456"}'
    env = snap_env(make_restore_env, stored=leaked)
    result = env.execute()
    text = all_exposed_text(env, result, caplog)
    assert "sk-live-123456" not in text
    assert leaked.hex() not in text


def test_receipt_keeps_the_existing_redacted_params(make_restore_env):
    env = snap_env(make_restore_env)
    env.execute()
    (payload,) = [p for (p,) in rows(env, "SELECT payload_json FROM audit_outbox")]
    assert "hunter2" not in payload
    assert "params_redacted" in payload


def test_duplicate_click_on_a_healthy_snapshot_applies_once(make_restore_env):
    env = snap_env(make_restore_env)
    first = env.execute()
    assert env.execute() == first
    assert env.infra.mutations == 2


# --------------------------------------------------------------------------
# Aperçu B02 d'un RESTORE_CONFIG avec snapshot : intégrité vérifiée, lecture seule
# --------------------------------------------------------------------------
def test_preview_with_a_healthy_snapshot_is_accepted_without_mutation(make_restore_env):
    env = snap_env(make_restore_env)
    result = env.executor.preview(env.action)
    assert result.reason_code is RC.PREVIEW
    assert env.infra.mutations == 0
    assert rows(env, "SELECT COUNT(*) FROM operations") == [(0,)]
    assert rows(env, "SELECT COUNT(*) FROM steps") == [(0,)]


def test_preview_with_a_corrupt_snapshot_is_invalid(make_restore_env):
    env = snap_env(make_restore_env, stored=b"tampered")
    result = env.executor.preview(env.action)
    assert (result.reason_code, result.detail) == (RC.INVALID, "SNAPSHOT_CORRUPT")
    assert (result.would_change, result.diff) == ((), ())
    assert env.infra.mutations == 0
    assert rows(env, "SELECT COUNT(*) FROM operations") == [(0,)]


def test_preview_with_a_missing_snapshot_is_invalid(make_restore_env):
    env = snap_env(make_restore_env, snapshots={})
    result = env.executor.preview(env.action)
    assert result.reason_code is RC.INVALID
    assert env.infra.mutations == 0


@pytest.mark.parametrize("scenario", ["healthy", "corrupt"])
def test_preview_never_exposes_the_snapshot_content(make_restore_env, caplog, scenario):
    caplog.set_level(logging.DEBUG)
    env = snap_env(make_restore_env, **({"stored": SECRET + b" "} if scenario == "corrupt" else {}))
    result = env.executor.preview(env.action)
    text = " ".join([repr(result), result.model_dump_json(), caplog.text])
    for fragment in forms(SECRET):
        assert fragment not in text
