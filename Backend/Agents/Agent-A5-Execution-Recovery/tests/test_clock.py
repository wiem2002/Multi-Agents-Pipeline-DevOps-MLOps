"""Tests de l'horloge injectable (Clock / SystemClock / FakeClock) — phase RED."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from a5 import clock as clock_module
from a5.clock import Clock, FakeClock, SystemClock

START = datetime(2026, 10, 16, 17, 30, tzinfo=UTC)


def test_system_clock_now_is_aware_utc():
    now = SystemClock().now()
    assert now.tzinfo is not None
    assert now.utcoffset() == timedelta(0)


def test_system_clock_sleep_delegates_to_time_sleep(monkeypatch):
    calls: list[float] = []
    monkeypatch.setattr("a5.clock.time.sleep", calls.append)
    SystemClock().sleep(2.5)
    assert calls == [2.5]


def test_system_clock_satisfies_protocol():
    assert isinstance(SystemClock(), Clock)


def test_fake_clock_satisfies_protocol():
    assert isinstance(FakeClock(START), Clock)


def test_fake_clock_rejects_naive_start():
    with pytest.raises(ValueError):
        FakeClock(datetime(2026, 10, 16, 17, 30))


def test_fake_clock_now_returns_start():
    assert FakeClock(START).now() == START


def test_fake_clock_now_is_stable_without_advance():
    c = FakeClock(START)
    assert c.now() == c.now()


def test_fake_clock_sleep_advances_time():
    c = FakeClock(START)
    c.sleep(30)
    assert c.now() == START + timedelta(seconds=30)


def test_fake_clock_sleep_records_durations():
    c = FakeClock(START)
    c.sleep(1)
    c.sleep(2.5)
    assert c.sleeps == [1, 2.5]


def test_fake_clock_sleeps_initially_empty():
    assert FakeClock(START).sleeps == []


def test_fake_clock_sleep_zero_is_allowed():
    c = FakeClock(START)
    c.sleep(0)
    assert c.now() == START
    assert c.sleeps == [0]


def test_fake_clock_negative_sleep_rejected():
    c = FakeClock(START)
    with pytest.raises(ValueError):
        c.sleep(-1)
    assert c.now() == START


def test_fake_clock_advance_with_seconds():
    c = FakeClock(START)
    c.advance(90)
    assert c.now() == START + timedelta(seconds=90)


def test_fake_clock_advance_with_timedelta():
    c = FakeClock(START)
    c.advance(timedelta(minutes=5))
    assert c.now() == START + timedelta(minutes=5)


def test_fake_clock_advance_does_not_record_sleep():
    c = FakeClock(START)
    c.advance(10)
    assert c.sleeps == []


def test_fake_clock_set_changes_instant():
    c = FakeClock(START)
    target = datetime(2027, 1, 1, tzinfo=UTC)
    c.set(target)
    assert c.now() == target


def test_fake_clock_set_naive_rejected():
    c = FakeClock(START)
    with pytest.raises(ValueError):
        c.set(datetime(2027, 1, 1))
    assert c.now() == START


def test_module_exports():
    for name in ("Clock", "SystemClock", "FakeClock"):
        assert hasattr(clock_module, name)


# --- Durcissement après revue (code-reviewer MEDIUM 9) ---
@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -0.5])
def test_fake_clock_sleep_rejects_non_finite_or_negative_without_side_effect(bad):
    c = FakeClock(START)
    with pytest.raises(ValueError):
        c.sleep(bad)
    assert c.now() == START
    assert c.sleeps == []


@pytest.mark.parametrize("bad", [-1, float("nan"), float("inf"), timedelta(seconds=-1)])
def test_fake_clock_advance_rejects_backwards_or_non_finite(bad):
    c = FakeClock(START)
    with pytest.raises(ValueError):
        c.advance(bad)
    assert c.now() == START


@pytest.mark.parametrize("op", ["sleep", "advance"])
def test_fake_clock_overflow_is_value_error_without_side_effect(op):
    c = FakeClock(START)
    with pytest.raises(ValueError):
        getattr(c, op)(1e30)
    assert c.now() == START
    assert c.sleeps == []


@pytest.mark.parametrize("op", ["sleep", "advance"])
def test_fake_clock_rejects_bool_duration(op):
    c = FakeClock(START)
    with pytest.raises(ValueError):
        getattr(c, op)(True)


def test_fake_clock_overflowing_start_is_value_error():
    from datetime import timezone

    with pytest.raises(ValueError):
        FakeClock(datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=5))))
