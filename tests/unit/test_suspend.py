"""Unit tests for sleep/suspend detection and timer resilience."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from phasekit import agent, gates, loopguard


def test_suspend_watch_detects_sleep_when_exiting_before_next_tick(monkeypatch) -> None:
    wall = 1000.0
    mono = 100.0
    monkeypatch.setattr(gates.time, "time", lambda: wall)
    monkeypatch.setattr(gates.time, "monotonic", lambda: mono)

    with gates.SuspendWatch() as watch:
        # Let the watcher thread block inside _stop.wait(TICK), then simulate
        # a 90s system sleep followed by a gate failure 0.05s after wake.
        time.sleep(0.02)
        wall += 90.0
        time.sleep(0.05)
        wall += 0.05
        mono += 0.05

    assert watch.slept >= 85.0


def test_suspend_watch_ignores_normal_tick_without_sleep(monkeypatch) -> None:
    wall = 1000.0
    mono = 100.0
    monkeypatch.setattr(gates.time, "time", lambda: wall)
    monkeypatch.setattr(gates.time, "monotonic", lambda: mono)

    with gates.SuspendWatch() as watch:
        time.sleep(0.02)
        wall += 0.5
        mono += 0.5

    assert watch.slept == 0.0


def test_start_stall_guard_ignores_three_hour_sleep(tmp_path: Path, monkeypatch) -> None:
    log_path = tmp_path / "run.log"
    wall = 1000.0
    mono = 100.0
    monkeypatch.setattr(agent.time, "time", lambda: wall)
    monkeypatch.setattr(agent.time, "monotonic", lambda: mono)

    kills: list[int] = []
    monkeypatch.setattr(agent, "select_agent_process", lambda *_args, **_kw: [4242])
    monkeypatch.setattr(agent, "stop_process_tree", lambda pid: kills.append(pid))

    tick_done = threading.Event()
    orig_event = agent.threading.Event

    class FastEvent:
        def __init__(self) -> None:
            self._inner = orig_event()
            self._ticks = 0

        def is_set(self) -> bool:
            return self._inner.is_set()

        def set(self) -> None:
            self._inner.set()

        def wait(self, _timeout: float | None = None) -> bool:
            if self._ticks == 1:
                tick_done.set()
            self._ticks += 1
            return self._inner.wait(0.01)

    monkeypatch.setattr(agent.threading, "Event", FastEvent)

    guard = agent.start_stall_guard(str(log_path), 45.0, since=wall, runner_pid=123)
    assert guard is not None
    try:
        # Advance wall clock by 3 hours while monotonic advances by 1 second.
        wall += 3 * 3600.0
        mono += 1.0
        assert tick_done.wait(timeout=2.0)
        assert not guard.stalled
        assert kills == []
    finally:
        agent.stop_stall_guard(guard)


def test_start_stall_guard_still_trips_on_real_awake_silence(tmp_path: Path, monkeypatch) -> None:
    log_path = tmp_path / "run.log"
    wall = 1000.0
    mono = 100.0
    real_monotonic = time.monotonic
    monkeypatch.setattr(agent.time, "time", lambda: wall)
    monkeypatch.setattr(agent.time, "monotonic", lambda: mono)

    kills: list[int] = []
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
            return self._inner.wait(0.01)

    monkeypatch.setattr(agent.threading, "Event", FastEvent)

    guard = agent.start_stall_guard(str(log_path), 45.0, since=wall, runner_pid=123)
    assert guard is not None
    try:
        # First sleep 3 hours (no stall), then sit genuinely silent for 46 awake minutes.
        wall += 3 * 3600.0
        mono += 1.0
        time.sleep(0.05)
        wall += 46 * 60.0
        mono += 46 * 60.0
        deadline = real_monotonic() + 2.0
        while not guard.stalled and real_monotonic() < deadline:
            time.sleep(0.01)
        assert guard.stalled
        assert kills == [4242]
    finally:
        agent.stop_stall_guard(guard)


def test_step_watch_and_segment_ignore_three_hour_sleep(tmp_path: Path, monkeypatch) -> None:
    wall = 1000.0
    mono = 100.0
    monkeypatch.setattr(loopguard.time, "time", lambda: wall)
    monkeypatch.setattr(loopguard.time, "monotonic", lambda: mono)
    monkeypatch.setattr(loopguard, "tree_fingerprint", lambda _d: "HEAD|same")

    guard = loopguard.new_loop_guard(str(tmp_path), no_progress_minutes=120.0)
    assert guard is not None
    loopguard.begin_segment(guard, wall)

    # Simulate 3-hour sleep: wall jumps 10,800s while monotonic advances 1s.
    wall += 3 * 3600.0
    mono += 1.0
    assert loopguard.step_watch(guard) == ""
    assert guard.stretches == 0

    # Ending the segment records only active (~1s) time, not 3 hours.
    loopguard.end_segment(guard)
    assert guard.idle_seconds == 1.0

    # A second segment also does not inherit slept time, yet real awake time trips idle.
    loopguard.begin_segment(guard, wall)
    assert loopguard.step_watch(guard) == ""
    wall += 120 * 60.0
    mono += 120 * 60.0
    assert loopguard.step_watch(guard) == "idle"
    assert guard.stretches == 1

