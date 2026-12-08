"""Unit tests for sleep/suspend detection and timer resilience."""

from __future__ import annotations

import time

from phasekit import gates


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
