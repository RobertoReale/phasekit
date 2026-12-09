"""
The real clocks of phasekit.clock, with nothing mocked: the sleep detection of the gates, the
stall guard and the loop guard is only as good as these. A machine cannot be put to sleep in a
test; what can be checked is that each platform reads the clock that does (or does not) count
sleep, and that both behave as monotonic clocks.
"""

from __future__ import annotations

import itertools
import sys
import time

import pytest

from phasekit import clock

EXPECTED = {
    "win32": ("QueryUnbiasedInterruptTime", "GetTickCount64"),
    "linux": ("CLOCK_MONOTONIC", "CLOCK_BOOTTIME"),
    "darwin": ("CLOCK_UPTIME_RAW", "CLOCK_MONOTONIC"),
}


@pytest.mark.parametrize("read", [clock.awake, clock.with_sleep], ids=["awake", "with_sleep"])
def test_each_clock_never_goes_back(read: clock.Clock) -> None:
    samples = [read() for _ in range(50)]
    assert all(b >= a for a, b in itertools.pairwise(samples)), samples


def test_the_clock_that_counts_sleep_is_never_behind_the_one_that_does_not() -> None:
    assert clock.with_sleep() - clock.awake() >= -1.0


def test_both_clocks_advance_with_real_time() -> None:
    awake, with_sleep = clock.awake(), clock.with_sleep()
    time.sleep(0.25)
    assert 0.15 <= clock.awake() - awake < 5.0
    assert 0.15 <= clock.with_sleep() - with_sleep < 5.0


@pytest.mark.skipif(sys.platform not in EXPECTED, reason="no expected clock for this platform")
def test_this_platform_reads_its_own_clocks_not_the_fallback() -> None:
    platform = "linux" if sys.platform.startswith("linux") else sys.platform
    assert EXPECTED[platform] == clock.IMPLEMENTATION
