"""
The test hooks: the one place the Python runner reads a variable that exists for tests only
(tests/README.md). Each one makes a run fail or wait the way a test needs, and does nothing
while its variable is unset. Standard library only, and no import of another phasekit module,
so any module can read a hook without an import cycle.
"""

from __future__ import annotations

import contextlib
import os


def stream_fault() -> str:
    """
    The line of the agent's output that makes the runner's read fail, with the error a holder
    of the log made pwsh's Add-Content throw (1.16): PHASEKIT_TEST_STREAM_FAULT, or "" for none.
    """
    return os.environ.get("PHASEKIT_TEST_STREAM_FAULT") or ""


def suspended_seconds() -> float:
    """
    The seconds of suspension every attempt of a gate reports, as if the machine had slept
    through it: PHASEKIT_TEST_SUSPEND, or 0.0 when it is unset or does not parse.
    """
    fake = os.environ.get("PHASEKIT_TEST_SUSPEND")
    if fake:
        with contextlib.suppress(ValueError):
            return float(fake)
    return 0.0


def capped_wait(seconds: float) -> float:
    """
    How long a runner's wait (a dropped connection, a usage limit, a network error the run gave
    up on) really lasts: `seconds`, or for tests only (tests/README.md) at most
    PHASEKIT_TEST_WAIT_SECONDS. What the wait says (its minutes, its resume time) is unchanged.
    """
    cap = os.environ.get("PHASEKIT_TEST_WAIT_SECONDS")
    if cap:
        with contextlib.suppress(ValueError):
            return max(0.0, min(seconds, float(cap)))
    return seconds


def capped_poll(seconds: float) -> float:
    """
    How long a runner sleeps between two looks while it waits (the next look of a usage-limit
    wait, of a wait for the owner's answer): `seconds`, or for tests only (tests/README.md) at
    most PHASEKIT_TEST_POLL_SECONDS. The cap is never under 0.1 s, so a cap of 0 is no busy
    loop; a poll already shorter than that is left as it is, since a cap never lengthens one.
    """
    cap = os.environ.get("PHASEKIT_TEST_POLL_SECONDS")
    if cap:
        with contextlib.suppress(ValueError):
            return min(seconds, max(0.1, float(cap)))
    return seconds
