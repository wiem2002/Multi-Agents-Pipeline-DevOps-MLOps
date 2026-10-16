"""B01 relance d'un job CI (mock), lot 6c : contrats, ``MockCiAdapter``, porte, playbook ``rerun_ci_job`` — phase RED.

Aucun réseau, aucun token : ``MockCiAdapter`` compte les relances (``reruns``) et journalise ses appels (``calls``).
Le verdict vient du run CI, jamais du vérificateur S05 de l'infrastructure.

Décisions de test (ambiguïtés tranchées, à confirmer dans ``notes/decisions.md``) :
- ``MockCiAdapter.reruns`` est un entier ; ``calls`` contient les noms de méthodes (``"read_run"``, ``"rerun"``),
  y compris pour un ``rerun`` refusé en 403 (la tentative est journalisée, ``reruns`` reste 0) ;
- le suivi se teste avec ``polls_to_complete`` >= 2 (au moins une pause de ``CI_POLL_S`` = 30 s) ;
- budget de suivi : ``max_duration_s=300`` -> échéance à 180 s (budget moins 120 s réservées à S05) ;
- sans ``ci`` : le playbook lève ``ValueError`` avant tout appel ; au niveau exécuteur, tout sauf ``RECOVERED``
  est accepté (levée, ou résultat ``UNKNOWN`` / ``ESCALATED`` / ``DENIED``), avec zéro appel à l'infrastructure mutante.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta

import pytest
from conftest import CI_DROP, CI_REF, CI_REPO, CI_RUN_ID, CI_SHA, CI_WORKFLOW, FixedJitter, ci_overrides

import a5.playbooks as playbooks
from a5.adapters.base import AccessDeniedError
from a5.adapters.ci import CiAdapter, MockCiAdapter
from a5.fixtures import FIXTURE_NOW, load_fixture
from a5.schemas import (
    ActionType,
    CiRun,
    CiRunStatus,
    OperationStatus,
    ReasonCode,
    RecoveryVerdict,
    RerunCiJobAction,
    parse_approved_action,
    payload_hash,
)

OS = OperationStatus
RC = ReasonCode
RV = RecoveryVerdict
CS = CiRunStatus
BUDGET = {"max_duration_s": 300}
LIVE = load_fixture("AUTH_VALID").live_state


def ci_run(*, status=CS.COMPLETED, conclusion="failure", attempt=1, sha=CI_SHA, workflow=CI_WORKFLOW, ref=CI_REF):
    conclusion = None if status is not CS.COMPLETED else conclusion
    return CiRun(
        run_id=CI_RUN_ID, workflow=workflow, ref=ref, sha=sha, status=status, conclusion=conclusion, attempt=attempt
    )


def mock_ci(run=None, **kw):
    runs = {} if run is False else {(CI_REPO, CI_RUN_ID): run or ci_run()}
    return MockCiAdapter(runs, **kw)


@pytest.fixture
def make_ci_env(make_env):
    """``make_ci_env(**kw)`` -> ``Env`` sur ``AUTH_VALID`` avec une action RERUN_CI_JOB ; ``ci=`` par défaut : mock sain."""

    def _make(**kw):
        kw.setdefault("ci", mock_ci(polls_to_complete=2))
        kw = {**BUDGET, "rng": FixedJitter(0.0), **kw}
        return make_env("AUTH_VALID", drop=CI_DROP, **{**ci_overrides(), **kw})

    return _make


def reruns(env):
    return list(env.extras["ci"].calls).count("rerun")


def rows(env, sql):
    conn = sqlite3.connect(env.db_path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


# --------------------------------------------------------------------------
# Contrats
# --------------------------------------------------------------------------
def test_rerun_action_is_parsed_from_a_payload(make_ci_action):
    action = make_ci_action()
    assert isinstance(action, RerunCiJobAction)
    assert action.action_type == ActionType.RERUN_CI_JOB == "RERUN_CI_JOB"
    assert (action.repo, action.workflow, action.ref, action.run_id) == (CI_REPO, CI_WORKFLOW, CI_REF, CI_RUN_ID)
    assert action.approved_sha == CI_SHA
    assert action.is_prod_deploy is False


def test_rerun_action_round_trips_through_the_parser(make_ci_action):
    action = make_ci_action(is_prod_deploy=True)
    assert parse_approved_action(action.model_dump(mode="json")) == action


@pytest.mark.parametrize("repo", ["", "noslash", "a/b/c", "a b/c", "a/b c", "/x", "x/", "a/" + "b" * 101, "é/x", "a;rm/x"])
def test_rerun_action_rejects_a_malformed_repo(make_ci_action, repo):
    with pytest.raises(ValueError):
        make_ci_action(repo=repo)


@pytest.mark.parametrize("sha", ["", "a" * 39, "a" * 41, "A" * 40, "g" * 40, "sha256:" + "a" * 40, 40])
def test_rerun_action_rejects_a_malformed_sha(make_ci_action, sha):
    with pytest.raises(ValueError):
        make_ci_action(approved_sha=sha)


@pytest.mark.parametrize("run_id", [0, -1, "42", 4.0, True, None])
def test_rerun_action_rejects_a_bad_run_id(make_ci_action, run_id):
    with pytest.raises(ValueError):
        make_ci_action(run_id=run_id)


@pytest.mark.parametrize("flag", ["yes", 1, "true", None])
def test_rerun_action_rejects_a_non_boolean_prod_flag(make_ci_action, flag):
    with pytest.raises(ValueError):
        make_ci_action(is_prod_deploy=flag)


@pytest.mark.parametrize("missing", ["repo", "workflow", "ref", "run_id", "approved_sha"])
def test_rerun_action_requires_its_fields(make_ci_action, missing):
    raw = make_ci_action().model_dump(mode="json")
    del raw[missing]  # retiré du payload complet (les champs CI viennent des overrides, pas de la fixture)
    with pytest.raises(ValueError):
        parse_approved_action(raw)


def test_rerun_action_refuses_unknown_fields_such_as_a_command(make_ci_action):
    with pytest.raises(ValueError):
        make_ci_action(command="gh run rerun 1; rm -rf /")


def test_rerun_action_refuses_rollback_fields(make_action):
    with pytest.raises(ValueError):
        make_action("AUTH_VALID", **ci_overrides())  # rollback_revision / rollback_digest non retirés


def test_the_payload_hash_covers_sha_and_run_id(make_ci_action):
    base = payload_hash(make_ci_action())
    assert payload_hash(make_ci_action(approved_sha="b" * 40)) != base
    assert payload_hash(make_ci_action(run_id=CI_RUN_ID + 1)) != base


def test_ci_run_status_members():
    assert {s.value for s in CiRunStatus} == {"QUEUED", "IN_PROGRESS", "COMPLETED"}


def test_ci_run_contract_bounds():
    assert ci_run().attempt == 1
    with pytest.raises(ValueError):
        ci_run(attempt=0)
    with pytest.raises(ValueError):
        ci_run(sha="x" * 40)
    with pytest.raises(ValueError):
        CiRun(run_id=1, workflow="w", ref="r", sha=CI_SHA, status=CS.COMPLETED, conclusion="exploded", attempt=1)


def test_ci_run_is_immutable():
    with pytest.raises(ValueError):
        ci_run().attempt = 9  # type: ignore[misc]


def test_playbook_is_allowlisted_for_the_ci_action_only():
    assert tuple(playbooks.REGISTRY["rerun_ci_job"].allowed_params) == ()
    assert playbooks.REGISTRY["rerun_ci_job"].action_type == ActionType.RERUN_CI_JOB
    assert playbooks.is_allowed("rerun_ci_job", ActionType.RERUN_CI_JOB) is True
    assert playbooks.is_allowed("rerun_ci_job", ActionType.ROLLBACK_DEPLOYMENT) is False
    assert playbooks.is_allowed("rollback_deployment", ActionType.RERUN_CI_JOB) is False
    assert playbooks.is_allowed("rerun_ci_job", ActionType.RERUN_CI_JOB, {"force": True}) is False


# --------------------------------------------------------------------------
# Mock CI
# --------------------------------------------------------------------------
def test_mock_ci_satisfies_the_port():
    assert isinstance(mock_ci(), CiAdapter)


def test_mock_ci_read_run_unknown_returns_none():
    assert mock_ci(False).read_run(CI_REPO, CI_RUN_ID) is None
    assert mock_ci().read_run("autre/depot", CI_RUN_ID) is None


def test_mock_ci_read_run_without_rerun_is_stable_and_free():
    ci = mock_ci()
    assert ci.read_run(CI_REPO, CI_RUN_ID) == ci_run()
    assert ci.read_run(CI_REPO, CI_RUN_ID) == ci_run()
    assert ci.reruns == 0


def test_mock_ci_rerun_queues_a_new_attempt():
    ci = mock_ci()
    run = ci.rerun(CI_REPO, CI_RUN_ID, fencing_token=7)
    assert (run.status, run.attempt, run.conclusion) == (CS.QUEUED, 2, None)
    assert ci.reruns == 1
    assert "rerun" in ci.calls


def test_mock_ci_rerun_without_permission_raises_403_and_counts_nothing():
    ci = mock_ci(permission=False)
    with pytest.raises(AccessDeniedError) as caught:
        ci.rerun(CI_REPO, CI_RUN_ID, fencing_token=1)
    assert caught.value.status_code == 403
    assert ci.reruns == 0


def poll_until_completed(ci, limit=10):
    seen = []
    for _ in range(limit):
        run = ci.read_run(CI_REPO, CI_RUN_ID)
        seen.append(run.status)
        if run.status is CS.COMPLETED:
            return run, seen
    raise AssertionError(f"jamais COMPLETED : {seen}")


def test_mock_ci_progresses_to_completed_with_the_next_outcome():
    ci = mock_ci(outcomes=("success",), polls_to_complete=2)
    ci.rerun(CI_REPO, CI_RUN_ID, fencing_token=1)
    run, seen = poll_until_completed(ci)
    assert (run.conclusion, run.attempt) == ("success", 2)
    assert seen[0] is not CS.COMPLETED
    order = [CS.QUEUED, CS.IN_PROGRESS, CS.COMPLETED]
    assert [order.index(s) for s in seen] == sorted(order.index(s) for s in seen)
    assert ci.read_run(CI_REPO, CI_RUN_ID).status is CS.COMPLETED  # stable une fois terminé


def test_mock_ci_consumes_outcomes_in_order_across_reruns():
    ci = mock_ci(outcomes=("failure", "success"), polls_to_complete=1)
    ci.rerun(CI_REPO, CI_RUN_ID, fencing_token=1)
    assert poll_until_completed(ci)[0].conclusion == "failure"
    ci.rerun(CI_REPO, CI_RUN_ID, fencing_token=2)
    run, _ = poll_until_completed(ci)
    assert (run.conclusion, run.attempt) == ("success", 3)
    assert ci.reruns == 2


# --------------------------------------------------------------------------
# Nominal
# --------------------------------------------------------------------------
def test_nominal_rerun_polls_then_recovers_on_the_ci_verdict(make_ci_env):
    env = make_ci_env(verdict=RV.FAILED)  # le vérificateur d'infrastructure n'a aucune voix
    result = env.execute()
    assert (result.status, result.verdict, result.reason_code) == (OS.RECOVERED, RV.RECOVERED, None)
    assert env.extras["ci"].reruns == 1
    assert f"CI-RERUN-{CI_RUN_ID}-2" in result.evidence_ids
    assert env.infra.mutations == 0
    assert env.extras["verifier"].seen == [] and env.extras["verifier"].state_seen == []


def test_nominal_rerun_polls_every_30_seconds_with_the_injected_clock(make_ci_env, monkeypatch):
    import time

    monkeypatch.setattr(time, "sleep", lambda s: (_ for _ in ()).throw(AssertionError("time.sleep réel interdit")))
    env = make_ci_env(ci=mock_ci(polls_to_complete=3))
    assert env.execute().status is OS.RECOVERED
    assert env.clock.sleeps
    assert set(env.clock.sleeps) == {30}


def test_nominal_rerun_goes_through_the_gate_and_the_normal_lifecycle(make_ci_env):
    env = make_ci_env()
    env.execute()
    assert env.policy.calls >= 1
    events = env.store.events("OP-000001")
    assert (OS.RUNNING, OS.VERIFYING) in events or (OS.READY, OS.RUNNING) in events
    assert events[-1][1] is OS.RECOVERED


def test_rerun_publishes_a_receipt(make_ci_env):
    env = make_ci_env()
    result = env.execute()
    assert result.audit_status.value == "DELIVERED"
    assert len(env.audit_lines()) == 1


def test_double_click_replays_the_stored_result_with_a_single_rerun(make_ci_env):
    env = make_ci_env()
    first = env.execute()
    calls = list(env.extras["ci"].calls)
    assert env.execute() == first
    assert env.extras["ci"].reruns == 1
    assert list(env.extras["ci"].calls) == calls
    assert rows(env, "SELECT COUNT(*) FROM idempotency_keys") == [(1,)]


# --------------------------------------------------------------------------
# Négatifs
# --------------------------------------------------------------------------
def test_prod_deploy_is_denied_before_policy_and_never_rerun(make_ci_env):
    env = make_ci_env(is_prod_deploy=True)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.DENIED, RC.DENIED)
    assert "GATE-PROD_DEPLOY_RERUN" in result.evidence_ids
    assert env.policy.calls == 0
    assert env.extras["ci"].reruns == 0
    assert list(env.extras["ci"].calls) == []
    assert env.infra.mutations == 0


def test_prod_deploy_denial_is_not_stored_under_the_key(make_ci_env):
    env = make_ci_env(is_prod_deploy=True)
    env.execute()
    assert rows(env, "SELECT COUNT(*) FROM idempotency_keys") == [(0,)]


def test_a_different_sha_is_refused_without_rerun(make_ci_env):
    env = make_ci_env(ci=mock_ci(ci_run(sha="b" * 40)))
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.DENIED)
    assert "CI-RUN-MISMATCH" in result.evidence_ids
    assert env.extras["ci"].reruns == 0
    assert "rerun" not in env.extras["ci"].calls


@pytest.mark.parametrize("field", ["workflow", "ref"])
def test_a_different_workflow_or_ref_is_refused_without_rerun(make_ci_env, field):
    env = make_ci_env(ci=mock_ci(ci_run(**{field: "autre"})))
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.DENIED)
    assert "CI-RUN-MISMATCH" in result.evidence_ids
    assert env.extras["ci"].reruns == 0


def test_a_deleted_run_is_escalated_as_no_target(make_ci_env):
    env = make_ci_env(ci=mock_ci(False))
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.NO_TARGET)
    assert "CI-RUN-NOT-FOUND" in result.evidence_ids
    assert env.extras["ci"].reruns == 0


@pytest.mark.parametrize("status", [CS.QUEUED, CS.IN_PROGRESS])
def test_a_run_already_in_flight_is_never_rerun(make_ci_env, status):
    env = make_ci_env(ci=mock_ci(ci_run(status=status)))
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.ALREADY_RUNNING)
    assert "CI-ALREADY-RUNNING" in result.evidence_ids
    assert env.extras["ci"].reruns == 0
    assert result.verdict is not RV.RECOVERED


def test_a_403_is_escalated_after_a_single_attempt(make_ci_env):
    env = make_ci_env(ci=mock_ci(permission=False))
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.DENIED)
    assert "INFRA-ACCESS-DENIED" in result.evidence_ids
    assert reruns(env) == 1
    assert env.extras["ci"].reruns == 0
    assert env.clock.sleeps == []


@pytest.mark.parametrize("conclusion", ["failure", "cancelled"])
def test_a_failed_or_cancelled_rerun_is_escalated_with_a_failed_verdict(make_ci_env, conclusion):
    env = make_ci_env(ci=mock_ci(outcomes=(conclusion,), polls_to_complete=2), verdict=RV.RECOVERED)
    result = env.execute()
    assert (result.status, result.verdict) == (OS.ESCALATED, RV.FAILED)
    assert result.status is not OS.RECOVERED
    assert env.extras["ci"].reruns == 1


def test_a_run_that_never_completes_ends_in_human_review_at_the_deadline(make_ci_env):
    env = make_ci_env(ci=mock_ci(polls_to_complete=10_000), verdict=RV.RECOVERED)
    result = env.execute()
    assert (result.status, result.verdict) == (OS.HUMAN_REVIEW, RV.INCONCLUSIVE)
    assert "CI-POLL-TIMEOUT" in result.evidence_ids
    assert env.extras["ci"].reruns == 1
    assert set(env.clock.sleeps) == {30}
    assert sum(env.clock.sleeps) <= 180 + 30  # borné par l'échéance (budget - réserve S05), à une pause près


def test_a_timed_out_rerun_is_not_rerun_on_the_second_click(make_ci_env):
    env = make_ci_env(ci=mock_ci(polls_to_complete=10_000))
    first = env.execute()
    assert env.execute() == first
    assert env.extras["ci"].reruns == 1


def test_an_expired_approval_never_reaches_the_ci(make_env):
    ci = mock_ci()
    env = make_env("AUTH_EXPIRED", drop=CI_DROP, **{**ci_overrides(), "ci": ci, "approval_expires_at": "2026-10-16T17:00:00Z"})
    result = env.execute()
    assert result.status is OS.EXPIRED
    assert list(ci.calls) == []


def test_a_revoked_policy_never_reaches_the_ci(make_ci_env):
    env = make_ci_env(policy_mode="revoked")
    result = env.execute()
    assert result.status is OS.DENIED
    assert list(env.extras["ci"].calls) == []


# --------------------------------------------------------------------------
# Sans ci : fail closed
# --------------------------------------------------------------------------
def test_the_playbook_without_ci_raises_before_any_call(make_ci_action):
    from a5.adapters.mock import MockInfrastructureAdapter

    infra = MockInfrastructureAdapter(LIVE)
    ctx = playbooks.PlaybookContext(
        clock=None, metrics=None, deadline=FIXTURE_NOW + timedelta(seconds=60), lock_alive=lambda: True,
    )
    with pytest.raises(ValueError):
        playbooks.get("rerun_ci_job").run(make_ci_action(), LIVE, infra, 1, ctx=ctx)
    assert infra.calls == ()


def test_the_executor_without_ci_never_recovers_and_never_touches_the_infrastructure(make_env):
    env = make_env("AUTH_VALID", drop=CI_DROP, **{**ci_overrides(), **BUDGET})
    try:
        result = env.execute()
    except ValueError:
        pass
    else:
        assert result.status in (OS.UNKNOWN, OS.ESCALATED, OS.DENIED)
        assert result.status is not OS.RECOVERED
    assert env.infra.mutations == 0
    assert {"restore_revision", "deploy_image", "apply_config", "restart_rollout", "set_traffic"}.isdisjoint(
        env.infra.calls
    )


def test_make_env_does_not_pass_ci_unless_provided(make_env):
    assert "ci" not in make_env().extras


# --------------------------------------------------------------------------
# Aperçu (B02) d'un RERUN_CI_JOB
# --------------------------------------------------------------------------
def test_preview_of_a_rerun_goes_through_the_gate_without_infra_dry_run(make_ci_env):
    env = make_ci_env()
    result = env.executor.preview(env.action)
    assert (result.reason_code, result.would_change, result.diff) == (RC.PREVIEW, (), ())
    assert "server_dry_run" not in env.infra.calls
    assert env.extras["ci"].reruns == 0
    assert env.infra.mutations == 0
    assert env.policy.calls == 1
    assert rows(env, "SELECT COUNT(*) FROM operations") == [(0,)]
    assert rows(env, "SELECT COUNT(*) FROM idempotency_keys") == [(0,)]


def test_preview_of_a_prod_deploy_rerun_is_denied(make_ci_env):
    env = make_ci_env(is_prod_deploy=True)
    result = env.executor.preview(env.action)
    assert (result.reason_code, result.detail) == (RC.DENIED, "PROD_DEPLOY_RERUN")
    assert env.policy.calls == 0
    assert env.extras["ci"].reruns == 0
    assert rows(env, "SELECT COUNT(*) FROM operations") == [(0,)]


def test_preview_of_a_rerun_with_a_revoked_policy_is_denied(make_ci_env):
    env = make_ci_env(policy_mode="revoked")
    result = env.executor.preview(env.action)
    assert (result.reason_code, result.detail) == (RC.DENIED, "POLICY_REVOKED")
    assert env.extras["ci"].reruns == 0
