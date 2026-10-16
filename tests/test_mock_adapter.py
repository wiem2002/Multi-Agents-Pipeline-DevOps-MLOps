"""Tests de l'adaptateur d'infrastructure simulé (``MockInfrastructureAdapter``) — phase RED."""

from __future__ import annotations

import dataclasses

import pytest

from a5.adapters.base import (
    InfraError,
    InfraPermanentError,
    InfraUncertainError,
    PreconditionFailedError,
    StaleFencingTokenError,
    TargetNotFoundError,
)
from a5.adapters.mock import MockInfrastructureAdapter, MutationRecord
from a5.fixtures import load_fixture
from a5.schemas import Target

LIVE = load_fixture("AUTH_VALID").live_state
TARGET = Target(env="staging", namespace="mlops", deployment="prediction-api", revision="rev17")
KEY = "staging/mlops/prediction-api"


def restore(infra, *, token=1, expected_rv=None, revision="rev17"):
    return infra.restore_revision(
        TARGET, revision, fencing_token=token, expected_resource_version=expected_rv
    )


# --------------------------------------------------------------------------
# Hiérarchie d'erreurs
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("exc", "parent"),
    [
        (InfraPermanentError, InfraError),
        (InfraUncertainError, InfraError),
        (PreconditionFailedError, InfraPermanentError),
        (StaleFencingTokenError, InfraPermanentError),
        (TargetNotFoundError, InfraPermanentError),
    ],
)
def test_error_hierarchy(exc, parent):
    assert issubclass(exc, parent)


def test_uncertain_is_not_permanent():
    assert not issubclass(InfraUncertainError, InfraPermanentError)


# --------------------------------------------------------------------------
# Lecture
# --------------------------------------------------------------------------
def test_read_target_returns_state_without_mutation():
    infra = MockInfrastructureAdapter(LIVE)
    assert infra.read_target(TARGET) == LIVE
    assert infra.mutations == 0
    assert infra.calls == ("read_target",)


@pytest.mark.parametrize(
    "other",
    [
        {"env": "production"},
        {"namespace": "other"},
        {"deployment": "other-api"},
    ],
    ids=["env", "namespace", "deployment"],
)
def test_read_unknown_target_raises(other):
    infra = MockInfrastructureAdapter(LIVE)
    with pytest.raises(TargetNotFoundError):
        infra.read_target(TARGET.model_copy(update=other))


def test_initial_state_property():
    assert MockInfrastructureAdapter(LIVE).state == LIVE


def test_set_live_replaces_state():
    infra = MockInfrastructureAdapter(LIVE)
    newer = LIVE.model_copy(update={"revision": "rev19", "resource_version": "4790"})
    infra.set_live(newer)
    assert infra.read_target(TARGET).revision == "rev19"
    assert infra.mutations == 0


# --------------------------------------------------------------------------
# Mutation
# --------------------------------------------------------------------------
def test_restore_applies_revision_and_bumps_resource_version():
    infra = MockInfrastructureAdapter(LIVE)
    new = restore(infra, token=3)
    assert new.revision == "rev17"
    assert new.resource_version == "4712"
    assert infra.state == new
    assert infra.mutations == 1


def test_restore_logs_the_mutation():
    infra = MockInfrastructureAdapter(LIVE)
    restore(infra, token=3)
    assert infra.mutation_log == (
        MutationRecord(method="restore_revision", target_key=KEY, revision="rev17", fencing_token=3),
    )


def test_mutation_record_is_immutable():
    record = MutationRecord(method="restore_revision", target_key=KEY, revision="rev17", fencing_token=1)
    with pytest.raises((dataclasses.FrozenInstanceError, TypeError, ValueError)):
        record.revision = "rev1"


def test_non_numeric_resource_version_gets_suffix():
    infra = MockInfrastructureAdapter(LIVE.model_copy(update={"resource_version": "abc"}))
    assert restore(infra).resource_version == "abc-1"


def test_calls_record_method_names_in_order():
    infra = MockInfrastructureAdapter(LIVE)
    infra.read_target(TARGET)
    restore(infra)
    infra.read_target(TARGET)
    assert infra.calls == ("read_target", "restore_revision", "read_target")


def test_restore_on_unknown_target_raises_and_does_not_mutate():
    infra = MockInfrastructureAdapter(LIVE)
    with pytest.raises(TargetNotFoundError):
        infra.restore_revision(
            TARGET.model_copy(update={"deployment": "other-api"}),
            "rev17",
            fencing_token=1,
            expected_resource_version=None,
        )
    assert infra.mutations == 0


# --------------------------------------------------------------------------
# Précondition de version et fencing (EV-015)
# --------------------------------------------------------------------------
def test_matching_expected_resource_version_is_accepted():
    infra = MockInfrastructureAdapter(LIVE)
    restore(infra, expected_rv="4711")
    assert infra.mutations == 1


def test_resource_version_mismatch_raises_without_mutation():
    infra = MockInfrastructureAdapter(LIVE)
    with pytest.raises(PreconditionFailedError):
        restore(infra, expected_rv="9999")
    assert infra.mutations == 0
    assert infra.state == LIVE


def test_stale_fencing_token_is_rejected():
    infra = MockInfrastructureAdapter(LIVE)
    restore(infra, token=5)
    with pytest.raises(StaleFencingTokenError):
        restore(infra, token=4)
    assert infra.mutations == 1


def test_equal_fencing_token_is_accepted():
    infra = MockInfrastructureAdapter(LIVE)
    restore(infra, token=5)
    restore(infra, token=5)
    assert infra.mutations == 2


def test_higher_fencing_token_is_accepted():
    infra = MockInfrastructureAdapter(LIVE)
    restore(infra, token=5)
    restore(infra, token=6)
    assert infra.mutations == 2


def test_token_is_recorded_before_precondition_check():
    """Ordre de la spec : le jeton le plus haut est retenu avant la précondition de version."""
    infra = MockInfrastructureAdapter(LIVE)
    with pytest.raises(PreconditionFailedError):
        restore(infra, token=5, expected_rv="9999")
    with pytest.raises(StaleFencingTokenError):
        restore(infra, token=4)
    assert infra.mutations == 0


# --------------------------------------------------------------------------
# Pannes injectées
# --------------------------------------------------------------------------
def test_fail_before_raises_and_counts_nothing():
    boom = InfraUncertainError("avant")
    infra = MockInfrastructureAdapter(LIVE, fail_before=boom)
    with pytest.raises(InfraUncertainError) as info:
        restore(infra)
    assert info.value is boom
    assert infra.mutations == 0
    assert infra.state == LIVE
    assert infra.calls == ("restore_revision",)


def test_fail_after_raises_after_the_mutation_is_counted():
    boom = InfraUncertainError("après")
    infra = MockInfrastructureAdapter(LIVE, fail_after=boom)
    with pytest.raises(InfraUncertainError) as info:
        restore(infra)
    assert info.value is boom
    assert infra.mutations == 1
    assert infra.state.revision == "rev17"


def test_fail_before_wins_over_unknown_target():
    boom = InfraUncertainError("avant")
    infra = MockInfrastructureAdapter(LIVE, fail_before=boom)
    with pytest.raises(InfraUncertainError):
        infra.restore_revision(
            TARGET.model_copy(update={"deployment": "other-api"}),
            "rev17",
            fencing_token=1,
            expected_resource_version=None,
        )


def test_read_target_is_not_affected_by_fail_before():
    infra = MockInfrastructureAdapter(LIVE, fail_before=InfraUncertainError("x"))
    assert infra.read_target(TARGET) == LIVE


# --------------------------------------------------------------------------
# Concurrence
# --------------------------------------------------------------------------
def test_concurrent_restores_do_not_lose_updates(run_concurrently):
    infra = MockInfrastructureAdapter(LIVE)
    run_concurrently([lambda: restore(infra, token=1) for _ in range(8)])
    assert infra.mutations == 8
    assert len(infra.mutation_log) == 8
    assert infra.state.resource_version == str(4711 + 8)
