"""
Running the agent: the launch, the stall guard that stops an agent gone silent, and the stop of
a whole process tree. The Python counterpart of Invoke-Agent, Start-StallGuard,
Select-AgentProcess, Stop-StallGuard and Stop-ProcessTree in legacy/pwsh/lib/PhaseKit.ps1 (PLAN.md 3.9).

What the agent writes is logged and rendered by phasekit.streams. A resume under a chosen
account first copies the conversation across from the account that holds it
(phasekit.accounts.copy_session_to_account); the retries around a run are phasekit.limits'.
"""

from __future__ import annotations

import contextlib
import io
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field

from phasekit import accounts, clock, loopguard, streams, testhooks
from phasekit.gates import write_host
from phasekit.lessons import ieq, lower_invariant
from phasekit.models import AgentCommand, command_line, convert_to_agent_command
from phasekit.plan import tail_lines
from phasekit.usage import NOTE_MARKER, net_double

# How long an agent may stay silent ($script:StallMinutes). The caller passes the config's.
STALL_MINUTES = 45.0
# Antigravity idle and waiting on background tasks: a state that does not end by itself.
AGY_IDLE_PATTERN = r"root agent idle; waiting for \d+ background task"
_CONSOLE_HOSTS = ("conhost", "openconsole")


@dataclass
class AgentState:
    backend: str = ""  # $script:LastAgentBackend: whose allowance a limit belongs to
    stalled: bool = False  # $script:LastAgentStalled
    launched: bool = False  # $script:AgentLaunched: an exception from here on is the run failing
    error_logged: BaseException | None = None  # $script:RunErrorLogged: the error already in the log
    active_pid: int | None = None  # currently running agent subprocess PID for signal cleanup

    def reset(self) -> None:
        self.backend = ""
        self.stalled = False
        self.launched = False
        self.error_logged = None
        self.active_pid = None


AGENT = AgentState()


# ---------------------------------------------------------------------------
# An error mid-run (PLAN.md 1.16)
# ---------------------------------------------------------------------------

def format_run_error(exc: BaseException) -> list[str]:
    """
    Format-RunError: the whole of an error a run threw, as lines. pwsh writes the exception with
    its .NET stack and then where in phasekit it was thrown; Python's traceback says both.
    """
    import traceback  # only on the way out of a failing run

    text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    return [line.rstrip() for line in text.splitlines() if line.strip()]


def write_run_error_log(log_path: str, exc: BaseException) -> None:
    """
    Write-RunErrorLog: the whole error at the end of the log of the attempt that threw, as
    phasekit notes. Never raises: it is written while a run is failing.
    """
    with contextlib.suppress(Exception):
        streams.add_log_line(log_path, "")
        streams.add_log_line(log_path, f"{NOTE_MARKER} The run stopped on an error: {exc}")
        for line in format_run_error(exc):
            streams.add_log_line(log_path, f"{NOTE_MARKER}   {line}")


# ---------------------------------------------------------------------------
# Processes
# ---------------------------------------------------------------------------

@dataclass
class ProcessRow:
    """One process as Select-AgentProcess reads it: Id, ParentId, Name and StartTime (epoch s)."""
    pid: int
    ppid: int
    name: str
    start: float | None = None


# On Linux: the wall clock minus the boot clock, as at the last launch_moment.
_BOOT_OFFSET: float | None = None


def launch_moment() -> float:
    """
    time.time(), for the moment an agent is launched: the -Since of the guards that look for
    it. On Linux it also keeps how far the wall clock stood from the boot clock a process's
    start is counted in, and _proc_start converts with that offset, not the one of the moment
    it looks: a wall clock stepped in between (NTP, a virtual machine's time sync - WSL moved
    it by seconds within a minute, 2026-11-26) would otherwise put an agent started just after
    this moment before it.
    """
    global _BOOT_OFFSET
    now = time.time()
    if sys.platform == "linux":
        _BOOT_OFFSET = now - time.clock_gettime(time.CLOCK_BOOTTIME)
    return now


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    # A kernel32 of its own: the prototypes set here must not change ctypes.windll's.
    _KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _TH32CS_SNAPPROCESS = 0x2
    _PROCESS_TERMINATE = 0x1
    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _STILL_ACTIVE = 259
    _INVALID_HANDLE = ctypes.c_void_p(-1).value

    class _ProcessEntry(ctypes.Structure):
        _fields_ = [  # the ctypes layout of PROCESSENTRY32W
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    _KERNEL32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _KERNEL32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    _KERNEL32.Process32FirstW.restype = wintypes.BOOL
    _KERNEL32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
    _KERNEL32.Process32NextW.restype = wintypes.BOOL
    _KERNEL32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
    _KERNEL32.OpenProcess.restype = wintypes.HANDLE
    _KERNEL32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _KERNEL32.GetProcessTimes.restype = wintypes.BOOL
    _KERNEL32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    _KERNEL32.GetExitCodeProcess.restype = wintypes.BOOL
    _KERNEL32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _KERNEL32.TerminateProcess.restype = wintypes.BOOL
    _KERNEL32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
    _KERNEL32.CloseHandle.restype = wintypes.BOOL
    _KERNEL32.CloseHandle.argtypes = [wintypes.HANDLE]
    _KERNEL32.GetSystemDirectoryW.restype = wintypes.UINT
    _KERNEL32.GetSystemDirectoryW.argtypes = [wintypes.LPWSTR, wintypes.UINT]

    def _processes() -> list[ProcessRow]:
        """Get-Process: every process with its parent, from one toolhelp snapshot. No native command."""
        snap = _KERNEL32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
        if not snap or snap == _INVALID_HANDLE:
            return []
        rows: list[ProcessRow] = []
        try:
            entry = _ProcessEntry()
            entry.dwSize = ctypes.sizeof(_ProcessEntry)
            ok = _KERNEL32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                rows.append(ProcessRow(int(entry.th32ProcessID), int(entry.th32ParentProcessID), entry.szExeFile))
                ok = _KERNEL32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            _KERNEL32.CloseHandle(snap)
        return rows

    def _handle_start(handle: wintypes.HANDLE, *, check_alive: bool = False) -> float | None:
        if check_alive:
            code = wintypes.DWORD()
            if _KERNEL32.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value != _STILL_ACTIVE:
                return None
        created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
        if not _KERNEL32.GetProcessTimes(handle, ctypes.byref(created), ctypes.byref(exited),
                                         ctypes.byref(kernel), ctypes.byref(user)):
            return None
        ticks = (int(created.dwHighDateTime) << 32) | int(created.dwLowDateTime)
        return ticks / 1e7 - 11644473600.0  # FILETIME counts 100 ns from 1601

    def _start_of(row: ProcessRow) -> float | None:
        """Process.StartTime, or None where pwsh's `try { $p.StartTime } catch { }` gets nothing."""
        handle = _KERNEL32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, row.pid)
        if not handle:
            return None
        try:
            return _handle_start(handle)
        finally:
            _KERNEL32.CloseHandle(handle)

    def process_start(pid: int) -> float | None:
        """O(1) single-PID start time lookup (epoch seconds), or None when the process is gone."""
        if pid <= 0:
            return None
        handle = _KERNEL32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        try:
            return _handle_start(handle, check_alive=True)
        finally:
            _KERNEL32.CloseHandle(handle)

    def _terminate(pid: int) -> None:
        """Stop-Process -Force -ErrorAction SilentlyContinue: TerminateProcess, as .NET's Kill, exit code -1."""
        handle = _KERNEL32.OpenProcess(_PROCESS_TERMINATE, False, pid)
        if not handle:
            return
        try:
            _KERNEL32.TerminateProcess(handle, 0xFFFFFFFF)
        finally:
            _KERNEL32.CloseHandle(handle)

    def _taskkill() -> str:
        """Join-Path ([Environment]::SystemDirectory) 'taskkill.exe'."""
        buffer = ctypes.create_unicode_buffer(260)
        size = _KERNEL32.GetSystemDirectoryW(buffer, 260)
        system = buffer.value if 0 < size < 260 else os.path.join(os.environ.get("SYSTEMROOT", r"C:\Windows"),
                                                                  "System32")
        return os.path.join(system, "taskkill.exe")

    def _kill_tree_natively(pid: int) -> bool:
        """
        taskkill /PID <id> /T /F, started directly: no window, both outputs redirected and
        drained, a 30 s wait and then a kill. Whether it did the job: exit 0, or 128 ("not
        found"), which leaves nothing to do either.
        """
        try:
            done = subprocess.run([_taskkill(), "/PID", str(pid), "/T", "/F"], stdin=subprocess.DEVNULL,
                                  capture_output=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW,
                                  check=False)
        except (OSError, subprocess.SubprocessError):
            return False
        return done.returncode in (0, 128)

else:
    import signal

    def _proc_start(pid: int) -> float | None:
        """
        On Linux, when a process started, to the clock tick, from /proc/<pid>/stat: ps's
        lstart counts from a boot time kept in whole seconds, and so can put a child up to a
        second before the moment it started - before -Since, for an agent started just after
        it (measured on Ubuntu, 2026-11-26). The end of that tick, as lstart's end of second,
        on the wall clock as it stood at the last launch_moment. None off Linux, or when the
        process is gone.
        """
        if sys.platform != "linux":
            return None
        try:
            with open(f"/proc/{pid}/stat", "rb") as f:
                tail = f.read().rsplit(b")", 1)[1].split()
                if tail[0] == b"Z":
                    return None
                ticks = int(tail[19])  # field 22, starttime
            offset = _BOOT_OFFSET if _BOOT_OFFSET is not None else time.time() - time.clock_gettime(time.CLOCK_BOOTTIME)
            return offset + (ticks + 1) / os.sysconf("SC_CLK_TCK")
        except (OSError, IndexError, ValueError):
            return None

    def _processes() -> list[ProcessRow]:
        """Get-Process: every process with its parent and start, from `ps`."""
        env = dict(os.environ, LC_ALL="C")
        try:
            child = subprocess.Popen(["ps", "-A", "-o", "pid=,ppid=,lstart=,comm="], stdin=subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
        except OSError:
            return []
        try:
            out, _ = child.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate()
            return []
        rows: list[ProcessRow] = []
        for line in out.decode("utf-8", errors="replace").splitlines():
            parts = line.split(None, 7)
            if len(parts) < 8 or not parts[0].isdigit() or not parts[1].isdigit():
                continue
            if int(parts[0]) == child.pid:  # ps itself: a child of this process, never the agent
                continue
            try:
                # lstart has whole seconds: the end of that second, so a child started just
                # after -Since is never taken for one started before it.
                start: float | None = time.mktime(time.strptime(" ".join(parts[2:7]), "%a %b %d %H:%M:%S %Y")) + 0.999
            except (ValueError, OverflowError):
                start = None
            rows.append(ProcessRow(int(parts[0]), int(parts[1]), os.path.basename(parts[7]), start))
        return rows

    def _start_of(row: ProcessRow) -> float | None:
        if sys.platform == "linux":
            precise = _proc_start(row.pid)
            if precise is not None:
                return precise
        return row.start

    def process_start(pid: int) -> float | None:
        """O(1) single-PID start time lookup (epoch seconds), or None when the process is gone."""
        if pid <= 0:
            return None
        if sys.platform == "linux":
            return _proc_start(pid)
        env = dict(os.environ, LC_ALL="C")
        try:
            done = subprocess.run(
                ["ps", "-o", "lstart=", "-p", str(pid)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                env=env,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        text = done.stdout.decode("utf-8", errors="replace").strip()
        if done.returncode != 0 or not text:
            return None
        try:
            return time.mktime(time.strptime(" ".join(text.split()), "%a %b %d %H:%M:%S %Y")) + 0.999
        except (ValueError, OverflowError):
            return None

    def _terminate(pid: int) -> None:
        """Stop-Process -Force -ErrorAction SilentlyContinue: SIGKILL."""
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGKILL)

    def _kill_tree_natively(pid: int) -> bool:
        return False


def select_agent_process(runner_pid: int, since: float, processes: list[ProcessRow] | None = None) -> list[int]:
    """
    Select-AgentProcess: the PIDs of the agent a stall guard was started for - the runner's
    direct children that started at or after `since`. Never the runner itself, and never a
    console host (conhost, OpenConsole), whenever it started: without its console the runner
    cannot start another native command. `processes` takes the rows directly, for tests.
    """
    if processes is None:
        processes = [ProcessRow(r.pid, runner_pid, r.name, _start_of(r))
                     for r in _processes() if r.ppid == runner_pid and r.pid != runner_pid]
    found: list[int] = []
    for p in processes:
        if p.ppid != runner_pid or p.pid == runner_pid:
            continue
        name = lower_invariant(p.name)
        if name.endswith(".exe"):
            name = name[:-4]
        if name in _CONSOLE_HOSTS:
            continue
        if p.start is None or p.start < since:
            continue
        found.append(p.pid)
    return found


def stop_process_tree(pid: int) -> None:
    """
    Stop-ProcessTree: a process and everything under it - the claude, the gates it started and
    the test server those started. On Windows taskkill does it, started directly (see
    _kill_tree_natively); when it cannot start or does not end, the walk below, which needs no
    native command, does the job.
    """
    if _kill_tree_natively(pid):
        return
    rows = _processes()
    by_pid = {r.pid: r for r in rows}
    if pid not in by_pid:
        return
    children: dict[int, list[ProcessRow]] = {}
    for r in rows:
        if r.pid != r.ppid:
            children.setdefault(r.ppid, []).append(r)

    visited: set[int] = set()

    def _walk(curr_pid: int) -> None:
        if curr_pid in visited:
            return
        visited.add(curr_pid)
        me = by_pid.get(curr_pid)
        if me is None:
            return
        born = _start_of(me)
        for child in children.get(curr_pid, ()):
            # A child older than its parent names a parent id that has since been reused: it
            # belongs to somebody else.
            child_born = _start_of(child)
            if born is not None and child_born is not None and child_born < born:
                continue
            _walk(child.pid)
        _terminate(curr_pid)

    _walk(pid)


# ---------------------------------------------------------------------------
# The stall guard
# ---------------------------------------------------------------------------

@dataclass
class StallGuard:
    """What Start-StallGuard hands back: its thread and the synchronized state."""
    stop: threading.Event
    thread: threading.Thread | None = None
    stalled: bool = False
    stopped: list[int] = field(default_factory=list)


def _tail(path: str, count: int) -> list[str]:
    """Get-Content -Tail <count>, read from the end: a log can be many megabytes."""
    return tail_lines(path, count)


def start_stall_guard(log_path: str, minutes: float, since: float | None = None,
                      runner_pid: int | None = None) -> StallGuard | None:
    """
    Start-StallGuard: watches the agent's log from a thread of its own while the agent runs,
    and stops the agent's process tree once the log has not grown for `minutes`. When the
    log's last lines are Antigravity idle and waiting on background tasks, a fifth of that.
    What it stops is the agent and nothing else (select_agent_process). None when it is off.
    """
    if not minutes > 0:  # NaN included, as -not ($Minutes -gt 0)
        return None
    since_at = launch_moment() if since is None else since
    runner = os.getpid() if runner_pid is None else runner_pid
    guard = StallGuard(stop=threading.Event())
    # Silence is measured on a clock that stops while the machine sleeps (phasekit.clock): a
    # night asleep is not an agent that went quiet. It starts now, not when the thread first
    # runs, which a busy machine can delay.
    start_growth = clock.awake()
    start_seen: tuple[int, int] | None = None
    if os.path.exists(log_path):
        with contextlib.suppress(OSError):
            st = os.stat(log_path)
            start_seen = (st.st_size, st.st_mtime_ns)

    def watch() -> None:
        last_growth = start_growth
        seen = start_seen
        poll = max(0.5, min(15.0, minutes * 60 / 6))
        while not guard.stop.is_set():
            if guard.stop.wait(round(poll * 1000) / 1000):  # Start-Sleep -Milliseconds ([int] ...)
                break
            limit = minutes
            if os.path.exists(log_path):
                with contextlib.suppress(OSError):
                    st = os.stat(log_path)
                    now_seen = (st.st_size, st.st_mtime_ns)
                    if now_seen != seen:
                        seen = now_seen
                        last_growth = clock.awake()
                try:
                    tail = "\n".join(_tail(log_path, 2))
                except OSError:
                    tail = ""
                if re.search(AGY_IDLE_PATTERN, tail, re.IGNORECASE):
                    limit = minutes / 5
            elapsed = clock.awake() - last_growth
            if elapsed / 60 < limit:
                continue
            guard.stalled = True
            # Chosen before the first stop: what stopping starts (taskkill.exe is a child of
            # the runner too) is not the agent.
            agent = select_agent_process(runner, since_at)
            guard.stopped = agent
            for pid in agent:
                stop_process_tree(pid)
            break

    guard.thread = threading.Thread(target=watch, name="phasekit-stall-guard", daemon=True)
    guard.thread.start()
    return guard


def stop_stall_guard(guard: StallGuard | None) -> bool:
    """Stop-StallGuard: ends the guard. Whether it had found the agent stuck and stopped it."""
    if guard is None:
        return False
    guard.stop.set()
    if guard.thread is not None:
        guard.thread.join(20)
        guard.thread = None
    return bool(guard.stalled)


# ---------------------------------------------------------------------------
# The launch
# ---------------------------------------------------------------------------

def _exit_code(code: int) -> int:
    """$LASTEXITCODE is an Int32: a Windows exit code past 0x7FFFFFFF reads negative."""
    return code - (1 << 32) if code > 0x7FFFFFFF else code


def _guard_line(line: str, launched_at: float, pid: int | None = None) -> None:
    """
    The loop guard on one line of the stream (Invoke-Agent's render block): compacted twice
    with no change to the tree, or no change for noProgressMinutes, stops the agent here, and
    invoke_agent_retries sets it back to work.
    """
    guard = loopguard.GUARD
    if guard is None or guard.action:
        return
    step = loopguard.step_compaction(guard) if loopguard.is_compaction_line(line) else ""
    if not step:
        step = loopguard.step_watch(guard)
    if step:
        guard.action = step
        if pid is not None:
            stop_process_tree(pid)
        else:
            for child_pid in select_agent_process(os.getpid(), launched_at):
                stop_process_tree(child_pid)


def _stream(cmd: AgentCommand, log_path: str, session_file: str, launched_at: float = 0.0,
            *, env: dict[str, str] | None = None) -> int:
    """
    `& $exe @runArgs 2>&1 | % { Add-LogLine; Write-StreamLine }`: every line the agent writes,
    standard error merged in, logged and rendered as it comes. UTF-8 on the pipe, whatever the
    console's code page. Returns the exit code.
    """
    from phasekit.limits import AGY_AUTH_PATTERN  # limits imports this module

    exe = shutil.which(cmd.exe) or cmd.exe  # a claude.cmd is found through PATHEXT, as pwsh finds it
    agy = ieq(cmd.backend, "agy")
    # Standard input closed for agy: without a login it asks for an authorization code on
    # stdin, and an open one held it there until its own timeout (`@() | & agy`).
    proc = subprocess.Popen(command_line(exe, cmd.args), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            stdin=subprocess.DEVNULL if agy else None, env=env)
    assert proc.stdout is not None
    AGENT.active_pid = proc.pid
    login_gone = False
    # For tests only (tests/README.md): the line of the agent's that is exactly this text makes
    # the read fail, with the error a holder of the log made pwsh's Add-Content throw (1.16).
    fault = testhooks.stream_fault()
    try:
        with io.TextIOWrapper(proc.stdout, encoding="utf-8", errors="replace", newline=None) as out:
            for raw in out:
                line = raw[:-1] if raw.endswith("\n") else raw
                if fault and line == fault:
                    raise ValueError("Stream was not readable.")
                streams.add_log_line(log_path, line)
                streams.write_stream_line(line, session_file)
                # What agy itself wrote outside its JSON stream: its words for a lost login.
                if (agy and not line.lstrip().startswith("{")
                        and re.search(AGY_AUTH_PATTERN, line, re.IGNORECASE)):
                    login_gone = True
                _guard_line(line, launched_at, proc.pid)
        proc.wait()
    except BaseException:
        # The pipeline stopped part way (an error rendering a line, Ctrl+C): the native
        # command's tree is stopped with it, rather than left writing to nobody. pwsh itself
        # leaves it running; Invoke-Agent stops it since 1.16, in its catch.
        if proc.poll() is None:
            stop_process_tree(proc.pid)
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(30)
        raise
    finally:
        if AGENT.active_pid == proc.pid:
            AGENT.active_pid = None
    code = _exit_code(proc.returncode)
    # A lost login is a failure whatever agy's exit code says, so the retry loop reads why.
    return 1 if code == 0 and login_gone else code


def invoke_agent(claude_args: list[str], log_path: str, session_file: str, *, allow_credits: bool = False,
                 stall_minutes: float = STALL_MINUTES) -> int:
    """
    Invoke-Agent: runs claude (or agy) and renders its stream-json output as one readable line
    per event. Plain text output prints nothing until the very end of a run that can last an
    hour, which is indistinguishable from a hang. Returns the agent's exit code; 1 for an agent
    the stall guard stopped.
    """
    from phasekit.cli import version_line  # the CLI imports this module

    streams.reset_stream_clock()
    # Claude Code or Antigravity, decided by the model or by the conversation resumed.
    cmd = convert_to_agent_command(claude_args, allow_credits=allow_credits)
    AGENT.backend = cmd.backend
    write_host("")
    write_host("-" * 72)
    shown = "agy" if ieq(cmd.backend, "agy") else "claude"
    write_host(f"{shown} {' '.join(cmd.args)}")

    # Read at every start, so `phasekit account` reaches the very next claude. Claude
    # accounts only: Antigravity runs under the account its own CLI signed in with.
    account = accounts.active_account()
    env = os.environ.copy()
    if not env.get("CLAUDE_CONFIG_DIR"):
        env.pop("CLAUDE_CONFIG_DIR", None)
    claude = ieq(cmd.backend, "claude")
    # `claude -p` stops background subagents ten minutes after its own last turn, working or not,
    # drops what they had done and still reports success. The stall guard already stops an
    # agent that has gone silent, and a working subagent writes to the log: with the guard on,
    # it alone decides, so no work is cut off at ten minutes. A value the user set stays.
    if claude and stall_minutes > 0 and "CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS" not in env:
        env["CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS"] = "0"
    if claude and account.chosen:
        write_host(f"account {account.name}  ({account.dir})")
        # A `--resume <id>` whose conversation is in another account is copied across first.
        at = claude_args.index("--resume") if "--resume" in claude_args else -1  # [array]::IndexOf
        if 0 <= at < len(claude_args) - 1 and not accounts.copy_session_to_account(claude_args[at + 1], account.dir):
            write_host(f"conversation {claude_args[at + 1]} not found in any account - the resume will fail")
        env["CLAUDE_CONFIG_DIR"] = account.dir
    # A new log opens with the version line; every retry, resume and restart appends to the
    # same log, so only the first attempt finds it missing or empty.
    try:
        empty = not os.path.exists(log_path) or (os.path.isfile(log_path) and os.path.getsize(log_path) == 0)
    except OSError:
        empty = False
    if empty:
        with contextlib.suppress(Exception):  # pwsh's bare catch
            streams.add_log_line(log_path, f"{NOTE_MARKER} {version_line()}")
    # Which account this attempt runs under, in the log itself.
    if claude and account.name and not ieq(account.name, "(environment)"):
        with contextlib.suppress(Exception):
            streams.add_log_line(log_path, f"{NOTE_MARKER} account {account.name}")
    write_host("-" * 72)

    AGENT.stalled = False
    streams.STATE.log_path = log_path
    AGENT.launched = True
    # The agent is whatever the runner starts from this moment on: the guard finds it among
    # the runner's children by the moment, as pwsh's has to.
    launched_at = launch_moment()
    guard = start_stall_guard(log_path, stall_minutes, since=launched_at)
    # The loop guard counts only the time an agent runs, never a wait between two attempts.
    loop = loopguard.GUARD
    loopguard.begin_segment(loop, launched_at)
    try:
        code = _stream(cmd, log_path, session_file, launched_at, env=env)
        if stop_stall_guard(guard):
            AGENT.stalled = True
            note = (f"{NOTE_MARKER} No output for {net_double(stall_minutes)} min: "
                    "the agent was stuck and has been stopped.")
            write_host("")
            write_host(note)
            with open(log_path, "a", encoding="utf-8", newline="") as f:  # two Add-Content calls
                f.write(os.linesep)
                f.write(note + os.linesep)
            if code == 0:
                code = 1
        if loop is not None and loop.action and code == 0:
            code = 1
        return code
    except Exception as exc:
        # Invoke-Agent's catch: the agent is already stopped (_stream), the whole error goes
        # into the log, and the error goes on up as it came.
        write_run_error_log(log_path, exc)
        AGENT.error_logged = exc
        raise
    finally:
        loopguard.end_segment(loop)
        stop_stall_guard(guard)
