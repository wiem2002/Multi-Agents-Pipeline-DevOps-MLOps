"""B08 — branches limites de ``Executor.reconcile`` (complète ``test_reconcile.py``).

- interruption (``KeyboardInterrupt``) pendant l'écriture reprise : relancée, opération et clé ``UNKNOWN``, verrou libéré ;
- réconciliation interrompue (opération laissée en ``RECONCILING``) puis relancée : reprise normale, reçu ``-R1`` unique ;
- Policy révoquée entre l'autorisation et la revérification juste avant ``RUNNING`` : revue humaine, zéro mutation.
"""

from __future__ import annotations

import pytest
from test_reconcile import LIVE, OP, UNCERTAIN, outbox_ids, reconcile, unknown_env

from a5.adapters.mock import MockInfrastructureAdapter
from a5.policy_client import FakePolicyService
from a5.schemas import OperationStatus, ReasonCode, RecoveryVerdict
from a5.store import KeyState, target_key

OS = OperationStatus
RC = ReasonCode
RV = RecoveryVerdict
KEY = "ACT-008"


class InterruptingInfra(MockInfrastructureAdapter):
    """``restore_revision`` et/ou ``read_target`` interrompus sur demande (simulation d'un arrêt du worker)."""

    def __init__(self, initial, **kw):
        super().__init__(initial, **kw)
        self.interrupt_write = False
        self.interrupt_read = False

    def restore_revision(self, *args, **kw):
        if self.interrupt_write:
            raise KeyboardInterrupt
        return super().restore_revision(*args, **kw)

    def read_target(self, target):
        if self.interrupt_read:
            raise KeyboardInterrupt
        return super().read_target(target)


class RevokingPolicy(FakePolicyService):
    """Policy valide jusqu'à l'appel ``revoke_from`` (exclu), révoquée à partir de cet appel."""

    def __init__(self, revoke_from: int) -> None:
        super().__init__()
        self.revoke_from = revoke_from

    def verify(self, action):
        if self.calls + 1 >= self.revoke_from:
            self.mode = "revoked"
        return super().verify(action)


def test_an_interrupt_during_the_resumed_write_propagates_and_leaves_everything_unknown(make_env):
    env = unknown_env(make_env, applied=False, infra=InterruptingInfra(LIVE, fail_before=UNCERTAIN))
    env.infra.interrupt_write = True
    with pytest.raises(KeyboardInterrupt):
        reconcile(env)
    assert env.store.get_status(OP) is OS.UNKNOWN
    assert env.store.lookup(KEY).state is KeyState.UNKNOWN
    assert env.infra.mutations == 0
    assert env.store.acquire_lock(target_key(env.action.target), "other-worker", 10, env.clock.now()) is not None


def test_an_interrupted_reconcile_is_picked_up_again_from_reconciling(make_env):
    env = unknown_env(make_env, applied=False, infra=InterruptingInfra(LIVE, fail_before=UNCERTAIN))
    env.infra.interrupt_read = True
    with pytest.raises(KeyboardInterrupt):
        reconcile(env)
    assert env.store.get_status(OP) is OS.RECONCILING
    assert env.store.lookup(KEY).state is KeyState.UNKNOWN

    env.infra.interrupt_read = False
    result = reconcile(env)
    assert (result.status, result.verdict) == (OS.RECOVERED, RV.RECOVERED)
    assert env.infra.mutations == 1
    assert outbox_ids(env).count(f"RCPT-{OP}-R1") == 1
    assert f"RCPT-{OP}-R2" not in outbox_ids(env)


def test_without_an_expected_resource_version_an_untouched_looking_target_is_diverged(make_env):
    # Revue sécurité 5c : la seule révision ne prouve pas « rien appliqué » (lecture en retard) → jamais de 2ᵉ mutation.
    env = unknown_env(make_env, applied=False, expected_resource_version=None)
    calls = env.policy.calls
    result = reconcile(env)
    assert (result.status, result.reason_code) == (OS.HUMAN_REVIEW, RC.RECONCILE_FIRST)
    assert "RECON-DIVERGED" in result.evidence_ids
    assert (env.infra.mutations, env.policy.calls) == (0, calls)


def test_a_failed_settlement_after_a_terminal_status_never_leaves_the_key_stuck(make_env, monkeypatch):
    # Revue code 5c : statut terminal atteint puis échec d'écriture de la clé → clé soldée en revue humaine.
    env = unknown_env(make_env, applied=True)
    real = env.store.settle_unknown
    failures = [RuntimeError("disque plein (simulé)")]

    def flaky(*args, **kw):
        if failures:
            raise failures.pop()
        return real(*args, **kw)

    monkeypatch.setattr(env.store, "settle_unknown", flaky)
    with pytest.raises(RuntimeError):
        reconcile(env)
    record = env.store.lookup(KEY)
    assert record.state is KeyState.COMPLETED
    assert (record.result.status, record.result.reason_code) == (OS.HUMAN_REVIEW, RC.RECONCILE_FIRST)
    assert "RECON-FINALIZE-FAILED" in record.result.evidence_ids
    assert reconcile(env) == record.result
    assert env.infra.mutations == 1


def test_a_policy_revoked_between_authorization_and_recheck_stops_the_resume(make_env):
    # execute : appels 1 (porte) et 2 (recheck) ; reconcile : 3 (porte), 4 (recheck) → révoquée au 4ᵉ.
    env = unknown_env(make_env, applied=False, policy=RevokingPolicy(revoke_from=4))
    result = reconcile(env)
    assert result.status is OS.HUMAN_REVIEW
    assert result.reason_code is RC.DENIED
    assert "RECON-NOT-APPLIED" in result.evidence_ids
    assert (env.infra.mutations, env.policy.calls) == (0, 4)
    assert env.store.lookup(KEY).state is KeyState.COMPLETED
