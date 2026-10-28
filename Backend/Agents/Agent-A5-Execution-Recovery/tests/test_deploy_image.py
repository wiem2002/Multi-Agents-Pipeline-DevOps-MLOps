"""Déploiement d'image vérifié S08 (mock) — phase RED.

Couvre l'adaptateur simulé (``deploy_image``), le contrat ``DeploymentReceipt``, le playbook
``deploy_image``, la porte S01 et l'exécuteur de bout en bout. Scénarios S08 : « 503 une fois puis succès,
un seul effet », « digest inconnu », « crashloop », « UID obsolète ». Les erreurs EV-011/EV-013 sont
rappelées sur ``deploy_image`` (timeout -> RECONCILE_FIRST ; 403 -> une seule tentative).

Les preuves portent sur les effets : ``infra.mutations`` / ``infra.calls`` / ``mutation_log``,
``clock.sleeps``, ``store.events`` et le vérificateur (``state_seen``). L'action vient de
``AUTH_VALID`` (fabriques ``make_deploy_action`` / ``make_deploy_env``) : digest neuf ``NEW_DIGEST``,
``target.revision='rev19'``, UID du live, sans rollback.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from conftest import DEPLOY_DROP, NEW_DIGEST, FixedJitter, deploy_overrides

from a5.adapters.base import (
    AccessDeniedError,
    ImageNotFoundError,
    InfraTransientError,
    InfraUncertainError,
    PreconditionFailedError,
    StaleFencingTokenError,
    TargetNotFoundError,
)
from a5.adapters.mock import MockInfrastructureAdapter, MutationRecord
from a5.fixtures import load_fixture
from a5.gate import GateCheck, Refusal, authorize
from a5.playbooks import REGISTRY, PlaybookContext, PlaybookOutcome, deploy_image, is_allowed
from a5.policy_client import FakePolicyService
from a5.retry import Retrier, RetryPolicy
from a5.schemas import (
    ActionType,
    AuditStatus,
    DeploymentReceipt,
    ExecutionPermit,
    OperationStatus,
    ReasonCode,
    RecoveryVerdict,
    Target,
)
from a5.store import target_key
from pydantic import ValidationError

OS = OperationStatus
RC = ReasonCode
RV = RecoveryVerdict
LIVE = load_fixture("AUTH_VALID").live_state
KEY = "staging/mlops/prediction-api"
OP = "OP-000001"
OTHER_DIGEST = "sha256:" + "f" * 64
KNOWN_DIGESTS = set(LIVE.revision_digests.values())
TARGET19 = Target(env="staging", namespace="mlops", deployment="prediction-api", revision="rev19")


def transient(status=503, retry_after=None):
    return InfraTransientError("indisponible", status_code=status, retry_after_s=retry_after)


def deploy(infra, *, token=1, rv="4711", uid=LIVE.uid, digest=NEW_DIGEST, target=TARGET19):
    return infra.deploy_image(target, digest, fencing_token=token, expected_resource_version=rv, expected_uid=uid)


class HookedInfra(MockInfrastructureAdapter):
    """Adaptateur dont l'écriture déclenche un événement externe avant de s'exécuter."""

    def __init__(self, initial, **kw):
        super().__init__(initial, **kw)
        self.on_deploy = None

    def deploy_image(self, *args, **kw):
        if self.on_deploy is not None:
            self.on_deploy()
        return super().deploy_image(*args, **kw)


# --------------------------------------------------------------------------
# Adaptateur simulé : effet
# --------------------------------------------------------------------------
def test_mock_deploy_serves_the_new_revision_and_digest():
    infra = MockInfrastructureAdapter(LIVE)
    after = deploy(infra)
    assert (after.revision, after.image_digest) == ("rev19", NEW_DIGEST)
    assert infra.state == after


def test_mock_deploy_records_the_digest_and_the_revision():
    infra = MockInfrastructureAdapter(LIVE)
    after = deploy(infra)
    assert after.revision_digests["rev19"] == NEW_DIGEST
    assert after.revision_digests["rev18"] == LIVE.revision_digests["rev18"]
    assert after.available_revisions == (*LIVE.available_revisions, "rev19")


def test_mock_deploy_bumps_the_resource_version_and_marks_replicas_ready():
    not_ready = LIVE.model_copy(update={"ready_replicas": 1})
    after = deploy(MockInfrastructureAdapter(not_ready))
    assert after.resource_version == "4712"
    assert (after.ready_replicas, after.desired_replicas) == (3, 3)


def test_mock_deploy_clears_any_canary():
    canary = LIVE.model_copy(update={"canary_percent": 20, "canary_digest": NEW_DIGEST, "canary_revision": "rev19"})
    after = deploy(MockInfrastructureAdapter(canary))
    assert (after.canary_percent, after.canary_digest, after.canary_revision) == (None, None, None)


def test_mock_deploy_lists_an_already_known_revision_only_once():
    known = LIVE.model_copy(
        update={
            "available_revisions": (*LIVE.available_revisions, "rev19"),
            "revision_digests": {**LIVE.revision_digests, "rev19": NEW_DIGEST},
        }
    )
    after = deploy(MockInfrastructureAdapter(known))
    assert after.available_revisions.count("rev19") == 1
    assert after.revision == "rev19"


def test_mock_deploy_is_counted_and_logged_as_one_mutation():
    infra = MockInfrastructureAdapter(LIVE)
    deploy(infra, token=3)
    assert infra.mutations == 1
    assert infra.calls == ("deploy_image",)
    assert infra.mutation_log == (MutationRecord("deploy_image", KEY, "rev19", 3),)


def test_mock_deploy_applies_a_crashloop_override():
    infra = MockInfrastructureAdapter(LIVE, rollout_override={"ready_replicas": 0})
    after = deploy(infra)
    assert (after.revision, after.ready_replicas, after.desired_replicas) == ("rev19", 0, 3)
    assert infra.mutations == 1


def test_mock_deploy_accepts_a_digest_present_in_the_registry():
    infra = MockInfrastructureAdapter(LIVE, image_registry=KNOWN_DIGESTS | {NEW_DIGEST})
    assert deploy(infra).image_digest == NEW_DIGEST


# --------------------------------------------------------------------------
# Adaptateur simulé : refus (aucune mutation)
# --------------------------------------------------------------------------
def assert_refused(infra, exc_type, **kw):
    with pytest.raises(exc_type) as caught:
        deploy(infra, **kw)
    assert infra.mutations == 0
    assert infra.state == LIVE
    return caught.value


def test_mock_deploy_refuses_an_unknown_target():
    other = Target(env="staging", namespace="mlops", deployment="other-api", revision="rev19")
    assert_refused(MockInfrastructureAdapter(LIVE), TargetNotFoundError, target=other)


def test_mock_deploy_refuses_a_changed_uid():
    assert_refused(MockInfrastructureAdapter(LIVE), PreconditionFailedError, uid="uid-replaced-0002")


def test_mock_deploy_refuses_a_changed_resource_version():
    assert_refused(MockInfrastructureAdapter(LIVE), PreconditionFailedError, rv="9999")


def test_mock_deploy_skips_the_resource_version_check_when_none_is_expected():
    assert deploy(MockInfrastructureAdapter(LIVE), rv=None).revision == "rev19"


def test_mock_deploy_refuses_a_digest_unknown_to_the_registry():
    infra = MockInfrastructureAdapter(LIVE, image_registry=KNOWN_DIGESTS)
    err = assert_refused(infra, ImageNotFoundError)
    assert isinstance(err, PreconditionFailedError)


def test_mock_deploy_refuses_a_revision_already_bound_to_another_digest():
    bound = LIVE.model_copy(update={"revision_digests": {**LIVE.revision_digests, "rev19": OTHER_DIGEST}})
    infra = MockInfrastructureAdapter(bound)
    with pytest.raises(PreconditionFailedError):
        deploy(infra)
    assert infra.mutations == 0
    assert infra.state == bound


def test_mock_deploy_accepts_a_revision_already_bound_to_the_same_digest():
    bound = LIVE.model_copy(update={"revision_digests": {**LIVE.revision_digests, "rev19": NEW_DIGEST}})
    assert deploy(MockInfrastructureAdapter(bound)).image_digest == NEW_DIGEST


def test_mock_deploy_checks_the_fencing_token_before_the_uid():
    infra = MockInfrastructureAdapter(LIVE)
    with pytest.raises(PreconditionFailedError):
        deploy(infra, token=5, uid="uid-replaced-0002")
    with pytest.raises(StaleFencingTokenError):
        deploy(infra, token=4, uid="uid-replaced-0002")
    assert infra.mutations == 0


def test_mock_deploy_checks_the_resource_version_before_the_registry():
    infra = MockInfrastructureAdapter(LIVE, image_registry=KNOWN_DIGESTS)
    err = assert_refused(infra, PreconditionFailedError, rv="9999")
    assert not isinstance(err, ImageNotFoundError)


def test_mock_deploy_rejects_a_token_older_than_a_previous_write():
    infra = MockInfrastructureAdapter(LIVE)
    infra.restore_revision(
        Target(env="staging", namespace="mlops", deployment="prediction-api", revision="rev17"),
        "rev17",
        fencing_token=5,
        expected_resource_version="4711",
        expected_digest=LIVE.revision_digests["rev17"],
    )
    after_restore = infra.state
    with pytest.raises(StaleFencingTokenError):
        deploy(infra, token=4, rv=after_restore.resource_version)
    assert (infra.mutations, infra.state) == (1, after_restore)


def test_mock_deploy_honours_the_failure_injections():
    before = MockInfrastructureAdapter(LIVE, fail_before=transient())
    with pytest.raises(InfraTransientError):
        deploy(before)
    assert (before.mutations, before.calls) == (0, ("deploy_image",))

    after = MockInfrastructureAdapter(LIVE, fail_after=InfraUncertainError("timeout"))
    with pytest.raises(InfraUncertainError):
        deploy(after)
    assert after.mutations == 1

    once = MockInfrastructureAdapter(LIVE, fail_on={1: transient()})
    with pytest.raises(InfraTransientError):
        deploy(once)
    assert deploy(once).revision == "rev19"
    assert once.mutations == 1


# --------------------------------------------------------------------------
# Schémas : DeployImageAction, DeploymentReceipt, PlaybookOutcome
# --------------------------------------------------------------------------
def test_deploy_action_derived_from_auth_valid_is_valid(make_deploy_action):
    action = make_deploy_action()
    assert action.action_type == "DEPLOY_IMAGE"
    assert (action.playbook_id, action.target.revision, action.image_digest) == ("deploy_image", "rev19", NEW_DIGEST)
    assert (action.expected_uid, action.expected_current_revision) == (LIVE.uid, "rev18")


def test_deploy_action_must_target_a_new_revision(make_deploy_action):
    with pytest.raises(ValueError):
        make_deploy_action(target={**load_fixture("AUTH_VALID").approved_action.target.model_dump(), "revision": "rev18"})


def test_deploy_action_requires_the_expected_uid(make_action):
    with pytest.raises(ValueError):
        make_action("AUTH_VALID", drop=(*DEPLOY_DROP, "expected_uid"), **{k: v for k, v in deploy_overrides().items() if k != "expected_uid"})


def receipt_kwargs(**kw):
    base = {
        "receipt_id": "DP-ACT-008-1",
        "action_id": "ACT-008",
        "target": TARGET19,
        "before_revision": "rev18",
        "after_revision": "rev19",
        "before_digest": LIVE.image_digest,
        "after_digest": NEW_DIGEST,
        "expected_digest": NEW_DIGEST,
        "uid": LIVE.uid,
        "ready_replicas": 3,
        "desired_replicas": 3,
        "resource_version_after": "4712",
        "fencing_token": 1,
        "attempts": 1,
        "duration_s": 0.0,
    }
    return {**base, **kw}


def test_deployment_receipt_accepts_a_complete_receipt():
    receipt = DeploymentReceipt(**receipt_kwargs())
    assert (receipt.receipt_id, receipt.attempts, receipt.uid) == ("DP-ACT-008-1", 1, LIVE.uid)


def test_deployment_receipt_optional_observations_may_be_absent():
    receipt = DeploymentReceipt(
        **receipt_kwargs(
            before_revision=None, after_revision=None, before_digest=None, after_digest=None,
            ready_replicas=None, desired_replicas=None, resource_version_after=None,
        )
    )
    assert receipt.after_digest is None


def test_deployment_receipt_is_frozen_and_forbids_extra_fields():
    receipt = DeploymentReceipt(**receipt_kwargs())
    with pytest.raises(ValidationError):
        receipt.attempts = 2  # type: ignore[misc]
    with pytest.raises(ValidationError):
        DeploymentReceipt(**receipt_kwargs(extra=1))


@pytest.mark.parametrize(
    "bad",
    [
        {"fencing_token": 0},
        {"attempts": 0},
        {"attempts": True},
        {"duration_s": -0.1},
        {"expected_digest": "latest"},
        {"after_digest": "sha256:XYZ"},
        {"receipt_id": "../x"},
    ],
    ids=["token-0", "attempts-0", "attempts-bool", "duration-neg", "digest-tag", "digest-bad", "id-path"],
)
def test_deployment_receipt_rejects_invalid_values(bad):
    with pytest.raises(ValidationError):
        DeploymentReceipt(**receipt_kwargs(**bad))


def test_playbook_outcome_has_no_deployment_receipt_by_default():
    out = PlaybookOutcome(applied=False, reason_code=None, before_revision=None, after_revision=None)
    assert out.deployment_receipt is None


# --------------------------------------------------------------------------
# Registre et playbook deploy_image
# --------------------------------------------------------------------------
def test_registry_exposes_deploy_image():
    spec = REGISTRY["deploy_image"]
    assert spec.action_type == ActionType.DEPLOY_IMAGE
    assert spec.allowed_params == frozenset()
    assert spec.run is deploy_image


def test_deploy_image_is_allowed_only_for_its_action_type():
    assert is_allowed("deploy_image", ActionType.DEPLOY_IMAGE) is True
    assert is_allowed("deploy_image", ActionType.ROLLBACK_DEPLOYMENT) is False
    assert is_allowed("deploy_image", ActionType.DEPLOY_IMAGE, {"force": True}) is False
    assert is_allowed("rollback_deployment", ActionType.DEPLOY_IMAGE) is False


def test_playbook_deploys_with_a_single_write_and_reports_the_proof(make_deploy_action):
    action, infra = make_deploy_action(), MockInfrastructureAdapter(LIVE)
    out = deploy_image(action, LIVE, infra, 7)
    assert out.applied is True
    assert out.reason_code is None
    assert (out.before_revision, out.after_revision) == ("rev18", "rev19")
    assert out.evidence_ids == ("MUT-7", "DP-ACT-008-7")
    assert infra.calls == ("deploy_image",)
    assert infra.mutation_log == (MutationRecord("deploy_image", KEY, "rev19", 7),)


def test_playbook_receipt_describes_what_the_deployment_produced(make_deploy_action):
    out = deploy_image(make_deploy_action(), LIVE, MockInfrastructureAdapter(LIVE), 7)
    receipt = out.deployment_receipt
    assert receipt is not None
    assert (receipt.receipt_id, receipt.action_id, receipt.target.revision) == ("DP-ACT-008-7", "ACT-008", "rev19")
    assert (receipt.before_revision, receipt.after_revision) == ("rev18", "rev19")
    assert (receipt.before_digest, receipt.after_digest, receipt.expected_digest) == (LIVE.image_digest, NEW_DIGEST, NEW_DIGEST)
    assert (receipt.uid, receipt.resource_version_after, receipt.fencing_token) == (LIVE.uid, "4712", 7)
    assert (receipt.ready_replicas, receipt.desired_replicas, receipt.attempts) == (3, 3, 1)
    assert receipt.duration_s >= 0


def test_playbook_passes_the_pinned_resource_version_and_uid_to_the_write(make_deploy_action):
    stale_rv = make_deploy_action(expected_resource_version="9999")
    infra = MockInfrastructureAdapter(LIVE)
    with pytest.raises(PreconditionFailedError):
        deploy_image(stale_rv, LIVE, infra, 1)
    other_uid = make_deploy_action(expected_uid="uid-replaced-0002")
    with pytest.raises(PreconditionFailedError):
        deploy_image(other_uid, LIVE, infra, 1)
    assert infra.mutations == 0


@pytest.mark.parametrize(
    "error",
    [transient(), InfraUncertainError("timeout"), AccessDeniedError("refusé", status_code=403), ImageNotFoundError("digest")],
    ids=["transient", "uncertain", "403", "image-404"],
)
def test_playbook_without_a_retrier_lets_errors_through_after_one_attempt(make_deploy_action, error):
    infra = MockInfrastructureAdapter(LIVE, fail_before=error)
    with pytest.raises(type(error)):
        deploy_image(make_deploy_action(), LIVE, infra, 1)
    assert infra.calls == ("deploy_image",)


def test_playbook_context_has_no_retrier_by_default(clock):
    ctx = PlaybookContext(clock=clock, metrics=None, deadline=clock.now(), lock_alive=lambda: True)
    assert ctx.retrier is None


def test_playbook_retries_a_transient_error_through_the_context_retrier(make_deploy_action, clock):
    retrier = Retrier(
        clock, FixedJitter(0.0), RetryPolicy(), deadline=clock.now() + timedelta(seconds=300),
        guard=lambda: None, action_id="ACT-008", fencing_token=7,
    )
    ctx = PlaybookContext(
        clock=clock, metrics=None, deadline=clock.now() + timedelta(seconds=300), lock_alive=lambda: True,
        retrier=retrier,
    )
    infra = MockInfrastructureAdapter(LIVE, fail_on={1: transient()})
    out = deploy_image(make_deploy_action(), LIVE, infra, 7, ctx=ctx)
    assert out.applied is True
    assert (infra.mutations, infra.calls.count("deploy_image"), clock.sleeps) == (1, 2, [0.5])
    assert out.deployment_receipt.attempts == 2
    assert [r.fencing_token for r in infra.mutation_log] == [7]


# --------------------------------------------------------------------------
# Porte S01
# --------------------------------------------------------------------------
def test_gate_issues_a_permit_for_a_valid_deploy(make_deploy_action, clock):
    out = authorize(make_deploy_action(), LIVE, FakePolicyService(), clock)
    assert isinstance(out, ExecutionPermit)


def test_gate_refuses_a_deploy_under_another_playbook_id(make_deploy_action, clock):
    out = authorize(make_deploy_action(playbook_id="rollback_deployment"), LIVE, FakePolicyService(), clock)
    assert isinstance(out, Refusal)
    assert out.detail is GateCheck.PLAYBOOK_NOT_ALLOWED


def test_gate_refuses_a_revision_already_bound_to_another_digest(make_deploy_action, clock):
    bound = LIVE.model_copy(update={"revision_digests": {**LIVE.revision_digests, "rev19": OTHER_DIGEST}})
    out = authorize(make_deploy_action(), bound, FakePolicyService(), clock)
    assert isinstance(out, Refusal)
    assert (out.status, out.reason_code, out.detail) == (
        OS.STALE_TARGET, RC.STALE_TARGET, GateCheck.PINNED_DIGEST_MISMATCH,
    )


def test_gate_accepts_a_revision_already_bound_to_the_same_digest(make_deploy_action, clock):
    bound = LIVE.model_copy(update={"revision_digests": {**LIVE.revision_digests, "rev19": NEW_DIGEST}})
    assert isinstance(authorize(make_deploy_action(), bound, FakePolicyService(), clock), ExecutionPermit)


def test_gate_refuses_a_changed_uid_as_stale(make_deploy_action, clock):
    replaced = LIVE.model_copy(update={"uid": "uid-replaced-0002"})
    out = authorize(make_deploy_action(), replaced, FakePolicyService(), clock)
    assert isinstance(out, Refusal)
    assert (out.status, out.detail) == (OS.STALE_TARGET, GateCheck.UID_CHANGED)


# --------------------------------------------------------------------------
# Exécuteur : succès
# --------------------------------------------------------------------------
def test_executor_deploy_is_recovered_with_one_mutation(make_deploy_env):
    env = make_deploy_env(verdict=RV.RECOVERED)
    result = env.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.RECOVERED, None, RV.RECOVERED)
    assert result.audit_status is AuditStatus.DELIVERED
    assert (result.before_revision, result.after_revision) == ("rev18", "rev19")


def test_executor_deploy_writes_once_with_the_preflight_token(make_deploy_env):
    env = make_deploy_env(verdict=RV.RECOVERED)
    env.execute()
    assert env.infra.mutation_log == (MutationRecord("deploy_image", KEY, "rev19", 1),)
    assert env.infra.state.image_digest == NEW_DIGEST
    assert env.infra.calls.count("deploy_image") == 1


def test_executor_deploy_chains_the_mutation_and_deployment_proofs(make_deploy_env):
    result = make_deploy_env(verdict=RV.RECOVERED).execute()
    assert result.evidence_ids[:2] == ("MUT-1", "DP-ACT-008-1")


def test_executor_deploy_is_judged_against_the_new_revision_and_digest(make_deploy_env):
    env = make_deploy_env(verdict=RV.RECOVERED)
    env.execute()
    verifier = env.extras["verifier"]
    ((action, after, revision, digest),) = verifier.state_seen
    assert (revision, digest) == ("rev19", NEW_DIGEST)
    assert (after.revision, after.image_digest) == ("rev19", NEW_DIGEST)
    assert action.action_id == "ACT-008"
    assert verifier.seen == []


def test_executor_deploy_state_path_goes_through_verifying_to_recovered(make_deploy_env):
    env = make_deploy_env(verdict=RV.RECOVERED)
    env.execute()
    assert env.store.events(OP)[-2:] == [(OS.RUNNING, OS.VERIFYING), (OS.VERIFYING, OS.RECOVERED)]


def test_executor_deploy_is_proven_by_the_real_s05(make_deploy_env):
    env = make_deploy_env(health=True)
    result = env.execute()
    assert (result.status, result.verdict) == (OS.RECOVERED, RV.RECOVERED)
    assert {"MUT-1", "DP-ACT-008-1", "READY-OK", "DIGEST-OK"} <= set(result.evidence_ids)
    assert env.extras["prometheus"].calls == ((KEY, 30),) * 3
    assert env.clock.sleeps == [30, 30, 30, 30]


def test_executor_deploy_payload_is_accepted_from_json(make_deploy_env):
    env = make_deploy_env(verdict=RV.RECOVERED)
    result = env.executor.execute_payload(env.action.model_dump(mode="json"))
    assert result.status is OS.RECOVERED


def test_executor_deploy_replay_returns_the_stored_result_without_a_new_write(make_deploy_env):
    env = make_deploy_env(verdict=RV.RECOVERED)
    first = env.execute()
    assert env.execute() == first
    assert env.infra.mutations == 1


def test_executor_deploy_is_refused_without_a_valid_authorization(make_deploy_env):
    env = make_deploy_env(verdict=RV.RECOVERED, policy_mode="revoked")
    result = env.execute()
    assert result.status is OS.DENIED
    assert env.infra.mutations == 0


# --------------------------------------------------------------------------
# Exécuteur : 503 une fois puis succès = un seul effet (S08 + EV-012)
# --------------------------------------------------------------------------
def test_executor_deploy_503_once_then_success_has_a_single_effect(make_deploy_env):
    infra = MockInfrastructureAdapter(LIVE, fail_on={1: transient()})
    env = make_deploy_env(infra=infra, verdict=RV.RECOVERED, rng=FixedJitter(0.0), max_duration_s=300)
    result = env.execute()
    assert result.status is OS.RECOVERED
    assert infra.mutations == 1
    assert infra.calls.count("deploy_image") == 2
    assert env.clock.sleeps == [0.5]
    assert [r.fencing_token for r in infra.mutation_log] == [1]


def test_executor_deploy_503_once_then_success_traces_the_retry(make_deploy_env):
    infra = MockInfrastructureAdapter(LIVE, fail_on={1: transient()})
    env = make_deploy_env(infra=infra, verdict=RV.RECOVERED, rng=FixedJitter(0.0), max_duration_s=300)
    result = env.execute()
    assert result.evidence_ids[:2] == ("MUT-1", "DP-ACT-008-1")
    assert len([e for e in result.evidence_ids if e.startswith("RTY-")]) == 1


def test_executor_deploy_persistent_503_is_retry_exhausted_with_no_effect(make_deploy_env):
    infra = MockInfrastructureAdapter(LIVE, fail_before=transient())
    env = make_deploy_env(infra=infra, verdict=RV.RECOVERED, rng=FixedJitter(0.0), max_duration_s=300)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.RETRY_EXHAUSTED)
    assert (infra.calls.count("deploy_image"), infra.mutations, env.clock.sleeps) == (3, 0, [0.5, 1.0])


# --------------------------------------------------------------------------
# Exécuteur : digest inconnu (S08)
# --------------------------------------------------------------------------
@pytest.fixture
def unknown_digest(make_deploy_env):
    infra = MockInfrastructureAdapter(LIVE, image_registry=KNOWN_DIGESTS)
    return make_deploy_env(infra=infra, verdict=RV.RECOVERED, rng=FixedJitter(0.0), max_duration_s=300)


def test_executor_unknown_digest_is_escalated_as_no_target(unknown_digest):
    result = unknown_digest.execute()
    assert (result.status, result.reason_code, result.verdict) == (OS.ESCALATED, RC.NO_TARGET, None)
    assert result.audit_status is AuditStatus.DELIVERED


def test_executor_unknown_digest_leaves_an_image_not_found_proof(unknown_digest):
    assert "IMAGE-NOT-FOUND" in unknown_digest.execute().evidence_ids


def test_executor_unknown_digest_mutates_nothing_and_is_not_retried(unknown_digest):
    unknown_digest.execute()
    assert unknown_digest.infra.mutations == 0
    assert unknown_digest.infra.calls.count("deploy_image") == 1
    assert unknown_digest.clock.sleeps == []
    assert unknown_digest.infra.state == LIVE


def test_executor_unknown_digest_goes_running_failed_escalated(unknown_digest):
    unknown_digest.execute()
    assert unknown_digest.store.events(OP)[-2:] == [(OS.RUNNING, OS.FAILED), (OS.FAILED, OS.ESCALATED)]


# --------------------------------------------------------------------------
# Exécuteur : crashloop (S08)
# --------------------------------------------------------------------------
@pytest.fixture
def crashloop(make_deploy_env):
    infra = MockInfrastructureAdapter(LIVE, rollout_override={"ready_replicas": 0})
    return make_deploy_env(infra=infra, health=True)


def test_executor_crashloop_is_failed_then_escalated(crashloop):
    result = crashloop.execute()
    assert (result.status, result.verdict) == (OS.ESCALATED, RV.FAILED)
    assert "READY-FAIL" in result.evidence_ids
    assert crashloop.store.events(OP)[-2:] == [(OS.VERIFYING, OS.FAILED), (OS.FAILED, OS.ESCALATED)]


def test_executor_crashloop_is_never_compensated_nor_rolled_back(crashloop):
    crashloop.execute()
    assert crashloop.infra.mutations == 1
    assert crashloop.infra.calls.count("deploy_image") == 1
    assert "restore_revision" not in crashloop.infra.calls
    assert all(src is not OS.COMPENSATING and dst is not OS.COMPENSATING for src, dst in crashloop.store.events(OP))


def test_executor_crashloop_reads_no_metric_and_never_waits(crashloop):
    crashloop.execute()
    assert crashloop.extras["prometheus"].calls == ()
    assert crashloop.clock.sleeps == []


# --------------------------------------------------------------------------
# Exécuteur : UID obsolète (S08)
# --------------------------------------------------------------------------
def test_executor_uid_changed_before_the_gate_is_stale_with_no_write(make_deploy_env):
    replaced = LIVE.model_copy(update={"uid": "uid-replaced-0002"})
    env = make_deploy_env(infra=MockInfrastructureAdapter(replaced), verdict=RV.RECOVERED)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.STALE_TARGET, RC.STALE_TARGET)
    assert "GATE-UID_CHANGED" in result.evidence_ids
    assert env.infra.mutations == 0
    assert "deploy_image" not in env.infra.calls


def test_executor_uid_changed_at_write_time_is_a_permanent_denial(make_deploy_env):
    infra = HookedInfra(LIVE)
    infra.on_deploy = lambda: infra.set_live(infra.state.model_copy(update={"uid": "uid-replaced-0002"}))
    env = make_deploy_env(infra=infra, verdict=RV.RECOVERED, rng=FixedJitter(0.0), max_duration_s=300)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.DENIED)
    assert infra.mutations == 0
    assert infra.calls.count("deploy_image") == 1
    assert env.clock.sleeps == []
    assert env.store.events(OP)[-2:] == [(OS.RUNNING, OS.FAILED), (OS.FAILED, OS.ESCALATED)]


def test_executor_digest_known_for_another_content_is_stale_with_no_write(make_deploy_env):
    bound = LIVE.model_copy(update={"revision_digests": {**LIVE.revision_digests, "rev19": OTHER_DIGEST}})
    env = make_deploy_env(infra=MockInfrastructureAdapter(bound), verdict=RV.RECOVERED)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.STALE_TARGET, RC.STALE_TARGET)
    assert "GATE-PINNED_DIGEST_MISMATCH" in result.evidence_ids
    assert env.infra.mutations == 0


# --------------------------------------------------------------------------
# Exécuteur : EV-011 / EV-013 rappelés sur deploy_image
# --------------------------------------------------------------------------
def test_executor_deploy_timeout_is_unknown_reconcile_first_without_retry(make_deploy_env):
    infra = MockInfrastructureAdapter(LIVE, fail_after=InfraUncertainError("timeout"))
    env = make_deploy_env(infra=infra, verdict=RV.RECOVERED, rng=FixedJitter(0.0), max_duration_s=300)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.UNKNOWN, RC.RECONCILE_FIRST)
    assert (infra.calls.count("deploy_image"), infra.mutations, env.clock.sleeps) == (1, 1, [])
    assert env.execute() == result
    assert infra.calls.count("deploy_image") == 1


@pytest.mark.parametrize("status", [401, 403])
def test_executor_deploy_access_denied_is_escalated_after_one_attempt(make_deploy_env, status):
    infra = MockInfrastructureAdapter(LIVE, fail_before=AccessDeniedError("refusé", status_code=status))
    env = make_deploy_env(infra=infra, verdict=RV.RECOVERED, rng=FixedJitter(0.0), max_duration_s=300)
    result = env.execute()
    assert (result.status, result.reason_code) == (OS.ESCALATED, RC.DENIED)
    assert "INFRA-ACCESS-DENIED" in result.evidence_ids
    assert (infra.calls.count("deploy_image"), infra.mutations, env.clock.sleeps) == (1, 0, [])


def test_executor_deploy_lock_is_released_after_every_outcome(make_deploy_env):
    env = make_deploy_env(infra=MockInfrastructureAdapter(LIVE, image_registry=KNOWN_DIGESTS), verdict=RV.RECOVERED)
    env.execute()
    assert not env.store.check_token(target_key(env.action.target), 1, env.clock.now())
