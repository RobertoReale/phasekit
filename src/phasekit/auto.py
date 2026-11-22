"""
The sequence (`phasekit auto`), PLAN.md 3.14. So far only who is running it: Get-RunnerFile and
Get-RunnerState of lib/PhaseKit.ps1, ported ahead with the dashboard (3.11), whose "runner" line
is made of them; docs/port-notes.md says so.
"""

from __future__ import annotations

import contextlib
import os
import re
import socket
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from phasekit.config import Config, ps_str, ps_truthy
from phasekit.lessons import _read_text, ieq
from phasekit.prompt import _prop


def runner_file(config: Config) -> str:
    """Get-RunnerFile: the mark a running sequence leaves in the log folder."""
    return os.path.join(config.log_dir, "auto-running.json")


@dataclass
class RunnerState:
    """Get-RunnerState: the runner the mark names, and whether it is still there."""

    pid: int
    target: str
    started: datetime | None
    machine: str
    here: bool
    alive: bool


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

    row = next((r for r in agent._processes() if r.pid == pid), None)
    if row is None:
        return False, None
    return True, agent._start_of(row)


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

        from phasekit.accounts import from_json_object

        m = json.loads(_read_text(Path(file)), object_pairs_hook=from_json_object)
    except (OSError, ValueError):
        return None
    if not ps_truthy(_prop(m, "pid")):
        return None

    here = ieq(_prop(m, "machine"), socket.gethostname())
    pid = int(_prop(m, "pid"))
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
    return RunnerState(pid=pid, target=ps_str(_prop(m, "target")), started=started,
                       machine=ps_str(_prop(m, "machine")), here=here, alive=alive)
