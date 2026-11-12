"""Tests du préflight S06 (``preflight``) — phase RED.

EV-014 (verrou, BUSY) et EV-015 (jeton de fencing monotone).
"""

from __future__ import annotations

from datetime import timedelta

from a5.fixtures import load_fixture
from a5.preflight import LOCK_GRACE_S, preflight
from a5.schemas import PreflightResult, PreflightStatus
from a5.store import target_key

PS = PreflightStatus
LIVE = load_fixture("AUTH_VALID").live_state


def test_ready_result_carries_token_and_checks(store, make_action, clock):
    action = make_action()
    out = preflight(action, LIVE, store, clock, "w1")
    assert isinstance(out, PreflightResult)
    assert out.status is PS.READY
    assert out.fencing_token == 1
    assert out.target == action.target
    assert out.checks == ("max_targets", "resource_version", "lock")


def test_ready_takes_the_lock_on_the_target(store, make_action, clock):
    action = make_action()
    preflight(action, LIVE, store, clock, "w1")
    assert store.acquire_lock(target_key(action.target), "w2", 60, clock.now()) is None


def test_second_preflight_on_same_target_is_busy(store, make_action, clock):
    action = make_action()
    preflight(action, LIVE, store, clock, "w1")
    out = preflight(action, LIVE, store, clock, "w2")
    assert out.status is PS.BUSY
    assert out.fencing_token is None


def test_busy_does_not_steal_the_lock(store, make_action, clock):
    action = make_action()
    first = preflight(action, LIVE, store, clock, "w1")
    preflight(action, LIVE, store, clock, "w2")
    assert store.release_lock(target_key(action.target), "w1", first.fencing_token) is True


def test_resource_version_mismatch_is_stale(store, make_action, clock):
    live = LIVE.model_copy(update={"resource_version": "4790"})
    out = preflight(make_action(), live, store, clock, "w1")
    assert out.status is PS.STALE
    assert out.fencing_token is None


def test_stale_does_not_take_the_lock(store, make_action, clock):
    action = make_action()
    live = LIVE.model_copy(update={"resource_version": "4790"})
    preflight(action, live, store, clock, "w1")
    assert store.acquire_lock(target_key(action.target), "w2", 60, clock.now()) == 1


def test_missing_expected_resource_version_skips_the_check(store, make_action, clock):
    action = make_action(drop=("expected_resource_version",))
    live = LIVE.model_copy(update={"resource_version": "4790"})
    assert preflight(action, live, store, clock, "w1").status is PS.READY


def test_lock_ttl_is_max_duration_plus_grace(store, make_action, clock):
    action = make_action()  # max_duration_s = 120, marge LOCK_GRACE_S (D-029)
    preflight(action, LIVE, store, clock, "w1")
    clock.advance(timedelta(seconds=action.max_duration_s + LOCK_GRACE_S - 1))
    assert preflight(action, LIVE, store, clock, "w2").status is PS.BUSY
    clock.advance(timedelta(seconds=2))
    assert preflight(action, LIVE, store, clock, "w2").status is PS.READY


def test_expired_lock_takeover_issues_a_higher_token(store, make_action, clock):
    action = make_action()
    first = preflight(action, LIVE, store, clock, "w1")
    clock.advance(timedelta(seconds=action.max_duration_s + LOCK_GRACE_S + 1))
    second = preflight(action, LIVE, store, clock, "w2")
    assert second.fencing_token == first.fencing_token + 1


def test_token_increases_after_release(store, make_action, clock):
    action = make_action()
    first = preflight(action, LIVE, store, clock, "w1")
    store.release_lock(target_key(action.target), "w1", first.fencing_token)
    assert preflight(action, LIVE, store, clock, "w1").fencing_token == 2
