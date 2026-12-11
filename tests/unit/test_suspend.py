"""
Unit tests for sleep/suspend detection and timer resilience.

They move the two clocks of phasekit.clock by hand: `awake` stops while the machine sleeps,
`with_sleep` does not. tests/unit/test_clock.py checks the real clocks themselves.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from phasekit import agent, clock, gates, loopguard


class FakeClocks:
    """The two clocks of phasekit.clock, moved by the test."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.awake_at = 100.0
        self.with_sleep_at = 5000.0
        monkeypatch.setattr(clock, "awake", lambda: self.awake_at)
        monkeypatch.setattr(clock, "with_sleep", lambda: self.with_sleep_at)

    def run(self, seconds: float) -> None:
        """The machine is awake for `seconds`."""
        self.awake_at += seconds
        self.with_sleep_at += seconds

    def sleep(self, seconds: float) -> None:
        """The machine sleeps for `seconds`."""
        self.with_sleep_at += seconds


# ---------------------------------------------------------------------------
# SuspendWatch
# ---------------------------------------------------------------------------

def test_suspend_watch_detects_a_sleep_of_90_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PHASEKIT_TEST_SUSPEND", raising=False)
    clocks = FakeClocks(monkeypatch)
    with gates.SuspendWatch() as watch:
        clocks.run(1.0)
        clocks.sleep(90.0)
        clocks.run(0.05)  # the gate fails right after the wake
    assert watch.slept >= 85.0


def test_suspend_watch_ignores_a_gap_of_10_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PHASEKIT_TEST_SUSPEND", raising=False)
    clocks = FakeClocks(monkeypatch)
    with gates.SuspendWatch() as watch:
        clocks.run(5.0)
        clocks.sleep(10.0)
    assert watch.slept == 0.0


def test_suspend_watch_still_adds_the_test_suspension(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PHASEKIT_TEST_SUSPEND", "120")
    FakeClocks(monkeypatch)
    with gates.SuspendWatch() as watch:
        pass
    assert watch.slept == 120.0


# ---------------------------------------------------------------------------
# The stall guard
# ---------------------------------------------------------------------------

class Polls:
    """Counts the stall guard's polls."""

    def __init__(self) -> None:
        self.count = 0
        self.changed = threading.Condition()

    def tick(self) -> None:
        with self.changed:
            self.count += 1
            self.changed.notify_all()

    def wait_more(self, n: int = 2) -> bool:
        """
        Until the guard has started `n` more polls: with two, at least one full poll (a look at
        the log and at the clock) began after this call. It returns as soon as they have; the
        timeout only caps a guard that stopped polling, and is long enough for a loaded machine
        to schedule the guard's thread.
        """
        with self.changed:
            target = self.count + n
            return self.changed.wait_for(lambda: self.count >= target, timeout=30.0)


def _fast_stall_guard(monkeypatch: pytest.MonkeyPatch) -> tuple[list[int], Polls]:
    """Polls every 10 ms instead of every 15 s, and stops nothing real."""
    kills: list[int] = []
    polls = Polls()
    monkeypatch.setattr(agent, "select_agent_process", lambda *_args, **_kw: [4242])
    monkeypatch.setattr(agent, "stop_process_tree", lambda pid: kills.append(pid))
    orig_event = agent.threading.Event

    class FastEvent:
        def __init__(self) -> None:
            self._inner = orig_event()

        def is_set(self) -> bool:
            return self._inner.is_set()

        def set(self) -> None:
            self._inner.set()

        def wait(self, _timeout: float | None = None) -> bool:
            polls.tick()
            return self._inner.wait(0.01)

    monkeypatch.setattr(agent.threading, "Event", FastEvent)
    return kills, polls


def test_stall_guard_does_not_trip_across_three_hours_asleep(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clocks = FakeClocks(monkeypatch)
    kills, polls = _fast_stall_guard(monkeypatch)
    guard = agent.start_stall_guard(str(tmp_path / "run.log"), 45.0, since=time.time(), runner_pid=123)
    assert guard is not None
    try:
        clocks.run(1.0)
        clocks.sleep(3 * 3600.0)
        assert polls.wait_more()
        assert not guard.stalled
        assert kills == []
    finally:
        agent.stop_stall_guard(guard)


def test_stall_guard_trips_after_46_awake_minutes_of_silence(tmp_path: Path,
                                                             monkeypatch: pytest.MonkeyPatch) -> None:
    clocks = FakeClocks(monkeypatch)
    kills, _ = _fast_stall_guard(monkeypatch)
    guard = agent.start_stall_guard(str(tmp_path / "run.log"), 45.0, since=time.time(), runner_pid=123)
    assert guard is not None
    try:
        clocks.sleep(3 * 3600.0)
        clocks.run(46 * 60.0)
        deadline = time.monotonic() + 2.0
        while not guard.stalled and time.monotonic() < deadline:
            time.sleep(0.01)
        assert guard.stalled
        assert kills == [4242]
    finally:
        agent.stop_stall_guard(guard)


def test_stall_guard_counts_silence_from_its_start_not_from_its_thread(tmp_path: Path,
                                                                     monkeypatch: pytest.MonkeyPatch) -> None:
    # A busy machine can start the guard's thread late: the silence before it still counts.
    clocks = FakeClocks(monkeypatch)
    kills, _ = _fast_stall_guard(monkeypatch)
    real_thread = agent.threading.Thread

    class LateThread(real_thread):  # type: ignore[valid-type,misc]
        def run(self) -> None:
            time.sleep(0.05)
            super().run()

    monkeypatch.setattr(agent.threading, "Thread", LateThread)
    guard = agent.start_stall_guard(str(tmp_path / "run.log"), 45.0, since=time.time(), runner_pid=123)
    assert guard is not None
    try:
        clocks.run(46 * 60.0)  # before the thread has looked at anything
        deadline = time.monotonic() + 2.0
        while not guard.stalled and time.monotonic() < deadline:
            time.sleep(0.01)
        assert guard.stalled
        assert kills == [4242]
    finally:
        agent.stop_stall_guard(guard)


def test_stall_guard_counts_silence_from_the_last_growth_of_the_log(tmp_path: Path,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    clocks = FakeClocks(monkeypatch)
    kills, polls = _fast_stall_guard(monkeypatch)
    log = tmp_path / "run.log"
    log.write_text("one\n", encoding="utf-8")
    guard = agent.start_stall_guard(str(log), 45.0, since=time.time(), runner_pid=123)
    assert guard is not None
    try:
        clocks.run(40 * 60.0)
        with log.open("a", encoding="utf-8") as f:
            f.write("two\n")
        assert polls.wait_more()
        clocks.run(10 * 60.0)  # 50 min since the start, 10 since the log grew
        assert polls.wait_more()
        assert not guard.stalled
        assert kills == []
    finally:
        agent.stop_stall_guard(guard)


# ---------------------------------------------------------------------------
# The loop guard
# ---------------------------------------------------------------------------

def _loop_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> loopguard.LoopGuard:
    monkeypatch.setattr(loopguard, "tree_fingerprint", lambda _d: "HEAD|same")
    guard = loopguard.new_loop_guard(str(tmp_path), no_progress_minutes=120.0)
    assert guard is not None
    return guard


def test_step_watch_does_not_count_three_hours_asleep(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clocks = FakeClocks(monkeypatch)
    guard = _loop_guard(tmp_path, monkeypatch)
    loopguard.begin_segment(guard, 1000.0)
    clocks.run(1.0)
    clocks.sleep(3 * 3600.0)
    # `now` only paces how often the guard looks; it is never the time worked.
    assert loopguard.step_watch(guard, now=1000.0 + 3 * 3600.0 + 1.0) == ""
    assert guard.stretches == 0


def test_step_watch_trips_after_two_awake_hours(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clocks = FakeClocks(monkeypatch)
    guard = _loop_guard(tmp_path, monkeypatch)
    loopguard.begin_segment(guard, 1000.0)
    assert loopguard.step_watch(guard, now=1000.0) == ""
    clocks.sleep(3 * 3600.0)
    clocks.run(120 * 60.0)
    assert loopguard.step_watch(guard, now=1000.0 + 5 * 3600.0) == "idle"
    assert guard.stretches == 1


def test_end_segment_records_only_the_awake_seconds(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clocks = FakeClocks(monkeypatch)
    guard = _loop_guard(tmp_path, monkeypatch)
    loopguard.begin_segment(guard, 1000.0)
    clocks.run(1.0)
    clocks.sleep(3 * 3600.0)
    loopguard.end_segment(guard)
    assert guard.idle_seconds == 1.0
    assert guard.segment_start is None and guard.segment_awake is None


def test_end_segment_carries_awake_time_into_the_next_segment(tmp_path: Path,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    clocks = FakeClocks(monkeypatch)
    guard = _loop_guard(tmp_path, monkeypatch)
    loopguard.begin_segment(guard, 1000.0)
    clocks.run(70 * 60.0)
    loopguard.end_segment(guard)
    clocks.sleep(3 * 3600.0)  # a usage-limit wait the machine slept through
    loopguard.begin_segment(guard, 20000.0)
    clocks.run(49 * 60.0)
    assert loopguard.step_watch(guard, now=20000.0) == ""
    clocks.run(2 * 60.0)
    assert loopguard.step_watch(guard, now=20000.0 + 60.0) == "idle"
