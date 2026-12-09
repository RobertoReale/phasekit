"""
Two monotonic clocks, one that stops while the machine sleeps and one that keeps counting, so
that their difference over an interval is how long the machine was asleep (suspend, hibernation).

`time.monotonic()` cannot serve as either everywhere: on Windows it is QueryPerformanceCounter,
which keeps counting during sleep, while Linux's CLOCK_MONOTONIC and macOS's mach_absolute_time
stop. The sleep detection of the gates (SuspendWatch), the stall guard and the loop guard read
these two instead. Standard library only; nothing here fails at import on any platform, and a
clock that cannot be read falls back to `time.monotonic()` (awake) or `time.time()` (with sleep).
"""
from __future__ import annotations

import sys
import time
from collections.abc import Callable

Clock = Callable[[], float]


def _guarded(primary: Clock, fallback: Clock) -> Clock:
    """`primary`, or `fallback` for a call that fails."""
    def read() -> float:
        try:
            return primary()
        except (OSError, ValueError):
            return fallback()
    return read


def _posix(name: str, fallback: Clock) -> tuple[Clock, str]:
    """time.clock_gettime(time.<name>) when this system has that clock, else `fallback`."""
    if sys.platform != "win32":  # clock_gettime is POSIX only
        clock_id = getattr(time, name, None)
        if isinstance(clock_id, int):
            try:
                time.clock_gettime(clock_id)
            except OSError:
                pass
            else:
                return _guarded(lambda: time.clock_gettime(clock_id), fallback), name
    return fallback, fallback.__name__


def _windows() -> tuple[Clock, Clock, tuple[str, str]] | None:
    """QueryUnbiasedInterruptTime (awake) and GetTickCount64 (with sleep), or None."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes

        # A kernel32 of its own: the prototypes set here must not change ctypes.windll's.
        kernel32 = ctypes.WinDLL("kernel32")
        unbiased = kernel32.QueryUnbiasedInterruptTime
        unbiased.argtypes = [ctypes.POINTER(ctypes.c_ulonglong)]
        unbiased.restype = ctypes.c_int
        ticks = kernel32.GetTickCount64
        ticks.argtypes = []
        ticks.restype = ctypes.c_ulonglong
    except (OSError, AttributeError):
        return None

    def awake_win() -> float:
        value = ctypes.c_ulonglong()
        if not unbiased(ctypes.byref(value)):
            raise OSError("QueryUnbiasedInterruptTime failed")
        return value.value / 1e7  # 100 ns units

    def with_sleep_win() -> float:
        return float(ticks()) / 1000.0  # milliseconds

    return (_guarded(awake_win, time.monotonic), _guarded(with_sleep_win, time.time),
            ("QueryUnbiasedInterruptTime", "GetTickCount64"))


def _select() -> tuple[Clock, Clock, tuple[str, str]]:
    """The two clocks of this platform and their names, chosen once at import."""
    found = _windows()
    if found is not None:
        return found
    if sys.platform == "darwin":
        # Darwin's CLOCK_MONOTONIC counts sleep; CLOCK_UPTIME_RAW does not.
        awake_clock, awake_name = _posix("CLOCK_UPTIME_RAW", time.monotonic)
        sleep_clock, sleep_name = _posix("CLOCK_MONOTONIC", time.time)
    elif sys.platform.startswith("linux"):
        awake_clock, awake_name = _posix("CLOCK_MONOTONIC", time.monotonic)
        sleep_clock, sleep_name = _posix("CLOCK_BOOTTIME", time.time)
    else:
        awake_clock, awake_name = time.monotonic, "monotonic"
        sleep_clock, sleep_name = time.time, "time"
    return awake_clock, sleep_clock, (awake_name, sleep_name)


_AWAKE, _WITH_SLEEP, IMPLEMENTATION = _select()
# IMPLEMENTATION: the names of the clocks chosen, (awake, with_sleep); "monotonic" and "time"
# are the fallbacks.


def awake() -> float:
    """Seconds, monotonic, not counting the time the machine was asleep."""
    return _AWAKE()


def with_sleep() -> float:
    """Seconds, monotonic, counting the time the machine was asleep."""
    return _WITH_SLEEP()
