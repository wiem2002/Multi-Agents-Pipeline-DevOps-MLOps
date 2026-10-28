"""Saga S09 ``RESTORE_CONFIG`` (lot 5d) : contrats, mock, journal SQLite, playbook, porte, exécuteur — phase RED.

Correspondance ``notes/evals.md`` : EV-026 (échec de l'étape 2 + compensation préautorisée), EV-027 (même échec
sans préautorisation), puis les variantes de la section 8 de la spécification du lot 5d.

Saga MVP : 2 étapes codées en dur, ``apply_config`` (config -> ``CONFIG_TARGET``) puis ``restart_rollout``.
Chaque étape est journalisée (table ``steps``) **avant** sa mutation ; la compensation ``config_revert`` (préautorisée)
défait l'étape 1 ; l'étape 2 (redémarrage) n'est jamais compensée.

Les preuves portent sur les effets : ``infra.mutation_log`` / ``infra.calls``, ``store.steps(op)``,
``store.events(op)``, ``policy.calls`` et l'état live du mock. Aucun sleep réel (``FakeClock``).

Décisions de test (ambiguïtés tranchées, à confirmer dans ``notes/decisions.md``) :
- compensation **incertaine** : l'étape 1 reste ``DONE`` au journal (ni COMPENSATED ni COMPENSATION_FAILED : on ne sait pas) ;
- compensation **appliquée mais invariant non rétabli** (relecture) : l'étape 1 est ``COMPENSATED`` (la mutation a réussi),
  l'issue est ``HUMAN_REVIEW`` / ``PARTIAL`` ; « compensated » n'implique pas l'identité ;
- cause d'échec d'une erreur inattendue de l'adaptateur : nom du type (``SAGA-STEP-2-PreconditionFailedError``).
"""

from __future__ import annotations

import sqlite3
import time
from datetime import timedelta

import pytest
from conftest import (
    CONFIG_EXPECTED,
    CONFIG_OTHER,
    CONFIG_REVERT_STEP,
    CONFIG_TARGET,
    FixedJitter,
    hooked_config_infra,
    restore_live,
    restore_overrides,
)

import a5.playbooks as playbooks
import a5.schemas as schemas
from a5.adapters.base import (
    AccessDeniedError,
    InfraPermanentError,
    InfraTransientError,
    InfraUncertainError,
    PreconditionFailedError,
    StaleFencingTokenError,
    TargetNotFoundError,
)
from a5.adapters.mock import MockInfrastructureAdapter, MutationRecord
from a5.clock import FakeClock
from a5.fixtures import FIXTURE_NOW, load_fixture
from a5.gate import GateCheck, Refusal, authorize, recheck
from a5.policy_client import FakePolicyService
from a5.schemas import (
    ActionType,
    ExecutionPermit,
    OperationStatus,
    ReasonCode,
    RecoveryVerdict,
    Target,
    parse_approved_action,
    payload_hash,
)
from a5.store import KeyState, KeyStateError, SqliteStateStore

OS = OperationStatus
RC = ReasonCode
RV = RecoveryVerdict
B, C, E = CONFIG_EXPECTED, CONFIG_TARGET, CONFIG_OTHER
OP = "OP-000001"
KEY = "ACT-008"
TKEY = "staging/mlops/prediction-api"
UNCERTAIN = InfraUncertainError("timeout")
BUDGET = {"max_duration_s": 300}
TARGET = Target(env="staging", namespace="mlops", deployment="prediction-api", revision="rev18")
RV0, RV1, RV2 = "4711", "4712", "4713"  # resourceVersion : live, après l'étape 1, après l'étape 2


def perm() -> InfraPermanentError:
    return InfraPermanentError("refus")


def transient() -> InfraTransientError:
    return InfraTransientError("indisponible", status_code=503)


def st(name: str):
    """``SagaStepStatus`` par nom (résolu à l'exécution : phase RED, le symbole n'existe pas encore)."""
    return schemas.SagaStepStatus[name]


def rec(no: int, name: str, status: str, rv_before: str, rv_after: str | None = None, gen: int | None = 3):
    return schemas.SagaStepRecord(
        step_no=no, name=name, status=st(status), rv_before=rv_before, rv_after=rv_after, generation_before=gen
    )


def apply_rec(status: str, rv_after: str | None = None):
    return rec(1, "apply_config", status, RV0, rv_after)


def restart_rec(status: str, rv_after: str | None = None):
    return rec(2, "restart_rollout", status, RV1, rv_after)


def saga_env(make_restore_env, *, comp=True, infra=None, **kw):
    """Env RESTORE_CONFIG : budget de retry 300 s, jitter nul, compensation ``config_revert`` préautorisée."""
    kw = {**BUDGET, "rng": FixedJitter(0.0), **kw}
    if infra is not None:
        kw["infra"] = infra
    return make_restore_env(comp=comp, **kw)


def methods(env) -> list[str]:
    return [r.method for r in env.infra.mutation_log]


def tail(env, n: int):
    return env.store.events(OP)[-n:]


def statuses(env) -> list[tuple[int, str]]:
    return [(r.step_no, r.status.name) for r in env.store.steps(OP)]


def rty(result) -> list[str]:
    return [e for e in result.evidence_ids if e.startswith("RTY-")]


# ==========================================================================
# Contrats (schemas.py)
# ==========================================================================
def test_target_state_has_optional_config_fields_defaulting_to_none():
    state = load_fixture("AUTH_VALID").live_state
    assert (state.config_digest, state.restart_generation) == (None, None)


def test_target_state_accepts_config_digest_and_generation():
    state = restore_live()
    assert (state.config_digest, state.restart_generation) == (B, 3)


@pytest.mark.parametrize("bad", [-1, True, 1.5, "3"], ids=["negative", "bool", "float", "str"])
def test_target_state_rejects_an_invalid_restart_generation(bad):
    assert restore_live().restart_generation == 3  # base valide : seul ``bad`` doit être refusé
    with pytest.raises(ValueError):
        restore_live(restart_generation=bad)


def test_target_state_rejects_a_malformed_config_digest():
    assert restore_live().config_digest == B
    with pytest.raises(ValueError):
        restore_live(config_digest="latest")


def test_restore_config_action_is_valid_with_pinned_digests(make_restore_action):
    action = make_restore_action()
    assert isinstance(action, schemas.RestoreConfigAction)
    assert (action.config_digest, action.expected_config_digest) == (C, B)
    assert action.target.revision == action.expected_current_revision == "rev18"


def _raw(make_restore_action, **changes):
    raw = make_restore_action().model_dump(mode="json")
    raw.update(changes)
    return raw


def test_restore_config_requires_a_target_config_digest(make_restore_action):
    raw = _raw(make_restore_action)
    del raw["config_digest"]
    with pytest.raises(ValueError):
        parse_approved_action(raw)


def test_restore_config_requires_an_expected_config_digest(make_restore_action):
    raw = _raw(make_restore_action)
    del raw["expected_config_digest"]
    with pytest.raises(ValueError):
        parse_approved_action(raw)


def test_restore_config_rejects_identical_digests(make_restore_action):
    raw = _raw(make_restore_action, expected_config_digest=C)
    with pytest.raises(ValueError):
        parse_approved_action(raw)


def test_restore_config_requires_the_expected_resource_version(make_restore_action):
    raw = _raw(make_restore_action)
    del raw["expected_resource_version"]
    with pytest.raises(ValueError):
        parse_approved_action(raw)


def test_restore_config_target_revision_must_equal_the_expected_current_revision(make_restore_action):
    raw = _raw(make_restore_action)
    raw["target"]["revision"] = "rev17"
    with pytest.raises(ValueError):
        parse_approved_action(raw)


@pytest.mark.parametrize("bad", ["latest", "sha256:xyz", ""], ids=["tag", "short", "empty"])
def test_restore_config_rejects_a_malformed_digest(make_restore_action, bad):
    raw = _raw(make_restore_action, config_digest=bad)
    with pytest.raises(ValueError):
        parse_approved_action(raw)


def test_the_payload_hash_covers_the_config_digests(make_restore_action):
    base = make_restore_action()
    other = make_restore_action(config_digest=E)
    assert payload_hash(base) != payload_hash(other)


def test_saga_step_status_members():
    assert {s.name for s in schemas.SagaStepStatus} == {
        "STARTED", "DONE", "FAILED", "UNCERTAIN", "COMPENSATED", "COMPENSATION_FAILED",
    }


def test_saga_step_transitions_are_the_documented_graph():
    expected = {
        "STARTED": {"DONE", "FAILED", "UNCERTAIN"},
        "UNCERTAIN": {"STARTED", "DONE", "FAILED"},
        "DONE": {"COMPENSATED", "COMPENSATION_FAILED"},
        "FAILED": set(),
        "COMPENSATED": set(),
        "COMPENSATION_FAILED": set(),
    }
    actual = {src.name: {dst.name for dst in dsts} for src, dsts in schemas.SAGA_STEP_TRANSITIONS.items()}
    assert actual == expected


@pytest.mark.parametrize("bad", [0, 3, -1, True], ids=["zero", "three", "negative", "bool"])
def test_saga_step_record_rejects_a_step_number_outside_1_2(bad):
    with pytest.raises(ValueError):
        rec(bad, "apply_config", "STARTED", RV0)


def test_saga_step_record_rejects_a_negative_generation():
    with pytest.raises(ValueError):
        rec(1, "apply_config", "STARTED", RV0, gen=-1)


def test_saga_step_record_requires_rv_before():
    with pytest.raises(ValueError):
        schemas.SagaStepRecord(step_no=1, name="apply_config", status=st("STARTED"), rv_before=None, rv_after=None,
                               generation_before=None)


def test_saga_step_record_allows_an_unknown_generation_and_rv_after():
    record = rec(1, "apply_config", "STARTED", RV0, gen=None)
    assert (record.rv_after, record.generation_before) == (None, None)


def test_saga_outcome_without_failure_has_no_failed_step():
    outcome = schemas.SagaOutcome(steps=(), failed_step=None, failure_cause=None)
    assert (outcome.failed_step, outcome.failure_cause) == (None, None)


def test_saga_contracts_are_immutable():
    record = rec(1, "apply_config", "STARTED", RV0)
    with pytest.raises(ValueError):
        record.step_no = 2  # type: ignore[misc]


# ==========================================================================
# Mock : apply_config / restart_rollout
# ==========================================================================
def apply_args(**kw):
    return {"fencing_token": 7, "expected_resource_version": RV0, "expected_config_digest": B, **kw}


def restart_args(**kw):
    return {"fencing_token": 7, "expected_resource_version": RV0, "expected_config_digest": B, **kw}


def test_apply_config_sets_the_digest_and_bumps_the_resource_version():
    infra = MockInfrastructureAdapter(restore_live())
    after = infra.apply_config(TARGET, C, **apply_args())
    assert after.config_digest == C
    assert after.resource_version == RV1
    assert (after.revision, after.restart_generation) == ("rev18", 3)
    assert infra.state == after


def test_apply_config_records_one_mutation_with_the_token():
    infra = MockInfrastructureAdapter(restore_live())
    infra.apply_config(TARGET, C, **apply_args())
    assert infra.mutations == 1
    assert infra.calls == ("apply_config",)
    assert infra.mutation_log == (MutationRecord("apply_config", TKEY, "rev18", 7),)


def test_apply_config_refuses_a_changed_resource_version():
    infra = MockInfrastructureAdapter(restore_live())
    with pytest.raises(PreconditionFailedError):
        infra.apply_config(TARGET, C, **apply_args(expected_resource_version="9999"))
    assert infra.mutations == 0
    assert infra.state == restore_live()


def test_apply_config_refuses_an_unexpected_live_config():
    infra = MockInfrastructureAdapter(restore_live(config_digest=E))
    with pytest.raises(PreconditionFailedError):
        infra.apply_config(TARGET, C, **apply_args())
    assert infra.mutations == 0
    assert infra.state.config_digest == E


def test_apply_config_refuses_when_the_live_config_is_unknown():
    infra = MockInfrastructureAdapter(restore_live(config_digest=None))
    with pytest.raises(PreconditionFailedError):
        infra.apply_config(TARGET, C, **apply_args())
    assert infra.mutations == 0


def test_apply_config_refuses_a_stale_fencing_token():
    infra = MockInfrastructureAdapter(restore_live())
    infra.apply_config(TARGET, C, **apply_args(fencing_token=5))
    with pytest.raises(StaleFencingTokenError):
        infra.apply_config(TARGET, B, **apply_args(fencing_token=4, expected_resource_version=RV1, expected_config_digest=C))
    assert infra.mutations == 1
    assert infra.state.config_digest == C


def test_apply_config_refuses_an_unknown_target():
    infra = MockInfrastructureAdapter(restore_live())
    other = TARGET.model_copy(update={"deployment": "autre-api"})
    with pytest.raises(TargetNotFoundError):
        infra.apply_config(other, C, **apply_args())
    assert infra.mutations == 0


@pytest.mark.parametrize(
    ("faults", "mutations", "config"),
    [
        ({"fail_before": UNCERTAIN}, 0, B),
        ({"fail_after": UNCERTAIN}, 1, C),
        ({"fail_on": {1: UNCERTAIN}}, 0, B),
        ({"fail_after_on": {1: UNCERTAIN}}, 1, C),
    ],
    ids=["fail_before", "fail_after", "fail_on", "fail_after_on"],
)
def test_apply_config_honours_every_fault_injection(faults, mutations, config):
    infra = MockInfrastructureAdapter(restore_live(), **faults)
    with pytest.raises(InfraUncertainError):
        infra.apply_config(TARGET, C, **apply_args())
    assert infra.mutations == mutations
    assert infra.state.config_digest == config


def test_restart_rollout_increments_the_generation_and_makes_the_replicas_ready():
    infra = MockInfrastructureAdapter(restore_live(ready_replicas=1))
    after = infra.restart_rollout(TARGET, **restart_args())
    assert after.restart_generation == 4
    assert after.resource_version == RV1
    assert (after.ready_replicas, after.desired_replicas) == (3, 3)
    assert after.config_digest == B
    assert infra.mutation_log == (MutationRecord("restart_rollout", TKEY, "rev18", 7),)
    assert infra.calls == ("restart_rollout",)


def test_restart_rollout_counts_an_unknown_generation_as_zero():
    infra = MockInfrastructureAdapter(restore_live(restart_generation=None))
    assert infra.restart_rollout(TARGET, **restart_args()).restart_generation == 1


def test_restart_rollout_refuses_a_changed_resource_version():
    infra = MockInfrastructureAdapter(restore_live())
    with pytest.raises(PreconditionFailedError):
        infra.restart_rollout(TARGET, **restart_args(expected_resource_version="9999"))
    assert (infra.mutations, infra.state.restart_generation) == (0, 3)


def test_restart_rollout_refuses_when_the_config_is_not_the_expected_one():
    infra = MockInfrastructureAdapter(restore_live(config_digest=E))
    with pytest.raises(PreconditionFailedError):
        infra.restart_rollout(TARGET, **restart_args())
    assert (infra.mutations, infra.state.restart_generation) == (0, 3)


def test_restart_rollout_refuses_a_stale_fencing_token_and_an_unknown_target():
    infra = MockInfrastructureAdapter(restore_live())
    infra.restart_rollout(TARGET, **restart_args(fencing_token=5))
    with pytest.raises(StaleFencingTokenError):
        infra.restart_rollout(TARGET, **restart_args(fencing_token=4, expected_resource_version=RV1))
    with pytest.raises(TargetNotFoundError):
        infra.restart_rollout(TARGET.model_copy(update={"deployment": "autre-api"}), **restart_args(fencing_token=9))
    assert infra.mutations == 1


def test_restart_rollout_applies_the_rollout_override_crashloop():
    infra = MockInfrastructureAdapter(restore_live(ready_replicas=3), rollout_override={"ready_replicas": 0})
    after = infra.restart_rollout(TARGET, **restart_args())
    assert (after.ready_replicas, after.desired_replicas) == (0, 3)
    assert after.restart_generation == 4


@pytest.mark.parametrize(
    ("faults", "mutations", "generation"),
    [
        ({"fail_before": UNCERTAIN}, 0, 3),
        ({"fail_after": UNCERTAIN}, 1, 4),
        ({"fail_on": {1: UNCERTAIN}}, 0, 3),
        ({"fail_after_on": {1: UNCERTAIN}}, 1, 4),
    ],
    ids=["fail_before", "fail_after", "fail_on", "fail_after_on"],
)
def test_restart_rollout_honours_every_fault_injection(faults, mutations, generation):
    infra = MockInfrastructureAdapter(restore_live(), **faults)
    with pytest.raises(InfraUncertainError):
        infra.restart_rollout(TARGET, **restart_args())
    assert (infra.mutations, infra.state.restart_generation) == (mutations, generation)


def test_the_two_mutations_share_the_mutating_call_counter():
    infra = MockInfrastructureAdapter(restore_live(), fail_on={2: perm()})
    infra.apply_config(TARGET, C, **apply_args())
    with pytest.raises(InfraPermanentError):
        infra.restart_rollout(TARGET, **restart_args(expected_resource_version=RV1, expected_config_digest=C))
    assert (infra.mutations, infra.state.restart_generation) == (1, 3)


def test_apply_then_restart_chain_the_resource_versions():
    infra = MockInfrastructureAdapter(restore_live())
    infra.apply_config(TARGET, C, **apply_args())
    final = infra.restart_rollout(TARGET, **restart_args(expected_resource_version=RV1, expected_config_digest=C))
    assert (final.config_digest, final.restart_generation, final.resource_version) == (C, 4, RV2)


# ==========================================================================
# Journal SQLite : table ``steps``
# ==========================================================================
@pytest.fixture
def journal_store(a5_tmp, make_restore_action, clock):
    """(store, op, chemin du .db) : une opération RESTORE_CONFIG créée, aucune étape journalisée."""
    path = a5_tmp / "journal.db"
    s = SqliteStateStore(path)
    action = make_restore_action()
    op = s.create_operation(action, payload_hash(action), clock.now())
    try:
        yield s, op, path
    finally:
        s.close()


def start(s, op, clock, no=1, name="apply_config", rv_before=RV0, gen=3):
    s.step_start(op, no, name, rv_before=rv_before, generation_before=gen, now=clock.now())


def finish(s, op, clock, status, no=1, rv_after=None):
    s.step_finish(op, no, st(status), rv_after=rv_after, now=clock.now())


def test_steps_of_an_operation_without_journal_is_empty(journal_store):
    s, op, _ = journal_store
    assert s.steps(op) == ()


def test_step_start_persists_a_started_record(journal_store, clock):
    s, op, _ = journal_store
    start(s, op, clock)
    assert s.steps(op) == (apply_rec("STARTED"),)


def test_step_start_accepts_an_unknown_generation(journal_store, clock):
    s, op, _ = journal_store
    start(s, op, clock, gen=None)
    assert s.steps(op) == (rec(1, "apply_config", "STARTED", RV0, gen=None),)


def test_steps_are_returned_in_step_number_order(journal_store, clock):
    s, op, _ = journal_store
    start(s, op, clock, no=2, name="restart_rollout", rv_before=RV1)
    start(s, op, clock, no=1)
    assert [r.step_no for r in s.steps(op)] == [1, 2]


def test_step_finish_records_the_rv_after(journal_store, clock):
    s, op, _ = journal_store
    start(s, op, clock)
    finish(s, op, clock, "DONE", rv_after=RV1)
    assert s.steps(op) == (apply_rec("DONE", RV1),)


def test_step_finish_without_rv_after_keeps_the_recorded_one(journal_store, clock):
    s, op, _ = journal_store
    start(s, op, clock)
    finish(s, op, clock, "DONE", rv_after=RV1)
    finish(s, op, clock, "COMPENSATED")
    assert s.steps(op) == (apply_rec("COMPENSATED", RV1),)


def test_done_to_compensated_is_an_explicit_allowed_transition(journal_store, clock):
    s, op, _ = journal_store
    start(s, op, clock)
    finish(s, op, clock, "DONE", rv_after=RV1)
    finish(s, op, clock, "COMPENSATED")
    assert statuses_of(s, op) == [(1, "COMPENSATED")]


def statuses_of(s, op):
    return [(r.step_no, r.status.name) for r in s.steps(op)]


_ALLOWED = {
    "STARTED": {"DONE", "FAILED", "UNCERTAIN"},
    "UNCERTAIN": {"DONE", "FAILED"},  # UNCERTAIN -> STARTED passe par step_start (reprise)
    "DONE": {"COMPENSATED", "COMPENSATION_FAILED"},
    "FAILED": set(),
    "COMPENSATED": set(),
    "COMPENSATION_FAILED": set(),
}
_PATH = {
    "STARTED": [],
    "UNCERTAIN": ["UNCERTAIN"],
    "DONE": ["DONE"],
    "FAILED": ["FAILED"],
    "COMPENSATED": ["DONE", "COMPENSATED"],
    "COMPENSATION_FAILED": ["DONE", "COMPENSATION_FAILED"],
}
_PAIRS = [(src, dst) for src in _ALLOWED for dst in _ALLOWED if dst != "STARTED"]


@pytest.mark.parametrize(("src", "dst"), _PAIRS, ids=[f"{s}->{d}" for s, d in _PAIRS])
def test_step_finish_applies_exactly_the_documented_transitions(journal_store, clock, src, dst):
    s, op, _ = journal_store
    start(s, op, clock)
    for status in _PATH[src]:
        finish(s, op, clock, status, rv_after=RV1 if status == "DONE" else None)
    if dst in _ALLOWED[src]:
        finish(s, op, clock, dst)
        assert statuses_of(s, op) == [(1, dst)]
    else:
        with pytest.raises(KeyStateError):
            finish(s, op, clock, dst)
        assert statuses_of(s, op) == [(1, src)]


def test_step_finish_of_an_absent_step_is_refused(journal_store, clock):
    s, op, _ = journal_store
    with pytest.raises(KeyStateError):
        finish(s, op, clock, "DONE")
    assert s.steps(op) == ()


def test_step_start_twice_on_a_started_step_is_refused(journal_store, clock):
    s, op, _ = journal_store
    start(s, op, clock)
    with pytest.raises(KeyStateError):
        start(s, op, clock, rv_before="9999")
    assert s.steps(op) == (apply_rec("STARTED"),)


@pytest.mark.parametrize("final", ["DONE", "FAILED"])
def test_step_start_on_a_finished_step_is_refused(journal_store, clock, final):
    s, op, _ = journal_store
    start(s, op, clock)
    finish(s, op, clock, final, rv_after=RV1 if final == "DONE" else None)
    with pytest.raises(KeyStateError):
        start(s, op, clock)
    assert statuses_of(s, op) == [(1, final)]


def test_step_start_on_an_uncertain_step_restarts_it_with_the_new_observation(journal_store, clock):
    s, op, _ = journal_store
    start(s, op, clock)
    finish(s, op, clock, "UNCERTAIN")
    start(s, op, clock, rv_before="4800", gen=5)
    (record,) = s.steps(op)
    assert (record.status, record.rv_before, record.generation_before) == (st("STARTED"), "4800", 5)


def test_the_journal_of_one_operation_is_isolated_from_another(journal_store, clock, make_restore_action):
    s, op, _ = journal_store
    other = make_restore_action(idempotency_key="ACT-009", action_id="ACT-009")
    op2 = s.create_operation(other, payload_hash(other), clock.now())
    start(s, op, clock)
    assert s.steps(op2) == ()
    start(s, op2, clock, rv_before="1")
    assert [r.rv_before for r in s.steps(op)] == [RV0]
    assert [r.rv_before for r in s.steps(op2)] == ["1"]


def test_the_journal_survives_closing_and_reopening_the_database(journal_store, clock):
    s, op, path = journal_store
    start(s, op, clock)
    finish(s, op, clock, "DONE", rv_after=RV1)
    reopened = SqliteStateStore(path)
    try:
        assert reopened.steps(op) == (apply_rec("DONE", RV1),)
    finally:
        reopened.close()


def _raw_insert(path, op, *, step_no=1, status="STARTED"):
    conn = sqlite3.connect(path)
    try:
        conn.execute(
            "INSERT INTO steps (operation_id, step_no, name, status, rv_before, rv_after, generation_before, updated_at)"
            " VALUES (?, ?, 'x', ?, '1', NULL, NULL, '2026-10-16T17:30:00Z')",
            (op, step_no, status),
        )
        conn.commit()
    finally:
        conn.close()


def test_the_schema_enforces_one_row_per_operation_and_step(journal_store, clock):
    s, op, path = journal_store
    start(s, op, clock)
    with pytest.raises(sqlite3.IntegrityError):
        _raw_insert(path, op, step_no=1)


def test_the_schema_rejects_an_unknown_status(journal_store):
    _, op, path = journal_store
    with pytest.raises(sqlite3.IntegrityError):
        _raw_insert(path, op, status="BOGUS")


def test_the_schema_rejects_a_step_number_below_one(journal_store):
    _, op, path = journal_store
    with pytest.raises(sqlite3.IntegrityError):
        _raw_insert(path, op, step_no=0)


# ==========================================================================
# Allowlist : playbook restore_config et compensation config_revert
# ==========================================================================
def test_restore_config_is_in_the_allowlist_registry():
    spec = playbooks.REGISTRY["restore_config"]
    assert spec.action_type == ActionType.RESTORE_CONFIG
    assert spec.allowed_params == frozenset()
    assert callable(spec.run)


def test_config_revert_is_a_compensation_and_never_a_main_playbook():
    spec = playbooks.COMPENSATIONS["config_revert"]
    assert spec.action_type == ActionType.RESTORE_CONFIG
    assert spec.allowed_params == frozenset()
    assert "config_revert" not in playbooks.REGISTRY
    assert set(playbooks.COMPENSATIONS) == {"canary_abort", "config_revert"}


@pytest.mark.parametrize(
    ("playbook_id", "action_type", "params", "allowed"),
    [
        ("restore_config", ActionType.RESTORE_CONFIG, None, True),
        ("restore_config", ActionType.RESTORE_CONFIG, {}, True),
        ("restore_config", ActionType.RESTORE_CONFIG, {"force": True}, False),
        ("restore_config", ActionType.DEPLOY_IMAGE, None, False),
        ("restore_config", ActionType.ROLLBACK_DEPLOYMENT, None, False),
        ("rollback_deployment", ActionType.RESTORE_CONFIG, None, False),
        ("config_revert", ActionType.RESTORE_CONFIG, None, False),
    ],
)
def test_is_allowed_for_restore_config(playbook_id, action_type, params, allowed):
    assert playbooks.is_allowed(playbook_id, action_type, params) is allowed


def test_playbook_context_gains_a_journal_and_a_resume_step_with_safe_defaults(clock):
    ctx = playbooks.PlaybookContext(
        clock=clock, metrics=None, deadline=clock.now() + timedelta(seconds=60), lock_alive=lambda: True
    )
    assert (ctx.journal, ctx.resume_from) == (None, 1)


def test_restore_config_without_a_journal_raises_before_any_mutation(make_restore_action, clock):
    infra = MockInfrastructureAdapter(restore_live())
    ctx = playbooks.PlaybookContext(
        clock=clock, metrics=None, deadline=clock.now() + timedelta(seconds=60), lock_alive=lambda: True
    )
    action, live = make_restore_action(), restore_live()
    with pytest.raises(ValueError):
        playbooks.get("restore_config").run(action, live, infra, 1, ctx=ctx)
    assert infra.calls == ()


def test_restore_config_without_any_context_raises_before_any_mutation(make_restore_action):
    infra = MockInfrastructureAdapter(restore_live())
    action, live = make_restore_action(), restore_live()
    with pytest.raises(ValueError):
        playbooks.get("restore_config").run(action, live, infra, 1, ctx=None)
    assert infra.calls == ()


# ==========================================================================
# Porte : CONFIG_CHANGED, resume_step, contrôle de compensation commun
# ==========================================================================
def gate(action, live=None, *, policy=None, clock=None, resume_step=None):
    kw = {} if resume_step is None else {"resume_step": resume_step}
    return authorize(
        action, live or restore_live(), policy or FakePolicyService(), clock or FakeClock(FIXTURE_NOW), **kw
    )


def assert_refused(out, status, reason, detail):
    assert isinstance(out, Refusal)
    assert (out.status, out.reason_code, out.detail) == (status, reason, detail)


def test_gate_check_config_changed_exists():
    assert GateCheck.CONFIG_CHANGED.value == "CONFIG_CHANGED"


def test_gate_permits_when_the_live_config_is_the_expected_one(make_restore_action):
    assert isinstance(gate(make_restore_action()), ExecutionPermit)


@pytest.mark.parametrize("config", [C, E, None], ids=["already-target", "third-party", "unknown"])
def test_gate_refuses_a_live_config_that_is_not_the_expected_one(make_restore_action, config):
    out = gate(make_restore_action(), restore_live(config_digest=config))
    assert_refused(out, OS.STALE_TARGET, RC.STALE_TARGET, GateCheck.CONFIG_CHANGED)


def test_gate_with_resume_step_2_expects_the_target_config(make_restore_action):
    action = make_restore_action()
    assert isinstance(gate(action, restore_live(config_digest=C), resume_step=2), ExecutionPermit)
    assert_refused(
        gate(action, restore_live(config_digest=B), resume_step=2), OS.STALE_TARGET, RC.STALE_TARGET,
        GateCheck.CONFIG_CHANGED,
    )
    assert_refused(
        gate(action, restore_live(config_digest=E), resume_step=2), OS.STALE_TARGET, RC.STALE_TARGET,
        GateCheck.CONFIG_CHANGED,
    )


def test_gate_with_resume_step_1_is_the_default(make_restore_action):
    action = make_restore_action()
    assert isinstance(gate(action, resume_step=1), ExecutionPermit)
    assert_refused(
        gate(action, restore_live(config_digest=C), resume_step=1), OS.STALE_TARGET, RC.STALE_TARGET,
        GateCheck.CONFIG_CHANGED,
    )


def test_gate_still_checks_policy_expiry_and_revision_for_a_resume(make_restore_action, clock):
    action = make_restore_action()
    live_c = restore_live(config_digest=C)
    assert_refused(
        gate(action, live_c, policy=FakePolicyService(mode="revoked"), resume_step=2), OS.DENIED, RC.DENIED,
        GateCheck.POLICY_REVOKED,
    )
    expired = FakeClock(action.approval_expires_at)
    assert_refused(gate(action, live_c, clock=expired, resume_step=2), OS.EXPIRED, RC.EXPIRED, GateCheck.APPROVAL_EXPIRED)
    moved = restore_live(config_digest=C, revision="rev16")
    assert_refused(gate(action, moved, resume_step=2), OS.STALE_TARGET, RC.STALE_TARGET, GateCheck.REVISION_CHANGED)


def test_recheck_applies_the_same_config_expectations(make_restore_action, clock):
    action = make_restore_action()
    permit = gate(action)
    policy = FakePolicyService()
    assert recheck(permit, action, restore_live(), clock, policy=policy) is None
    out = recheck(permit, action, restore_live(config_digest=E), clock, policy=policy)
    assert_refused(out, OS.STALE_TARGET, RC.STALE_TARGET, GateCheck.CONFIG_CHANGED)


def test_recheck_with_resume_step_2_expects_the_target_config(make_restore_action, clock):
    action = make_restore_action()
    live_c = restore_live(config_digest=C)
    permit = gate(action, live_c, resume_step=2)
    policy = FakePolicyService()
    assert recheck(permit, action, live_c, clock, policy=policy, resume_step=2) is None
    out = recheck(permit, action, live_c, clock, policy=policy)  # défaut : étape 1 -> attend la config d'origine
    assert_refused(out, OS.STALE_TARGET, RC.STALE_TARGET, GateCheck.CONFIG_CHANGED)
    out = recheck(permit, action, restore_live(), clock, policy=policy, resume_step=2)
    assert_refused(out, OS.STALE_TARGET, RC.STALE_TARGET, GateCheck.CONFIG_CHANGED)


def comp_steps(*steps):
    return {"compensation_pre_authorized": True, "compensation_steps": list(steps)}


def test_gate_permits_the_config_revert_compensation(make_restore_action):
    assert isinstance(gate(make_restore_action(comp=True)), ExecutionPermit)


def test_gate_permits_the_flag_without_any_compensation_step(make_restore_action):
    assert isinstance(gate(make_restore_action(compensation_pre_authorized=True)), ExecutionPermit)


@pytest.mark.parametrize(
    "steps",
    [
        [{"playbook_id": "canary_abort", "params": {}}],
        [{"playbook_id": "rollback_deployment", "params": {}}],
        [{"playbook_id": "restore_config", "params": {}}],
        [{"playbook_id": "drop_database", "params": {}}],
        [CONFIG_REVERT_STEP, CONFIG_REVERT_STEP],
        [CONFIG_REVERT_STEP, {"playbook_id": "canary_abort", "params": {}}],
        [{"playbook_id": "config_revert", "params": {"force": True}}],
    ],
    ids=["canary_abort", "rollback", "main-playbook", "unknown", "two-steps", "mixed", "extra-param"],
)
def test_gate_denies_a_compensation_that_is_not_exactly_one_allowed_config_revert(make_restore_action, steps):
    policy = FakePolicyService()
    out = gate(make_restore_action(**comp_steps(*steps)), policy=policy)
    assert_refused(out, OS.DENIED, RC.DENIED, GateCheck.COMPENSATION_NOT_ALLOWED)
    assert policy.calls == 0  # contrôle commun, placé avant Policy comme pour le canary


def test_gate_denies_config_revert_on_a_canary_action(make_action):
    live = load_fixture("CANARY_BAD").live_state
    action = make_action("CANARY_BAD", **comp_steps(CONFIG_REVERT_STEP))
    out = authorize(action, live, FakePolicyService(), FakeClock(FIXTURE_NOW))
    assert_refused(out, OS.DENIED, RC.DENIED, GateCheck.COMPENSATION_NOT_ALLOWED)


def test_the_canary_keeps_its_own_canary_abort_compensation(make_action):
    live = load_fixture("CANARY_BAD").live_state
    action = make_action("CANARY_BAD", **comp_steps({"playbook_id": "canary_abort", "params": {}}))
    assert isinstance(authorize(action, live, FakePolicyService(), FakeClock(FIXTURE_NOW)), ExecutionPermit)


# ==========================================================================
# Exécuteur : chemin nominal
# ==========================================================================
def test_nominal_saga_applies_the_config_then_restarts_and_recovers(make_restore_env):
    env = saga_env(make_restore_env)
    result = env.execute()
    assert (result.status, result.verdict, result.reason_code) == (OS.RECOVERED, RV.RECOVERED, None)
    assert methods(env) == ["apply_config", "restart_rollout"]
    assert env.infra.mutations == 2
    assert result.evidence_ids[:3] == ("MUT-1-1", "MUT-1-2", "SAGA-DONE")
    assert rty(result) == []


def test_nominal_saga_leaves_the_target_in_the_expected_final_state(make_restore_env):
    env = saga_env(make_restore_env)
    env.execute()
    state = env.infra.state
    assert (state.config_digest, state.restart_generation, state.resource_version) == (C, 4, RV2)
    assert state.revision == "rev18"


def test_nominal_saga_uses_a_single_fencing_token_for_both_mutations(make_restore_env):
    env = saga_env(make_restore_env)
    env.execute()
    assert [r.fencing_token for r in env.infra.mutation_log] == [1, 1]
    assert [r.revision for r in env.infra.mutation_log] == ["rev18", "rev18"]


def test_nominal_saga_journal_ends_with_both_steps_done(make_restore_env):
    env = saga_env(make_restore_env)
    env.execute()
    assert env.store.steps(OP) == (apply_rec("DONE", RV1), restart_rec("DONE", RV2))


def test_each_step_is_journaled_as_started_before_its_mutation(make_restore_env):
    infra = hooked_config_infra()
    env = saga_env(make_restore_env, infra=infra)
    seen: dict[str, tuple] = {}
    infra.before[("apply_config", 1)] = lambda: seen.setdefault("apply", env.store.steps(OP))
    infra.before[("restart_rollout", 1)] = lambda: seen.setdefault("restart", env.store.steps(OP))
    env.execute()
    assert seen["apply"] == (apply_rec("STARTED"),)
    assert seen["restart"] == (apply_rec("DONE", RV1), restart_rec("STARTED"))


def test_nominal_saga_events_and_policy_calls(make_restore_env):
    env = saga_env(make_restore_env)
    env.execute()
    assert env.store.events(OP) == [
        (OS.RECEIVED, OS.VALIDATING), (OS.VALIDATING, OS.READY), (OS.READY, OS.RUNNING),
        (OS.RUNNING, OS.VERIFYING), (OS.VERIFYING, OS.RECOVERED),
    ]
    assert env.policy.calls == 2  # porte + revérification, rien d'autre
    assert env.store.lookup(KEY).state is KeyState.COMPLETED


def test_nominal_saga_verifies_the_live_state_after_both_steps(make_restore_env):
    env = saga_env(make_restore_env)
    env.execute()
    verifier = env.extras["verifier"]
    assert len(verifier.seen) == 1
    assert verifier.seen[0][1].config_digest == C
    assert verifier.seen[0][1].restart_generation == 4


def test_nominal_saga_never_sleeps(make_restore_env, monkeypatch):
    def forbidden(seconds):
        raise AssertionError("time.sleep réel interdit")

    monkeypatch.setattr(time, "sleep", forbidden)
    env = saga_env(make_restore_env)
    assert env.execute().status is OS.RECOVERED
    assert env.clock.sleeps == []


def test_a_duplicate_execution_replays_the_stored_result_without_effect(make_restore_env):
    env = saga_env(make_restore_env)
    first = env.execute()
    calls, policy_calls, steps = env.infra.calls, env.policy.calls, env.store.steps(OP)
    assert env.execute() == first
    assert (env.infra.calls, env.policy.calls, env.store.steps(OP)) == (calls, policy_calls, steps)


def test_the_saga_is_blocked_when_the_gate_sees_a_config_other_than_the_expected_one(make_restore_env):
    env = saga_env(make_restore_env, infra=hooked_config_infra(restore_live(config_digest=E)))
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.STALE_TARGET, RC.STALE_TARGET)
    assert result.evidence_ids == ("GATE-CONFIG_CHANGED",)
    assert env.infra.mutations == 0
    assert env.infra.calls == ("read_target",)
    assert env.store.lookup(KEY) is None
    assert env.store.steps(OP) == ()


def test_an_already_applied_config_is_not_applied_a_second_time_blindly(make_restore_env):
    env = saga_env(make_restore_env, infra=hooked_config_infra(restore_live(config_digest=C)))
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.STALE_TARGET, RC.STALE_TARGET)
    assert env.infra.mutations == 0


def test_the_gate_denies_a_compensation_outside_the_allowlist_before_any_effect(make_restore_env):
    env = saga_env(
        make_restore_env, comp=False,
        **comp_steps({"playbook_id": "rollback_deployment", "params": {}}),
    )
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.DENIED, RC.DENIED)
    assert result.evidence_ids == ("GATE-COMPENSATION_NOT_ALLOWED",)
    assert env.infra.mutations == 0
    assert env.store.steps(OP) == ()


def test_config_revert_cannot_be_run_as_the_main_playbook(make_restore_env):
    env = saga_env(make_restore_env, comp=False, playbook_id="config_revert")
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.DENIED, RC.DENIED)
    assert result.evidence_ids == ("GATE-PLAYBOOK_NOT_ALLOWED",)
    assert env.infra.mutations == 0


# ==========================================================================
# Vérification S05 : config live == cible
# ==========================================================================
def test_a_config_other_than_the_target_after_both_steps_fails_the_verification(make_restore_env):
    infra = hooked_config_infra()
    env = saga_env(make_restore_env, infra=infra)
    infra.after[("restart_rollout", 1)] = lambda: infra.set_live(infra.state.model_copy(update={"config_digest": E}))
    result = env.execute()
    assert (result.status, result.verdict) == (OS.ESCALATED, RV.FAILED)
    assert env.infra.mutations == 2
    assert tail(env, 3) == [(OS.RUNNING, OS.VERIFYING), (OS.VERIFYING, OS.FAILED), (OS.FAILED, OS.ESCALATED)]


def test_a_done_restart_is_never_compensated_when_the_verification_fails(make_restore_env):
    infra = hooked_config_infra()
    env = saga_env(make_restore_env, infra=infra, comp=True)
    infra.after[("restart_rollout", 1)] = lambda: infra.set_live(infra.state.model_copy(update={"config_digest": E}))
    env.execute()
    assert infra.calls.count("apply_config") == 1
    assert OS.COMPENSATING not in {dst for _, dst in env.store.events(OP)}
    assert statuses(env) == [(1, "DONE"), (2, "DONE")]


@pytest.mark.parametrize(
    ("verdict", "status"),
    [(RV.FAILED, OS.ESCALATED), (RV.PARTIAL, OS.HUMAN_REVIEW), (RV.INCONCLUSIVE, OS.HUMAN_REVIEW)],
)
def test_the_verifier_verdict_still_decides_after_a_complete_saga(make_restore_env, verdict, status):
    env = saga_env(make_restore_env, verdict=verdict)
    result = env.execute()
    assert (result.status, result.verdict) == (status, verdict)
    assert env.infra.mutations == 2
    assert statuses(env) == [(1, "DONE"), (2, "DONE")]


# ==========================================================================
# EV-026 : échec permanent de l'étape 2, compensation préautorisée
# ==========================================================================
def ev026_env(make_restore_env, **kw):
    return saga_env(make_restore_env, infra=hooked_config_infra(fail_on={2: perm()}), **kw)


def test_ev026_failed_restart_is_compensated_and_escalated(make_restore_env):
    env = ev026_env(make_restore_env)
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.ESCALATED, RC.COMPENSATED, RV.FAILED)
    assert "SAGA-STEP-2-FAILED" in result.evidence_ids


def test_ev026_mutations_are_apply_then_revert_and_no_restart_succeeded(make_restore_env):
    env = ev026_env(make_restore_env)
    env.execute()
    assert methods(env) == ["apply_config", "apply_config"]
    assert env.infra.calls.count("restart_rollout") == 1  # tentée une fois (refusée), jamais retentée
    assert env.infra.calls.count("apply_config") == 2
    assert {r.fencing_token for r in env.infra.mutation_log} == {1}


def test_ev026_config_and_generation_are_back_to_the_original_values(make_restore_env):
    env = ev026_env(make_restore_env)
    env.execute()
    state = env.infra.state
    assert (state.config_digest, state.restart_generation) == (B, 3)
    assert state.resource_version == RV2  # 4711 -> apply -> 4712 -> revert -> 4713


def test_ev026_journal_shows_step_1_compensated_and_step_2_failed(make_restore_env):
    env = ev026_env(make_restore_env)
    env.execute()
    assert env.store.steps(OP) == (apply_rec("COMPENSATED", RV1), restart_rec("FAILED"))


def test_ev026_events_go_failed_compensating_escalated(make_restore_env):
    env = ev026_env(make_restore_env)
    env.execute()
    assert tail(env, 3) == [
        (OS.RUNNING, OS.FAILED), (OS.FAILED, OS.COMPENSATING), (OS.COMPENSATING, OS.ESCALATED),
    ]
    assert env.store.lookup(KEY).state is KeyState.COMPLETED


def test_ev026_a_transient_error_during_the_compensation_is_retried(make_restore_env):
    infra = hooked_config_infra(fail_on={2: perm(), 3: transient()})
    env = saga_env(make_restore_env, infra=infra)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.COMPENSATED)
    assert infra.calls.count("apply_config") == 3
    assert methods(env) == ["apply_config", "apply_config"]
    assert env.clock.sleeps == [0.5]


def test_ev026_a_refused_compensation_is_partial_and_never_retried(make_restore_env):
    infra = hooked_config_infra(fail_on={2: perm()})
    env = saga_env(make_restore_env, infra=infra)
    infra.before[("apply_config", 2)] = lambda: infra.set_live(
        infra.state.model_copy(update={"resource_version": "9999"})  # un tiers a modifié la cible
    )
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.HUMAN_REVIEW, RC.PARTIAL, RV.FAILED)
    assert "COMP-FAILED" in result.evidence_ids
    assert methods(env) == ["apply_config"]
    assert infra.calls.count("apply_config") == 2
    assert infra.state.config_digest == C
    assert env.store.steps(OP) == (apply_rec("COMPENSATION_FAILED", RV1), restart_rec("FAILED"))
    assert tail(env, 3) == [
        (OS.RUNNING, OS.FAILED), (OS.FAILED, OS.COMPENSATING), (OS.COMPENSATING, OS.HUMAN_REVIEW),
    ]


def test_ev026_an_uncertain_compensation_is_partial_and_leaves_step_1_done(make_restore_env):
    infra = hooked_config_infra(fail_on={2: perm()}, fail_after_on={3: UNCERTAIN})
    env = saga_env(make_restore_env, infra=infra)
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.HUMAN_REVIEW, RC.PARTIAL, RV.FAILED)
    assert "COMP-UNCERTAIN" in result.evidence_ids
    assert infra.calls.count("apply_config") == 2  # jamais retentée
    assert methods(env) == ["apply_config", "apply_config"]
    assert env.store.steps(OP) == (apply_rec("DONE", RV1), restart_rec("FAILED"))  # ni COMPENSATED ni FAILED : inconnu
    assert tail(env, 1) == [(OS.COMPENSATING, OS.HUMAN_REVIEW)]


@pytest.mark.parametrize(
    "tamper",
    [{"config_digest": C}, {"restart_generation": 9}],
    ids=["config-not-reverted", "generation-changed"],
)
def test_ev026_compensated_does_not_imply_identity_the_invariant_is_reread(make_restore_env, tamper):
    infra = hooked_config_infra(fail_on={2: perm()})
    env = saga_env(make_restore_env, infra=infra)
    infra.after[("apply_config", 2)] = lambda: infra.set_live(infra.state.model_copy(update=tamper))
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.HUMAN_REVIEW, RC.PARTIAL, RV.FAILED)
    assert any(e.startswith("COMP-VERIFY-") for e in result.evidence_ids)
    assert "COMP-VERIFY-RECOVERED" not in result.evidence_ids
    assert env.store.steps(OP) == (apply_rec("COMPENSATED", RV1), restart_rec("FAILED"))
    assert tail(env, 1) == [(OS.COMPENSATING, OS.HUMAN_REVIEW)]


def test_ev026_third_party_config_change_between_the_steps_refuses_the_revert_too(make_restore_env):
    infra = hooked_config_infra()
    env = saga_env(make_restore_env, infra=infra)
    infra.after[("apply_config", 1)] = lambda: infra.set_live(infra.state.model_copy(update={"config_digest": E}))
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.HUMAN_REVIEW, RC.PARTIAL)
    assert "COMP-FAILED" in result.evidence_ids
    assert methods(env) == ["apply_config"]
    assert env.store.steps(OP) == (apply_rec("COMPENSATION_FAILED", RV1), restart_rec("FAILED"))
    assert infra.state.config_digest == E


# ==========================================================================
# EV-027 : même échec sans préautorisation
# ==========================================================================
def ev027_env(make_restore_env, **kw):
    return saga_env(make_restore_env, comp=False, infra=hooked_config_infra(fail_on={2: perm()}), **kw)


def test_ev027_without_preauthorization_the_failure_goes_to_human_review(make_restore_env):
    env = ev027_env(make_restore_env)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.HUMAN_REVIEW, RC.PARTIAL)
    assert "COMP-NOT-AUTHORIZED" in result.evidence_ids
    assert "SAGA-STEP-2-FAILED" in result.evidence_ids


def test_ev027_no_mutation_follows_the_failure(make_restore_env):
    env = ev027_env(make_restore_env)
    env.execute()
    assert methods(env) == ["apply_config"]
    assert env.infra.calls.count("apply_config") == 1
    assert env.infra.calls.count("restart_rollout") == 1
    assert env.infra.state.config_digest == C  # laissé appliqué : l'humain décide
    assert env.infra.state.restart_generation == 3


def test_ev027_events_go_failed_compensating_human_review(make_restore_env):
    env = ev027_env(make_restore_env)
    env.execute()
    assert tail(env, 3) == [
        (OS.RUNNING, OS.FAILED), (OS.FAILED, OS.COMPENSATING), (OS.COMPENSATING, OS.HUMAN_REVIEW),
    ]
    assert env.store.steps(OP) == (apply_rec("DONE", RV1), restart_rec("FAILED"))


def test_ev027_a_preauthorization_flag_without_any_step_is_not_a_preauthorization(make_restore_env):
    env = saga_env(
        make_restore_env, comp=False, compensation_pre_authorized=True,
        infra=hooked_config_infra(fail_on={2: perm()}),
    )
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.HUMAN_REVIEW, RC.PARTIAL)
    assert "COMP-NOT-AUTHORIZED" in result.evidence_ids
    assert methods(env) == ["apply_config"]


def test_ev027_an_expired_approval_blocks_the_compensation(make_restore_env):
    infra = hooked_config_infra(fail_on={2: perm()})
    env = saga_env(make_restore_env, infra=infra, approval_expires_at="2026-10-16T17:32:00Z")
    infra.before[("restart_rollout", 1)] = lambda: env.clock.advance(150)  # l'approbation expire pendant l'étape 2
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.HUMAN_REVIEW, RC.PARTIAL)
    assert "COMP-APPROVAL-EXPIRED" in result.evidence_ids
    assert methods(env) == ["apply_config"]
    assert infra.calls.count("apply_config") == 1
    assert tail(env, 1) == [(OS.COMPENSATING, OS.HUMAN_REVIEW)]


def test_ev027_a_lost_lock_blocks_the_compensation(make_restore_env):
    infra = hooked_config_infra(fail_on={2: perm()})
    env = saga_env(make_restore_env, infra=infra)
    infra.before[("restart_rollout", 1)] = lambda: env.clock.advance(900)  # dépasse le TTL (300 s + grâce), pas l'approbation
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.HUMAN_REVIEW, RC.PARTIAL)
    assert "COMP-LOCK-LOST" in result.evidence_ids
    assert methods(env) == ["apply_config"]
    assert infra.calls.count("apply_config") == 1
    assert statuses(env) == [(1, "DONE"), (2, "FAILED")]


# ==========================================================================
# Échec permanent de l'étape 1 : rien appliqué -> escalade, jamais de compensation
# ==========================================================================
def test_a_permanent_failure_of_step_1_escalates_without_any_mutation(make_restore_env):
    infra = hooked_config_infra(fail_on={1: perm()})
    env = saga_env(make_restore_env, infra=infra)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.DENIED)
    assert env.infra.mutations == 0
    assert infra.calls.count("apply_config") == 1
    assert infra.calls.count("restart_rollout") == 0
    assert env.store.steps(OP) == (apply_rec("FAILED"),)
    assert tail(env, 2) == [(OS.RUNNING, OS.FAILED), (OS.FAILED, OS.ESCALATED)]
    assert OS.COMPENSATING not in {dst for _, dst in env.store.events(OP)}


def test_a_precondition_failure_of_step_1_escalates_without_mutation(make_restore_env):
    infra = hooked_config_infra()
    env = saga_env(make_restore_env, infra=infra)
    infra.before[("apply_config", 1)] = lambda: infra.set_live(infra.state.model_copy(update={"config_digest": E}))
    result = env.execute()
    assert result.status is OS.ESCALATED
    assert env.infra.mutations == 0
    assert infra.calls.count("restart_rollout") == 0
    assert statuses(env) == [(1, "FAILED")]


def test_access_denied_on_step_1_is_one_attempt_and_escalates(make_restore_env):
    infra = hooked_config_infra(fail_on={1: AccessDeniedError("interdit", status_code=403)})
    env = saga_env(make_restore_env, infra=infra)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.DENIED)
    assert "INFRA-ACCESS-DENIED" in result.evidence_ids
    assert (infra.calls.count("apply_config"), env.infra.mutations) == (1, 0)
    assert statuses(env) == [(1, "FAILED")]


def test_a_persistent_503_on_step_1_exhausts_the_retries_without_mutation(make_restore_env):
    infra = hooked_config_infra(fail_on={1: transient(), 2: transient(), 3: transient()})
    env = saga_env(make_restore_env, infra=infra)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.RETRY_EXHAUSTED)
    assert infra.calls.count("apply_config") == 3
    assert env.infra.mutations == 0
    assert env.clock.sleeps == [0.5, 1.0]
    assert statuses(env) == [(1, "FAILED")]
    assert infra.calls.count("restart_rollout") == 0


# ==========================================================================
# Étape 2 : retries, accès refusé, précondition
# ==========================================================================
def test_one_503_on_step_2_then_success_restarts_exactly_once(make_restore_env):
    infra = hooked_config_infra(fail_on={2: transient()})
    env = saga_env(make_restore_env, infra=infra)
    result = env.execute()
    assert (result.status, result.verdict) == (OS.RECOVERED, RV.RECOVERED)
    assert infra.calls.count("restart_rollout") == 2
    assert methods(env) == ["apply_config", "restart_rollout"]
    assert infra.state.restart_generation == 4
    assert env.clock.sleeps == [0.5]
    assert len(rty(result)) == 1
    assert env.store.steps(OP) == (apply_rec("DONE", RV1), restart_rec("DONE", RV2))


def test_a_persistent_503_on_step_2_fails_the_step_with_retry_exhausted_then_compensates(make_restore_env):
    infra = hooked_config_infra(fail_on={2: transient(), 3: transient(), 4: transient()})
    env = saga_env(make_restore_env, infra=infra)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.COMPENSATED)
    assert {"SAGA-STEP-2-FAILED", "SAGA-STEP-2-RETRY_EXHAUSTED"} <= set(result.evidence_ids)
    assert rty(result) != []
    assert infra.calls.count("restart_rollout") == 3
    assert methods(env) == ["apply_config", "apply_config"]
    assert env.clock.sleeps == [0.5, 1.0]
    assert env.store.steps(OP) == (apply_rec("COMPENSATED", RV1), restart_rec("FAILED"))


def test_a_persistent_503_on_step_2_without_preauthorization_is_partial(make_restore_env):
    infra = hooked_config_infra(fail_on={2: transient(), 3: transient(), 4: transient()})
    env = saga_env(make_restore_env, comp=False, infra=infra)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.HUMAN_REVIEW, RC.PARTIAL)
    assert {"SAGA-STEP-2-RETRY_EXHAUSTED", "COMP-NOT-AUTHORIZED"} <= set(result.evidence_ids)
    assert methods(env) == ["apply_config"]


def test_access_denied_on_step_2_is_a_saga_failure_with_the_access_denied_cause(make_restore_env):
    infra = hooked_config_infra(fail_on={2: AccessDeniedError("interdit", status_code=403)})
    env = saga_env(make_restore_env, comp=False, infra=infra)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.HUMAN_REVIEW, RC.PARTIAL)
    assert {"SAGA-STEP-2-FAILED", "SAGA-STEP-2-ACCESS_DENIED"} <= set(result.evidence_ids)
    assert infra.calls.count("restart_rollout") == 1
    assert methods(env) == ["apply_config"]


def test_a_third_party_config_change_between_the_steps_fails_step_2_by_precondition(make_restore_env):
    infra = hooked_config_infra()
    env = saga_env(make_restore_env, comp=False, infra=infra)
    infra.after[("apply_config", 1)] = lambda: infra.set_live(infra.state.model_copy(update={"config_digest": E}))
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.HUMAN_REVIEW, RC.PARTIAL)
    assert {"SAGA-STEP-2-FAILED", "SAGA-STEP-2-PreconditionFailedError", "COMP-NOT-AUTHORIZED"} <= set(
        result.evidence_ids
    )
    assert infra.calls.count("restart_rollout") == 1  # tentée, refusée par la précondition de config
    assert methods(env) == ["apply_config"]
    assert (infra.state.config_digest, infra.state.restart_generation) == (E, 3)
    assert env.store.steps(OP) == (apply_rec("DONE", RV1), restart_rec("FAILED"))


# ==========================================================================
# Effet incertain : UNKNOWN, journal UNCERTAIN, aucune mutation suivante
# ==========================================================================
@pytest.mark.parametrize(
    ("faults", "mutations", "expected_steps", "restarts", "applies"),
    [
        ({"fail_on": {1: UNCERTAIN}}, 0, [(1, "UNCERTAIN")], 0, 1),
        ({"fail_after_on": {1: UNCERTAIN}}, 1, [(1, "UNCERTAIN")], 0, 1),
        ({"fail_on": {2: UNCERTAIN}}, 1, [(1, "DONE"), (2, "UNCERTAIN")], 1, 1),
        ({"fail_after_on": {2: UNCERTAIN}}, 2, [(1, "DONE"), (2, "UNCERTAIN")], 1, 1),
        ({"fail_on": {2: RuntimeError("panne inattendue")}}, 1, [(1, "DONE"), (2, "UNCERTAIN")], 1, 1),
    ],
    ids=["step1-before", "step1-after", "step2-before", "step2-after", "step2-unexpected-error"],
)
def test_an_uncertain_step_leaves_unknown_with_an_uncertain_journal_and_no_follow_up(
    make_restore_env, faults, mutations, expected_steps, restarts, applies
):
    infra = hooked_config_infra(**faults)
    env = saga_env(make_restore_env, infra=infra)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.UNKNOWN, RC.RECONCILE_FIRST)
    assert env.infra.mutations == mutations
    assert statuses(env) == expected_steps
    assert infra.calls.count("restart_rollout") == restarts
    assert infra.calls.count("apply_config") == applies  # aucun retry, aucune compensation
    assert env.clock.sleeps == []
    assert tail(env, 1) == [(OS.RUNNING, OS.UNKNOWN)]
    assert env.store.lookup(KEY).state is KeyState.UNKNOWN


def test_an_uncertain_step_2_keeps_the_observations_needed_for_the_reconciliation(make_restore_env):
    env = saga_env(make_restore_env, infra=hooked_config_infra(fail_after_on={2: UNCERTAIN}))
    env.execute()
    assert env.store.steps(OP) == (apply_rec("DONE", RV1), restart_rec("UNCERTAIN"))
