"""Correctifs issus des revues du lot 6c (code, sécurité) — tests écrits avant le code (RED).

- HIGH (sécurité) : le caractère « déploiement prod » d'un run CI est lu à la source (``CiRun.deploys_to_prod``),
  pas seulement déclaré par l'approbation ;
- MEDIUM : sans adaptateur CI, refus **avant** verrou et RUNNING (pas d'UNKNOWN trompeur) ; aperçu : diff limité aux
  champs prévus ; lecture de run périmée juste après la relance ignorée ; arrêt B05 honoré pendant le suivi CI ;
  issues sans effet (ALREADY_RUNNING…) non comptées par le coupe-circuit ; panne de lecture du snapshot = refus propre.
"""

from __future__ import annotations

import sqlite3

from conftest import CI_REF, CI_REPO, CI_RUN_ID, CI_SHA, CI_WORKFLOW, FixedJitter, restore_live
from test_ci_rerun import ci_run, make_ci_env, mock_ci  # noqa: F401 - fixture réutilisée
from test_stop import stop

from a5.adapters.ci import MockCiAdapter
from a5.adapters.mock import MockInfrastructureAdapter
from a5.fixtures import load_fixture
from a5.schemas import (
    CiRun,
    CiRunStatus,
    DiffEntry,
    DryRunResult,
    OperationStatus,
    ReasonCode,
    RecoveryVerdict,
)

OS = OperationStatus
RC = ReasonCode
RV = RecoveryVerdict
CS = CiRunStatus
LIVE = load_fixture("AUTH_VALID").live_state


def rows(env, sql):
    conn = sqlite3.connect(env.db_path)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


# --------------------------------------------------------------------------
# HIGH : déploiement prod lu à la source
# --------------------------------------------------------------------------
def test_ci_run_has_a_deploys_to_prod_flag_defaulting_to_false():
    assert ci_run().deploys_to_prod is False


def test_a_run_that_deploys_to_prod_is_never_rerun_even_if_the_approval_says_otherwise(make_ci_env):
    prod = CiRun(
        run_id=CI_RUN_ID, workflow=CI_WORKFLOW, ref=CI_REF, sha=CI_SHA, status=CS.COMPLETED,
        conclusion="failure", attempt=1, deploys_to_prod=True,
    )
    env = make_ci_env(ci=MockCiAdapter({(CI_REPO, CI_RUN_ID): prod}), is_prod_deploy=False)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.DENIED)
    assert "CI-PROD-DEPLOY" in result.evidence_ids
    assert env.extras["ci"].reruns == 0


# --------------------------------------------------------------------------
# MEDIUM : sans adaptateur CI, refus avant le verrou
# --------------------------------------------------------------------------
def test_without_a_ci_adapter_the_rerun_is_refused_before_any_lock(make_ci_env):
    env = make_ci_env(ci=None)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.DENIED, RC.DENIED)
    assert result.evidence_ids == ("GATE-CI_UNAVAILABLE",)
    assert env.store.events("OP-000001") == [(OS.RECEIVED, OS.VALIDATING), (OS.VALIDATING, OS.DENIED)]
    assert rows(env, "SELECT COUNT(*) FROM locks") == [(0,)]


# --------------------------------------------------------------------------
# MEDIUM : lecture périmée juste après la relance
# --------------------------------------------------------------------------
class StaleFirstReadCi(MockCiAdapter):
    """Juste après la relance, le CI renvoie encore l'ancien run terminé (tentative précédente, en échec)."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.stale_left = 0

    def rerun(self, repo, run_id, *, fencing_token):
        run = super().rerun(repo, run_id, fencing_token=fencing_token)
        self.stale_left = 1
        return run

    def read_run(self, repo, run_id):
        if self.stale_left:
            self.stale_left -= 1
            return ci_run(attempt=1, conclusion="failure")
        return super().read_run(repo, run_id)


def test_a_stale_completed_read_right_after_the_rerun_is_ignored(make_ci_env):
    ci = StaleFirstReadCi({(CI_REPO, CI_RUN_ID): ci_run()}, polls_to_complete=1)
    env = make_ci_env(ci=ci)
    result = env.execute()
    assert (result.status, result.verdict) == (OS.RECOVERED, RV.RECOVERED)
    assert ci.reruns == 1


class AlwaysStaleSuccessCi(MockCiAdapter):
    """Après la relance, le CI renvoie toujours l'ancienne tentative, terminée en succès (jamais la nouvelle)."""

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.relaunched = False

    def rerun(self, repo, run_id, *, fencing_token):
        run = super().rerun(repo, run_id, fencing_token=fencing_token)
        self.relaunched = True
        return run

    def read_run(self, repo, run_id):
        if self.relaunched:
            return ci_run(attempt=1, conclusion="success")
        return super().read_run(repo, run_id)


def test_a_stale_success_until_the_deadline_is_never_reported_as_recovered(make_ci_env):
    # Contre-revue 6c (HIGH) : à l'échéance, le verdict ne se fonde jamais sur une tentative antérieure.
    env = make_ci_env(ci=AlwaysStaleSuccessCi({(CI_REPO, CI_RUN_ID): ci_run()}))
    result = env.execute()
    assert (result.status, result.verdict) == (OS.HUMAN_REVIEW, RV.INCONCLUSIVE)
    assert "CI-POLL-TIMEOUT" in result.evidence_ids
    assert "CI-SUCCESS" not in result.evidence_ids


# --------------------------------------------------------------------------
# MEDIUM : arrêt B05 pendant le suivi CI
# --------------------------------------------------------------------------
class StopDuringPollCi(MockCiAdapter):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.env = None
        self.after_rerun = False

    def rerun(self, repo, run_id, *, fencing_token):
        run = super().rerun(repo, run_id, fencing_token=fencing_token)
        self.after_rerun = True
        return run

    def read_run(self, repo, run_id):
        if self.after_rerun:
            self.after_rerun = False
            stop(self.env)
        return super().read_run(repo, run_id)


def test_a_stop_during_the_ci_follow_up_is_honored(make_ci_env):
    ci = StopDuringPollCi({(CI_REPO, CI_RUN_ID): ci_run()}, polls_to_complete=5)
    env = make_ci_env(ci=ci)
    ci.env = env
    result = env.execute()
    assert result.status is OS.CANCELLED
    assert {"STOP-HONORED", "STOP-PARTIAL-STATE-LEFT"} <= set(result.evidence_ids)
    assert ci.reruns == 1


# --------------------------------------------------------------------------
# MEDIUM : issues sans effet non comptées par le coupe-circuit
# --------------------------------------------------------------------------
def test_no_effect_outcomes_never_open_the_circuit(make_ci_env, make_ci_action):
    env = make_ci_env(ci=mock_ci(ci_run(status=CS.IN_PROGRESS)), circuit=True)
    for i in range(4):
        action = make_ci_action(idempotency_key=f"ACT-R{i}", action_id=f"ACT-R{i}", max_duration_s=300)
        result = env.executor.execute(action)
        assert (result.status, result.reason_code) == (OS.ESCALATED, RC.ALREADY_RUNNING)
    assert rows(env, "SELECT COUNT(*) FROM circuit_events WHERE outcome = 'FAILURE'") == [(0,)]


# --------------------------------------------------------------------------
# MEDIUM : aperçu — diff limité aux champs prévus
# --------------------------------------------------------------------------
class LeakyDryRunInfra(MockInfrastructureAdapter):
    def server_dry_run(self, target, changes):
        real = super().server_dry_run(target, changes)
        extra = DiffEntry(field="db_password", before=None, after="hunter2")
        return DryRunResult(changed_targets=real.changed_targets, diff=(*real.diff, extra))


def test_preview_keeps_only_the_planned_fields_of_the_dry_run_diff(make_env):
    env = make_env(infra=LeakyDryRunInfra(LIVE))
    result = env.executor.preview(env.action)
    assert result.reason_code is RC.PREVIEW
    assert {d.field for d in result.diff} <= {"revision", "image_digest"}
    assert "hunter2" not in result.model_dump_json()


# --------------------------------------------------------------------------
# MEDIUM : panne de lecture du snapshot
# --------------------------------------------------------------------------
class BrokenSnapshotInfra(MockInfrastructureAdapter):
    def read_snapshot(self, snapshot_ref):
        raise OSError("disque illisible")


def test_a_snapshot_read_failure_is_a_clean_refusal_in_preview_and_execution(make_restore_env):
    env = make_restore_env(
        infra=BrokenSnapshotInfra(restore_live()), snapshot_ref="SNAP-001", max_duration_s=300, rng=FixedJitter(0.0)
    )
    preview = env.executor.preview(env.action)
    assert (preview.reason_code, preview.detail) == (RC.INVALID, "SNAPSHOT_READ_ERROR")
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.DENIED)
    assert "SNAPSHOT-READ-ERROR" in result.evidence_ids
    assert env.infra.mutations == 0
