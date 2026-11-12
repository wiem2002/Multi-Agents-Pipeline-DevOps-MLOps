"""Correctifs issus des revues des lots 6a/6b (code, sécurité, base de données) — tests écrits avant le code (RED).

- HIGH : une demande d'arrêt est liée à **son** action (``action_id`` ≠ celui de l'opération de la clé → DENIED) ;
- HIGH : un essai HALF_OPEN ne reste jamais bloqué (bail d'un cooldown ; issue non comptée de l'essai → retour OPEN) ;
- HIGH : horodatages SQLite normalisés UTC, format fixe (comparaisons textuelles sûres) ;
- MEDIUM : demande d'arrêt toujours soldée (refus après le stop, reconcile) ; issues dédupliquées par opération ;
  preuve explicite d'un état partiel laissé par un arrêt honoré.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta, timezone

from test_stop import WriteHookInfra, stop, stop_rows

import a5.schemas as schemas
from a5.adapters.base import InfraUncertainError
from a5.adapters.mock import MockInfrastructureAdapter
from a5.circuit import CircuitBreaker
from a5.fixtures import load_fixture
from a5.policy_client import FakePolicyService, PolicyDecision
from a5.schemas import CircuitStatus, MetricsSample, OperationStatus, RecoveryVerdict
from a5.store import _ts

OS = OperationStatus
RV = RecoveryVerdict
LIVE = load_fixture("AUTH_VALID").live_state
OP = "OP-000001"
FAMILY = "ROLLBACK_DEPLOYMENT:staging/mlops/prediction-api"
OK = MetricsSample(samples=60, requests=600, error_rate=0.004, p95_ms=320.0)


# --------------------------------------------------------------------------
# HIGH : stop lié à son action
# --------------------------------------------------------------------------
def test_a_stop_for_another_action_is_denied_and_writes_nothing(make_env):
    infra = WriteHookInfra(LIVE)
    env = make_env("AUTH_VALID", infra=infra, verdict=RV.RECOVERED)
    receipts = []
    infra.hooks[("restore_revision", 1)] = lambda: receipts.append(stop(env, action_id="ACT-AUTRE"))
    result = env.execute()
    (receipt,) = receipts
    assert (receipt.status, receipt.detail) == (schemas.StopStatus.DENIED, "ACTION_MISMATCH")
    assert stop_rows(env) == []
    assert not any(e.startswith("STOP-") for e in result.evidence_ids)


def test_a_stop_for_another_action_on_a_finished_operation_leaks_nothing(make_env):
    env = make_env("AUTH_VALID", verdict=RV.RECOVERED)
    env.execute()
    receipt = stop(env, action_id="ACT-AUTRE")
    assert (receipt.status, receipt.detail, receipt.evidence_ids) == (schemas.StopStatus.DENIED, "ACTION_MISMATCH", ())


# --------------------------------------------------------------------------
# HIGH : HALF_OPEN jamais bloqué
# --------------------------------------------------------------------------
def opened(store, clock):
    breaker = CircuitBreaker(store, clock)
    for i in range(3):
        breaker.record(FAMILY, f"OP-F{i}", OS.ESCALATED)
    return breaker


def test_a_half_open_trial_that_never_reports_expires_after_its_lease(store, clock):
    # Bail = max(cooldown, durée maximale d'une exécution + grâce du verrou = 930 s) : jamais deux essais à la fois.
    breaker = opened(store, clock)
    clock.advance(600)
    assert breaker.admit(FAMILY, "OP-TRIAL") is None  # essai admis, puis le processus disparaît
    clock.advance(929)
    assert breaker.admit(FAMILY, "OP-NEW") is not None  # essai lent (≤ 900 s + grâce) : toujours seul
    clock.advance(1)
    assert breaker.admit(FAMILY, "OP-NEW") is None  # bail expiré : nouvel essai
    assert breaker.state(FAMILY).state is CircuitStatus.HALF_OPEN


def test_an_uncounted_outcome_of_the_trial_releases_it(store, clock):
    breaker = opened(store, clock)
    clock.advance(600)
    assert breaker.admit(FAMILY, "OP-TRIAL") is None
    breaker.record(FAMILY, "OP-TRIAL", OS.CANCELLED)  # essai arrêté (B05) : ni succès ni échec
    assert breaker.state(FAMILY).state is CircuitStatus.OPEN
    assert breaker.admit(FAMILY, "OP-NEXT") is None  # cooldown déjà écoulé : réessai immédiat


def test_a_cancelled_trial_end_to_end_does_not_leave_the_circuit_half_open(make_canary_env):
    env = make_canary_env(canary_metrics=[OK] * 3, verdict=RV.RECOVERED, circuit=True)
    circuit = env.extras["circuit"]
    family = circuit.family_key(env.action)
    for i in range(3):
        circuit.record(family, f"OP-F{i}", OS.ESCALATED)
    env.clock.advance(600)
    prom = env.extras["canary_prometheus"]
    real = prom.window
    fired = []

    def window(target, duration_s):
        if not fired:
            fired.append(stop(env))
        return real(target, duration_s)

    prom.window = window
    assert env.execute().status is OS.CANCELLED
    assert circuit.state(family).state is CircuitStatus.OPEN


# --------------------------------------------------------------------------
# HIGH : horodatages normalisés
# --------------------------------------------------------------------------
def test_timestamps_are_normalised_to_utc_with_a_fixed_format():
    paris = timezone(timedelta(hours=2))
    a = datetime(2026, 10, 16, 19, 30, tzinfo=paris)
    b = datetime(2026, 10, 16, 17, 30, tzinfo=UTC)
    assert _ts(a) == _ts(b)
    assert _ts(b) == "2026-10-16T17:30:00.000000+00:00"
    assert _ts(b + timedelta(microseconds=1)) > _ts(b)


def test_the_circuit_window_is_correct_across_timezones(store, clock):
    class OffsetClock:
        """Même instant que ``clock``, exprimé en UTC+02:00."""

        def now(self):
            return clock.now().astimezone(timezone(timedelta(hours=2)))

    utc = CircuitBreaker(store, clock)
    shifted = CircuitBreaker(store, OffsetClock())
    utc.record(FAMILY, "OP-1", OS.ESCALATED)
    shifted.record(FAMILY, "OP-2", OS.ESCALATED)
    clock.advance(601)
    assert utc.state(FAMILY).failures == 0  # les deux échecs sont hors fenêtre, quel que soit le fuseau


# --------------------------------------------------------------------------
# MEDIUM : déduplication et purge
# --------------------------------------------------------------------------
def test_the_same_operation_is_counted_once(store, clock, a5_tmp):
    breaker = CircuitBreaker(store, clock)
    for _ in range(3):
        breaker.record(FAMILY, "OP-1", OS.UNKNOWN)
    assert breaker.state(FAMILY).state is CircuitStatus.CLOSED
    conn = sqlite3.connect(a5_tmp / "store.db")
    try:
        assert conn.execute("SELECT COUNT(*) FROM circuit_events").fetchone() == (1,)
    finally:
        conn.close()


def test_events_older_than_the_window_are_purged(store, clock, a5_tmp):
    breaker = CircuitBreaker(store, clock)
    breaker.record(FAMILY, "OP-OLD", OS.ESCALATED)
    clock.advance(700)
    breaker.record(FAMILY, "OP-NEW", OS.ESCALATED)
    conn = sqlite3.connect(a5_tmp / "store.db")
    try:
        assert conn.execute("SELECT operation_id FROM circuit_events").fetchall() == [("OP-NEW",)]
    finally:
        conn.close()


# --------------------------------------------------------------------------
# MEDIUM : demande d'arrêt toujours soldée
# --------------------------------------------------------------------------
class RevokeAtRecheck(FakePolicyService):
    """2ᵉ ``verify`` (revérification) : un stop est demandé puis l'autorisation est révoquée."""

    def __init__(self):
        super().__init__()
        self.verifies = 0
        self.env = None

    def verify(self, action):
        self.verifies += 1
        if self.verifies == 2:
            stop(self.env)
            self.calls += 1
            return PolicyDecision.REVOKED
        return super().verify(action)


def test_a_stop_on_an_operation_refused_afterwards_is_settled_not_honored(make_env):
    policy = RevokeAtRecheck()
    env = make_env("AUTH_VALID", policy=policy, verdict=RV.RECOVERED)
    policy.env = env
    result = env.execute()
    assert result.status is OS.DENIED
    assert env.store.stop_state(OP) == "NOT_HONORED"


def test_a_stop_during_reconciliation_is_settled_and_reported(make_env):
    infra = MockInfrastructureAdapter(LIVE, fail_after=InfraUncertainError("timeout"))
    env = make_env("AUTH_VALID", infra=infra, verdict=RV.RECOVERED)
    assert env.execute().status is OS.UNKNOWN
    assert stop(env).status is schemas.StopStatus.STOP_PENDING
    infra._fail_after = None
    result = env.executor.reconcile(env.action)
    assert result.status is OS.RECOVERED
    assert "STOP-NOT-HONORED" in result.evidence_ids
    assert env.store.stop_state(OP) == "NOT_HONORED"


# --------------------------------------------------------------------------
# MEDIUM : état partiel explicite
# --------------------------------------------------------------------------
def test_a_stop_honored_after_a_mutation_says_a_partial_state_is_left(make_canary_env):
    env = make_canary_env(canary_metrics=[OK] * 3, verdict=RV.RECOVERED)
    prom = env.extras["canary_prometheus"]
    real = prom.window
    fired = []

    def window(target, duration_s):
        if not fired:
            fired.append(stop(env))
        return real(target, duration_s)

    prom.window = window
    result = env.execute()
    assert result.status is OS.CANCELLED
    assert "STOP-PARTIAL-STATE-LEFT" in result.evidence_ids


def test_a_stop_honored_before_any_mutation_leaves_no_partial_state(make_env):
    from test_stop import HookPolicy

    policy = HookPolicy()
    env = make_env("AUTH_VALID", policy=policy, verdict=RV.RECOVERED)
    policy.on_verify[2] = lambda: stop(env)
    result = env.execute()
    assert result.status is OS.CANCELLED
    assert "STOP-PARTIAL-STATE-LEFT" not in result.evidence_ids
