"""
"keepAwake": the process-wide idle wake lock. SetThreadExecutionState on Windows, caffeinate on
macOS and systemd-inhibit on Linux; nested holders share one inhibitor.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass

from phasekit.gates import write_host

# SetThreadExecutionState: ES_CONTINUOUS | ES_SYSTEM_REQUIRED.
_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001
_ES_KEEP_AWAKE = _ES_CONTINUOUS | _ES_SYSTEM_REQUIRED
_KEPT_AWAKE_MSG = "  keepAwake: the machine will not go to sleep on its own while this sequence runs."
_NOT_KEPT_AWAKE_MSG = (
    "  keepAwake: this machine could not be kept awake; the sequence runs, but a sleep pauses it."
)


@dataclass
class _WakeLockState:
    depth: int = 0
    held: bool = False
    warned: bool = False
    process: subprocess.Popen[bytes] | None = None
    pipe_w: int | None = None


_WAKE_LOCK = _WakeLockState()
_WAKE_LOCK_MUTEX = threading.Lock()


def _warn_awake_unavailable(message: str, quiet: bool) -> None:
    if not quiet and not _WAKE_LOCK.warned:
        write_host(message)
        _WAKE_LOCK.warned = True


def _spawn_wake_process(command: list[str], use_pipe: bool, quiet: bool) -> bool:
    r_fd: int | None = None
    w_fd: int | None = None
    try:
        if use_pipe:
            r_fd, w_fd = os.pipe()
        proc = subprocess.Popen(
            command,
            stdin=r_fd if r_fd is not None else subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except (OSError, ValueError):
        for fd in (r_fd, w_fd):
            if fd is not None:
                with contextlib.suppress(OSError):
                    os.close(fd)
        _warn_awake_unavailable(f"  {command[0]} would not start - a long wait may be cut short by sleep.", quiet)
        return False

    if r_fd is not None:
        with contextlib.suppress(OSError):
            os.close(r_fd)

    try:
        proc.wait(timeout=0.5)
        held = False
    except subprocess.TimeoutExpired:
        held = True

    if held:
        _WAKE_LOCK.process = proc
        _WAKE_LOCK.pipe_w = w_fd
        return True

    if w_fd is not None:
        with contextlib.suppress(OSError):
            os.close(w_fd)
    _warn_awake_unavailable(f"  {command[0]} would not start - a long wait may be cut short by sleep.", quiet)
    return False


def _start_wake_inhibitor(quiet: bool) -> bool:
    if sys.platform == "win32":
        try:
            import ctypes

            kernel32 = getattr(ctypes, "windll").kernel32  # noqa: B009 - windll exists on Windows only
            return bool(kernel32.SetThreadExecutionState(_ES_KEEP_AWAKE))
        except Exception:
            _warn_awake_unavailable(
                "  Could not ask Windows to stay awake - a long wait may be cut short by sleep.",
                quiet,
            )
            return False

    if sys.platform == "darwin":
        command: list[str] | None = ["caffeinate", "-i", "-w", str(os.getpid())]
        use_pipe = False
    elif sys.platform.startswith("linux"):
        command = [
            "systemd-inhibit",
            "--what=idle",
            "--who=phasekit",
            "--why=a phasekit sequence is running",
            "--mode=block",
            "--",
            "cat",
        ]
        use_pipe = True
    else:
        command = None
        use_pipe = False

    if command is None or shutil.which(command[0]) is None:
        what = f"{command[0]} is not installed" if command else "this platform offers no way to ask"
        _warn_awake_unavailable(
            f"  Cannot keep the machine awake ({what}). A long wait may be cut short by sleep.",
            quiet,
        )
        return False
    return _spawn_wake_process(command, use_pipe, quiet)


def acquire_wake_lock(*, quiet: bool = False) -> bool:
    """Acquire or increment the process-wide idle wake lock."""
    with _WAKE_LOCK_MUTEX:
        _WAKE_LOCK.depth += 1
        if _WAKE_LOCK.depth == 1:
            _WAKE_LOCK.held = _start_wake_inhibitor(quiet=quiet)
        return _WAKE_LOCK.held


def release_wake_lock(*, force: bool = False) -> None:
    """Decrement the wake lock depth and release the platform inhibitor when zero."""
    with _WAKE_LOCK_MUTEX:
        if force:
            _WAKE_LOCK.depth = 0
        elif _WAKE_LOCK.depth > 0:
            _WAKE_LOCK.depth -= 1
        if _WAKE_LOCK.depth > 0:
            return
        had_pipe = _WAKE_LOCK.pipe_w is not None
        if _WAKE_LOCK.pipe_w is not None:
            with contextlib.suppress(OSError):
                os.close(_WAKE_LOCK.pipe_w)
            _WAKE_LOCK.pipe_w = None
        proc = _WAKE_LOCK.process
        _WAKE_LOCK.process = None
        if proc is not None:
            if had_pipe:
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    with contextlib.suppress(OSError):
                        proc.kill()
                    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                        proc.wait(timeout=2.0)
                except OSError:
                    pass
            else:
                with contextlib.suppress(OSError):
                    proc.kill()
                with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                    proc.wait(timeout=2.0)
        if _WAKE_LOCK.held and sys.platform == "win32":
            with contextlib.suppress(Exception):
                import ctypes

                kernel32 = getattr(ctypes, "windll").kernel32  # noqa: B009 - windll exists on Windows only
                kernel32.SetThreadExecutionState(_ES_CONTINUOUS)
        _WAKE_LOCK.held = False


def keep_awake(dry_run: bool) -> None:
    """
    "keepAwake": true. The machine does not go to sleep on its own while this process runs: a
    sequence makes no progress asleep, and a suite that measures real time fails across a
    suspension. Only idle sleep is held off; a sleep the person chooses (the lid, the menu)
    still happens. It ends with the process, so nothing is left to undo.
    """
    if dry_run:
        write_host("  keepAwake: dry run, the machine is left as it is.")
        return
    held = acquire_wake_lock(quiet=True)
    write_host(_KEPT_AWAKE_MSG if held else _NOT_KEPT_AWAKE_MSG)
