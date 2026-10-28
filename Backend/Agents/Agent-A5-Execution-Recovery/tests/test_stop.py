"""B05 Emergency Stop, lot 6a : ``Executor.request_stop`` et points sûrs coopératifs — phase RED.

Correspondance ``notes/evals.md`` : EV-033a (stop pendant l'écriture finale : jamais d'annulation d'une mutation
terminée) et EV-033b (droits d'arrêt absents : l'opération continue normalement).

Un stop n'annule jamais une écriture engagée : il est honoré à un point sûr (avant RUNNING, entre deux paliers canary,
entre les deux étapes de la saga) ou la preuve ``STOP-NOT-HONORED`` est ajoutée au résultat. Aucun rollback automatique.

Les preuves portent sur les effets : ``infra.mutations`` / ``mutation_log`` / ``calls``, ``policy.calls``,
``store.events(op)``, lignes SQLite ``stop_requests``, clé d'idempotence. Les stops « pendant » l'exécution sont injectés
par des crochets synchrones (sous-classe du mock, Policy ou source de métriques) : aucun thread, aucun sleep réel.

Décisions de test (ambiguïtés tranchées, à confirmer dans ``notes/decisions.md``) :
- stop avant RUNNING déclenché pendant la **revérification** (2ᵉ appel ``policy.verify``, état READY, clé réservée) :
  la porte (1er appel) précède la réservation de la clé, un stop y serait ``NOT_FOUND`` ;
- reçu de refus ``DENIED`` : seuls ``status`` et ``detail`` sont figés (``operation_id`` non asserté) ;
- ``reason_code`` d'une annulation avant RUNNING : non figé ; après RUNNING : ``None`` (spec) ;
- ``settle_stop`` sur une demande déjà soldée ou avec un état invalide : l'état stocké ne change pas (no-op ou erreur) ;
- ``verify_stop`` incrémente ``policy.calls`` comme ``verify`` (compteur unique).
"""

from __future__ import annotations

import contextlib
import itertools
import sqlite3

import pytest
from conftest import FixedJitter, restore_live

import a5.schemas as schemas
from a5.adapters.mock import MockInfrastructureAdapter
from a5.fixtures import load_fixture
from a5.policy_client import FakePolicyService, PolicyDecision, PolicyUnavailableError
from a5.schemas import MetricsSample, OperationStatus, RecoveryVerdict

OS = OperationStatus
RV = RecoveryVerdict
LIVE = load_fixture("AUTH_VALID").live_state
OP = "OP-000001"
KEY = "ACT-008"
STOP_REF = "STOP-551"
OK = MetricsSample(samples=60, requests=600, error_rate=0.004, p95_ms=320.0)
CANARY_COMP = {
    "compensation_pre_authorized": True,
    "compensation_steps": [{"playbook_id": "canary_abort", "params": {}}],
}


# --------------------------------------------------------------------------
# Doubles et aides
# --------------------------------------------------------------------------
class WriteHookInfra(MockInfrastructureAdapter):
    """Mock dont ``hooks[(méthode, n)]`` s'exécute au début de la n-ième écriture de la méthode (avant tout effet)."""

    def __init__(self, initial, **kw):
        super().__init__(initial, **kw)
        self.hooks = {}
        self._seen = {}

    def _enter_mutation(self, method):
        n = self._seen[method] = self._seen.get(method, 0) + 1
        hook = self.hooks.get((method, n))
        if hook is not None:
            hook()
        return super()._enter_mutation(method)


class HookPolicy(FakePolicyService):
    """Faux Policy dont ``on_verify[n]`` s'exécute après le n-ième appel à ``verify`` (n = 1 : porte, 2 : revérification)."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.verifies = 0
        self.on_verify = {}

    def verify(self, action):
        self.verifies += 1
        decision = super().verify(action)
        hook = self.on_verify.get(self.verifies)
        if hook is not None:
            hook()
        return decision


def stop(env, **kw):
    """Demande d'arrêt de l'opération de l'env (droit ``STOP-551`` par défaut)."""
    fields = {
        "action_id": env.action.action_id,
        "idempotency_key": env.action.idempotency_key,
        "stop_ref": STOP_REF,
        "requested_by": "ops-1",
    }
    fields.update(kw)
    return env.executor.request_stop(schemas.StopRequest(**fields))


def arm(infra, method, env, receipts, *, n=1, times=1, **kw):
    """Au n-ième appel de ``method`` de l'infra, émet ``times`` demandes d'arrêt et collecte les reçus."""

    def hook():
        for _ in range(times):
            receipts.append(stop(env, **kw))

    infra.hooks[(method, n)] = hook


def rows(env, sql):
    conn = sqlite3.connect(env.db_path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def stop_rows(env):
    return rows(env, "SELECT operation_id, stop_ref, requested_by, state FROM stop_requests")


def writes(env):
    """Appels d'infrastructure autres que la lecture."""
    return [c for c in env.infra.calls if c != "read_target"]


def on_window(env, fn):
    """Appelle ``fn(n)`` avant chaque lecture de fenêtre du canary (simule un événement externe)."""
    prom = env.extras["canary_prometheus"]
    real = prom.window
    counter = itertools.count(1)

    def wrapped(target, duration_s):
        fn(next(counter))
        return real(target, duration_s)

    prom.window = wrapped


# --------------------------------------------------------------------------
# Contrats et port Policy
# --------------------------------------------------------------------------
def test_stop_status_members():
    assert {s.name for s in schemas.StopStatus} == {
        "STOP_REQUESTED", "STOP_PENDING", "ALREADY_FINISHED", "NOT_FOUND", "DENIED",
    }


def test_stop_request_requires_all_fields():
    ok = {"action_id": "ACT-008", "idempotency_key": KEY, "stop_ref": STOP_REF, "requested_by": "ops-1"}
    assert schemas.StopRequest(**ok).stop_ref == STOP_REF
    for missing in ok:
        partial = {k: v for k, v in ok.items() if k != missing}
        with pytest.raises(ValueError):
            schemas.StopRequest(**partial)


@pytest.mark.parametrize("field", ["action_id", "idempotency_key", "stop_ref", "requested_by"])
def test_stop_request_rejects_malformed_identifiers(field):
    ok = {"action_id": "ACT-008", "idempotency_key": KEY, "stop_ref": STOP_REF, "requested_by": "ops-1"}
    with pytest.raises(ValueError):
        schemas.StopRequest(**{**ok, field: "bad id; DROP TABLE"})


def test_cancel_receipt_defaults():
    receipt = schemas.CancelReceipt(status=schemas.StopStatus.NOT_FOUND, operation_id=None, action_id="ACT-008")
    assert (receipt.detail, receipt.evidence_ids) == (None, ())


def _req(ref=STOP_REF):
    return schemas.StopRequest(action_id="ACT-008", idempotency_key=KEY, stop_ref=ref, requested_by="ops-1")


def test_fake_policy_verify_stop_valid_and_counts_calls():
    policy = FakePolicyService()
    assert policy.verify_stop(_req()) is PolicyDecision.VALID
    assert policy.calls == 1


def test_fake_policy_verify_stop_unknown_ref():
    assert FakePolicyService().verify_stop(_req("STOP-999")) is PolicyDecision.UNKNOWN_REF


def test_fake_policy_verify_stop_revoked():
    assert FakePolicyService(mode="revoked").verify_stop(_req()) is PolicyDecision.REVOKED


def test_fake_policy_verify_stop_unreachable_raises_and_counts():
    policy = FakePolicyService(mode="unreachable")
    with pytest.raises(PolicyUnavailableError):
        policy.verify_stop(_req())
    assert policy.calls == 1


def test_fake_policy_known_stop_refs_is_configurable():
    policy = FakePolicyService(known_stop_refs=frozenset({"STOP-777"}))
    assert policy.verify_stop(_req("STOP-777")) is PolicyDecision.VALID
    assert policy.verify_stop(_req(STOP_REF)) is PolicyDecision.UNKNOWN_REF


def test_stop_right_is_distinct_from_the_approval_right(make_action):
    """Un ``approval_ref`` valide n'autorise pas un arrêt (et réciproquement un STOP-… n'approuve rien)."""
    policy = FakePolicyService(known_stop_refs=frozenset())
    assert policy.verify(make_action()) is PolicyDecision.VALID
    assert policy.verify_stop(_req("AUTH-551")) is PolicyDecision.UNKNOWN_REF
    assert FakePolicyService().verify_stop(_req(STOP_REF)) is PolicyDecision.VALID
    assert FakePolicyService(known_refs=frozenset()).verify(make_action()) is PolicyDecision.UNKNOWN_REF


# --------------------------------------------------------------------------
# Store : table stop_requests
# --------------------------------------------------------------------------
@pytest.fixture
def op_id(store, make_action, clock):
    """Une opération existante (``stop_requests.operation_id`` référence ``operations``)."""
    action = make_action()
    return store.create_operation(action, schemas.payload_hash(action), clock.now())


def test_store_stop_state_is_none_without_request(store, op_id):
    assert store.stop_state(op_id) is None


def test_store_request_stop_first_request_wins_and_is_idempotent(store, op_id, clock, a5_tmp):
    assert store.request_stop(op_id, STOP_REF, "ops-1", clock.now()) is True
    assert store.request_stop(op_id, "STOP-552", "ops-2", clock.now()) is False
    assert store.stop_state(op_id) == "REQUESTED"
    conn = sqlite3.connect(a5_tmp / "store.db")
    try:
        got = conn.execute("SELECT operation_id, stop_ref, requested_by, state FROM stop_requests").fetchall()
    finally:
        conn.close()
    assert got == [(op_id, STOP_REF, "ops-1", "REQUESTED")]


@pytest.mark.parametrize("final", ["HONORED", "NOT_HONORED"])
def test_store_settle_stop_moves_requested_to_final_state(store, op_id, clock, final):
    store.request_stop(op_id, STOP_REF, "ops-1", clock.now())
    store.settle_stop(op_id, final, clock.now())
    assert store.stop_state(op_id) == final


def test_store_settle_stop_does_not_leave_a_final_state(store, op_id, clock):
    store.request_stop(op_id, STOP_REF, "ops-1", clock.now())
    store.settle_stop(op_id, "HONORED", clock.now())
    with contextlib.suppress(Exception):
        store.settle_stop(op_id, "NOT_HONORED", clock.now())
    assert store.stop_state(op_id) == "HONORED"


def test_store_settle_stop_rejects_an_unknown_state(store, op_id, clock):
    store.request_stop(op_id, STOP_REF, "ops-1", clock.now())
    with contextlib.suppress(Exception):
        store.settle_stop(op_id, "BOGUS", clock.now())
    assert store.stop_state(op_id) == "REQUESTED"


# --------------------------------------------------------------------------
# EV-033a : stop pendant l'écriture finale -> jamais « annulé »
# --------------------------------------------------------------------------
@pytest.fixture
def late(make_env):
    """Rollback dont l'écriture déclenche un stop ; ``env.extras['receipts']`` collecte les reçus."""
    infra = WriteHookInfra(LIVE)
    env = make_env("AUTH_VALID", infra=infra, verdict=RV.RECOVERED)
    env.extras["receipts"] = []
    arm(infra, "restore_revision", env, env.extras["receipts"])
    return env


def test_ev033a_stop_during_final_write_is_pending(late):
    late.execute()
    (receipt,) = late.extras["receipts"]
    assert receipt.status is schemas.StopStatus.STOP_PENDING
    assert receipt.operation_id == OP
    assert receipt.action_id == "ACT-008"


def test_ev033a_the_started_write_is_never_interrupted_nor_undone(late):
    result = late.execute()
    assert late.infra.mutations == 1
    assert [r.method for r in late.infra.mutation_log] == ["restore_revision"]
    assert late.infra.state.revision == "rev17"
    assert (result.status, result.verdict) == (OS.RECOVERED, RV.RECOVERED)


def test_ev033a_result_keeps_its_real_status_with_stop_not_honored(late):
    result = late.execute()
    assert result.status is OS.RECOVERED
    assert "STOP-NOT-HONORED" in result.evidence_ids
    assert "STOP-HONORED" not in result.evidence_ids
    assert any(e.startswith("MUT-") for e in result.evidence_ids)


def test_ev033a_operation_is_never_cancelled(late):
    late.execute()
    assert all(dst is not OS.CANCELLED for _, dst in late.store.events(OP))
    assert late.store.events(OP)[-1] == (OS.VERIFYING, OS.RECOVERED)


def test_ev033a_request_is_persisted_then_settled_not_honored(late):
    late.execute()
    assert stop_rows(late) == [(OP, STOP_REF, "ops-1", "NOT_HONORED")]
    assert late.store.stop_state(OP) == "NOT_HONORED"


def test_ev033a_key_is_completed_with_the_stop_not_honored_result(late):
    result = late.execute()
    record = late.store.lookup(KEY)
    assert record.state.value == "COMPLETED"
    assert record.result == result
    assert "STOP-NOT-HONORED" in record.result.evidence_ids


def test_ev033a_replaying_the_action_returns_the_stored_result_without_new_effect(late):
    first = late.execute()
    again = late.execute()
    assert again == first
    assert late.infra.mutations == 1


def test_stop_not_honored_keeps_a_failed_outcome_as_is(make_env):
    infra = WriteHookInfra(LIVE)
    env = make_env("AUTH_VALID", infra=infra, verdict=RV.FAILED)
    receipts = []
    arm(infra, "restore_revision", env, receipts)
    result = env.execute()
    assert (result.status, result.verdict) == (OS.ESCALATED, RV.FAILED)
    assert "STOP-NOT-HONORED" in result.evidence_ids
    assert env.store.stop_state(OP) == "NOT_HONORED"
    assert receipts[0].status is schemas.StopStatus.STOP_PENDING


def test_stop_during_a_single_write_deploy_has_no_safe_point_after_running(make_deploy_env):
    infra = WriteHookInfra(LIVE)
    env = make_deploy_env(infra=infra, verdict=RV.RECOVERED)
    receipts = []
    arm(infra, "deploy_image", env, receipts)
    result = env.execute()
    assert receipts[0].status is schemas.StopStatus.STOP_PENDING
    assert (result.status, env.infra.mutations) == (OS.RECOVERED, 1)
    assert "STOP-NOT-HONORED" in result.evidence_ids


def test_stop_request_does_not_touch_the_infrastructure(late):
    seen = {}
    infra = late.infra

    def hook():
        before = infra.calls, infra.mutations
        seen["receipt"] = stop(late)
        seen["unchanged"] = (infra.calls, infra.mutations) == before

    infra.hooks[("restore_revision", 1)] = hook
    late.execute()
    assert seen["receipt"].status is schemas.StopStatus.STOP_PENDING
    assert seen["unchanged"] is True


def test_double_stop_is_idempotent_one_row_and_one_evidence(make_env):
    infra = WriteHookInfra(LIVE)
    env = make_env("AUTH_VALID", infra=infra, verdict=RV.RECOVERED)
    receipts = []
    infra.hooks[("restore_revision", 1)] = lambda: (
        receipts.append(stop(env)),
        receipts.append(stop(env, requested_by="ops-2")),
    )
    result = env.execute()
    assert [r.status for r in receipts] == [schemas.StopStatus.STOP_PENDING] * 2
    assert stop_rows(env) == [(OP, STOP_REF, "ops-1", "NOT_HONORED")]  # la 1re demande gagne
    assert result.evidence_ids.count("STOP-NOT-HONORED") == 1


# --------------------------------------------------------------------------
# EV-033b : droits d'arrêt absents -> DENIED, l'opération continue
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("mode", "ref", "detail"),
    [
        ("valid", "STOP-999", "POLICY_UNKNOWN_REF"),
        ("revoked", STOP_REF, "POLICY_REVOKED"),
        ("unreachable", STOP_REF, "POLICY_UNREACHABLE"),
    ],
)
def test_ev033b_missing_stop_right_is_denied_and_the_operation_continues(make_env, mode, ref, detail):
    infra = WriteHookInfra(LIVE)
    policy = FakePolicyService()
    env = make_env("AUTH_VALID", infra=infra, policy=policy, verdict=RV.RECOVERED)
    receipts = []

    def hook():
        policy.mode = mode
        try:
            receipts.append(stop(env, stop_ref=ref))
        finally:
            policy.mode = "valid"

    infra.hooks[("restore_revision", 1)] = hook
    result = env.execute()
    (receipt,) = receipts
    assert (receipt.status, receipt.detail) == (schemas.StopStatus.DENIED, detail)
    assert (result.status, result.verdict) == (OS.RECOVERED, RV.RECOVERED)
    assert not any(e.startswith("STOP-") for e in result.evidence_ids)
    assert env.infra.mutations == 1
    assert stop_rows(env) == []
    assert env.store.stop_state(OP) is None


def test_ev033b_denied_stop_does_not_cancel_a_pre_running_operation(make_env):
    policy = HookPolicy(known_stop_refs=frozenset())
    env = make_env("AUTH_VALID", policy=policy, verdict=RV.RECOVERED)
    receipts = []
    policy.on_verify[2] = lambda: receipts.append(stop(env))
    result = env.execute()
    assert receipts[0].status is schemas.StopStatus.DENIED
    assert (result.status, env.infra.mutations) == (OS.RECOVERED, 1)
    assert stop_rows(env) == []


def test_stop_is_denied_when_stop_refs_are_empty_even_if_the_approval_is_valid(make_env):
    policy = FakePolicyService(known_stop_refs=frozenset())
    env = make_env("AUTH_VALID", policy=policy, verdict=RV.RECOVERED)
    first = env.execute()
    receipt = stop(env)
    assert first.status is OS.RECOVERED  # l'approbation est bien valide
    assert (receipt.status, receipt.detail) == (schemas.StopStatus.DENIED, "POLICY_UNKNOWN_REF")


def test_denied_stop_is_decided_before_any_lookup_so_an_unknown_key_is_denied_not_not_found(make_env):
    env = make_env("AUTH_VALID", policy=FakePolicyService(mode="unreachable"))
    receipt = stop(env, idempotency_key="ACT-INCONNUE")
    assert (receipt.status, receipt.detail) == (schemas.StopStatus.DENIED, "POLICY_UNREACHABLE")
    assert env.policy.calls == 1
    assert stop_rows(env) == []


# --------------------------------------------------------------------------
# NOT_FOUND / ALREADY_FINISHED
# --------------------------------------------------------------------------
def test_stop_on_unknown_key_is_not_found_and_writes_nothing(make_env):
    env = make_env("AUTH_VALID")
    receipt = stop(env, idempotency_key="ACT-INCONNUE")
    assert receipt.status is schemas.StopStatus.NOT_FOUND
    assert env.policy.calls == 1  # le droit d'arrêt est vérifié d'abord
    assert stop_rows(env) == []
    assert env.infra.calls == ()


def test_stop_on_a_refused_operation_is_not_found(make_env):
    """Un refus n'est jamais stocké sous la clé : rien à arrêter."""
    stale = LIVE.model_copy(update={"revision": "rev19"})
    env = make_env("AUTH_VALID", live=stale)
    assert env.execute().status is OS.STALE_TARGET
    assert stop(env).status is schemas.StopStatus.NOT_FOUND
    assert stop_rows(env) == []


def test_stop_on_a_finished_operation_is_already_finished_with_stored_evidence(make_env):
    env = make_env("AUTH_VALID", verdict=RV.RECOVERED)
    result = env.execute()
    calls, mutations = env.infra.calls, env.infra.mutations
    receipt = stop(env)
    assert receipt.status is schemas.StopStatus.ALREADY_FINISHED
    assert receipt.operation_id == OP
    assert receipt.evidence_ids == result.evidence_ids
    assert any(e.startswith("MUT-") for e in receipt.evidence_ids)
    assert (env.infra.calls, env.infra.mutations) == (calls, mutations)


def test_stop_on_a_finished_operation_writes_nothing_and_never_says_cancelled(make_env):
    env = make_env("AUTH_VALID", verdict=RV.RECOVERED)
    result = env.execute()
    events = env.store.events(OP)
    stop(env)
    assert stop_rows(env) == []
    assert env.store.stop_state(OP) is None
    assert env.store.events(OP) == events
    assert env.store.lookup(KEY).result == result
    assert result.status is OS.RECOVERED


def test_stop_on_an_escalated_operation_is_already_finished(make_env):
    env = make_env("AUTH_VALID", verdict=RV.FAILED)
    result = env.execute()
    receipt = stop(env)
    assert result.status is OS.ESCALATED
    assert receipt.status is schemas.StopStatus.ALREADY_FINISHED
    assert receipt.evidence_ids == result.evidence_ids


# --------------------------------------------------------------------------
# Point sûr « avant RUNNING »
# --------------------------------------------------------------------------
@pytest.fixture
def early(make_env):
    """Stop demandé pendant la revérification (READY, clé réservée) : annulation sans aucune mutation."""
    policy = HookPolicy()
    env = make_env("AUTH_VALID", policy=policy, verdict=RV.RECOVERED)
    env.extras["receipts"] = []
    policy.on_verify[2] = lambda: env.extras["receipts"].append(stop(env))
    return env


def test_stop_before_running_receipt_is_stop_requested(early):
    early.execute()
    (receipt,) = early.extras["receipts"]
    assert receipt.status is schemas.StopStatus.STOP_REQUESTED
    assert receipt.operation_id == OP


def test_stop_before_running_cancels_with_zero_mutation(early):
    result = early.execute()
    assert result.status is OS.CANCELLED
    assert "STOP-HONORED" in result.evidence_ids
    assert early.infra.mutations == 0
    assert writes(early) == []


def test_stop_before_running_goes_ready_to_cancelled(early):
    early.execute()
    assert early.store.events(OP) == [
        (OS.RECEIVED, OS.VALIDATING),
        (OS.VALIDATING, OS.READY),
        (OS.READY, OS.CANCELLED),
    ]
    assert early.store.get_status(OP) is OS.CANCELLED


def test_stop_before_running_abandons_the_key(early):
    early.execute()
    assert early.store.lookup(KEY) is None
    assert early.store.stop_state(OP) == "HONORED"
    assert stop_rows(early) == [(OP, STOP_REF, "ops-1", "HONORED")]


def test_stop_before_running_releases_the_target_lock(early):
    assert early.execute().status is OS.CANCELLED
    token = early.store.acquire_lock("staging/mlops/prediction-api", "autre-worker", 60, early.clock.now())
    assert token is not None


def test_stop_before_running_does_not_prevent_a_later_fresh_execution(early):
    first = early.execute()
    second = early.execute()  # clé abandonnée : nouvelle opération ; l'ancien stop ne la vise pas
    assert first.status is OS.CANCELLED
    assert (second.status, second.verdict) == (OS.RECOVERED, RV.RECOVERED)
    assert early.infra.mutations == 1
    assert early.store.stop_state("OP-000002") is None


def test_stop_during_the_infra_read_of_the_recheck_is_also_honored_before_running(make_env):
    class ReadHookInfra(MockInfrastructureAdapter):
        def __init__(self, initial, **kw):
            super().__init__(initial, **kw)
            self.reads = 0
            self.on_read = {}

        def read_target(self, target):
            self.reads += 1
            hook = self.on_read.get(self.reads)
            if hook is not None:
                hook()
            return super().read_target(target)

    infra = ReadHookInfra(LIVE)
    env = make_env("AUTH_VALID", infra=infra, verdict=RV.RECOVERED)
    receipts = []
    infra.on_read[2] = lambda: receipts.append(stop(env))  # 1re lecture : exécution ; 2e : revérification
    result = env.execute()
    assert receipts[0].status is schemas.StopStatus.STOP_REQUESTED
    assert result.status is OS.CANCELLED
    assert env.infra.mutations == 0


# --------------------------------------------------------------------------
# Point sûr canary : en tête de chaque palier d'index > 1
# --------------------------------------------------------------------------
def canary_stop_env(make_canary_env, *, stop_at_window=1, **kw):
    env = make_canary_env(canary_metrics=[OK] * 3, verdict=RV.RECOVERED, **kw)
    env.extras["receipts"] = []
    on_window(
        env, lambda n: env.extras["receipts"].append(stop(env)) if n == stop_at_window else None
    )
    return env


def test_canary_stop_during_step1_monitoring_cancels_after_one_step(make_canary_env):
    env = canary_stop_env(make_canary_env)
    result = env.execute()
    (receipt,) = env.extras["receipts"]
    assert receipt.status is schemas.StopStatus.STOP_PENDING
    assert result.status is OS.CANCELLED
    assert "STOP-HONORED" in result.evidence_ids
    assert (result.verdict, result.reason_code) == (RV.INCONCLUSIVE, None)


def test_canary_stop_applies_no_further_step_and_leaves_traffic_at_step1(make_canary_env):
    env = canary_stop_env(make_canary_env)
    result = env.execute()
    assert result.status is OS.CANCELLED
    assert [r.percent for r in env.infra.mutation_log] == [5]
    assert env.infra.calls.count("set_traffic") == 1
    assert env.infra.state.canary_percent == 5
    assert env.infra.state.revision == "rev18"  # jamais promu


def test_canary_stop_keeps_the_playbook_evidence_of_the_applied_step(make_canary_env):
    env = canary_stop_env(make_canary_env)
    result = env.execute()
    assert result.status is OS.CANCELLED
    assert "CANARY-5" in result.evidence_ids
    assert any(e.startswith("MUT-") for e in result.evidence_ids)
    assert not any("ABORT" in e.upper() for e in result.evidence_ids)


def test_canary_stop_never_triggers_a_rollback_even_if_compensation_is_pre_authorized(make_canary_env):
    env = canary_stop_env(make_canary_env, **CANARY_COMP)
    result = env.execute()
    assert result.status is OS.CANCELLED
    assert [r.percent for r in env.infra.mutation_log] == [5]  # pas de set_traffic(0) : pas de canary_abort
    states = {s for ev in env.store.events(OP) for s in ev}
    assert OS.COMPENSATING not in states and OS.FAILED not in states
    assert not any(e.startswith("COMP-") for e in result.evidence_ids)


def test_canary_stop_goes_running_to_cancelled_without_verification(make_canary_env):
    env = canary_stop_env(make_canary_env)
    env.execute()
    assert env.store.events(OP)[-1] == (OS.RUNNING, OS.CANCELLED)
    assert env.extras["verifier"].seen == [] and env.extras["verifier"].state_seen == []


def test_canary_stop_settles_the_request_honored_and_completes_the_key(make_canary_env):
    env = canary_stop_env(make_canary_env)
    result = env.execute()
    assert stop_rows(env) == [(OP, STOP_REF, "ops-1", "HONORED")]
    record = env.store.lookup("ACT-009")
    assert record.state.value == "COMPLETED"
    assert record.result == result


def test_canary_stop_during_step2_monitoring_keeps_two_steps(make_canary_env):
    env = canary_stop_env(make_canary_env, stop_at_window=2)
    result = env.execute()
    assert result.status is OS.CANCELLED
    assert [r.percent for r in env.infra.mutation_log] == [5, 20]
    assert env.infra.state.canary_percent == 20


def test_canary_without_stop_is_unaffected(make_canary_env):
    env = make_canary_env(canary_metrics=[OK] * 3, verdict=RV.RECOVERED)
    result = env.execute()
    assert result.status is OS.RECOVERED
    assert [r.percent for r in env.infra.mutation_log] == [5, 20, 100]
    assert not any(e.startswith("STOP-") for e in result.evidence_ids)


def test_canary_stop_during_the_last_step_has_no_safe_point_left(make_canary_env):
    env = canary_stop_env(make_canary_env, stop_at_window=3)
    result = env.execute()
    assert [r.percent for r in env.infra.mutation_log] == [5, 20, 100]
    assert result.status is OS.RECOVERED
    assert "STOP-NOT-HONORED" in result.evidence_ids
    assert stop_rows(env) == [(OP, STOP_REF, "ops-1", "NOT_HONORED")]


# --------------------------------------------------------------------------
# Point sûr saga RESTORE_CONFIG : entre l'étape 1 DONE et l'étape 2
# --------------------------------------------------------------------------
@pytest.fixture
def saga(make_restore_env):
    infra = WriteHookInfra(restore_live())
    env = make_restore_env(comp=True, infra=infra, max_duration_s=300, rng=FixedJitter(0.0))
    env.extras["receipts"] = []
    arm(infra, "apply_config", env, env.extras["receipts"])
    return env


def test_saga_stop_during_step1_cancels_before_step2(saga):
    result = saga.execute()
    (receipt,) = saga.extras["receipts"]
    assert receipt.status is schemas.StopStatus.STOP_PENDING
    assert result.status is OS.CANCELLED
    assert "STOP-HONORED" in result.evidence_ids
    assert (result.verdict, result.reason_code) == (RV.INCONCLUSIVE, None)


def test_saga_stop_mutations_are_apply_config_only(saga):
    saga.execute()
    assert [r.method for r in saga.infra.mutation_log] == ["apply_config"]
    assert saga.infra.mutations == 1
    assert "restart_rollout" not in saga.infra.calls


def test_saga_stop_journal_has_step1_done_and_no_step2_row(saga):
    saga.execute()
    steps = saga.store.steps(OP)
    assert [(s.step_no, s.status) for s in steps] == [(1, schemas.SagaStepStatus.DONE)]


def test_saga_stop_never_compensates_even_if_pre_authorized(saga):
    result = saga.execute()
    from conftest import CONFIG_TARGET

    assert saga.infra.state.config_digest == CONFIG_TARGET  # étape 1 conservée : aucun config_revert
    assert saga.infra.calls.count("apply_config") == 1
    states = {s for ev in saga.store.events(OP) for s in ev}
    assert OS.COMPENSATING not in states and OS.FAILED not in states
    assert not any(e.startswith("COMP-") for e in result.evidence_ids)
    assert saga.store.events(OP)[-1] == (OS.RUNNING, OS.CANCELLED)


def test_saga_stop_settles_honored_and_completes_the_key(saga):
    result = saga.execute()
    assert stop_rows(saga) == [(OP, STOP_REF, "ops-1", "HONORED")]
    record = saga.store.lookup(saga.action.idempotency_key)
    assert record.state.value == "COMPLETED"
    assert record.result == result


def test_saga_stop_during_step2_has_no_safe_point_left(make_restore_env):
    infra = WriteHookInfra(restore_live())
    env = make_restore_env(comp=True, infra=infra, max_duration_s=300, rng=FixedJitter(0.0))
    receipts = []
    arm(infra, "restart_rollout", env, receipts)
    result = env.execute()
    assert [r.method for r in env.infra.mutation_log] == ["apply_config", "restart_rollout"]
    assert result.status is OS.RECOVERED
    assert "STOP-NOT-HONORED" in result.evidence_ids
    assert receipts[0].status is schemas.StopStatus.STOP_PENDING


def test_saga_without_stop_is_unaffected(make_restore_env):
    env = make_restore_env(comp=True, max_duration_s=300, rng=FixedJitter(0.0))
    result = env.execute()
    assert result.status is OS.RECOVERED
    assert not any(e.startswith("STOP-") for e in result.evidence_ids)
    assert stop_rows(env) == []
    assert [s.step_no for s in env.store.steps(OP)] == [1, 2]
