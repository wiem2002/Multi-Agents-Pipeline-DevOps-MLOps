"""B02 aperçu (dry-run), lot 6c : ``Executor.preview`` — phase RED.

Un aperçu ne mute rien et n'écrit rien : ni opération, ni clé d'idempotence, ni verrou, ni reçu (outbox, fichier BO05).
Les preuves portent sur les effets : ``infra.mutations`` / ``calls``, tables SQLite vides, ``policy.calls``.

Décisions de test (ambiguïtés tranchées, à confirmer dans ``notes/decisions.md``) :
- ``diff`` : seuls les champs prévus sont assertés (un champ de précondition ``resource_version`` peut s'y trouver) ;
  les valeurs sont des chaînes (``str(valeur)``), ``None`` reste ``None`` ;
- ``planned_changes`` d'un RERUN_CI_JOB : aucune clé d'infrastructure (au plus ``resource_version``) ;
- RV obsolète : ``PreconditionFailedError`` du mock -> ``INVALID`` / ``detail == "PreconditionFailedError"`` ;
- un aperçu relit la cible exactement une fois et rappelle le dry-run exactement une fois (aucun cache).
"""

from __future__ import annotations

import sqlite3

import pytest
from conftest import CONFIG_EXPECTED, CONFIG_TARGET, NEW_DIGEST, restore_live

import a5.playbooks as playbooks
from a5.adapters.base import (
    DryRunUnsupportedError,
    InfraPermanentError,
    PreconditionFailedError,
    TargetNotFoundError,
)
from a5.adapters.mock import MockInfrastructureAdapter
from a5.executor import InvalidActionError
from a5.fixtures import load_fixture
from a5.schemas import (
    DiffEntry,
    OperationStatus,
    PreviewResult,
    ReasonCode,
    RecoveryVerdict,
)

LIVE = load_fixture("AUTH_VALID").live_state
TKEY = "staging/mlops/prediction-api"
RC = ReasonCode
RV = RecoveryVerdict
TABLES = ("operations", "operation_events", "idempotency_keys", "locks", "audit_outbox", "steps")


def table_counts(env):
    conn = sqlite3.connect(env.db_path)
    try:
        return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}
    finally:
        conn.close()


def assert_nothing_written(env):
    assert table_counts(env) == dict.fromkeys(TABLES, 0)
    assert env.audit_lines() == []


def diff_map(result):
    return {d.field: (d.before, d.after) for d in result.diff}


# --------------------------------------------------------------------------
# Contrats
# --------------------------------------------------------------------------
def test_diff_entry_accepts_none_and_200_chars():
    assert DiffEntry(field="revision", before=None, after="x" * 200).after == "x" * 200


@pytest.mark.parametrize("kw", [{"before": "x" * 201, "after": "a"}, {"before": "a", "after": "x" * 201}])
def test_diff_entry_rejects_values_over_200_chars(kw):
    with pytest.raises(ValueError):
        DiffEntry(field="revision", **kw)


def test_diff_entry_rejects_an_invalid_field_name():
    with pytest.raises(ValueError):
        DiffEntry(field="bad field!", before=None, after=None)


def test_preview_result_defaults_and_immutability():
    result = PreviewResult(action_id="ACT-008", reason_code=RC.PREVIEW)
    assert (result.detail, result.would_change, result.diff) == (None, (), ())
    with pytest.raises(ValueError):
        result.detail = "x"  # type: ignore[misc]


def test_preview_result_bounds_would_change_and_diff():
    with pytest.raises(ValueError):
        PreviewResult(action_id="ACT-008", reason_code=RC.PREVIEW, would_change=tuple(f"e/n/d{i}" for i in range(17)))
    entry = DiffEntry(field="revision", before="a", after="b")
    with pytest.raises(ValueError):
        PreviewResult(action_id="ACT-008", reason_code=RC.PREVIEW, diff=(entry,) * 33)
    assert len(PreviewResult(action_id="ACT-008", reason_code=RC.PREVIEW, diff=(entry,) * 32).diff) == 32


def test_preview_result_rejects_unknown_fields():
    with pytest.raises(ValueError):
        PreviewResult(action_id="ACT-008", reason_code=RC.PREVIEW, secret="x")  # type: ignore[call-arg]


# --------------------------------------------------------------------------
# Mock : server_dry_run ne mute jamais
# --------------------------------------------------------------------------
def test_mock_dry_run_never_mutates_and_reports_a_field_diff():
    infra = MockInfrastructureAdapter(LIVE)
    target = load_fixture("AUTH_VALID").approved_action.target
    result = infra.server_dry_run(target, {"revision": "rev17", "resource_version": "4711"})
    assert result.changed_targets == (TKEY,)
    assert DiffEntry(field="revision", before="rev18", after="rev17") in result.diff
    assert infra.mutations == 0
    assert infra.state == LIVE
    assert "server_dry_run" in infra.calls


def test_mock_dry_run_renders_values_as_strings_and_none_as_none():
    infra = MockInfrastructureAdapter(LIVE)
    target = load_fixture("AUTH_VALID").approved_action.target
    result = infra.server_dry_run(target, {"restart_generation": 4, "canary_percent": None})
    by_field = {d.field: d for d in result.diff}
    assert by_field["restart_generation"].after == "4"
    assert by_field["canary_percent"].after is None


def test_mock_dry_run_reports_extra_targets():
    infra = MockInfrastructureAdapter(LIVE, dry_run_extra_targets=("staging/other/x",))
    target = load_fixture("AUTH_VALID").approved_action.target
    assert infra.server_dry_run(target, {}).changed_targets == (TKEY, "staging/other/x")
    assert infra.mutations == 0


def test_mock_dry_run_unsupported_raises_a_permanent_error():
    infra = MockInfrastructureAdapter(LIVE, dry_run_supported=False)
    target = load_fixture("AUTH_VALID").approved_action.target
    with pytest.raises(DryRunUnsupportedError):
        infra.server_dry_run(target, {})
    assert issubclass(DryRunUnsupportedError, InfraPermanentError)
    assert infra.mutations == 0


def test_mock_dry_run_rejects_a_stale_resource_version_and_an_unknown_target():
    infra = MockInfrastructureAdapter(LIVE)
    target = load_fixture("AUTH_VALID").approved_action.target
    with pytest.raises(PreconditionFailedError):
        infra.server_dry_run(target, {"resource_version": "1"})
    other = target.model_copy(update={"deployment": "autre"})
    with pytest.raises(TargetNotFoundError):
        infra.server_dry_run(other, {})
    assert (infra.mutations, infra.state) == (0, LIVE)


# --------------------------------------------------------------------------
# planned_changes : fonction pure
# --------------------------------------------------------------------------
def test_planned_changes_rollback(make_action):
    action = make_action()
    changes = playbooks.planned_changes(action, LIVE)
    assert (changes["revision"], changes["image_digest"]) == ("rev17", action.rollback_digest)
    assert changes["resource_version"] == "4711"


def test_planned_changes_deploy(make_deploy_action):
    changes = playbooks.planned_changes(make_deploy_action(), LIVE)
    assert (changes["revision"], changes["image_digest"]) == ("rev19", NEW_DIGEST)


def test_planned_changes_canary_uses_the_first_step_only(make_action, canary_live):
    action = make_action("CANARY_BAD")
    changes = playbooks.planned_changes(action, canary_live)
    assert (changes["canary_percent"], changes["canary_digest"]) == (5, action.image_digest)


def test_planned_changes_restore_config_bumps_the_restart_generation(make_restore_action):
    live = restore_live()
    changes = playbooks.planned_changes(make_restore_action(), live)
    assert changes["config_digest"] == CONFIG_TARGET
    assert changes["restart_generation"] == live.restart_generation + 1


def test_planned_changes_is_pure_and_deterministic(make_action):
    action = make_action()
    before = LIVE.model_copy()
    assert playbooks.planned_changes(action, LIVE) == playbooks.planned_changes(action, LIVE)
    assert LIVE == before


def test_planned_changes_omits_the_resource_version_when_the_action_has_none(make_action):
    action = make_action(drop=("expected_resource_version",))
    assert "resource_version" not in playbooks.planned_changes(action, LIVE)


def test_planned_changes_for_ci_touches_no_infrastructure_field(make_ci_action):
    changes = playbooks.planned_changes(make_ci_action(), LIVE)
    assert set(changes) <= {"resource_version"}


# --------------------------------------------------------------------------
# Aperçu nominal : diff et would_change par type, aucune écriture
# --------------------------------------------------------------------------
def test_preview_rollback_reports_the_diff_and_writes_nothing(make_env):
    env = make_env()
    result = env.executor.preview(env.action)
    assert (result.reason_code, result.detail) == (RC.PREVIEW, None)
    assert result.action_id == env.action.action_id
    assert result.would_change == (TKEY,)
    diff = diff_map(result)
    assert diff["revision"] == ("rev18", "rev17")
    assert diff["image_digest"] == (LIVE.image_digest, env.action.rollback_digest)
    assert env.infra.mutations == 0
    assert env.infra.state == LIVE
    assert_nothing_written(env)


def test_preview_deploy_reports_the_new_revision_and_digest(make_deploy_env):
    env = make_deploy_env()
    result = env.executor.preview(env.action)
    assert (result.reason_code, result.would_change) == (RC.PREVIEW, (TKEY,))
    diff = diff_map(result)
    assert diff["revision"] == ("rev18", "rev19")
    assert diff["image_digest"] == (LIVE.image_digest, NEW_DIGEST)
    assert env.infra.mutations == 0
    assert_nothing_written(env)


def test_preview_canary_reports_the_first_step(make_canary_env):
    env = make_canary_env()
    result = env.executor.preview(env.action)
    assert (result.reason_code, result.would_change) == (RC.PREVIEW, (TKEY,))
    diff = diff_map(result)
    assert diff["canary_percent"] == (None, "5")
    assert diff["canary_digest"] == (None, env.action.image_digest)
    assert env.infra.mutations == 0
    assert_nothing_written(env)


def test_preview_restore_config_reports_the_config_and_generation(make_restore_env):
    env = make_restore_env()
    result = env.executor.preview(env.action)
    assert (result.reason_code, result.would_change) == (RC.PREVIEW, (TKEY,))
    diff = diff_map(result)
    assert diff["config_digest"] == (CONFIG_EXPECTED, CONFIG_TARGET)
    assert diff["restart_generation"] == ("3", "4")
    assert env.infra.mutations == 0
    assert_nothing_written(env)


def test_preview_consults_policy_through_the_full_gate(make_env):
    env = make_env()
    env.executor.preview(env.action)
    assert env.policy.calls == 1


def test_preview_does_not_consume_an_operation_id_nor_block_the_real_execution(make_env):
    env = make_env(verdict=RV.RECOVERED)
    env.executor.preview(env.action)
    result = env.execute()
    assert (result.status, result.verdict) == (OperationStatus.RECOVERED, RV.RECOVERED)
    assert env.infra.mutations == 1
    assert env.store.get_status("OP-000001") is OperationStatus.RECOVERED


def test_preview_after_execution_still_changes_nothing(make_env):
    env = make_env(verdict=RV.RECOVERED)
    env.execute()
    counts = table_counts(env)
    mutations = env.infra.mutations
    env.executor.preview(env.action)
    assert table_counts(env) == counts
    assert env.infra.mutations == mutations


def test_two_previews_reread_the_target_and_call_the_dry_run_twice(make_env):
    env = make_env()
    first = env.executor.preview(env.action)
    assert env.infra.calls.count("read_target") == 1
    assert env.infra.calls.count("server_dry_run") == 1
    second = env.executor.preview(env.action)
    assert env.infra.calls.count("read_target") == 2
    assert env.infra.calls.count("server_dry_run") == 2
    assert first == second


def test_preview_sees_a_live_change_between_two_calls(make_env):
    env = make_env()
    assert env.executor.preview(env.action).reason_code is RC.PREVIEW
    env.infra.set_live(LIVE.model_copy(update={"revision": "rev19"}))
    assert env.executor.preview(env.action).reason_code is RC.STALE_TARGET


def test_preview_never_sleeps_for_real(make_env, monkeypatch):
    import time

    def forbidden(seconds):
        raise AssertionError("time.sleep réel interdit")

    monkeypatch.setattr(time, "sleep", forbidden)
    env = make_env()
    assert env.executor.preview(env.action).reason_code is RC.PREVIEW
    assert env.clock.sleeps == []


# --------------------------------------------------------------------------
# Aperçu refusé par la porte (négatifs) : aucune écriture, aucun dry-run
# --------------------------------------------------------------------------
def test_preview_of_an_expired_approval_is_refused(make_env):
    env = make_env("AUTH_EXPIRED")
    result = env.executor.preview(env.action)
    assert result.reason_code is RC.EXPIRED
    assert result.detail == "APPROVAL_EXPIRED"
    assert (result.would_change, result.diff) == ((), ())
    assert "server_dry_run" not in env.infra.calls
    assert env.infra.mutations == 0
    assert_nothing_written(env)


def test_preview_of_a_stale_target_is_refused(make_env):
    env = make_env("STALE_TARGET")
    result = env.executor.preview(env.action)
    assert result.reason_code is RC.STALE_TARGET
    assert result.detail == "REVISION_CHANGED"
    assert "server_dry_run" not in env.infra.calls
    assert_nothing_written(env)


def test_preview_with_a_revoked_policy_is_refused(make_env):
    env = make_env(policy_mode="revoked")
    result = env.executor.preview(env.action)
    assert (result.reason_code, result.detail) == (RC.DENIED, "POLICY_REVOKED")
    assert env.policy.calls == 1
    assert "server_dry_run" not in env.infra.calls
    assert_nothing_written(env)


def test_preview_with_an_unreachable_policy_fails_closed(make_env):
    env = make_env(policy_mode="unreachable")
    result = env.executor.preview(env.action)
    assert (result.reason_code, result.detail) == (RC.DENIED, "POLICY_UNREACHABLE")
    assert "server_dry_run" not in env.infra.calls
    assert_nothing_written(env)


def test_preview_of_an_unknown_target_is_denied(make_env):
    other = LIVE.model_copy(update={"deployment": "autre-api"})
    env = make_env(infra=MockInfrastructureAdapter(other))
    result = env.executor.preview(env.action)
    assert (result.reason_code, result.detail) == (RC.DENIED, "TARGET_NOT_FOUND")
    assert "server_dry_run" not in env.infra.calls
    assert env.policy.calls == 0
    assert_nothing_written(env)


@pytest.mark.parametrize("bad", [None, {}, "ACT-008", 42, object()])
def test_preview_rejects_anything_but_an_approved_action(make_env, bad):
    env = make_env()
    with pytest.raises(InvalidActionError):
        env.executor.preview(bad)
    assert env.infra.calls == ()
    assert env.policy.calls == 0
    assert_nothing_written(env)


# --------------------------------------------------------------------------
# Négatifs du dry-run
# --------------------------------------------------------------------------
def test_preview_with_an_unsupported_dry_run_is_invalid(make_env):
    infra = MockInfrastructureAdapter(LIVE, dry_run_supported=False)
    env = make_env(infra=infra)
    result = env.executor.preview(env.action)
    assert (result.reason_code, result.detail) == (RC.INVALID, "DRY_RUN_UNSUPPORTED")
    assert (result.would_change, result.diff) == ((), ())
    assert infra.mutations == 0
    assert_nothing_written(env)


def test_preview_touching_an_extra_target_is_denied_without_leaking_the_diff(make_env):
    infra = MockInfrastructureAdapter(LIVE, dry_run_extra_targets=("staging/other/x",))
    env = make_env(infra=infra)
    result = env.executor.preview(env.action)
    assert (result.reason_code, result.detail) == (RC.DENIED, "PREVIEW_OUT_OF_SCOPE")
    assert (result.would_change, result.diff) == ((), ())
    assert infra.mutations == 0
    assert_nothing_written(env)


def test_preview_with_a_stale_resource_version_is_invalid(make_env):
    live = LIVE.model_copy(update={"resource_version": "4799"})
    env = make_env(infra=MockInfrastructureAdapter(live))
    result = env.executor.preview(env.action)
    assert (result.reason_code, result.detail) == (RC.INVALID, "PreconditionFailedError")
    assert (result.would_change, result.diff) == ((), ())
    assert env.infra.mutations == 0
    assert_nothing_written(env)


def test_preview_with_an_extra_target_never_calls_a_mutation(make_env):
    infra = MockInfrastructureAdapter(LIVE, dry_run_extra_targets=("staging/other/x",))
    env = make_env(infra=infra)
    env.executor.preview(env.action)
    assert set(infra.calls) <= {"read_target", "server_dry_run"}
