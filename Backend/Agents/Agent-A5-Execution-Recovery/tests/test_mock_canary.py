"""``MockInfrastructureAdapter.set_traffic`` (port ``InfraAdapter``, Phase 4) — phase RED.

Soutien d'EV-022..EV-025 : le palier est une mutation comptée (``mutations``,
``mutation_log`` avec ``percent``), fencée, conditionnée par la ``resourceVersion``
et par le digest ; la promotion (100 %) change la version stable, le palier 0 retire
le canary sans toucher au stable. Pannes : ``fail_on`` (avant) et ``fail_after_on`` (après),
indexées sur le k-ième appel mutant (``restore_revision`` et ``set_traffic`` confondus).
"""

from __future__ import annotations

import pytest

from a5.adapters.base import (
    InfraPermanentError,
    InfraUncertainError,
    PreconditionFailedError,
    StaleFencingTokenError,
    TargetNotFoundError,
)
from a5.adapters.mock import MockInfrastructureAdapter
from a5.schemas import Target

NEW_DIGEST = "sha256:" + "1" * 64
OTHER_DIGEST = "sha256:" + "2" * 64
TARGET = Target(env="staging", namespace="mlops", deployment="prediction-api", revision="rev19")
OTHER_TARGET = Target(env="staging", namespace="mlops", deployment="other-api", revision="rev19")


@pytest.fixture
def infra(canary_live):
    return MockInfrastructureAdapter(canary_live)


def traffic(infra, percent, *, token=1, digest=NEW_DIGEST, rv="auto", target=TARGET):
    expected = infra.state.resource_version if rv == "auto" else rv
    return infra.set_traffic(target, percent, image_digest=digest, fencing_token=token, expected_resource_version=expected)


# --------------------------------------------------------------------------
# Paliers 1..99
# --------------------------------------------------------------------------
def test_partial_step_sets_the_three_canary_fields(infra):
    out = traffic(infra, 5)
    assert (out.canary_percent, out.canary_digest, out.canary_revision) == (5, NEW_DIGEST, "rev19")
    assert infra.state == out


def test_partial_step_leaves_the_stable_version_untouched(infra, canary_live):
    traffic(infra, 5)
    s = infra.state
    assert (s.revision, s.image_digest) == (canary_live.revision, canary_live.image_digest)
    assert s.available_revisions == canary_live.available_revisions
    assert s.revision_digests == canary_live.revision_digests


def test_partial_step_bumps_the_resource_version_and_readiness(infra):
    out = traffic(infra, 5)
    assert out.resource_version == "4712"
    assert out.ready_replicas == out.desired_replicas == 3


def test_partial_step_is_one_counted_mutation_with_percent(infra):
    traffic(infra, 5, token=3)
    assert infra.mutations == 1
    (rec,) = infra.mutation_log
    assert (rec.method, rec.revision, rec.percent, rec.fencing_token) == ("set_traffic", "rev19", 5, 3)
    assert infra.calls == ("set_traffic",)


def test_next_partial_step_replaces_the_percent(infra):
    traffic(infra, 5)
    out = traffic(infra, 20)
    assert (out.canary_percent, out.resource_version) == (20, "4713")
    assert [r.percent for r in infra.mutation_log] == [5, 20]


def test_restore_revision_records_no_percent(infra):
    infra.restore_revision(TARGET, "rev17", fencing_token=1, expected_resource_version="4711", expected_digest=None)
    assert infra.mutation_log[0].percent is None


# --------------------------------------------------------------------------
# Promotion (100 %) et retrait (0 %)
# --------------------------------------------------------------------------
def test_promotion_makes_the_canary_the_stable_version(infra):
    traffic(infra, 5)
    out = traffic(infra, 100)
    assert (out.revision, out.image_digest) == ("rev19", NEW_DIGEST)
    assert out.revision_digests["rev19"] == NEW_DIGEST
    assert (out.canary_percent, out.canary_digest, out.canary_revision) == (None, None, None)


def test_promotion_registers_the_revision_once(infra):
    traffic(infra, 5)
    traffic(infra, 100)
    assert infra.state.available_revisions.count("rev19") == 1


def test_promotion_directly_at_100_is_allowed(infra):
    out = traffic(infra, 100)
    assert (out.revision, out.canary_percent, out.resource_version) == ("rev19", None, "4712")
    assert infra.mutations == 1


def test_promotion_keeps_the_digests_of_the_other_revisions(infra, canary_live):
    traffic(infra, 100)
    for rev, digest in canary_live.revision_digests.items():
        assert infra.state.revision_digests[rev] == digest


def test_promotion_makes_all_replicas_ready(infra):
    assert traffic(infra, 100).ready_replicas == 3


def test_promotion_honours_the_rollout_override(canary_live):
    """Readiness trompeuse injectée : le 100 % produit l'état truqué, la vérification S05 tranchera."""
    bad = "sha256:" + "d" * 64
    infra = MockInfrastructureAdapter(canary_live, rollout_override={"image_digest": bad, "ready_replicas": 1})
    out = traffic(infra, 100)
    assert (out.image_digest, out.ready_replicas) == (bad, 1)


def test_zero_percent_removes_the_canary_and_keeps_the_stable_version(infra, canary_live):
    traffic(infra, 20)
    out = traffic(infra, 0)
    assert (out.canary_percent, out.canary_digest, out.canary_revision) == (None, None, None)
    assert (out.revision, out.image_digest) == (canary_live.revision, canary_live.image_digest)
    assert out.resource_version == "4713"
    assert [r.percent for r in infra.mutation_log] == [20, 0]


def test_zero_percent_without_a_canary_in_progress_is_refused(infra):
    with pytest.raises(PreconditionFailedError):
        traffic(infra, 0)
    assert infra.mutations == 0
    assert infra.state.resource_version == "4711"


# --------------------------------------------------------------------------
# Préconditions : cible, fencing, resourceVersion, digest
# --------------------------------------------------------------------------
def test_unknown_target_is_refused_without_mutation(infra):
    with pytest.raises(TargetNotFoundError):
        traffic(infra, 5, target=OTHER_TARGET)
    assert infra.mutations == 0


def test_stale_fencing_token_is_refused_without_mutation(infra):
    traffic(infra, 5, token=5)
    with pytest.raises(StaleFencingTokenError):
        traffic(infra, 20, token=4)
    assert infra.mutations == 1
    assert infra.state.canary_percent == 5


def test_fencing_is_shared_with_restore_revision(infra):
    infra.restore_revision(TARGET, "rev17", fencing_token=5, expected_resource_version=None, expected_digest=None)
    with pytest.raises(StaleFencingTokenError):
        traffic(infra, 5, token=4)
    assert infra.mutations == 1


def test_same_token_may_chain_steps(infra):
    traffic(infra, 5, token=2)
    traffic(infra, 20, token=2)
    assert infra.mutations == 2


def test_wrong_resource_version_is_refused_without_mutation(infra):
    with pytest.raises(PreconditionFailedError):
        traffic(infra, 5, rv="9999")
    assert infra.mutations == 0
    assert infra.state.canary_percent is None


def test_missing_expected_resource_version_skips_the_check(infra):
    assert traffic(infra, 5, rv=None).canary_percent == 5


def test_unknown_digest_is_refused_when_a_registry_is_configured(canary_live):
    infra = MockInfrastructureAdapter(canary_live, image_registry={OTHER_DIGEST})
    with pytest.raises(PreconditionFailedError):
        traffic(infra, 5)
    assert infra.mutations == 0
    assert infra.state.canary_percent is None


def test_known_digest_is_accepted_when_a_registry_is_configured(canary_live):
    infra = MockInfrastructureAdapter(canary_live, image_registry={NEW_DIGEST})
    assert traffic(infra, 5).canary_digest == NEW_DIGEST


def test_any_digest_is_accepted_without_a_registry(infra):
    assert traffic(infra, 5, digest=OTHER_DIGEST).canary_digest == OTHER_DIGEST


def test_another_digest_is_refused_while_a_canary_is_in_progress(infra):
    traffic(infra, 5)
    with pytest.raises(PreconditionFailedError):
        traffic(infra, 20, digest=OTHER_DIGEST)
    assert infra.mutations == 1
    assert infra.state.canary_digest == NEW_DIGEST


def test_precondition_errors_are_permanent_errors(infra):
    with pytest.raises(InfraPermanentError):
        traffic(infra, 5, rv="9999")


# --------------------------------------------------------------------------
# restore_revision retire le canary
# --------------------------------------------------------------------------
def test_restore_revision_clears_the_canary(infra):
    traffic(infra, 20)
    out = infra.restore_revision(
        TARGET, "rev17", fencing_token=1, expected_resource_version=infra.state.resource_version, expected_digest=None
    )
    assert (out.canary_percent, out.canary_digest, out.canary_revision) == (None, None, None)
    assert out.revision == "rev17"


# --------------------------------------------------------------------------
# Pannes injectables
# --------------------------------------------------------------------------
def test_fail_before_applies_to_set_traffic_without_mutation(canary_live):
    infra = MockInfrastructureAdapter(canary_live, fail_before=InfraPermanentError("down"))
    with pytest.raises(InfraPermanentError):
        traffic(infra, 5)
    assert infra.mutations == 0


def test_fail_before_wins_over_an_unknown_target(canary_live):
    infra = MockInfrastructureAdapter(canary_live, fail_before=InfraUncertainError("net"))
    with pytest.raises(InfraUncertainError):
        traffic(infra, 5, target=OTHER_TARGET)


def test_fail_on_raises_before_applying_the_kth_mutating_call(canary_live):
    infra = MockInfrastructureAdapter(canary_live, fail_on={2: InfraPermanentError("k2")})
    traffic(infra, 5)
    with pytest.raises(InfraPermanentError):
        traffic(infra, 20)
    assert infra.mutations == 1
    assert infra.state.canary_percent == 5


def test_fail_on_is_one_shot_and_the_next_call_applies(canary_live):
    infra = MockInfrastructureAdapter(canary_live, fail_on={2: InfraPermanentError("k2")})
    traffic(infra, 5)
    with pytest.raises(InfraPermanentError):
        traffic(infra, 20)
    traffic(infra, 20)
    assert [r.percent for r in infra.mutation_log] == [5, 20]


def test_fail_on_counts_restore_revision_and_set_traffic_together(canary_live):
    infra = MockInfrastructureAdapter(canary_live, fail_on={2: InfraPermanentError("k2")})
    infra.restore_revision(TARGET, "rev17", fencing_token=1, expected_resource_version="4711", expected_digest=None)
    with pytest.raises(InfraPermanentError):
        traffic(infra, 5)
    assert infra.mutations == 1


def test_fail_on_first_call_blocks_the_first_step(canary_live):
    infra = MockInfrastructureAdapter(canary_live, fail_on={1: InfraPermanentError("k1")})
    with pytest.raises(InfraPermanentError):
        traffic(infra, 5)
    assert infra.mutations == 0


def test_fail_after_on_applies_then_raises(canary_live):
    infra = MockInfrastructureAdapter(canary_live, fail_after_on={1: InfraUncertainError("lost reply")})
    with pytest.raises(InfraUncertainError):
        traffic(infra, 5)
    assert infra.mutations == 1
    assert infra.state.canary_percent == 5


def test_fail_after_on_targets_only_the_kth_call(canary_live):
    infra = MockInfrastructureAdapter(canary_live, fail_after_on={2: InfraUncertainError("lost reply")})
    traffic(infra, 5)
    with pytest.raises(InfraUncertainError):
        traffic(infra, 20)
    assert infra.mutations == 2
    assert infra.state.canary_percent == 20


def test_fail_on_and_fail_after_on_do_not_interfere(canary_live):
    infra = MockInfrastructureAdapter(
        canary_live, fail_on={1: InfraPermanentError("before")}, fail_after_on={2: InfraUncertainError("after")}
    )
    with pytest.raises(InfraPermanentError):
        traffic(infra, 5)
    with pytest.raises(InfraUncertainError):
        traffic(infra, 5)
    assert infra.mutations == 1
