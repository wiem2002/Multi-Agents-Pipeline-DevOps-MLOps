"""Correctifs issus des revues du lot 5d (code, sécurité, base de données) — tests écrits avant le code (RED).

- sécurité : ``resume_step`` / ``resume_from`` ∈ {1, 2} ; reprise à l'étape 2 seulement si l'étape 1 est DONE au journal ;
- sécurité + code : APPLIED exige **exactement** un redémarrage (+1 génération ; génération inconnue = 0) ;
- code : une erreur après ``COMPENSATING`` ne laisse jamais l'opération bloquée (revue humaine, PARTIAL) ;
- code : branches atteignables de la compensation (panne inattendue, relecture impossible, verrou perdu) ;
- base de données : la transition d'étape est gardée côté SQL (``AND status = ?``).
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from conftest import CONFIG_TARGET, FixedJitter, hooked_config_infra, restore_live

import a5.playbooks as playbooks
import a5.saga as saga
from a5.adapters.base import InfraPermanentError, InfraUncertainError
from a5.clock import FakeClock
from a5.fixtures import FIXTURE_NOW
from a5.gate import authorize, recheck
from a5.policy_client import FakePolicyService
from a5.schemas import OperationStatus, ReasonCode, RecoveryVerdict, SagaStepRecord, SagaStepStatus, payload_hash
from a5.store import KeyState, KeyStateError, SqliteStateStore

OS = OperationStatus
RC = ReasonCode
RV = RecoveryVerdict
S = SagaStepStatus
C = CONFIG_TARGET
OP = "OP-000001"
KEY = "ACT-008"
RV0, RV1, RV2 = "4711", "4712", "4713"


def perm() -> InfraPermanentError:
    return InfraPermanentError("refus")


def saga_env(make_restore_env, *, comp=True, infra=None, **kw):
    kw = {"max_duration_s": 300, "rng": FixedJitter(0.0), **kw}
    if infra is not None:
        kw["infra"] = infra
    return make_restore_env(comp=comp, **kw)


def rec(no, status, rv_before, rv_after=None, gen=3):
    return SagaStepRecord(
        step_no=no, name="apply_config" if no == 1 else "restart_rollout", status=status,
        rv_before=rv_before, rv_after=rv_after, generation_before=gen,
    )


# --------------------------------------------------------------------------
# resume_step / resume_from bornés
# --------------------------------------------------------------------------
@pytest.mark.parametrize("bad", [0, 3, -1])
def test_authorize_rejects_a_resume_step_outside_1_2(make_restore_action, bad):
    with pytest.raises(ValueError):
        authorize(make_restore_action(), restore_live(), FakePolicyService(), FakeClock(FIXTURE_NOW), resume_step=bad)


@pytest.mark.parametrize("bad", [0, 3])
def test_recheck_rejects_a_resume_step_outside_1_2(make_restore_action, bad):
    action = make_restore_action()
    clock = FakeClock(FIXTURE_NOW)
    permit = authorize(action, restore_live(), FakePolicyService(), clock)
    with pytest.raises(ValueError):
        recheck(permit, action, restore_live(), clock, policy=FakePolicyService(), resume_step=bad)


class FakeJournal:
    def __init__(self, records=()):
        self._records = tuple(records)
        self.started = []

    def start(self, step_no, name, *, rv_before, generation_before):
        self.started.append(step_no)

    def finish(self, step_no, status, *, rv_after=None):
        pass

    def records(self):
        return self._records


def ctx_with(journal, resume_from, clock):
    return playbooks.PlaybookContext(
        clock=clock, metrics=None, deadline=clock.now() + timedelta(seconds=60), lock_alive=lambda: True,
        journal=journal, resume_from=resume_from,
    )


@pytest.mark.parametrize("bad", [0, 3])
def test_restore_config_rejects_a_resume_from_outside_1_2_before_any_call(make_restore_action, clock, bad):
    infra = hooked_config_infra()
    journal = FakeJournal()
    with pytest.raises(ValueError):
        playbooks.restore_config(make_restore_action(), restore_live(), infra, 1, ctx=ctx_with(journal, bad, clock))
    assert (infra.calls, journal.started) == ((), [])


@pytest.mark.parametrize("j1", [None, S.UNCERTAIN, S.FAILED], ids=["absent", "uncertain", "failed"])
def test_resume_from_step_2_requires_step_1_done_in_the_journal(make_restore_action, clock, j1):
    infra = hooked_config_infra(restore_live(config_digest=C))
    journal = FakeJournal(() if j1 is None else (rec(1, j1, RV0),))
    with pytest.raises(ValueError):
        playbooks.restore_config(
            make_restore_action(), restore_live(config_digest=C), infra, 1, ctx=ctx_with(journal, 2, clock)
        )
    assert (infra.calls, journal.started) == ((), [])


# --------------------------------------------------------------------------
# APPLIED : exactement un redémarrage
# --------------------------------------------------------------------------
def observe(action, live, *records):
    return saga.observe_restore_config(action, live, tuple(records)).name


def test_applied_requires_exactly_one_restart(make_restore_action):
    records = (rec(1, S.DONE, RV0, RV1), rec(2, S.UNCERTAIN, RV1))
    action = make_restore_action()
    assert observe(action, restore_live(config_digest=C, resource_version=RV2, restart_generation=4), *records) == "APPLIED"
    assert observe(action, restore_live(config_digest=C, resource_version=RV2, restart_generation=5), *records) == "DIVERGED"


def test_an_unknown_initial_generation_counts_as_zero(make_restore_action):
    records = (rec(1, S.DONE, RV0, RV1, gen=None), rec(2, S.UNCERTAIN, RV1, gen=None))
    live = restore_live(config_digest=C, resource_version=RV2, restart_generation=1)
    assert observe(make_restore_action(), live, *records) == "APPLIED"


def test_a_crash_after_step_2_with_an_unknown_initial_generation_is_verified(make_restore_env):
    infra = hooked_config_infra(restore_live(restart_generation=None), fail_after_on={2: InfraUncertainError("t")})
    env = saga_env(make_restore_env, infra=infra)
    assert env.execute().status is OS.UNKNOWN
    infra._fail_after_on.clear()
    result = env.executor.reconcile(env.action)
    assert (result.status, result.evidence_ids[0]) == (OS.RECOVERED, "RECON-APPLIED")
    assert env.infra.mutations == 2


# --------------------------------------------------------------------------
# Jamais bloqué en COMPENSATING
# --------------------------------------------------------------------------
def test_an_error_while_compensating_ends_in_human_review_never_stuck(make_restore_env, monkeypatch):
    env = saga_env(make_restore_env, infra=hooked_config_infra(fail_on={2: perm()}))
    real = env.store.step_finish

    def flaky(operation_id, step_no, status, **kw):
        if status is S.COMPENSATED:
            raise RuntimeError("disque plein (simulé)")
        return real(operation_id, step_no, status, **kw)

    monkeypatch.setattr(env.store, "step_finish", flaky)
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.HUMAN_REVIEW, RC.PARTIAL, RV.FAILED)
    assert "COMP-FAILED" in result.evidence_ids
    assert env.store.get_status(OP) is OS.HUMAN_REVIEW
    assert env.store.lookup(KEY).state is KeyState.COMPLETED


# --------------------------------------------------------------------------
# Branches atteignables de la compensation
# --------------------------------------------------------------------------
def test_an_unexpected_error_in_the_revert_is_failed_and_leaves_step_1_done(make_restore_env):
    env = saga_env(make_restore_env, infra=hooked_config_infra(fail_on={2: perm(), 3: RuntimeError("panne")}))
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.HUMAN_REVIEW, RC.PARTIAL)
    assert "COMP-FAILED" in result.evidence_ids
    assert env.infra.calls.count("apply_config") == 2  # jamais retentée
    assert [(r.step_no, r.status) for r in env.store.steps(OP)] == [(1, S.DONE), (2, S.FAILED)]


def test_an_unreadable_target_after_the_revert_is_never_compensated(make_restore_env):
    infra = hooked_config_infra(fail_on={2: perm()})
    env = saga_env(make_restore_env, infra=infra)
    real_read = infra.read_target

    def after_revert_unreadable(target):
        if infra.mutations == 2:  # apply + revert faits : la relecture de l'invariant échoue
            raise ConnectionError("lecture impossible")
        return real_read(target)

    infra.read_target = after_revert_unreadable  # type: ignore[method-assign]
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.HUMAN_REVIEW, RC.PARTIAL)
    assert "COMP-VERIFY-ERROR" in result.evidence_ids


def test_a_lock_lost_while_verifying_the_revert_is_never_compensated(make_restore_env):
    infra = hooked_config_infra(fail_on={2: perm()})
    env = saga_env(make_restore_env, infra=infra)
    infra.after[("apply_config", 2)] = lambda: env.clock.advance(900)  # TTL dépassé, approbation encore valide
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.HUMAN_REVIEW, RC.PARTIAL)
    assert "LOCK-LOST-DURING-VERIFY" in result.evidence_ids


# --------------------------------------------------------------------------
# Base de données : transition gardée côté SQL
# --------------------------------------------------------------------------
def test_step_finish_guards_the_transition_in_sql(a5_tmp, make_restore_action, clock):
    store = SqliteStateStore(a5_tmp / "guard.db")
    try:
        action = make_restore_action()
        op = store.create_operation(action, payload_hash(action), clock.now())
        store.step_start(op, 1, "apply_config", rv_before=RV0, generation_before=3, now=clock.now())
        real_conn = store._conn

        class RacingConn:
            """Simule une écriture concurrente entre le SELECT et l'UPDATE (même transaction)."""

            def __init__(self, conn):
                self._c = conn

            def execute(self, sql, *args):
                cur = self._c.execute(sql, *args)
                if sql.startswith("SELECT status FROM steps"):
                    self._c.execute("UPDATE steps SET status = 'FAILED' WHERE operation_id = ? AND step_no = 1", (op,))
                return cur

            def __getattr__(self, name):
                return getattr(self._c, name)

        store._conn = lambda: RacingConn(real_conn())  # type: ignore[method-assign]
        with pytest.raises(KeyStateError):
            store.step_finish(op, 1, S.DONE, rv_after=RV1, now=clock.now())
        store._conn = real_conn  # type: ignore[method-assign]
        # Garde SQL : DONE n'est jamais écrit sur une étape qui n'est plus STARTED (rollback de la transaction).
        assert [(r.step_no, r.status) for r in store.steps(op)] == [(1, S.STARTED)]
    finally:
        store.close()
