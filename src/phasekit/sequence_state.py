"""
What a sequence keeps on disk: the runner mark (`Get-RunnerFile`, `Set-RunnerMark`,
`Clear-RunnerMark`, `Get-RunnerState`), the files through which `phasekit reply` hands the owner's
answer to a runner that waits for it ("escalationTimeoutHours"), and the journal
(`Open-AutoJournal`, `Close-AutoJournal`, `Get-AutoJournalFile`; `Write-AutoProgress` is
`gates.write_auto_progress`). The sequence itself is in auto.py.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import socket
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from phasekit import gates as gates_module
from phasekit import plan as plan_module
from phasekit.config import Config, _parse_int, atomic_write_bytes, file_lock, ps_str, ps_truthy
from phasekit.gates import write_host
from phasekit.lessons import _read_text, ieq
from phasekit.prompt import _prop


def runner_file(config: Config) -> str:
    """Get-RunnerFile: the mark a running sequence leaves in the log folder."""
    return os.path.join(config.log_dir, "auto-running.json")


# --- waiting for the owner ("escalationTimeoutHours") ------------------------------------------

def owner_wait_file(config: Config) -> str:
    """Which target the runner waits on, and until when: what `phasekit reply` looks for."""
    return os.path.join(config.log_dir, "auto-waiting.json")


def owner_wait_note(config: Config) -> str:
    """The question, the arbiter's view and the deadline, for the owner to read while it waits."""
    return os.path.join(config.log_dir, "auto-waiting.txt")


def owner_answer_file(config: Config) -> str:
    """Where `phasekit reply` leaves the owner's answer for the runner that waits for it."""
    return os.path.join(config.log_dir, "auto-answer.txt")


def is_decision_gate(config: Config, target: str) -> bool:
    """A task titled "DECISION GATE" waits for the owner's input: never decided by default."""
    try:
        outline = plan_module.plan_outline(plan_module.read_lines(config.plan))
    except OSError:
        return False
    found = outline.targets.get(target)
    return found is not None and "DECISION GATE" in found.title.upper()


def hand_answer_to_waiting_runner(config: Config, target: str, answer: str) -> bool:
    """
    `phasekit reply` while the sequence waits for the owner on that target: the answer goes to
    the runner, which sends it in the same conversation, instead of a second process resuming
    a conversation the runner is about to resume too. False when nobody waits on it.
    """
    answer_file = owner_answer_file(config)
    with file_lock(f"{answer_file}.lock"):
        try:
            waiting = json.loads(Path(owner_wait_file(config)).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return False
        if not isinstance(waiting, dict) or not ieq(ps_str(waiting.get("target")), target):
            return False
        runner = runner_state(config)
        if runner is None or not runner.alive or not answer.strip():
            return False
        atomic_write_bytes(answer_file, answer.strip().encode("utf-8"))
    write_host("")
    write_host(f"  The sequence was waiting for this answer (process {runner.pid}): handed to it.")
    write_host(f"  {target} carries on in the same conversation; follow it with  phasekit logs -Follow")
    return True


@dataclass
class RunnerState:
    """Get-RunnerState: the runner the mark names, and whether it is still there."""

    pid: int
    target: str
    started: datetime | None
    machine: str
    here: bool
    alive: bool
    argv: list[str] | None = None
    # The accounts it ran with (accounts.ACCOUNT_VARIABLES); None for a mark that has no record.
    env: dict[str, str] | None = None


# The ISO 8601 forms ConvertFrom-Json turns into a [datetime].
_JSON_DATE = re.compile(
    r"^(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(?:\.(\d{1,7}))?(Z|[+-]\d\d:\d\d)?$")


def _json_datetime(value: Any) -> datetime:
    """
    `[datetime] $m.field` of what ConvertFrom-Json read: a time with no zone is kept as written,
    one with "Z" stays a UTC wall clock, one with an offset becomes local time. Anything else
    throws, as the cast does.
    """
    m = _JSON_DATE.match(value) if isinstance(value, str) else None
    if not m:
        raise ValueError(f"Cannot convert {value!r} to System.DateTime")
    year, month, day, hour, minute, second, fraction, zone = m.groups()
    at = datetime(int(year), int(month), int(day), int(hour), int(minute), int(second),
                  int((fraction or "0")[:6].ljust(6, "0")))
    if zone and zone != "Z":
        offset = timedelta(hours=int(zone[1:3]), minutes=int(zone[4:6]))
        at = at.replace(tzinfo=timezone(-offset if zone[0] == "-" else offset)).astimezone().replace(tzinfo=None)
    return at


def _process_start(pid: int) -> tuple[bool, float | None]:
    """Get-Process -Id: whether the process is there, and its StartTime (None where it throws)."""
    from phasekit import agent

    start = agent.process_start(pid)
    if start is None:
        return False, None
    return True, start


def runner_state(config: Config) -> RunnerState | None:
    """
    Get-RunnerState: None with no mark, else the runner it names. `alive` needs the pid and its
    start time to match (a recycled pid is not the runner). A mark from another machine is
    reported as such: the pid means nothing here.
    """
    file = runner_file(config)
    if not os.path.exists(file):
        return None
    try:
        import json

        from phasekit.accounts import from_json_object, recorded_environment

        m = json.loads(_read_text(Path(file)), object_pairs_hook=from_json_object)
    except (OSError, ValueError):
        return None
    # A mark whose pid is not a process number (a damaged file, an edit by hand) names no runner.
    pid = _parse_int(ps_str(_prop(m, "pid"))) if ps_truthy(_prop(m, "pid")) else None
    if pid is None or pid <= 0:
        return None

    here = ieq(_prop(m, "machine"), socket.gethostname())
    alive = False
    if here:
        exists, start = _process_start(pid)
        if exists:
            try:
                if start is None:
                    raise ValueError("StartTime")
                gap = _json_datetime(_prop(m, "pidStart")) - datetime.fromtimestamp(start)
                alive = abs(gap.total_seconds()) < 2
            except (ValueError, OverflowError, OSError):
                alive = True

    started = None
    with contextlib.suppress(ValueError):
        started = _json_datetime(_prop(m, "started"))
    raw_argv = _prop(m, "argv")
    argv = list(raw_argv) if isinstance(raw_argv, list) and all(isinstance(a, str) for a in raw_argv) else None
    return RunnerState(pid=pid, target=ps_str(_prop(m, "target")), started=started,
                       machine=ps_str(_prop(m, "machine")), here=here, alive=alive, argv=argv,
                       env=recorded_environment(_prop(m, "env")))


@contextlib.contextmanager
def runner_accounts(config: Config) -> Iterator[dict[str, str] | None]:
    """
    While it lasts, this process sees the accounts of the run going on in this project, when
    they are not this window's: a runner started with PHASEKIT_HOME or PHASEKIT_CLAUDE_HOME of
    its own keeps its choice, records and readings there, and a dashboard typed elsewhere would
    show, and write to, those of other accounts. Yields the runner's variables, or None when
    nothing had to change.
    """
    from phasekit.accounts import ACCOUNT_VARIABLES, account_environment, same_accounts

    runner = None
    with contextlib.suppress(Exception):
        runner = runner_state(config)
    if runner is None or not runner.alive or runner.env is None or same_accounts(runner.env):
        yield None
        return
    saved = account_environment()
    try:
        for name in ACCOUNT_VARIABLES:
            os.environ.pop(name, None)
        os.environ.update(runner.env)
        yield runner.env
    finally:
        for name in ACCOUNT_VARIABLES:
            os.environ.pop(name, None)
        os.environ.update(saved)


def _set_runner_mark_unlocked(config: Config, target: str) -> None:
    """Build and atomically write `auto-running.json`; caller must hold `<runner_file>.lock`."""
    from phasekit.accounts import account_environment
    from phasekit.lessons import to_json

    pid = os.getpid()
    _, start = _process_start(pid)
    mark = {
        "pid": pid,
        "pidStart": gates_module.round_trip_now(
            datetime.fromtimestamp(start if start is not None else time.time())
        ),
        "started": gates_module.round_trip_now(),
        "target": target,
        "machine": socket.gethostname(),
        "config": config.config_path,
        "argv": list(sys.argv),
        # Which accounts it may use, for whatever starts it again (resume, the watchdog).
        "env": account_environment(),
    }
    atomic_write_bytes(runner_file(config), to_json(mark).encode("utf-8", errors="replace"))


def set_runner_mark(config: Config, target: str) -> None:
    """
    Set-RunnerMark: records this process as the runner, and which target it is on. Called again
    at every target, so a mark left behind by a killed run names the target it died on. The pid
    and the moment it started, since pids are handed out again.
    """
    file = runner_file(config)
    with file_lock(f"{file}.lock"):
        _set_runner_mark_unlocked(config, target)


def clear_runner_mark(config: Config) -> None:
    """
    Clear-RunnerMark: removes the mark, but only if it is this process's. A second runner that
    refused to start must not delete the mark of the one it refused to disturb.
    """
    file = runner_file(config)
    with file_lock(f"{file}.lock"):
        state = runner_state(config)
        if state is not None and state.pid != os.getpid():
            return
        with contextlib.suppress(OSError):
            os.remove(file)


# ---------------------------------------------------------------------------
# The journal
# ---------------------------------------------------------------------------

def auto_journal_file(config: Config) -> str:
    """Get-AutoJournalFile."""
    return gates_module.join_path(config.log_dir, "auto-progress.log")


def open_auto_journal(config: Config) -> None:
    """
    Open-AutoJournal: starts the journal a sequence writes its own progress into, truncated, so
    it answers what is happening now. On a project's first sequence the log folder is made.
    """
    path = auto_journal_file(config)
    gates_module.AUTO_JOURNAL = path
    try:
        os.makedirs(config.log_dir, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(f"{datetime.now():%H:%M:%S}  sequence started{os.linesep}")
    except OSError:
        gates_module.AUTO_JOURNAL = None


def close_auto_journal() -> None:
    """Close-AutoJournal: Write-AutoProgress is silent again."""
    gates_module.close_auto_journal()
