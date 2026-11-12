"""Tests du port Policy et de son faux — phase RED."""

from __future__ import annotations

import pytest

from a5.policy_client import (
    FakePolicyService,
    PolicyDecision,
    PolicyUnavailableError,
)


def test_decision_values():
    assert {d.value for d in PolicyDecision} == {"VALID", "REVOKED", "UNKNOWN_REF"}


def test_unavailable_error_is_exception():
    assert issubclass(PolicyUnavailableError, Exception)


def test_valid_mode_accepts_known_ref(make_action):
    policy = FakePolicyService()
    assert policy.verify(make_action(approval_ref="AUTH-551")) is PolicyDecision.VALID


@pytest.mark.parametrize("ref", ["AUTH-551", "AUTH-552"])
def test_default_known_refs(make_action, ref):
    assert FakePolicyService(mode="valid").verify(make_action(approval_ref=ref)) is PolicyDecision.VALID


def test_unknown_ref_is_reported(make_action):
    assert FakePolicyService().verify(make_action(approval_ref="AUTH-999")) is PolicyDecision.UNKNOWN_REF


def test_custom_known_refs(make_action):
    policy = FakePolicyService(known_refs=frozenset({"AUTH-777"}))
    assert policy.verify(make_action(approval_ref="AUTH-777")) is PolicyDecision.VALID
    assert policy.verify(make_action(approval_ref="AUTH-551")) is PolicyDecision.UNKNOWN_REF


def test_revoked_mode_revokes_known_ref(make_action):
    policy = FakePolicyService(mode="revoked")
    assert policy.verify(make_action(approval_ref="AUTH-551")) is PolicyDecision.REVOKED


def test_unreachable_mode_raises(make_action):
    policy = FakePolicyService(mode="unreachable")
    with pytest.raises(PolicyUnavailableError):
        policy.verify(make_action())


def test_calls_starts_at_zero():
    assert FakePolicyService().calls == 0


def test_calls_counts_each_verification(make_action):
    policy = FakePolicyService()
    policy.verify(make_action())
    policy.verify(make_action(approval_ref="AUTH-999"))
    assert policy.calls == 2


def test_calls_incremented_even_when_unreachable(make_action):
    policy = FakePolicyService(mode="unreachable")
    with pytest.raises(PolicyUnavailableError):
        policy.verify(make_action())
    assert policy.calls == 1
