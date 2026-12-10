"""
The sequence (`phasekit auto`), PLAN.md 3.14: the Python counterpart of `Invoke-Auto` of
bin/phasekit.ps1 and of what it needs from lib/PhaseKit.ps1 - the runner mark
(`Get-RunnerFile`, `Set-RunnerMark`, `Clear-RunnerMark`, `Get-RunnerState`, the last two ported
ahead with the dashboard in 3.11), the journal (`Open-AutoJournal`, `Close-AutoJournal`,
`Get-AutoJournalFile`; `Write-AutoProgress` is `gates.write_auto_progress`), and the readings of
a run that ended badly (`Test-DeadSession`, `Test-TransientFailure`, `Test-UnfinishedWorkStop`,
`Test-NativeCommand`, `Get-RunFailureStop`, `Get-RunErrorWait`, `Get-OrphanedWork`).

`Invoke-Auto` keeps its state in variables that the functions it calls read by PowerShell's
dynamic scope - `$Model`, `$Effort`, `$Text`, `$File`, `$Phase` and `$script:ExtraPrompt`, which
`Invoke-Run` picks up from whoever called it. Here they are the fields of one `_Sequence`, and
each run is handed them explicitly (`run.RunOptions`). A nested pwsh function that assigns one
of them assigns its own local copy; the Python methods save and restore the field to match.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from phasekit import agent as agent_module
from phasekit import config as config_module
from phasekit import gates as gates_module
from phasekit import git as git_module
from phasekit import limits as limits_module
from phasekit import models as models_module
from phasekit import plan as plan_module
from phasekit import prompt as prompt_module
from phasekit import review as review_module
from phasekit import run as run_module
from phasekit import streams as streams_module
from phasekit import testhooks
from phasekit.config import Config, atomic_write_bytes, claude_env_command, file_lock, ps_str, ps_truthy
from phasekit.gates import write_auto_progress, write_host
from phasekit.lessons import _log_tail, _read_text, ieq
from phasekit.prompt import _prop
from phasekit.usage import NOTE_MARKER, net_double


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
    raw_argv = _prop(m, "argv")
    argv = list(raw_argv) if isinstance(raw_argv, list) and all(isinstance(a, str) for a in raw_argv) else None
    return RunnerState(pid=pid, target=ps_str(_prop(m, "target")), started=started,
                       machine=ps_str(_prop(m, "machine")), here=here, alive=alive, argv=argv)


def _set_runner_mark_unlocked(config: Config, target: str) -> None:
    """Build and atomically write `auto-running.json`; caller must hold `<runner_file>.lock`."""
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


# ---------------------------------------------------------------------------
# How a run ended
# ---------------------------------------------------------------------------

_DEAD_SESSION = re.compile(r"No conversation found with session ID", re.IGNORECASE)
# A gateway status is a number on its own: never the digits inside a session id
# ("fed2c591-4503-..."), a fraction of a second or a longer number, which made a crash look
# like the network.
_TRANSIENT = re.compile(r"api error|stalled mid-stream|connection (reset|closed|error)|ECONNRESET|ETIMEDOUT|"
                        r"socket hang up|(?<![\w.+-])50[234](?![\w.:+-])|overloaded", re.IGNORECASE)


def test_dead_session(log_tail: str) -> bool:
    """Test-DeadSession: the pinned conversation is not on this machine any more."""
    return _DEAD_SESSION.search(log_tail) is not None


def test_transient_failure(log_tail: str) -> bool:
    """Test-TransientFailure: whether a non-zero exit was the network rather than the work."""
    return _TRANSIENT.search(log_tail) is not None


def test_unfinished_work_stop(report: git_module.PhaseReport) -> bool:
    """
    Test-UnfinishedWorkStop: did this phase stop with its work on disk and no commit behind it?
    Every other problem disqualifies it, since each says something nobody has understood yet,
    except an unticked ledger row when the branch still has no commits on it (the task died
    before ticking and committing).
    """
    if report.ok:
        return False
    dirty = False
    no_commits = False
    unticked = False
    for problem in report.problems:
        if ieq(problem, "the branch has no commits on it"):
            no_commits = True
            continue
        if "uncommitted change(s)" in problem:
            dirty = True
            continue
        if "task(s) in this phase not ticked:" in problem:
            unticked = True
            continue
        return False
    return dirty and (not unticked or no_commits)


def test_native_command(timeout: float = 30) -> bool:
    """
    Test-NativeCommand: can this process still start a native command? A runner whose console
    host is gone cannot, and nothing short of a new process has a console again.

    Or the start hangs: git waits on the console that is gone and never ends. So the start is
    bounded, as in pwsh: a git that has not ended in `timeout` seconds is stopped and counts as
    a start that failed.
    """
    try:
        done = subprocess.run(["git", "--version"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              check=False, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


@dataclass
class FailureStop:
    """What Get-RunFailureStop returns: the stop note's why and next, and whether to keep the mark."""

    why: str
    next: str
    keep_mark: bool


def run_failure_stop(target: str, message: str, agent_launched: bool, native_works: bool = True) -> FailureStop:
    """
    Get-RunFailureStop: what the stop note says when the run of a target throws. Before the agent
    was launched it is a precondition refusing to start; after, the run failing mid-way; and a
    runner that can no longer start native commands keeps its mark, so the watchdog restarts it.
    """
    if not agent_launched:
        return FailureStop(f"{target} could not start: {message}",
                           "Read what it names above - a tree left dirty by the target before this one is the\n"
                           "  usual cause, and the fix is to finish or discard that work, not to rerun this target.",
                           False)
    if not native_works:
        return FailureStop(f"{target} stopped mid-run: this runner can no longer start native commands ({message})",
                           "Nothing to do: the watchdog restarts the runner, and a fresh runner has a fresh console.\n"
                           f"  Nothing of {target} is lost: its branch and its conversation are kept. "
                           "Without a watchdog:  phasekit resume",
                           True)
    return FailureStop(f"{target} stopped mid-run on an error: {message}",
                       f"Nothing of {target} is lost: its branch and its conversation are kept. Once the cause of the\n"
                       "  error is gone,  phasekit resume  carries on the same conversation.",
                       False)


# How long the sequence waits before it resumes the conversation of a target whose run threw
# mid-way, the first time and the second. A third error is the stop (PLAN.md 1.16).
RUN_ERROR_WAITS: tuple[int, ...] = (30, 120)


def run_error_wait(count: int, agent_launched: bool, native_works: bool = True, has_session: bool = True) -> int:
    """
    Get-RunErrorWait: the seconds to wait before resuming a run that threw, or 0 for no resume. A
    refusal to start, a runner without native commands and a target with no conversation left
    are not resumed; the first two errors mid-run are.
    """
    if not agent_launched or not native_works or not has_session:
        return 0
    if count < 1 or count > len(RUN_ERROR_WAITS):
        return 0
    return RUN_ERROR_WAITS[count - 1]


# ---------------------------------------------------------------------------
# Work a runner left running
# ---------------------------------------------------------------------------

# What an agent's background command can hang from ($script:OrphanRootNames). An orphan whose
# root is anything else - an editor, a browser - is somebody's application.
ORPHAN_ROOT_NAMES = ("bash.exe", "sh.exe", "cmd.exe", "pwsh.exe", "powershell.exe",
                     "node.exe", "npm.exe", "npx.exe", "python.exe", "py.exe", "git.exe")


@dataclass
class ProcessInfo:
    """One row of Win32_Process as Get-OrphanedWork reads it."""

    pid: int
    ppid: int
    name: str
    created: datetime | None  # CreationDate, local
    command_line: str | None


def _before(a: datetime | None, b: datetime | None) -> bool:
    """`$a -le $b` of two dates, where $null is less than any date."""
    if a is None:
        return True
    return b is not None and a <= b


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    # An ntdll of its own: the prototype set here must not change ctypes.windll's.
    _NTDLL = ctypes.WinDLL("ntdll")
    _NTDLL.NtQueryInformationProcess.restype = ctypes.c_long
    _NTDLL.NtQueryInformationProcess.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG,
                                                 ctypes.POINTER(wintypes.ULONG)]
    _PROCESS_COMMAND_LINE_INFORMATION = 60

    class _UnicodeString(ctypes.Structure):
        _fields_ = [("Length", wintypes.USHORT), ("MaximumLength", wintypes.USHORT), ("Buffer", ctypes.c_void_p)]

    def _command_line(pid: int) -> str | None:
        """Win32_Process.CommandLine: None for a process this user cannot open, as CIM gives."""
        kernel32 = agent_module._KERNEL32
        handle = kernel32.OpenProcess(agent_module._PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        try:
            size = wintypes.ULONG(0)
            _NTDLL.NtQueryInformationProcess(handle, _PROCESS_COMMAND_LINE_INFORMATION, None, 0, ctypes.byref(size))
            if not size.value:
                return None
            buffer = ctypes.create_string_buffer(size.value)
            if _NTDLL.NtQueryInformationProcess(handle, _PROCESS_COMMAND_LINE_INFORMATION, buffer, size,
                                                ctypes.byref(size)) != 0:
                return None
            text = _UnicodeString.from_buffer(buffer)
            return ctypes.wstring_at(text.Buffer, text.Length // 2) if text.Buffer else ""
        finally:
            kernel32.CloseHandle(handle)

    def _process_table() -> list[ProcessInfo]:
        """`Get-CimInstance Win32_Process`: the id, parent, name, creation and command line of each."""
        table: list[ProcessInfo] = []
        for row in agent_module._processes():
            start = agent_module._start_of(row)
            table.append(ProcessInfo(row.pid, row.ppid, row.name,
                                     datetime.fromtimestamp(start) if start is not None else None,
                                     _command_line(row.pid)))
        return table

else:
    def _process_table() -> list[ProcessInfo]:
        return []


def orphaned_work(since: datetime, dirs: list[str], processes: list[ProcessInfo] | None = None) -> list[ProcessInfo]:
    """
    Get-OrphanedWork: process trees a runner started and no longer holds. A root counts when its
    parent is gone (or its pid was reused by a younger process), it started at or after `since`,
    it is a shell or a command-line tool, and something in its tree names one of `dirs` on its
    command line. Windows only; `processes` takes the table directly, for tests.
    """
    if not processes:
        if sys.platform != "win32":
            return []
        processes = _process_table()

    by_id: dict[int, ProcessInfo] = {}
    children: dict[int, list[ProcessInfo]] = {}
    for p in processes:
        by_id[p.pid] = p
        children.setdefault(p.ppid, []).append(p)

    found: list[ProcessInfo] = []
    for p in processes:
        if p.created is None or p.created < since:
            continue
        if p.name.lower() not in ORPHAN_ROOT_NAMES:
            continue
        parent = by_id.get(p.ppid)
        # A parent younger than its child is a reused pid - someone else entirely.
        if parent is not None and _before(parent.created, p.created):
            continue

        names_project = False
        pending = [p]
        while pending and not names_project:
            n = pending.pop()
            for d in dirs:
                if d and n.command_line and d.lower() in n.command_line.lower():
                    names_project = True
            for c in children.get(n.pid, []):
                if c.created is not None and n.created is not None and c.created >= n.created:
                    pending.append(c)
        if names_project:
            found.append(p)
    return found


# ---------------------------------------------------------------------------
# The sequence
# ---------------------------------------------------------------------------

@dataclass
class AutoOptions(run_module.RunOptions):
    """The parameters of bin/phasekit.ps1 that `auto` reads, on top of the run paths' ones."""

    phase: str | None = None  # the positional target, $Phase before the loop sets it
    targets: str | None = None
    push: bool = False


@dataclass
class Detail:
    """One part of a stop note's body: a gate that failed, what the agent said, a log."""

    name: str
    code: int | None
    tail: str


@dataclass
class FallbackResult:
    """What Invoke-RunWithFallback returns: the exit code and, if it handed over, the model now."""

    exit: int
    handed_over: bool
    model: Any
    effort: Any


@dataclass
class _Rejection:
    kind: str
    detail: str
    why: str
    stop_detail: list[Detail]
    next: str


def _spec(value: Any) -> str | None:
    """A model or effort as Initialize-Run applies it: only when it is truthy."""
    return ps_str(value) if ps_truthy(value) else None


def _arbiter_detail(arbiter: review_module.ArbiterResult | None) -> list[Detail]:
    """Get-ArbiterDetail: what an escalating arbiter said, for the stop note."""
    if arbiter is not None and ieq(arbiter.decision, "ESCALATE") and arbiter.text:
        return [Detail("the arbiter, for the owner", None, arbiter.text)]
    return []


@dataclass
class _Sequence:
    """
    One `phasekit auto`: Invoke-Auto's variables, and its nested functions as methods. `model`,
    `effort`, `text`, `file` and `phase` are `$Model`, `$Effort`, `$Text`, `$File` and `$Phase`,
    which Invoke-Run reads from its caller; `extra_prompt` is `$script:ExtraPrompt`.
    """

    cfg: Config
    opts: AutoOptions
    phase: str | None = None
    model: Any = None
    effort: Any = None
    text: str | None = None
    file: str | None = None
    extra_prompt: str = ""
    attempted: set[str] = field(default_factory=set)
    answered: set[str] = field(default_factory=set)
    arbitrated: set[str] = field(default_factory=set)
    # Targets this walk found already done: landing them was not this walk's, nor is their pauseAfter.
    skipped: set[str] = field(default_factory=set)
    # The target `phasekit pause` stopped, when this walk is its resume: its conversation is kept.
    paused_target: str = ""
    run_errors: dict[str, int] = field(default_factory=dict)
    run_gave_up: BaseException | None = None  # $script:RunGaveUp
    run_error_journaled: BaseException | None = None  # $script:RunErrorJournaled
    _woke: bool = False

    @property
    def stop_file(self) -> str:
        return gates_module.join_path(self.cfg.log_dir, "auto-stopped.txt")

    @property
    def done_file(self) -> str:
        return gates_module.join_path(self.cfg.log_dir, "auto-finished.txt")

    # --- one run, as Invoke-Run sees it from here ------------------------------------------

    def _options(self) -> run_module.RunOptions:
        o = self.opts
        return run_module.RunOptions(config=self.cfg.config_path, model=_spec(self.model), effort=_spec(self.effort),
                                     max_retries=o.max_retries, wait_minutes=o.wait_minutes, text=self.text,
                                     file=self.file, no_branch=o.no_branch, dry_run=o.dry_run, force=o.force)

    def _invoke_run(self, mode: str) -> int:
        return run_module.invoke_run(mode, self.phase, self._options(), self.extra_prompt)

    def _newest_log(self, target: str) -> str | None:
        """The target's newest log: `Get-ChildItem -Filter "phase-<target>-*.log"`, by LastWriteTime."""
        pattern = f"phase-{git_module.safe_name(target)}-*.log".lower()
        try:
            names = os.listdir(self.cfg.log_dir)
        except OSError:
            return None
        found = [os.path.join(self.cfg.log_dir, n) for n in names if _wildcard(n.lower(), pattern)]
        found = [f for f in found if os.path.exists(f)]
        if not found:
            return None
        return max(found, key=os.path.getmtime)

    def _last_words(self, target: str, max_chars: int = 4000) -> str:
        last = self._newest_log(target)
        if not last:
            return ""
        return prompt_module.agent_last_words(_log_tail(Path(last), 400), max_chars=max_chars)

    # --- Stop-Auto ---------------------------------------------------------------------------

    def stop(self, target: str, why: str, next_: str, detail: list[Detail] | None = None,
             keep_runner_mark: bool = False) -> None:
        """
        Stop-Auto: the stop note, with the last lines of whatever failed in the file itself. With
        `keep_runner_mark` the stop is one the watchdog is meant to undo: the mark stays and no
        notice goes out.
        """
        body = ""
        for d in detail or []:
            if not d:
                continue
            code = f" (exit {d.code})" if d.code is not None else ""
            body += f"\n--- {d.name}{code} ---\n{d.tail}\n"
        # A here-string of bin/phasekit.ps1: its lines end as that file's do.
        text = os.linesep.join([f"Unattended sequence stopped at {target}", f"{datetime.now():%Y-%m-%d %H:%M}", "",
                                f"Why: {why}", body, f"What to do: {next_}"])
        Path(self.stop_file).write_bytes((text + os.linesep).encode("utf-8", errors="replace"))
        write_auto_progress(f"STOPPED at {target} - {why}")
        close_auto_journal()
        if not keep_runner_mark:
            clear_runner_mark(self.cfg)
        write_host("")
        write_host(f"STOPPED at {target}")
        write_host(f"  {why}")
        write_host(f"  {next_}")
        write_host(f"  Written to: {self.stop_file}")
        if not keep_runner_mark:
            limits_module.notify_owner(self.cfg, f"phasekit stopped at {target}", f"{why}\n\n{next_}",
                                       kind="attention")

    # --- errors mid-run ----------------------------------------------------------------------

    def _journal_error(self, exc: BaseException, summary: str) -> None:
        """Write-RunErrorJournal: the whole error in the journal, under what happened. Once per error."""
        write_auto_progress(f"{self.phase} : {summary}")
        for line in agent_module.format_run_error(exc):
            write_auto_progress(f"    {line}")
        self.run_error_journaled = exc

    def run_resuming(self, run_mode: str) -> int:
        """
        Invoke-RunResuming: one run of a step that survives an error mid-run. The error goes into
        the journal and, after a wait, the same conversation is resumed; a third error, a refusal
        to start or a runner without native commands is raised on.
        """
        how = run_mode
        while True:
            # Per attempt: a fix round that cannot start is a refusal, whatever ran before it.
            agent_module.AGENT.launched = False
            try:
                return self._invoke_run(how)
            except Exception as exc:
                launched = agent_module.AGENT.launched
                native = test_native_command() if launched else True
                mid_run = launched and native
                count = 0
                pinned: str | None = None
                phase = ps_str(self.phase)
                if mid_run:
                    count = 1 + self.run_errors.get(phase.lower(), 0)
                    self.run_errors[phase.lower()] = count
                    pinned = prompt_module.pinned_session(self.cfg, phase)
                wait = run_error_wait(count, launched, native, bool(pinned))
                msg = str(exc)
                of = f"{count} of {len(RUN_ERROR_WAITS) + 1}"
                label = f"{net_double(wait / 60)} min" if wait >= 60 else f"{wait} s"
                at = f"{datetime.now() + timedelta(seconds=wait):%H:%M:%S}"
                if not launched:
                    summary = f"could not start: {msg}"
                elif not native:
                    summary = f"stopped mid-run: this runner can no longer start native commands ({msg})"
                elif wait > 0:
                    summary = (f"stopped mid-run on an error ({of}): {msg} - the agent is stopped; resuming the "
                               f"same conversation in {label}, at ~{at}")
                elif not pinned:
                    summary = f"stopped mid-run on an error ({of}): {msg} - no conversation is left to resume"
                else:
                    summary = f"stopped mid-run on an error ({of}): {msg} - not resumed again"
                self._journal_error(exc, summary)
                # Raised outside the agent's stream, it is not in the log yet.
                log = streams_module.STATE.log_path
                if launched and log and exc is not agent_module.AGENT.error_logged:
                    agent_module.write_run_error_log(log, exc)
                    agent_module.AGENT.error_logged = exc
                if wait <= 0:
                    if mid_run:
                        self.run_gave_up = exc
                    raise
                write_host("")
                write_host(f"  {phase} stopped mid-run on an error ({msg}) - resuming the same conversation in "
                           f"{label} (error {of}).")
                if log:
                    with contextlib.suppress(Exception):
                        streams_module.add_log_line(log, f"{NOTE_MARKER} Resuming the same conversation in {label}, "
                                                         f"at ~{at} (error {of}).")
                time.sleep(wait)
                streams_module.STATE.session_id = pinned
                how = "continue"

    def stop_on_run_error(self, exc: BaseException) -> None:
        """Stop-OnRunError: the stop for an error a step's run raised, with the whole error in it."""
        launched = agent_module.AGENT.launched
        native = test_native_command() if launched else True
        msg = str(exc)
        if exc is not self.run_error_journaled:
            self._journal_error(exc, f"the run threw: {msg}")
        stop = run_failure_stop(ps_str(self.phase), msg, launched, native)
        detail = [Detail("the error, in full", None, "\n".join(agent_module.format_run_error(exc)))] if launched else []
        self.stop(ps_str(self.phase), stop.why, stop.next, detail, keep_runner_mark=stop.keep_mark)

    # --- limitFallback -----------------------------------------------------------------------

    def _back_to_claude(self, home_model: Any, home_effort: Any, home_session: str | None, account: str) -> int:
        """
        The fallback's wait ended because a Claude account is usable again: the step goes back to
        the model it started on, in its own conversation when that was a Claude one (else in a
        fresh session over the branch, told it is a continuation). Python version only.
        """
        cfg, state = self.cfg, limits_module.LIMITS
        phase = ps_str(self.phase)
        self.model, self.effort = home_model, home_effort
        home_spec = home_model if ps_truthy(home_model) else cfg.model
        back = models_module.format_model_label(home_spec, home_effort if ps_truthy(home_effort) else cfg.effort)
        write_auto_progress(f"{phase} : account {account} is usable again - back to {back}")
        state.allow_limit_fallback = True
        state.limit_fallback_pending = False
        if home_session and not re.match(r"(?i)^agy:", home_session):
            streams_module.STATE.session_id = home_session
            with contextlib.suppress(Exception):
                Path(prompt_module.session_file(cfg, phase)).write_bytes((home_session + os.linesep).encode("utf-8"))
            return self.run_resuming("continue")
        self.extra_prompt = ("The session on the fallback model stopped to wait for its quota, in the middle of the "
                             "task; a Claude account is usable again. You continue it; nothing of its work is lost.")
        try:
            return self.run_resuming("finish")
        finally:
            self.extra_prompt = ""

    def run_with_fallback(self, run_mode: str, note: str = "") -> FallbackResult:
        """
        Invoke-RunWithFallback: one step of a target with limitFallback behind it. When every
        Claude account is spent, the step goes on, on the next model in the list, in a fresh
        session over the branch, told what it was in the middle of (`note`). When the list runs
        out, the last session waits for its reset; a model whose login is gone is skipped.

        `$Model` and `$Effort` are this function's own in pwsh once it assigns them: the caller's
        are put back on the way out, and the result says which model the step ended on.
        """
        cfg = self.cfg
        state = limits_module.LIMITS
        state.allow_limit_fallback = True
        state.limit_fallback_pending = False
        state.limit_fallback_list = None
        handed_over = False
        saved = (self.model, self.effort)
        home_model, home_effort = self.model, self.effort
        phase = ps_str(self.phase)
        gone = limits_module.test_agent_login_gone
        label = models_module.format_model_label
        try:
            code = self.run_resuming(run_mode)
            # The conversation that met the limit, to come back to.
            home_session = streams_module.STATE.session_id
            # The list comes from the run that decided to fall back.
            fb_list = state.limit_fallback_list if state.limit_fallback_list is not None else cfg.limit_fallback
            fallbacks = [models_module.model_spec(x) for x in (fb_list or []) if ps_truthy(x)]
            fb = 0
            while state.limit_fallback_pending:
                state.limit_fallback_pending = False
                current = self.model if ps_truthy(self.model) else cfg.model
                source = label(current, self.effort)
                while fb < len(fallbacks) and gone(ps_str(fallbacks[fb].model)):
                    write_auto_progress(f"{phase} : skipping {label(fallbacks[fb].model, fallbacks[fb].effort)} "
                                        "in limitFallback - its login is gone")
                    fb += 1
                if fb >= len(fallbacks):
                    home_spec = home_model if ps_truthy(home_model) else cfg.model
                    if gone(ps_str(current)):
                        if gone(ps_str(home_spec)):
                            # Every model this step could use has lost its login: a person's to fix.
                            write_auto_progress(f"{phase} : no model left with a login - {source} cannot carry on")
                            state.last_stop_reason = "auth"
                            break
                        # Back to where the step started, in its own conversation.
                        self.model, self.effort = home_model, home_effort
                        handed_over = False
                        back = label(home_spec, home_effort if ps_truthy(home_effort) else cfg.effort)
                        write_auto_progress(f"{phase} : no model left in limitFallback - back to {back}, "
                                            "waiting for its reset")
                        state.allow_limit_fallback = False
                        session_file = prompt_module.session_file(cfg, phase)
                        if home_session and not (re.match(r"(?i)^agy:", home_session)
                                                 and not ieq(models_module.agent_backend(ps_str(home_spec)), "agy")):
                            streams_module.STATE.session_id = home_session
                            with contextlib.suppress(Exception):
                                Path(session_file).write_bytes((home_session + os.linesep).encode("utf-8"))
                            code = self.run_resuming("continue")
                        else:
                            self.extra_prompt = (f"The session on {source} stopped because that CLI's login is gone, "
                                                 "in the middle of the task. You continue it; nothing of its work "
                                                 "is lost." + (f"\n\nIt had just been told this, and was acting "
                                                               f"on it:\n{note}" if note else ""))
                            try:
                                code = self.run_resuming("finish")
                            finally:
                                self.extra_prompt = ""
                        break
                    write_auto_progress(f"{phase} : limitFallback exhausted - waiting for the reset on {source}")
                    state.allow_limit_fallback = False
                    # A step that started on Claude watches the Claude accounts while the fallback
                    # waits out its own quota: the first one usable again ends that wait.
                    home_backend = models_module.agent_backend(ps_str(home_spec))
                    state.watch_claude_accounts = (ieq(home_backend, "claude")
                                                   and not ieq(models_module.agent_backend(ps_str(current)), "claude"))
                    state.claude_account_back = ""
                    try:
                        code = self.run_resuming("continue")
                    finally:
                        state.watch_claude_accounts = False
                    if state.claude_account_back:
                        code = self._back_to_claude(home_model, home_effort, home_session, state.claude_account_back)
                        state.claude_account_back = ""
                        handed_over = False
                        if state.limit_fallback_pending:
                            continue
                        break
                    # The last fallback's login can go while it waits for its reset: then the step
                    # goes back to where it started, as above.
                    if code != 0 and state.last_stop_reason == "auth" and gone(ps_str(current)):
                        state.limit_fallback_pending = True
                        continue
                    break
                nxt = fallbacks[fb]
                fb += 1
                self.model, self.effort = nxt.model, nxt.effort
                handed_over = True
                login_gone = gone(ps_str(current))
                what = "login gone" if login_gone else "usage limit"
                write_auto_progress(f"{phase} : {what} on {source} - handing over to {label(nxt.model, nxt.effort)}")
                because = "that CLI's login is gone" if login_gone else "its usage allowance ran out"
                self.extra_prompt = (f"The session on {source} stopped because {because}, in the middle of the task. "
                                     "You continue it on another model; nothing of its work is lost."
                                     + (f"\n\nIt had just been told this, and was acting on it:\n{note}"
                                        if note else ""))
                try:
                    code = self.run_resuming("finish")
                finally:
                    self.extra_prompt = ""
            result = FallbackResult(code, handed_over, self.model, self.effort)
        finally:
            state.allow_limit_fallback = False
            self.model, self.effort = saved
        return result

    # --- the arbiter -------------------------------------------------------------------------

    def arbiter_step(self, stop_target: str, problems: str) -> review_module.ArbiterResult | None:
        """
        Invoke-ArbiterStep: a target that stopped with a question, put to the arbiter when it is
        on - once per target. On ANSWER the answer is recorded and sent in the target's own
        conversation (or to a fresh session over the branch, if that is gone). None when the
        arbiter is off or already had its turn.
        """
        cfg = self.cfg
        if not ps_truthy(cfg.arbiter) or stop_target.lower() in self.arbitrated:
            return None
        self.arbitrated.add(stop_target.lower())
        question = self._last_words(stop_target, max_chars=12000)
        write_auto_progress(f"{stop_target} : stopped with a question - the arbiter reads it")
        try:
            a = review_module.arbiter(cfg, stop_target, problems, question)
        except Exception as exc:
            a = review_module.ArbiterResult(decision="NONE", text=str(exc), log="")
        if not ieq(a.decision, "ANSWER"):
            what = "leaves it to the owner" if ieq(a.decision, "ESCALATE") else "gave no decision"
            write_auto_progress(f"{stop_target} : the arbiter {what}")
            if ieq(a.decision, "ESCALATE"):
                waited = self._wait_for_owner(stop_target, question, a)
                if waited is not None:
                    return waited
            return a
        decisions_file = review_module.add_arbiter_decision(
            cfg.log_dir, stop_target, question, a.text,
            model=models_module.format_model_label(cfg.arbiter_model, cfg.arbiter_effort))
        write_auto_progress(f"{stop_target} : the arbiter answered (decisions.md) - the agent carries on")
        message = ("Answer to your question, from the arbiter: phasekit's independent reviewer, which answers "
                   f"technical questions in the owner's place and records each answer in {decisions_file} "
                   "for the owner to read.\n\n" + a.text)
        self._send_answer(stop_target, message, "the arbiter's answer")
        return a

    def _wait_for_owner(self, target: str, question: str | None,
                        a: review_module.ArbiterResult) -> review_module.ArbiterResult | None:
        """
        "escalationTimeoutHours": a question the arbiter left to the owner waits for an answer,
        with the runner alive, instead of ending the sequence. An answer given meanwhile
        (`phasekit reply`, handed over through auto-answer.txt) is sent in the target's
        conversation; with none by the deadline, the arbiter's recommendation is applied and
        recorded in decisions.md as a default the owner can review. A decision gate is never
        decided by default: it stops, as without the setting. None when the target stops.
        """
        cfg = self.cfg
        hours = float(cfg.escalation_timeout_hours or 0)
        if hours <= 0:
            return None
        gate = is_decision_gate(cfg, target)
        until = datetime.now() + timedelta(hours=hours)
        then = ("it stops for you, as a decision gate is never decided by default" if gate
                else "the arbiter's recommendation is applied and recorded in decisions.md, "
                     "and the sequence carries on")
        answer_file = owner_answer_file(cfg)
        with contextlib.suppress(OSError):
            os.remove(answer_file)
        note = os.linesep.join([
            f"The sequence is waiting for the owner at {target}, until {until:%Y-%m-%d %H:%M}",
            "",
            f"If nobody answers by then, {then}.",
            "",
            "Answer it, and the sequence carries on at once in the same conversation:",
            f'    phasekit reply {target} -Text "your answer"      (or -File <path>)',
            "",
            "--- what the agent said last ---",
            question or "",
            "",
            "--- the arbiter, for the owner ---",
            a.text,
        ])
        atomic_write_bytes(owner_wait_note(cfg), (note + os.linesep).encode("utf-8", errors="replace"))
        atomic_write_bytes(owner_wait_file(cfg), json.dumps({
            "target": target,
            "until": until.isoformat(timespec="seconds"),
            "pid": os.getpid(),
            "machine": socket.gethostname(),
        }).encode("utf-8"))
        write_auto_progress(f"{target} : waiting for the owner until {until:%d/%m/%Y %H:%M} (auto-waiting.txt)")
        write_host("")
        write_host(f"  {target} waits for you until {until:%d/%m/%Y %H:%M}: {owner_wait_note(cfg)}")
        write_host(f'  Answer:  phasekit reply {target} -Text "your answer"')
        limits_module.notify_owner(cfg, f"phasekit needs you at {target}",
                                   f"Answer by {until:%d/%m/%Y %H:%M} with: phasekit reply {target} -Text \"...\". "
                                   f"Otherwise {then}. The question: auto-waiting.txt.", kind="attention")
        answer = self._poll_owner_answer(until, hours)

        if answer:
            review_module.add_arbiter_decision(cfg.log_dir, target, question, answer, model="while waiting",
                                               answered_by="The owner")
            write_auto_progress(f"{target} : the owner answered while the sequence waited - the agent carries on")
            self._send_answer(target, "Answer to your question, from the owner:\n\n" + answer, "the owner's answer")
            return review_module.ArbiterResult(decision="ANSWER", text=answer, log=a.log)
        if gate:
            write_auto_progress(f"{target} : nobody answered in {hours:g} h - a decision gate waits for a person")
            return None
        default = (f"Applied by default: the owner did not answer within {hours:g} h, so the arbiter's "
                   "recommendation stands. Review it; a choice you disagree with is undone with a fix task.\n\n"
                   + a.text)
        decisions_file = review_module.add_arbiter_decision(
            cfg.log_dir, target, question, default,
            model=models_module.format_model_label(cfg.arbiter_model, cfg.arbiter_effort))
        write_auto_progress(f"{target} : nobody answered in {hours:g} h - the arbiter's recommendation is applied "
                            "(decisions.md)")
        limits_module.notify_owner(cfg, f"phasekit went on at {target}",
                                   f"Nobody answered in {hours:g} h, so the arbiter's recommendation was applied. "
                                   "Review it in decisions.md.", kind="attention")
        message = (f"Nobody answered your question within {hours:g} h. Proceed with the option the arbiter "
                   f"recommends below. It is recorded in {decisions_file} as a default the owner will review: "
                   "say in your report and in the commit message that this choice was made by default.\n\n"
                   + a.text)
        self._send_answer(target, message, "the default answer")
        return review_module.ArbiterResult(decision="ANSWER", text=default, log=a.log)

    def _poll_owner_answer(self, until: datetime, hours: float) -> str | None:
        """Poll `auto-answer.txt` until `until`, with a final locked check after the deadline exits."""
        cfg = self.cfg
        answer_file = owner_answer_file(cfg)
        poll = min(30.0, max(0.5, hours * 3600 / 20))

        def _take() -> str | None:
            if not os.path.exists(answer_file):
                return None
            text = Path(answer_file).read_text(encoding="utf-8-sig").strip()
            with contextlib.suppress(OSError):
                os.remove(answer_file)
            return text or None

        answer: str | None = None
        # A wait, not a run: the machine stays awake for the owner's answer whatever "keepAwake"
        # says, as it does through a usage-limit wait (limits.wait_until_deadline).
        limits_module.set_machine_awake()
        try:
            while datetime.now() < until:
                if os.path.exists(answer_file):
                    with file_lock(f"{answer_file}.lock"):
                        answer = _take()
                    if answer:
                        break
                time.sleep(poll)
            if not answer:
                with file_lock(f"{answer_file}.lock"):
                    answer = _take()
                    if not answer:
                        with contextlib.suppress(OSError):
                            os.remove(owner_wait_file(cfg))
        finally:
            limits_module.set_machine_awake(off=True)
            for f in (owner_wait_file(cfg), owner_wait_note(cfg)):
                with contextlib.suppress(OSError):
                    os.remove(f)
        return answer

    def _send_answer(self, stop_target: str, message: str, what: str) -> None:
        """An answer, sent in the target's own conversation, or to a fresh session over the branch."""
        cfg = self.cfg
        has_session = bool(prompt_module.pinned_session(cfg, stop_target))
        # `$Text = ''; $File = ''`: this function's own, so the caller's are put back after.
        saved = (self.text, self.file)
        self.text, self.file = "", ""
        try:
            if has_session:
                self.text = message
                self.run_with_fallback("reply", message)
            else:
                self.extra_prompt = message
                self.run_with_fallback("finish", message)
        except Exception as exc:
            write_host(f"  {what} did not get through ({exc}).")
        finally:
            self.extra_prompt = ""
            self.text, self.file = saved

    # --- Invoke-Auto -------------------------------------------------------------------------

    def _done(self, target: str, item: models_module.SequenceEntry) -> bool:
        return git_module.target_done(self.cfg, target, allow_no_commits=item.allow_no_commits)

    def _ready(self, target: str, item: models_module.SequenceEntry) -> git_module.PhaseReport:
        return git_module.phase_ready(self.cfg, target, allow_no_commits=item.allow_no_commits)

    def _stop_gave_up(self) -> int:
        assert self.run_gave_up is not None
        self.stop_on_run_error(self.run_gave_up)
        return 1

    def walk(self) -> int:
        """Invoke-Auto from the pause check on. The exit code of `phasekit auto`."""
        started = self._start_walk()
        if isinstance(started, int):
            return started
        sequence = started

        # -Model and -Effort on the command line are this run's defaults; a sequence entry
        # overrides them for its own target.
        cli_model = self.opts.model
        cli_effort = self.opts.effort

        while True:
            sequence = self._reread_sequence(sequence)
            item = next((s for s in sequence if s.target.lower() not in self.attempted), None)
            if item is None:
                break
            self.attempted.add(item.target.lower())
            code = self._walk_target(item, cli_model, cli_effort)
            if code is None:
                code = self._pause_after(item, sequence)
            if code is not None:
                return code

        if self.opts.dry_run:
            write_host("")
            write_host(f"Dry run complete. Nothing ran or changed ({len(sequence)} target(s)).")
            return 0
        self._sequence_complete(sequence)
        return 0

    # The walk's steps. A step that returns an int ends the walk with that exit code; one that
    # returns None moves on.

    def _start_walk(self) -> list[models_module.SequenceEntry] | int:
        """Everything before the first target: the pause, the other runner, the listing, the checks."""
        from phasekit.resilience import pause_state, take_resumed_target

        cfg, opts = self.cfg, self.opts

        # A pause holds against every automatic start, and is lifted by `phasekit resume`. Exit 0:
        # a start that correctly declined is not a failure for a scheduler to report.
        paused = pause_state(cfg)
        if paused is not None and not opts.force:
            where = f" at {paused.target}" if paused.target else ""
            write_host("")
            write_host(f"  This sequence is paused{where}. Nothing starts it until:  phasekit resume")
            return 0
        sequence = models_module.auto_sequence(cfg, opts.targets)
        if not opts.dry_run:
            lock_path = Path(f"{runner_file(cfg)}.lock")
            with file_lock(lock_path, error_factory=lambda p: run_module.RunError(
                    f"the runner lock is held by another process ({p})")):
                if self._another_runner():
                    return 1
                _set_runner_mark_unlocked(cfg, "(starting)")
            if paused is not None:
                self.paused_target = paused.target or ""
                with contextlib.suppress(OSError):
                    os.remove(gates_module.join_path(cfg.log_dir, "auto-paused.json"))
            self.paused_target = take_resumed_target(cfg) or self.paused_target
            # Both markers are how a follower knows the sequence ended, and why.
            for marker in (self.stop_file, self.done_file):
                with contextlib.suppress(OSError):
                    os.remove(marker)
            open_auto_journal(cfg)

        to_run = self._list_sequence(sequence)
        if self.opts.push:
            write_host("  Pushing after each merge.")
        if not opts.dry_run:
            write_auto_progress(f"walking {len(sequence)} target(s): {', '.join(s.target for s in sequence)}")
        self._keep_going_after_reboot()

        if self._lint_stops() or self._preflight_stops(to_run):
            return 1
        return sequence

    def _keep_going_after_reboot(self) -> None:
        """
        The -Targets of this walk, for whatever relaunches it (the logon task); and, with
        "resumeAtLogon": true, the logon task itself, so a reboot carries the sequence on
        without the person having to set it up; with "keepAwake": true, no idle sleep while
        this process runs.
        """
        from phasekit import resilience, wakelock

        cfg, opts = self.cfg, self.opts
        if not opts.dry_run:
            resilience.remember_targets(cfg.log_dir, ps_str(opts.targets) if ps_truthy(opts.targets) else "")
        if ps_truthy(cfg.resume_at_logon):
            resilience.register_resume_at_logon(cfg, bool(opts.push), bool(opts.dry_run))
        if ps_truthy(cfg.keep_awake):
            wakelock.keep_awake(bool(opts.dry_run))
            if not opts.dry_run:
                self._woke = True

    def _another_runner(self) -> bool:
        """Two runners on one repository is not a race worth having: True when this one must not start."""
        cfg = self.cfg
        runner = runner_state(cfg)
        if runner is not None and runner.alive and runner.pid != os.getpid() and not self.opts.force:
            if runner.started is None:
                raise run_module.RunError("You cannot call a method on a null-valued expression.")
            write_host("")
            write_host(f"  A sequence is already running here - process {runner.pid}, started "
                       f"{runner.started:%d/%m/%Y %H:%M}, on {runner.target}.")
            write_host("  Watch it with  phasekit dashboard -Watch , or stop that process first.")
            write_host("  -Force starts anyway, which is almost never what you want.")
            return True
        if runner is not None and not runner.alive and runner.here:
            # The one failure an unattended run cannot report: the process that would have
            # reported it is the one that died.
            write_host("")
            write_host(f"  The previous runner (process {runner.pid}) was killed while on {runner.target} - "
                       "it never stopped, it died.")
        return False

    def _list_sequence(self, sequence: list[models_module.SequenceEntry]) -> int:
        """The listing at the start: every target, done or not. How many are left to run."""
        cfg = self.cfg
        write_host("")
        write_host(f"  Unattended sequence — {len(sequence)} target(s)")
        # One reading for the whole listing.
        listing = git_module.repo_snapshot(cfg)
        to_run = 0
        for s in sequence:
            m = s.model if ps_truthy(s.model) else cfg.model
            e = s.effort if ps_truthy(s.effort) else cfg.effort
            done = git_module.target_done(cfg, s.target, listing, allow_no_commits=s.allow_no_commits)
            if not done:
                to_run += 1
            mark = "done" if done else "    "
            note = f"   ({ps_str(s.note)})" if ps_truthy(s.note) else ""
            if models_module.pause_after_text(s) is not None and not done:
                note += "   [pauses after, for the owner's check]"
            write_host(f"    [{mark}] {s.target:<6} {ps_str(m)}/{ps_str(e)}{note}")
        write_host("")
        return to_run

    def _lint_stops(self) -> bool:
        """
        A plan with a structural error fails somewhere in the middle of an unattended night.
        Found here, it costs nothing. Warnings are printed and stop nothing.
        """
        cfg = self.cfg
        if not ps_truthy(cfg.lint_before_auto) or self.opts.dry_run:
            return False
        lint = plan_module.lint_plan(cfg)
        lint_errors = [f for f in lint if ieq(f.level, "error")]
        if lint:
            write_host("")
            for f in lint:
                write_host(plan_module.format_finding(f.level.upper(), f.where, f.message))
        if not lint_errors:
            return False
        self.stop("(the plan)", f"the plan has {len(lint_errors)} error(s), found before any target ran",
                  'phasekit lint   to see them; fix the plan, then rerun phasekit auto ("lintBeforeAuto": '
                  "false skips this check)",
                  [Detail("phasekit lint", None, "\n".join(f"{f.where}: {f.message}" for f in lint_errors))])
        return True

    def _preflight_stops(self, to_run: int) -> bool:
        """
        The same for what the plan cannot say (Get-DoctorFindings -SkipLint). A sequence with
        nothing left to run starts no agent, so it needs none of this.
        """
        from phasekit.doctor import doctor_findings  # the CLI imports this module

        cfg = self.cfg
        if not ps_truthy(cfg.preflight) or self.opts.dry_run or not to_run:
            return False
        found, _, _ = doctor_findings(cfg, skip_lint=True)
        doctor = [f for f in found if f.level.lower() in ("error", "warning")]
        doctor_errors = [f for f in doctor if ieq(f.level, "error")]
        if doctor:
            write_host("")
            for d in doctor:
                write_host(plan_module.format_finding("OK" if ieq(d.level, "info") else d.level.upper(),
                                                      d.where, d.message))
                if d.fix:
                    write_host(plan_module.format_finding("", "", f"fix: {d.fix}"))
        if not doctor_errors:
            return False
        self.stop("(pre-flight)", f"phasekit doctor found {len(doctor_errors)} error(s), before any target ran",
                  'phasekit doctor   to see them; fix them, then rerun phasekit auto ("preflight": false '
                  "skips this check)",
                  [Detail("phasekit doctor", None,
                          "\n".join(f"{d.where}: {d.message}   fix: {d.fix}" for d in doctor_errors))])
        return True

    def _reread_sequence(self, sequence: list[models_module.SequenceEntry]) -> list[models_module.SequenceEntry]:
        """
        Re-read on every iteration, so a target appended to autoSequence while the run is going
        is picked up. -Targets is the exception: an explicit list is the caller's.
        """
        if ps_truthy(self.opts.targets):
            return sequence
        try:
            fresh = models_module.auto_sequence(config_module.load_config(self.cfg.config_path))
            known = {s.target.lower() for s in sequence}
            added = [s for s in fresh if s.target.lower() not in known]
            if added:
                write_host("")
                write_host(f"  autoSequence grew while this run was walking it: "
                           f"{', '.join(s.target for s in added)}")
            return fresh
        except Exception as exc:
            # A half-written config is a normal thing to catch mid-save.
            write_host(f"  autoSequence could not be re-read ({exc}) - continuing with the "
                       "sequence this run started with.")
            return sequence

    def _walk_target(self, item: models_module.SequenceEntry, cli_model: str | None,
                     cli_effort: str | None) -> int | None:
        """One target: run it, retry what is worth retrying, then judge and land it."""
        cfg, opts = self.cfg, self.opts
        target = item.target
        # The entry's own model, else its tier, else the defaults.
        pick = models_module.resolve_target_model(cfg, item, cli_model or "", cli_effort or "")
        self.model = pick.model
        self.effort = pick.effort

        if self._done(target, item):
            self.skipped.add(target.lower())
            write_host(f"  {target} already done — skipping.")
            if not opts.dry_run:
                write_auto_progress(f"{target} already done - skipping")
            return None

        if ps_truthy(item.note):
            write_host("")
            write_host(f"  Note on {target} : {ps_str(item.note)}")

        write_host("")
        write_host("=" * 72)
        write_host(f"  {target}")
        write_host("=" * 72)

        self.phase = target
        if not opts.dry_run:
            set_runner_mark(cfg, target)
            write_auto_progress(f"{target} starting")

        # -DryRun prints each target's prompt and stops there.
        if opts.dry_run:
            self._invoke_run("run")
            return None

        mode = self._start_mode(target)
        verb = {"continue": "resuming", "finish": "finishing what was left on the branch with",
                "run": "running"}[mode]
        on = models_module.format_model_label(self.model if ps_truthy(self.model) else cfg.model,
                                              self.effort if ps_truthy(self.effort) else cfg.effort)
        write_auto_progress(f"{target} : {verb} the agent on {on} ({pick.source})")
        # A precondition that raises stops on purpose, said once; an error after the agent
        # was launched is resumed twice (run_resuming), and only the third reaches here.
        agent_module.AGENT.launched = False
        try:
            res = self.run_with_fallback(mode)
            exit_code = res.exit
            if res.handed_over:
                # From here the target belongs to this model.
                self.model, self.effort = res.model, res.effort
                pick = models_module.TargetModel(self.model, self.effort, pick.tier, "limitFallback")
        except Exception as exc:
            self.stop_on_run_error(exc)
            return 1
        finally:
            limits_module.LIMITS.allow_limit_fallback = False
        write_auto_progress(f"{target} : the agent ended with exit {exit_code}")

        if self._login_gone(target, exit_code):
            return 1
        retried = self._retry_failed_run(target, exit_code)
        if retried is None:
            return 1
        exit_code = retried

        # A run can end non-zero after its work already landed. Ask the outcome, not the
        # exit code.
        if self._done(target, item):
            write_host(f"  {target} landed and merged despite exit {exit_code} - moving on.")
            write_auto_progress(f"{target} : already landed and merged - moving on")
            return None
        return self._settle_target(item, pick, cli_model, cli_effort)

    def _start_mode(self, target: str) -> str:
        """
        Is there work, and is there a conversation? Work on the branch - commits, or uncommitted
        work on disk - decides against starting over; the conversation decides only how to carry on.
        """
        cfg = self.cfg
        session_file = prompt_module.session_file(cfg, target)
        branch_name = f"{ps_str(cfg.branch_prefix)}{target}"
        branch_exists = bool(git_module.git(cfg.code_dir, "rev-parse", "--verify", "--quiet", branch_name).lines)
        own_commits = 0
        if branch_exists:
            counted = git_module.git(cfg.code_dir, "rev-list", "--count",
                                     f"{git_module.main_branch(cfg)}..{branch_name}").lines
            own_commits = int(counted[0]) if counted else 0
        tree_dirty = bool(git_module.git(cfg.code_dir, "status", "--porcelain").lines)
        has_work = branch_exists and (own_commits > 0 or tree_dirty)
        has_session = os.path.exists(session_file)
        # A pause stops an agent at work, and its work need not show on the branch: a target that
        # writes only to ignored folders (an acceptance run under .experiments/) looked like an
        # empty attempt, and its resume threw the conversation away (2026-12-07).
        if not has_work and has_session and branch_exists and ieq(self.paused_target, target):
            write_host(f"  {target} was paused at work - resuming that session.")
            return "continue"
        mode = "continue" if has_work and has_session else "finish" if has_work else "run"

        if has_work:
            evidence = f"{own_commits} commit(s) on the branch" if own_commits > 0 else "uncommitted work on disk"
            if has_session:
                write_host(f"  {target} was already started ({evidence}) - resuming that session, not "
                           "restarting the phase.")
            else:
                write_host(f"  {target} was already started ({evidence}) and its conversation is gone - a "
                           "fresh session finishes it.")
                # One shot at finishing it.
                self.answered.add(target.lower())
        elif has_session:
            # Drop the pin: there is no session worth keeping behind a branch with nothing on it.
            write_host(f"  {target} left a session behind but committed nothing - starting it fresh.")
            with contextlib.suppress(OSError):
                os.remove(session_file)
        return mode

    def _login_gone(self, target: str, exit_code: int) -> bool:
        """An expired login is a person's to fix: True when the walk stops for it."""
        stop_reason = limits_module.LIMITS.last_stop_reason
        if exit_code != 0 and stop_reason == "auth" and ieq(agent_module.AGENT.backend, "agy"):
            self.stop(target, "the Antigravity (agy) login is gone, and no other model could carry on",
                      "Log in again: run  agy  in a terminal, then log in; then  phasekit resume.\n"
                      f"  Nothing of {target} is lost: its branch and its conversation are kept.")
            return True
        if exit_code != 0 and stop_reason == "auth":
            from phasekit.accounts import active_account

            who = active_account()
            self.stop(target, f"the Claude login of account {who.name} has expired",
                      f"Log in again:  {claude_env_command(who.dir)}   then /login\n"
                      "  (or switch to an account that works:  phasekit account <name>), then  phasekit resume.\n"
                      f"  Nothing of {target} is lost: its branch and its conversation are kept.")
            return True
        return False

    def _retry_failed_run(self, target: str, exit_code: int) -> int | None:
        """
        Usage limits are handled inside the run. What reaches here is a question, a crash, or a
        dropped connection; only the last is worth retrying. The exit code it ends with, or None
        when the walk stopped.
        """
        cfg = self.cfg
        tries = 0
        while exit_code != 0 and tries < 5:
            log_now = self._newest_log(target)
            tail = _log_tail(Path(log_now), 40) if log_now else ""

            if test_dead_session(tail):
                # Retrying a conversation this machine no longer holds cannot work: drop the pin
                # and judge what the branch holds.
                write_host("")
                write_host(f"  {target}'s pinned session no longer exists - retrying cannot bring it back.")
                write_host("  Dropping the pin and judging the branch on what is committed to it.")
                write_auto_progress(f"{target} : pinned session gone - judging the branch instead")
                with contextlib.suppress(OSError):
                    os.remove(prompt_module.session_file(cfg, target))
                break

            if not test_transient_failure(tail):
                if tries == 0:
                    # An interruption with no diagnosis at all gets exactly one resume.
                    write_host("")
                    write_host(f"  {target} ended non-zero with no network error in the log — one resume, "
                               "then I stop.")
                else:
                    break
            else:
                write_host("")
                write_host(f"  {target} hit a network error — resuming in 2 min (attempt {tries + 1} of 5).")
                at = f"{datetime.now() + timedelta(minutes=2):%d/%m/%Y %H:%M}"
                note = f"network error - resuming in 2 min, at ~{at} (attempt {tries + 1} of 5)."
                write_auto_progress(f"{target} : {note}")
                if log_now:
                    with contextlib.suppress(Exception), open(log_now, "a", encoding="utf-8", newline="") as handle:
                        handle.write(f"{NOTE_MARKER} A {note}{os.linesep}")
                time.sleep(testhooks.capped_wait(120))

            tries += 1
            if not prompt_module.pinned_session(cfg, target):
                write_host("  ...and there is no conversation left to resume, so this is where it stops.")
                break
            try:
                exit_code = self.run_resuming("continue")
            except Exception as exc:
                self.stop_on_run_error(exc)
                return None
        return exit_code

    def _settle_target(self, item: models_module.SequenceEntry, pick: models_module.TargetModel,
                       cli_model: str | None, cli_effort: str | None) -> int | None:
        """After the run: verify, answer once or ask the arbiter, then review, merge and push."""
        target = item.target
        report = self._ready(target, item)
        write_auto_progress(f"{target} : verify "
                            + ("passed" if report.ok else "failed - " + "; ".join(report.problems)))

        answered = self._answer_unfinished(item, report)
        if not isinstance(answered, git_module.PhaseReport):
            return answered
        report = answered

        arb: review_module.ArbiterResult | None = None
        if not report.ok:
            arb = self.arbiter_step(target, "; ".join(report.problems))
            if self.run_gave_up is not None:
                return self._stop_gave_up()
            if arb is not None and ieq(arb.decision, "ANSWER"):
                if self._done(target, item):
                    write_auto_progress(f"{target} : landed after the arbiter's answer - moving on")
                    return None
                report = self._ready(target, item)

        if not report.ok:
            # The problems say what the repository shows; the agent's last message says why.
            words = self._last_words(target)
            said = [Detail("what the agent said last", None, words)] if words else []
            self.stop(target, "; ".join(report.problems),
                      "Read the log, then answer in the same conversation:\n"
                      f'    phasekit reply {target} -Text "your answer"\n'
                      f"  ...or -File <path> for a long one, or  phasekit continue {target}  to just carry on.",
                      said + _arbiter_detail(arb))
            return 1

        outcome = self._review_and_merge(item, pick)
        if isinstance(outcome, int):
            return outcome
        # The model and effort a fix round chose belong to that round, not to the next target.
        self.model = cli_model
        self.effort = cli_effort
        if outcome == "landed":
            write_auto_progress(f"{target} : landed during a fix round - moving on")
            return None

        write_auto_progress(f"{target} : merged")
        if self.opts.push:
            return self._push(target)
        return None

    def _answer_unfinished(self, item: models_module.SequenceEntry,
                           report: git_module.PhaseReport) -> git_module.PhaseReport | int | None:
        """
        A task that ended without committing has a mechanical answer: give it, once per target.
        With the conversation there, a reply; without, a fresh session. The report to judge the
        target on, or what _walk_target returns.
        """
        cfg = self.cfg
        target = item.target
        if report.ok or not test_unfinished_work_stop(report) or target.lower() in self.answered:
            return report
        self.answered.add(target.lower())
        has_session = bool(prompt_module.pinned_session(cfg, target))
        how = "reply" if has_session else "finish"
        write_host("")
        if has_session:
            write_host(f"  {target} ended without committing - answering it once, in the same conversation.")
        else:
            write_host(f"  {target} ended without committing and its conversation is gone - a fresh "
                       "session finishes it.")
        write_auto_progress(f"{target} : ended without committing - {how}")
        # An exception here falls through to the stop it was trying to avoid.
        try:
            note = ""
            if has_session:
                self.text = prompt_module.unfinished_work_answer(target)
                self.file = ""
                note = self.text
            self.run_with_fallback(how, note)
        except Exception as exc:
            if self.run_gave_up is not None:
                return self._stop_gave_up()
            write_host(f"  that did not get through ({exc}).")
        finally:
            self.text = ""

        if self._done(target, item):
            write_host(f"  {target} landed after the answer - moving on.")
            write_auto_progress(f"{target} : landed after the answer - moving on")
            return None
        return self._ready(target, item)

    def _review_and_merge(self, item: models_module.SequenceEntry,
                          pick: models_module.TargetModel) -> int | Literal["merged", "landed"]:
        """
        Review (when on), then the gates and the merge. A rejection by either is told to the
        target in its own conversation for as many rounds as fixRounds allows. "merged", "landed"
        (by a fix round, merged by its own agent), or the exit code the walk stops with.
        """
        cfg = self.cfg
        target = item.target
        review_wanted = review_module.review_wanted(cfg, item)
        rounds = review_module.fix_rounds(cfg)
        round_no = 0
        previous: review_module.PreviousReview | None = None
        while True:
            rejection: _Rejection | None = None
            if review_wanted:
                reviewed = self._review_rejection(target, previous)
                if isinstance(reviewed, int):
                    return reviewed
                rejection = reviewed

            if rejection is None:
                rejection = self._merge_rejection(item)
                if rejection is None:
                    return "merged"

            if round_no >= len(rounds):
                more = f" (after {len(rounds)} fix round(s))" if rounds else ""
                self.stop(target, rejection.why + more, rejection.next, rejection.stop_detail)
                return 1

            step = rounds[round_no]
            round_no += 1
            if not prompt_module.pinned_session(cfg, target):
                self.stop(target, f"{rejection.why}, and its conversation is gone, so no fix round can be held",
                          rejection.next, rejection.stop_detail)
                return 1
            held = self._fix_round(target, rejection, step, f"{round_no} of {len(rounds)}", pick)
            if isinstance(held, int):
                return held
            pick = held

            if rejection.kind == "review":
                previous = review_module.PreviousReview(findings=rejection.detail,
                                                        answer=self._last_words(target, max_chars=4000))

            after = self._after_fix_round(item, round_no)
            if after is not None:
                return after

    def _review_rejection(self, target: str,
                          previous: review_module.PreviousReview | None) -> _Rejection | int | None:
        """The independent review: its rejection, None when it lets the gates decide, or a stop."""
        cfg = self.cfg
        write_auto_progress(f"{target} : independent review")
        try:
            rv = review_module.review(cfg, target, previous)
        except Exception as exc:
            rv = review_module.ReviewResult(verdict="INCONCLUSIVE", findings=str(exc), log="")
        write_auto_progress(f"{target} : review {rv.verdict}")
        if ieq(rv.verdict, "TAMPERED"):
            self.stop(target, "the repository changed while the read-only reviewer ran",
                      f'git -C "{cfg.code_dir}" status  and  git log  on the branch, then rerun '
                      "phasekit auto",
                      [Detail("review log", None, rv.log)])
            return 1
        if ieq(rv.verdict, "FAIL"):
            return _Rejection(
                kind="review", detail=rv.findings, why=f"the independent review rejected {target}",
                stop_detail=[Detail("review findings", None, rv.findings)],
                next=f"Read the findings and the review log ({rv.log}), then answer:  "
                     f"phasekit reply {target} -File <answer>")
        if ieq(rv.verdict, "INCONCLUSIVE"):
            # The reviewer is an extra layer, not the gate.
            write_host(f"  The review gave no verdict ({rv.findings}) - the gates decide alone.")
            write_auto_progress(f"{target} : review inconclusive - the gates decide alone")
        return None

    def _merge_rejection(self, item: models_module.SequenceEntry) -> _Rejection | None:
        """The gates, then the merge: None when it merged, else the gates' rejection."""
        target = item.target
        write_auto_progress(f"{target} : merging - the gates run first")
        merged = run_module.invoke_merge(target, self._options(), quiet=True,
                                         allow_no_commits=item.allow_no_commits)
        if merged == 0:
            return None
        failures = gates_module.last_gate_failures()
        return _Rejection(
            kind="gates",
            detail="\n".join(f"--- {ps_str(f.name)} (exit {f.code}) ---\n{f.tail}" for f in failures),
            why=gates_module.format_gate_failures(failures),
            stop_detail=[Detail(ps_str(f.name), f.code, f.tail) for f in failures],
            next=f"phasekit merge {target}   to see what blocked it")

    def _fix_round(self, target: str, rejection: _Rejection, step: review_module.FixRound, of: str,
                   pick: models_module.TargetModel) -> models_module.TargetModel | int:
        """One fix round, on the model it names. The target's model from now on, or a stop."""
        cfg = self.cfg
        self.model = step.model if step.model else pick.model
        self.effort = step.effort if step.effort else (None if step.model else pick.effort)
        write_host("")
        write_host(f"  {target} was rejected ({rejection.kind}) - fix round {of}, {step.label}.")
        write_auto_progress(f"{target} : rejected by the {rejection.kind} - fix round {of} ({step.label})")
        # The same CLI resumes the target's own conversation; a round on the other one
        # starts a fresh session over the branch, told what was rejected.
        pinned = ps_str(prompt_module.pinned_session(cfg, target))
        session_backend = "agy" if re.match(r"(?i)^agy:", pinned) else "claude"
        round_model = self.model if ps_truthy(self.model) else cfg.model
        how = "reply" if ieq(models_module.agent_backend(ps_str(round_model)), session_backend) else "finish"
        try:
            message = review_module.rejection_message(target, rejection.kind, rejection.detail, of)
            if how == "reply":
                self.text = message
            else:
                self.extra_prompt = message
            self.file = ""
            res = self.run_with_fallback(how, message)
            if res.handed_over:
                pick = models_module.TargetModel(res.model, res.effort, pick.tier, "limitFallback")
        except Exception as exc:
            if self.run_gave_up is not None:
                return self._stop_gave_up()
            write_host(f"  the fix round did not get through ({exc}).")
        finally:
            self.text = ""
            self.extra_prompt = ""
        return pick

    def _after_fix_round(self, item: models_module.SequenceEntry, round_no: int) -> int | Literal["landed"] | None:
        """
        Where a fix round left the target: "landed", a stop, or None to go round again, where
        the reviewer and the gates judge it.
        """
        target = item.target
        if self._done(target, item):
            return "landed"
        report = self._ready(target, item)
        arb = None
        if not report.ok:
            # The fix round stopped to ask: the arbiter may answer that too.
            arb = self.arbiter_step(target, f"after fix round {round_no}: " + "; ".join(report.problems))
            if self.run_gave_up is not None:
                return self._stop_gave_up()
            if arb is not None and ieq(arb.decision, "ANSWER"):
                if self._done(target, item):
                    return "landed"
                report = self._ready(target, item)
        if not report.ok:
            self.stop(target, f"after fix round {round_no}: " + "; ".join(report.problems),
                      "Read the log, then answer in the same conversation:\n"
                      f'    phasekit reply {target} -Text "your answer"',
                      _arbiter_detail(arb))
            return 1
        return None

    def _pause_after(self, item: models_module.SequenceEntry,
                     sequence: list[models_module.SequenceEntry]) -> int | None:
        """
        "pauseAfter": the target landed in this walk and targets are left, so the sequence stops
        for a person to check the product as a whole - what no per-target review can judge. It
        is a pause like `phasekit pause`: nothing restarts it (logon task, watchdog) until
        `phasekit resume`, which carries on with the same command line. Exit 0: stopping here
        is the plan, not a failure.
        """
        from phasekit.resilience import process_command_line, set_pause_state

        cfg = self.cfg
        target = item.target
        what = models_module.pause_after_text(item)
        if what is None or self.opts.dry_run or target.lower() in self.skipped or not self._done(target, item):
            return None
        snapshot = git_module.repo_snapshot(cfg)
        left = [s.target for s in sequence
                if not git_module.target_done(cfg, s.target, snapshot, allow_no_commits=s.allow_no_commits)]
        if not left:
            return None  # nothing after it: the sequence is complete, and its own notice says so
        set_pause_state(cfg, left[0], process_command_line(os.getpid()), reason=f"after {target}: {what}")
        write_auto_progress(f"PAUSED after {target} for the owner's check: {what}")
        line = self._stats_line()
        if line:
            write_auto_progress(f"stats: {line}")
        write_auto_progress("phasekit resume carries on with " + ", ".join(left))
        close_auto_journal()
        clear_runner_mark(cfg)
        write_host("")
        write_host(f"PAUSED after {target}, as its pauseAfter asks.")
        write_host(f"  Check: {what}")
        write_host(f"  Left: {len(left)} target(s), from {left[0]}. When the check is done:  phasekit resume")
        limits_module.notify_owner(cfg, f"phasekit paused after {target} for your check",
                                   f"Check: {what}\n\n{len(left)} target(s) left. Then:  phasekit resume",
                                   kind="attention")
        return 0

    def _stats_line(self) -> str:
        """The one-line statistics of the sequence; never what stops a walk."""
        from phasekit import stats as stats_module

        try:
            return stats_module.summary_line(stats_module.collect(self.cfg, self.opts.targets))
        except Exception:
            return ""

    def _push(self, target: str) -> int | None:
        """-Push: the code repository, then the notes repository that carries the ledger."""
        cfg = self.cfg
        if git_module.push_with_retry(cfg.code_dir) != 0:
            self.stop(target, "push failed, and retrying did not help",
                      f'git -C "{cfg.code_dir}" push   to see what the remote says, then rerun phasekit auto')
            return 1
        # The notes repo carries the ledger: pushing only the code repo leaves it alone.
        notes = git_module.notes_repo(cfg)
        tracked = bool(notes) and bool(git_module.git(notes or "", "rev-parse", "--abbrev-ref", "@{upstream}",
                                                      quiet=True).lines)
        if notes and tracked and git_module.push_with_retry(notes) != 0:
            self.stop(target, "push of the notes repository failed, and retrying did not help",
                      f'git -C "{notes}" push   to see what the remote says, then rerun phasekit auto')
            return 1
        write_auto_progress(f"{target} : pushed")
        return None

    def _sequence_complete(self, sequence: list[models_module.SequenceEntry]) -> None:
        """Every target ran, verified and merged: the marker, the journal, the notice."""
        cfg = self.cfg
        text = os.linesep.join(["Unattended sequence complete", f"{datetime.now():%Y-%m-%d %H:%M}", "",
                                "Every target ran, verified and merged."])
        Path(self.done_file).write_bytes((text + os.linesep).encode("utf-8"))
        clear_runner_mark(cfg)
        report = self._final_stats()
        if report:
            write_auto_progress(f"stats: {report[0]}")
        # Last, always: a follower knows the sequence is over by this line.
        write_auto_progress("sequence complete - every target ran, verified and merged")
        close_auto_journal()
        write_host("")
        write_host("Sequence complete. Every target ran, verified and merged.")
        for line in report[1:]:
            write_host(line)
        summary = f"\n\n{report[0]}" if report else ""
        limits_module.notify_owner(cfg, "phasekit: sequence complete",
                                   f"{len(sequence)} target(s) ran, verified and merged into "
                                   f"{git_module.main_branch(cfg)}.{summary}", kind="done")

    def _final_stats(self) -> list[str]:
        """
        The statistics of a finished sequence, saved as stats.json and stats.txt in the log
        folder: its one-line summary, then the report. Empty when they cannot be read - a
        finished sequence is never failed by its own bookkeeping.
        """
        from phasekit import stats as stats_module

        if self.opts.dry_run:
            return []
        try:
            s = stats_module.collect(self.cfg, self.opts.targets)
            stats_module.save_stats(self.cfg, s)
            return [stats_module.summary_line(s), *stats_module.format_stats(s)]
        except Exception:
            return []


def _wildcard(name: str, pattern: str) -> bool:
    """A `-Filter` wildcard: `*` any run of characters, `?` one; nothing else is special."""
    regex = "".join(".*" if c == "*" else "." if c == "?" else re.escape(c) for c in pattern)
    return re.fullmatch(regex, name, re.DOTALL) is not None


def invoke_auto(opts: AutoOptions) -> int:
    """
    Invoke-Auto: walks a list of targets unattended - run, verify, merge, next - and stops at the
    first thing that needs a person, saying exactly what and where. Skipping a failed target to
    "make progress" would build every later one on top of something nobody looked at.

    What it raises is pwsh's uncaught throw: the caller reports the message and exits 1.
    """
    try:
        cfg = config_module.load_config(opts.config)
    except config_module.ConfigError as exc:
        raise run_module.RunError(str(exc)) from exc
    if opts.model:
        cfg.model = opts.model
    if opts.effort:
        cfg.effort = opts.effort
    if opts.max_retries:
        cfg.max_retries = opts.max_retries
    if opts.wait_minutes:
        cfg.wait_minutes = opts.wait_minutes
    # Each run moves to workingDir; the config is pinned by its resolved path for the rest of it.
    sequence = _Sequence(cfg=cfg, opts=opts, phase=opts.phase, model=opts.model, effort=opts.effort,
                         text=opts.text, file=opts.file)
    agent_module.AGENT.error_logged = None
    prev_sigterm: Any = None
    installed_sigterm = False
    if hasattr(signal, "SIGTERM") and threading.current_thread() is threading.main_thread():
        def _handle_sigterm(_signum: int, _frame: Any) -> None:
            pid = agent_module.AGENT.active_pid
            if pid is not None:
                with contextlib.suppress(Exception):
                    agent_module.stop_process_tree(pid)
            raise SystemExit(143)

        prev_sigterm = signal.signal(signal.SIGTERM, _handle_sigterm)
        installed_sigterm = True
    try:
        return sequence.walk()
    finally:
        if installed_sigterm:
            signal.signal(signal.SIGTERM, prev_sigterm)
        if sequence._woke:
            from phasekit import wakelock as wakelock_module

            wakelock_module.release_wake_lock()
        gates_module.close_auto_journal()
