"""Branches défensives de l'exécuteur (fail closed), ajoutées après la phase GREEN.

Chaque cas simule une panne rare : vérificateur qui lève, relecture impossible,
course perdue à la réservation, reçu impossible à construire.
"""

from __future__ import annotations

import pytest

from a5 import executor as executor_module
from a5.fixtures import load_fixture
from a5.schemas import AuditStatus, OperationStatus, ReasonCode, RecoveryVerdict, payload_hash
from a5.store import Conflict, Existing, KeyState

OS = OperationStatus
RC = ReasonCode
LIVE = load_fixture("AUTH_VALID").live_state


class RaisingVerifier:
    def verify(self, action, after):
        raise RuntimeError("sonde en panne")


class FlakyReadInfra:
    """Lecture OK au 1er appel (porte), en échec au 2ᵉ (revérification)."""

    def __init__(self, inner):
        self.inner = inner
        self.reads = 0

    def read_target(self, target):
        self.reads += 1
        if self.reads == 2:
            raise TimeoutError("lecture perdue")
        return self.inner.read_target(target)

    def restore_revision(self, *args, **kwargs):
        return self.inner.restore_revision(*args, **kwargs)


def test_verifier_failure_is_inconclusive_never_recovered(make_env):
    """D-007 : vérification impossible → HUMAN_REVIEW / INCONCLUSIVE, jamais RECOVERED."""
    env = make_env(verifier=RaisingVerifier())
    result = env.execute()
    assert (result.status, result.verdict) == (OS.HUMAN_REVIEW, RecoveryVerdict.INCONCLUSIVE)
    assert "VERIF-ERROR" in result.evidence_ids
    assert env.infra.mutations == 1
    assert env.store.lookup(env.action.idempotency_key).state is KeyState.COMPLETED


def test_recheck_read_failure_is_denied_without_mutation(make_env):
    from a5.adapters.mock import MockInfrastructureAdapter

    flaky = FlakyReadInfra(MockInfrastructureAdapter(LIVE))
    env = make_env(infra=flaky)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.DENIED, RC.DENIED)
    assert flaky.inner.mutations == 0
    assert env.store.lookup(env.action.idempotency_key) is None
    assert env.store.events("OP-000001")[-1] == (OS.READY, OS.DENIED)


def _race(env, outcome_factory):
    """Fait croire à l'exécuteur que la clé était libre au lookup puis prise à la réservation."""
    original_lookup = env.store.lookup
    calls = {"n": 0}

    def lookup(key):
        calls["n"] += 1
        return None if calls["n"] == 1 else original_lookup(key)

    env.store.lookup = lookup  # type: ignore[method-assign]
    env.store.reserve = lambda key, ph, op, now: outcome_factory()  # type: ignore[method-assign]


def test_lost_race_with_other_payload_is_key_conflict(make_env, make_action):
    winner = make_env()
    winner.execute()
    record = winner.store.lookup(winner.action.idempotency_key)
    env = make_env()  # cible encore en rev18 : seule la réservation révèle la course
    env.action = make_action(max_duration_s=60)
    _race(env, lambda: Conflict(record))
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.DENIED, RC.KEY_CONFLICT)
    assert env.infra.mutations == 0


def test_lost_race_replays_the_winner_result(make_env):
    winner = make_env()
    first = winner.execute()
    record = winner.store.lookup(winner.action.idempotency_key)
    env = make_env()
    _race(env, lambda: Existing(record))
    assert env.execute() == first
    assert env.infra.mutations == 0


def test_lost_race_while_winner_in_flight_is_busy(make_env):
    env = make_env()
    ph = payload_hash(env.action)
    op = env.store.create_operation(env.action, ph, env.clock.now())
    env.store.reserve(env.action.idempotency_key, ph, op, env.clock.now())
    in_flight = env.store.lookup(env.action.idempotency_key)
    _race(env, lambda: Existing(in_flight))
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.DENIED, RC.BUSY)
    assert env.infra.mutations == 0


def test_unbuildable_receipt_is_audit_incomplete(make_env, monkeypatch):
    """EV-030 : reçu impossible à construire → audit_status INCOMPLETE, rien publié."""

    def broken(*args, **kwargs):
        raise ValueError("autorisation absente du reçu")

    monkeypatch.setattr(executor_module, "build_receipt", broken)
    env = make_env("AUTH_EXPIRED")
    result = env.execute()
    assert (result.status, result.audit_status, result.audit_ref) == (OS.EXPIRED, AuditStatus.INCOMPLETE, None)
    assert env.audit_lines() == []


def test_refusal_contract_rejects_non_refusal_status():
    from a5.gate import GateCheck, Refusal

    with pytest.raises(ValueError):
        Refusal(status=OS.RUNNING, reason_code=RC.DENIED, detail=GateCheck.TARGET_MISMATCH)


def test_unknown_operation_status_lookup_raises(store):
    with pytest.raises(KeyError):
        store.get_status("OP-999999")
