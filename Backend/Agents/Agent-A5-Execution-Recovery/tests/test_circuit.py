"""B03 coupe-circuit, lot 6b : ``CircuitBreaker`` (``a5.circuit``), tables ``circuit_events`` / ``circuits``,
``GateCheck.CIRCUIT_OPEN`` et branchement opt-in dans l'``Executor`` — phase RED.

Correspondance ``notes/evals.md`` : EV-034 (3 échecs / 600 s sur une même cible -> le 4ᵉ essai est refusé par le
coupe-circuit, sans mutation, sans verrou). Le coupe-circuit ne remplace pas la porte : Policy est consultée **avant**.

Les preuves portent sur les effets : ``infra.mutations`` / ``calls``, ``policy.calls``, ``store.events(op)``, lignes SQLite
``circuit_events`` / ``circuits`` et prises de verrou (espion sur ``store.acquire_lock``). Horloge ``FakeClock`` : aucun
sleep réel.

Décisions de test (ambiguïtés tranchées, à confirmer dans ``notes/decisions.md``) :
- ``CircuitStatus`` / ``CircuitState`` : recherchés dans ``a5.schemas`` puis ``a5.circuit`` (module non figé par la spec) ;
- ``family_key`` est une **méthode** de ``CircuitBreaker`` (``breaker.family_key(action)``) ;
- ``circuit=True`` / ``dict`` de ``make_env`` construit le breaker sur le store de l'env ; un store **fermé** simule la panne ;
- une famille « distincte » de bout en bout = autre ``action_type`` (DEPLOY_IMAGE) sur la même cible ; l'autre cible est
  couverte au niveau unitaire (clé de famille et ``admit``) ;
- ``record`` d'un op qui n'est pas ``trial_op`` en HALF_OPEN : aucune transition ;
- ``next_check_at`` d'un circuit OPEN = ``opened_at + cooldown`` ;
- frontière du cooldown : à ``opened_at + 600 s`` pile l'essai est admis, à 599 s il est refusé.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta

import pytest
import a5.schemas as schemas
from a5.adapters.mock import MockInfrastructureAdapter
from a5.adapters.base import InfraUncertainError
from a5.fixtures import load_fixture
from a5.gate import GateCheck
from a5.schemas import OperationStatus, ReasonCode, RecoveryVerdict
from a5.store import SqliteStateStore, target_key

OS = OperationStatus
RV = RecoveryVerdict
LIVE = load_fixture("AUTH_VALID").live_state
FAMILY = "ROLLBACK_DEPLOYMENT:staging/mlops/prediction-api"
TKEY = "staging/mlops/prediction-api"
OTHER_FAMILY = "ROLLBACK_DEPLOYMENT:staging/mlops/other-api"


def _symbol(name):
    import a5.circuit as circuit_module

    return getattr(schemas, name, None) or getattr(circuit_module, name)


def breaker_cls():
    from a5.circuit import CircuitBreaker

    return CircuitBreaker


def rows(path, sql):
    conn = sqlite3.connect(path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


# --------------------------------------------------------------------------
# Contrats
# --------------------------------------------------------------------------
def test_gate_check_circuit_open_exists_and_reason_code_too():
    assert GateCheck.CIRCUIT_OPEN.value == "CIRCUIT_OPEN"
    assert ReasonCode.CIRCUIT_OPEN.value == "CIRCUIT_OPEN"


def test_circuit_status_members():
    assert {s.name for s in _symbol("CircuitStatus")} == {"CLOSED", "OPEN", "HALF_OPEN"}


def test_circuit_state_contract():
    state_cls, status = _symbol("CircuitState"), _symbol("CircuitStatus")
    ok = state_cls(family_key=FAMILY, state=status.CLOSED, failures=0, opened_at=None, next_check_at=None)
    assert ok.failures == 0
    with pytest.raises(ValueError):
        state_cls(family_key=FAMILY, state=status.CLOSED, failures=-1, opened_at=None, next_check_at=None)
    with pytest.raises(ValueError):
        state_cls(family_key=FAMILY, state="BROKEN", failures=0, opened_at=None, next_check_at=None)


# --------------------------------------------------------------------------
# Unitaires CircuitBreaker (store SQLite temporaire)
# --------------------------------------------------------------------------
@pytest.fixture
def breaker(store, clock):
    return breaker_cls()(store, clock)


@pytest.fixture
def db(a5_tmp):
    return a5_tmp / "store.db"


_OP_IDS = __import__("itertools").count(1)


def fail(breaker, n, fam=FAMILY, status=OS.ESCALATED):
    # Identifiants uniques (une issue compte une fois par opération ; ``id(object())`` peut être réutilisé).
    for _ in range(n):
        breaker.record(fam, f"OP-F{next(_OP_IDS)}", status)


def open_it(breaker, fam=FAMILY):
    fail(breaker, 3, fam)
    return breaker.state(fam)


def test_family_key_is_action_type_and_target(breaker, make_action, make_deploy_action):
    action = make_action()
    assert breaker.family_key(action) == f"ROLLBACK_DEPLOYMENT:{target_key(action.target)}" == FAMILY
    assert breaker.family_key(make_deploy_action()) == f"DEPLOY_IMAGE:{TKEY}"


def test_unknown_family_is_closed_with_no_failures(breaker):
    state = breaker.state(FAMILY)
    assert (state.family_key, state.state, state.failures) == (FAMILY, _symbol("CircuitStatus").CLOSED, 0)
    assert (state.opened_at, state.next_check_at) == (None, None)


def test_admit_unknown_family_is_admitted_and_writes_nothing(breaker, db):
    assert breaker.admit(FAMILY, "OP-1") is None
    assert rows(db, "SELECT COUNT(*) FROM circuit_events") == [(0,)]


def test_two_failures_keep_the_circuit_closed_and_the_third_opens_it(breaker, clock):
    status = _symbol("CircuitStatus")
    fail(breaker, 2)
    assert (breaker.state(FAMILY).state, breaker.state(FAMILY).failures) == (status.CLOSED, 2)
    assert breaker.admit(FAMILY, "OP-9") is None
    fail(breaker, 1)
    state = breaker.state(FAMILY)
    assert state.state is status.OPEN
    assert state.opened_at == clock.now()
    assert state.next_check_at == clock.now() + timedelta(seconds=600)


def test_open_circuit_refuses_with_the_open_state(breaker):
    open_it(breaker)
    refused = breaker.admit(FAMILY, "OP-9")
    assert refused is not None
    assert (refused.family_key, refused.state) == (FAMILY, _symbol("CircuitStatus").OPEN)


def test_failures_and_open_circuit_are_persisted(breaker, db, clock):
    open_it(breaker)
    events = rows(db, "SELECT family_key, outcome, at FROM circuit_events")
    assert len(events) == 3
    assert {(f, o) for f, o, _ in events} == {(FAMILY, "FAILURE")}
    (circuit,) = rows(db, "SELECT family_key, state, opened_at FROM circuits")
    assert circuit[:2] == (FAMILY, "OPEN") and circuit[2] is not None


@pytest.mark.parametrize("status", [OS.FAILED, OS.ESCALATED, OS.HUMAN_REVIEW, OS.UNKNOWN])
def test_failure_statuses_are_recorded_as_failure(breaker, db, status):
    breaker.record(FAMILY, "OP-1", status)
    assert rows(db, "SELECT family_key, operation_id, outcome FROM circuit_events") == [(FAMILY, "OP-1", "FAILURE")]


def test_recovered_is_recorded_as_success(breaker, db):
    breaker.record(FAMILY, "OP-1", OS.RECOVERED)
    assert rows(db, "SELECT outcome FROM circuit_events") == [("SUCCESS",)]


@pytest.mark.parametrize("status", [OS.DENIED, OS.EXPIRED, OS.STALE_TARGET, OS.CANCELLED])
def test_refusals_are_never_recorded(breaker, db, status):
    fail(breaker, 5, status=status)
    assert rows(db, "SELECT COUNT(*) FROM circuit_events") == [(0,)]
    assert breaker.state(FAMILY).state is _symbol("CircuitStatus").CLOSED


def test_success_on_a_closed_circuit_does_not_reset_the_failure_count(breaker):
    fail(breaker, 2)
    breaker.record(FAMILY, "OP-S", OS.RECOVERED)
    breaker.record(FAMILY, "OP-F", OS.ESCALATED)
    assert breaker.state(FAMILY).state is _symbol("CircuitStatus").OPEN


def test_sliding_window_ignores_failures_older_than_the_window(breaker, clock):
    status = _symbol("CircuitStatus")
    fail(breaker, 1)
    clock.advance(300)
    fail(breaker, 1)
    clock.advance(400)  # le 1er échec a 700 s : hors fenêtre de 600 s
    fail(breaker, 1)
    assert breaker.state(FAMILY).state is status.CLOSED
    assert breaker.admit(FAMILY, "OP-9") is None


def test_failure_exactly_at_the_window_edge_is_outside_the_window(breaker, clock):
    fail(breaker, 1)
    clock.advance(300)
    fail(breaker, 1)
    clock.advance(300)  # 1er échec à 600 s pile : at > now - 600 est faux
    fail(breaker, 1)
    assert breaker.state(FAMILY).state is _symbol("CircuitStatus").CLOSED


def test_custom_threshold_and_window(store, clock):
    status = _symbol("CircuitStatus")
    custom = breaker_cls()(store, clock, threshold=2, window_s=100, cooldown_s=50)
    fail(custom, 2)
    state = custom.state(FAMILY)
    assert state.state is status.OPEN
    assert state.next_check_at == clock.now() + timedelta(seconds=50)


def test_families_are_independent(breaker):
    open_it(breaker)
    assert breaker.admit(OTHER_FAMILY, "OP-9") is None
    assert breaker.admit(f"DEPLOY_IMAGE:{TKEY}", "OP-10") is None
    assert breaker.state(OTHER_FAMILY).state is _symbol("CircuitStatus").CLOSED


def test_open_circuit_refuses_until_the_cooldown_boundary(breaker, clock):
    open_it(breaker)
    clock.advance(599)
    assert breaker.admit(FAMILY, "OP-9") is not None
    assert breaker.state(FAMILY).state is _symbol("CircuitStatus").OPEN
    clock.advance(1)
    assert breaker.admit(FAMILY, "OP-9") is None
    assert breaker.state(FAMILY).state is _symbol("CircuitStatus").HALF_OPEN


def test_half_open_admits_only_one_trial(breaker, clock, db):
    status = _symbol("CircuitStatus")
    open_it(breaker)
    clock.advance(600)
    assert breaker.admit(FAMILY, "OP-TRIAL") is None
    second = breaker.admit(FAMILY, "OP-OTHER")
    assert second is not None and second.state is status.HALF_OPEN
    assert rows(db, "SELECT state, trial_op FROM circuits") == [("HALF_OPEN", "OP-TRIAL")]


def test_half_open_admits_exactly_one_of_many_concurrent_callers(breaker, clock, run_concurrently):
    open_it(breaker)
    clock.advance(600)
    results = run_concurrently([lambda i=i: breaker.admit(FAMILY, f"OP-C{i}") for i in range(8)])
    assert sum(1 for r in results if r is None) == 1
    assert all(r.state is _symbol("CircuitStatus").HALF_OPEN for r in results if r is not None)


def test_closed_circuit_admits_every_concurrent_caller(breaker, run_concurrently):
    results = run_concurrently([lambda i=i: breaker.admit(FAMILY, f"OP-C{i}") for i in range(8)])
    assert results == [None] * 8


def test_trial_success_closes_the_circuit_and_resets_the_window(breaker, clock, db):
    status = _symbol("CircuitStatus")
    open_it(breaker)
    clock.advance(600)
    assert breaker.admit(FAMILY, "OP-TRIAL") is None
    breaker.record(FAMILY, "OP-TRIAL", OS.RECOVERED)
    state = breaker.state(FAMILY)
    assert state.state is status.CLOSED
    (closed_row,) = rows(db, "SELECT state, reset_at FROM circuits")
    assert closed_row[0] == "CLOSED" and closed_row[1] is not None
    # les 3 anciens échecs ne comptent plus : il en faut 3 nouveaux
    fail(breaker, 2)
    assert breaker.state(FAMILY).state is status.CLOSED
    fail(breaker, 1)
    assert breaker.state(FAMILY).state is status.OPEN


def test_trial_failure_reopens_with_a_new_opened_at(breaker, clock):
    status = _symbol("CircuitStatus")
    first_open = open_it(breaker).opened_at
    clock.advance(600)
    assert breaker.admit(FAMILY, "OP-TRIAL") is None
    breaker.record(FAMILY, "OP-TRIAL", OS.ESCALATED)
    state = breaker.state(FAMILY)
    assert state.state is status.OPEN
    assert state.opened_at == clock.now() and state.opened_at > first_open
    assert breaker.admit(FAMILY, "OP-NEXT") is not None  # nouveau cooldown complet
    clock.advance(600)
    assert breaker.admit(FAMILY, "OP-NEXT") is None


def test_a_non_trial_outcome_does_not_change_a_half_open_circuit(breaker, clock):
    status = _symbol("CircuitStatus")
    open_it(breaker)
    clock.advance(600)
    assert breaker.admit(FAMILY, "OP-TRIAL") is None
    breaker.record(FAMILY, "OP-LATE", OS.RECOVERED)
    assert breaker.state(FAMILY).state is status.HALF_OPEN


def test_release_returns_to_open_with_the_same_opened_at_and_retries_at_once(breaker, clock):
    status = _symbol("CircuitStatus")
    opened = open_it(breaker).opened_at
    clock.advance(700)
    assert breaker.admit(FAMILY, "OP-TRIAL") is None
    breaker.release(FAMILY, "OP-TRIAL")
    state = breaker.state(FAMILY)
    assert (state.state, state.opened_at) == (status.OPEN, opened)
    assert breaker.admit(FAMILY, "OP-RETRY") is None  # cooldown déjà écoulé : réessai immédiat
    assert breaker.state(FAMILY).state is status.HALF_OPEN


def test_release_by_a_non_trial_op_changes_nothing(breaker, clock):
    status = _symbol("CircuitStatus")
    open_it(breaker)
    clock.advance(600)
    assert breaker.admit(FAMILY, "OP-TRIAL") is None
    breaker.release(FAMILY, "OP-STRANGER")
    assert breaker.state(FAMILY).state is status.HALF_OPEN


# --------------------------------------------------------------------------
# Intégration Executor
# --------------------------------------------------------------------------
class Runner:
    """Exécute des rollbacks successifs (clés distinctes) sur la même cible ; l'état live est remis à zéro à chaque essai."""

    def __init__(self, env, make_action):
        self.env = env
        self.make_action = make_action
        self.n = 0

    def run(self, *, live=None, **overrides):
        self.n += 1
        self.env.infra.set_live(live or LIVE)
        key = f"ACT-C{self.n:03d}"
        action = self.make_action(idempotency_key=key, action_id=key, **overrides)
        return self.env.executor.execute(action)

    def op(self):
        return f"OP-{self.n:06d}"

    def verdict(self, verdict):
        self.env.extras["verifier"].verdict = verdict


@pytest.fixture
def runner(make_env, make_action):
    env = make_env("AUTH_VALID", verdict=RV.FAILED, circuit=True)
    return Runner(env, make_action)


def spy_locks(env):
    taken = []
    original = env.store.acquire_lock

    def wrapper(*args, **kwargs):
        taken.append(args)
        return original(*args, **kwargs)

    env.store.acquire_lock = wrapper
    return taken


def fail_three(runner):
    for _ in range(3):
        result = runner.run()
        assert result.status is OS.ESCALATED


def test_circuit_is_exposed_by_the_env_and_starts_closed(runner):
    assert runner.env.extras["circuit"].state(FAMILY).state is _symbol("CircuitStatus").CLOSED


def test_ev034_fourth_attempt_is_denied_by_the_open_circuit(runner):
    fail_three(runner)
    env = runner.env
    mutations, policy_calls = env.infra.mutations, env.policy.calls
    taken = spy_locks(env)
    result = runner.run()
    assert (result.status, result.reason_code) == (OS.DENIED, ReasonCode.CIRCUIT_OPEN)
    assert result.evidence_ids == ("GATE-CIRCUIT_OPEN",)
    assert env.infra.mutations == mutations == 3
    assert taken == []  # aucun verrou pris
    assert env.policy.calls == policy_calls + 1  # Policy consultée (porte) avant le coupe-circuit, pas de revérification


def test_ev034_denial_goes_validating_to_denied_and_is_not_stored_under_the_key(runner):
    fail_three(runner)
    result = runner.run()
    assert runner.env.store.events(runner.op()) == [(OS.RECEIVED, OS.VALIDATING), (OS.VALIDATING, OS.DENIED)]
    assert runner.env.store.lookup(result.idempotency_key) is None


def test_ev034_failures_are_counted_in_circuit_events(runner):
    fail_three(runner)
    got = rows(runner.env.db_path, "SELECT family_key, operation_id, outcome FROM circuit_events ORDER BY operation_id")
    assert got == [(FAMILY, f"OP-00000{i}", "FAILURE") for i in (1, 2, 3)]
    assert rows(runner.env.db_path, "SELECT state FROM circuits") == [("OPEN",)]


def test_ev034_denial_by_the_circuit_is_not_counted_as_a_failure(runner):
    fail_three(runner)
    runner.run()
    assert rows(runner.env.db_path, "SELECT COUNT(*) FROM circuit_events") == [(3,)]


def test_ev034_every_attempt_on_the_same_family_stays_blocked_until_cooldown(runner):
    fail_three(runner)
    for _ in range(3):
        assert runner.run().reason_code is ReasonCode.CIRCUIT_OPEN
    assert runner.env.infra.mutations == 3


def test_policy_is_consulted_before_the_circuit_and_its_refusal_is_not_a_circuit_matter(runner):
    fail_three(runner)
    runner.env.policy.mode = "revoked"
    result = runner.run()
    assert (result.status, result.reason_code) == (OS.DENIED, ReasonCode.DENIED)
    assert result.evidence_ids == ("GATE-POLICY_REVOKED",)
    assert rows(runner.env.db_path, "SELECT COUNT(*) FROM circuit_events") == [(3,)]


def test_failures_spread_over_more_than_the_window_do_not_open_the_circuit(runner):
    assert runner.run().status is OS.ESCALATED
    runner.env.clock.advance(300)
    assert runner.run().status is OS.ESCALATED
    runner.env.clock.advance(400)
    assert runner.run().status is OS.ESCALATED
    assert runner.env.extras["circuit"].state(FAMILY).state is _symbol("CircuitStatus").CLOSED
    assert runner.run().status is not OS.DENIED  # 4ᵉ essai admis
    assert runner.env.infra.mutations == 4


def test_a_different_action_type_on_the_same_target_is_not_blocked(runner, make_deploy_action):
    fail_three(runner)
    runner.env.infra.set_live(LIVE)
    runner.env.extras["verifier"].verdict = RV.RECOVERED
    result = runner.env.executor.execute(make_deploy_action(idempotency_key="ACT-D001", action_id="ACT-D001"))
    assert result.reason_code is not ReasonCode.CIRCUIT_OPEN
    assert result.status is OS.RECOVERED
    assert runner.env.infra.mutations == 4


@pytest.mark.parametrize("kind", ["stale", "denied", "busy", "expired"])
def test_refusals_are_never_counted(runner, kind):
    env = runner.env
    for _ in range(3):
        if kind == "stale":
            result = runner.run(live=LIVE.model_copy(update={"revision": "rev19"}))
            expected = OS.STALE_TARGET
        elif kind == "denied":
            env.policy.mode = "revoked"
            result = runner.run()
            env.policy.mode = "valid"
            expected = OS.DENIED
        elif kind == "busy":
            token = env.store.acquire_lock(TKEY, "autre-worker", 600, env.clock.now())
            assert token is not None
            result = runner.run()
            env.store.release_lock(TKEY, "autre-worker", token)
            expected = OS.DENIED
        else:
            past = (env.clock.now() - timedelta(seconds=1)).isoformat().replace("+00:00", "Z")
            result = runner.run(approval_expires_at=past)
            expected = OS.EXPIRED
        assert result.status is expected
        assert result.reason_code is not ReasonCode.CIRCUIT_OPEN
    assert rows(env.db_path, "SELECT COUNT(*) FROM circuit_events") == [(0,)]
    # 2 échecs réels après 3 refus : le circuit reste fermé, le 3ᵉ essai est admis
    assert runner.run().status is OS.ESCALATED
    assert runner.run().status is OS.ESCALATED
    third = runner.run()
    assert third.status is OS.ESCALATED and third.reason_code is not ReasonCode.CIRCUIT_OPEN
    assert env.infra.mutations == 3


def test_recovered_counts_as_success_without_closing_or_resetting_a_closed_circuit(runner):
    env = runner.env
    assert runner.run().status is OS.ESCALATED
    assert runner.run().status is OS.ESCALATED
    runner.verdict(RV.RECOVERED)
    assert runner.run().status is OS.RECOVERED
    assert rows(env.db_path, "SELECT outcome FROM circuit_events ORDER BY rowid") == [
        ("FAILURE",), ("FAILURE",), ("SUCCESS",),
    ]
    assert env.extras["circuit"].state(FAMILY).state is _symbol("CircuitStatus").CLOSED
    runner.verdict(RV.FAILED)
    assert runner.run().status is OS.ESCALATED  # 3ᵉ échec de la fenêtre : ouverture
    assert env.extras["circuit"].state(FAMILY).state is _symbol("CircuitStatus").OPEN
    assert runner.run().reason_code is ReasonCode.CIRCUIT_OPEN


def test_human_review_outcome_is_counted_as_a_failure(runner):
    runner.verdict(RV.INCONCLUSIVE)
    for _ in range(3):
        assert runner.run().status is OS.HUMAN_REVIEW
    assert runner.run().reason_code is ReasonCode.CIRCUIT_OPEN


# --- half-open de bout en bout ------------------------------------------------
class WriteHookInfra(MockInfrastructureAdapter):
    """Mock dont ``on_write`` s'exécute au début de l'écriture, **hors** du verrou interne du mock.

    (Un crochet dans ``_enter_mutation`` s'exécuterait verrou tenu : une exécution imbriquée qui relit la cible
    s'y bloquerait, le verrou du mock n'étant pas réentrant.)
    """

    def __init__(self, initial, **kw):
        super().__init__(initial, **kw)
        self.on_write = None

    def restore_revision(self, *args, **kw):
        if self.on_write is not None:
            hook, self.on_write = self.on_write, None
            hook()
        return super().restore_revision(*args, **kw)


def test_half_open_boundary_then_a_single_trial_is_admitted(runner):
    fail_three(runner)
    runner.env.clock.advance(599)
    assert runner.run().reason_code is ReasonCode.CIRCUIT_OPEN
    runner.env.clock.advance(1)
    trial = runner.run()
    assert trial.status is OS.ESCALATED and trial.reason_code is not ReasonCode.CIRCUIT_OPEN
    assert runner.env.infra.mutations == 4


def test_half_open_second_concurrent_attempt_is_refused_before_preflight(make_env, make_action):
    infra = WriteHookInfra(LIVE)
    env = make_env("AUTH_VALID", infra=infra, verdict=RV.FAILED, circuit=True)
    run = Runner(env, make_action)
    fail_three(run)
    env.clock.advance(600)
    nested = []
    taken = spy_locks(env)
    infra.on_write = lambda: nested.append(
        env.executor.execute(make_action(idempotency_key="ACT-NEST", action_id="ACT-NEST"))
    )
    trial = run.run()
    assert trial.status is OS.ESCALATED
    (second,) = nested
    assert (second.status, second.reason_code) == (OS.DENIED, ReasonCode.CIRCUIT_OPEN)
    assert second.evidence_ids == ("GATE-CIRCUIT_OPEN",)
    assert len(taken) == 1  # seul l'essai a pris le verrou
    assert infra.mutations == 4


def test_half_open_successful_trial_closes_the_circuit(runner):
    fail_three(runner)
    runner.env.clock.advance(600)
    runner.verdict(RV.RECOVERED)
    assert runner.run().status is OS.RECOVERED
    assert runner.env.extras["circuit"].state(FAMILY).state is _symbol("CircuitStatus").CLOSED
    assert runner.run().status is OS.RECOVERED  # plus aucune restriction
    assert runner.env.infra.mutations == 5


def test_half_open_failed_trial_reopens_with_a_new_opened_at(runner):
    fail_three(runner)
    circuit = runner.env.extras["circuit"]
    first_open = circuit.state(FAMILY).opened_at
    runner.env.clock.advance(600)
    assert runner.run().status is OS.ESCALATED
    state = circuit.state(FAMILY)
    assert state.state is _symbol("CircuitStatus").OPEN
    assert state.opened_at == runner.env.clock.now() and state.opened_at > first_open
    assert runner.run().reason_code is ReasonCode.CIRCUIT_OPEN
    assert runner.env.infra.mutations == 4


def test_half_open_trial_refused_later_is_released_and_the_next_attempt_is_admitted(runner):
    fail_three(runner)
    circuit = runner.env.extras["circuit"]
    opened = circuit.state(FAMILY).opened_at
    runner.env.clock.advance(600)
    stale_rv = LIVE.model_copy(update={"resource_version": "9999"})
    refused = runner.run(live=stale_rv)  # admis par le coupe-circuit, refusé au préflight
    assert refused.status is OS.STALE_TARGET
    assert runner.env.infra.mutations == 3
    state = circuit.state(FAMILY)
    assert (state.state, state.opened_at) == (_symbol("CircuitStatus").OPEN, opened)
    retry = runner.run()  # aucune attente supplémentaire
    assert retry.status is OS.ESCALATED and retry.reason_code is not ReasonCode.CIRCUIT_OPEN
    assert runner.env.infra.mutations == 4


# --- fail closed ---------------------------------------------------------------
def test_store_failure_during_admit_fails_closed(make_env, make_action, a5_tmp, clock):
    path = a5_tmp / "shared.db"
    breaker_store = SqliteStateStore(path)
    breaker = breaker_cls()(breaker_store, clock)
    env = make_env("AUTH_VALID", verdict=RV.RECOVERED, db_path=path, circuit=breaker)
    breaker_store.close()  # le store du coupe-circuit est en panne
    taken = spy_locks(env)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.DENIED, ReasonCode.CIRCUIT_OPEN)
    assert result.evidence_ids == ("GATE-CIRCUIT_OPEN",)
    assert env.infra.mutations == 0
    assert taken == []
    assert env.policy.calls == 1  # porte consultée, pas de revérification
    assert env.store.lookup("ACT-008") is None


def test_an_exception_raised_by_admit_fails_closed(make_env):
    env = make_env("AUTH_VALID", verdict=RV.RECOVERED, circuit=True)

    def boom(family, op_id):
        raise RuntimeError("panne")

    env.extras["circuit"].admit = boom
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.DENIED, ReasonCode.CIRCUIT_OPEN)
    assert env.infra.mutations == 0


# --- opt-in --------------------------------------------------------------------
@pytest.mark.parametrize("explicit_none", [False, True])
def test_without_a_circuit_nothing_changes(make_env, make_action, explicit_none):
    kw = {"circuit": None} if explicit_none else {}
    env = make_env("AUTH_VALID", verdict=RV.FAILED, **kw)
    run = Runner(env, make_action)
    for _ in range(5):
        result = run.run()
        assert result.status is OS.ESCALATED
        assert result.reason_code is not ReasonCode.CIRCUIT_OPEN
    assert env.infra.mutations == 5
    assert rows(env.db_path, "SELECT COUNT(*) FROM circuit_events") == [(0,)]
    assert rows(env.db_path, "SELECT COUNT(*) FROM circuits") == [(0,)]


def test_a_closed_circuit_does_not_change_a_successful_execution(make_env):
    env = make_env("AUTH_VALID", verdict=RV.RECOVERED, circuit=True)
    result = env.execute()
    assert (result.status, result.verdict) == (OS.RECOVERED, RV.RECOVERED)
    assert env.infra.mutations == 1
    assert env.store.events("OP-000001")[-1] == (OS.VERIFYING, OS.RECOVERED)


# --- issue d'une réconciliation ------------------------------------------------
def test_reconcile_outcome_is_recorded(make_env):
    uncertain = InfraUncertainError("timeout")
    infra = MockInfrastructureAdapter(LIVE, fail_after=uncertain)
    env = make_env("AUTH_VALID", infra=infra, verdict=RV.RECOVERED, circuit=True)
    first = env.execute()
    assert first.status is OS.UNKNOWN
    assert rows(env.db_path, "SELECT outcome FROM circuit_events ORDER BY rowid") == [("FAILURE",)]
    infra._fail_after = None  # panne retirée : l'effet a bien été appliqué
    second = env.executor.reconcile(env.action)
    assert second.status is OS.RECOVERED
    assert infra.mutations == 1
    assert rows(env.db_path, "SELECT outcome FROM circuit_events ORDER BY rowid") == [("FAILURE",), ("SUCCESS",)]
