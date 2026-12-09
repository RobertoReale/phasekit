"""
What keeps a sequence alive across terminals, crashes and reboots, PLAN.md 3.15: the Python
counterpart of lib/PhaseKit.ps1's pause file (`Get-PauseFile`, `Get-PauseState`,
`Set-PauseState`), its process helpers (`Get-ProcessCommandLine`, `Split-CommandLineArgs`,
`Remove-StaleGitLock`; `Stop-ProcessTree` is `agent.stop_process_tree`, ported with the stall
guard) and the watchdog's check (`Get-WatchdogFile`, `Invoke-WatchdogCheck`); of
bin/phasekit.ps1's `Start-Detached`, `-Detach` dispatch, `Invoke-Pause` and `Invoke-Resume`; and
of the two scripts that register a scheduled task, tools/watchdog.ps1 and
tools/resume-at-logon.ps1.

The scripts are not `phasekit` commands, and an installed package has no tools/ folder, so they
are this module's own command line:

    python -m phasekit.resilience watchdog -Once -Config path/to/phasekit.json
    python -m phasekit.resilience watchdog -Install -Push -Config path/to/phasekit.json
    python -m phasekit.resilience resume-at-logon -Install -Push -Config path/to/phasekit.json

with the scripts' parameters, and one more, `-DryRun`, which prints what `-Install` or
`-Uninstall` would register or remove and changes nothing (PLAN.md 3.15: the registration is
tested that way, never by registering a real task). resume-at-logon registers a Task Scheduler
task on Windows, as the script does, a launchd agent on macOS and a systemd user unit on Linux,
where the script only prints how to set one up (PLAN.md 3.15 asks for the three).
"""

from __future__ import annotations

import contextlib
import getpass
import hashlib
import os
import plistlib
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import IO, Any
from xml.sax.saxutils import escape as xml_escape

from phasekit import agent as agent_module
from phasekit import auto as auto_module
from phasekit import config as config_module
from phasekit.config import Config
from phasekit.gates import join_path, round_trip_now, write_host

# ---------------------------------------------------------------------------
# Pausing
# ---------------------------------------------------------------------------
#
# A pause stops the whole process tree now, and leaves a marker that every automatic start
# honours; a resume carries on the same target in the same conversation. Nothing a pause
# throws away was progress: the branch, the files on disk and the transcript all stay.


def resumed_target_file(config: Config) -> str:
    """`auto-resumed.txt`: the target `phasekit resume` lifted a pause on, read once by the runner it starts."""
    return join_path(config.log_dir, "auto-resumed.txt")


def take_resumed_target(config: Config) -> str:
    """The target a resume lifted a pause on, and the marker gone; "" when there is none."""
    path = resumed_target_file(config)
    try:
        with open(path, encoding="utf-8-sig") as f:
            target = f.read().strip()
    except OSError:
        return ""
    with contextlib.suppress(OSError):
        os.remove(path)
    return target


def pause_file(config: Config) -> str:
    """Get-PauseFile."""
    return join_path(config.log_dir, "auto-paused.json")


@dataclass
class PauseState:
    """Get-PauseState: when the sequence was paused, on which target, and the runner's command line."""

    since: datetime | None
    target: str
    command: str
    argv: list[str] | None = None
    # Why it stopped when the sequence paused itself ("pauseAfter"); empty for `phasekit pause`.
    reason: str = ""


def pause_state(config: Config) -> PauseState | None:
    """
    Get-PauseState: None when the sequence is not paused. A marker that cannot be read still
    means paused: a half-written file must not be what lets the logon task start a run
    somebody asked to hold.
    """
    import json

    path = pause_file(config)
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8-sig") as f:
            p = json.load(f)
    except (OSError, ValueError):
        p = None
    if not isinstance(p, dict) or not p:
        return PauseState(None, "", "")
    raw_argv = p.get("argv")
    argv = list(raw_argv) if isinstance(raw_argv, list) and all(isinstance(a, str) for a in raw_argv) else None
    return PauseState(
        config_module.parse_datetime(p.get("since")),
        config_module.ps_str(p.get("target")),
        config_module.ps_str(p.get("command")),
        argv=argv,
        reason=config_module.ps_str(p.get("reason")),
    )


def set_pause_state(
    config: Config,
    target: str,
    command: str,
    reason: str = "",
    argv: list[str] | None = None,
) -> None:
    """
    Set-PauseState: `[ordered]@{ since; target; command } | ConvertTo-Json | Set-Content`, and
    the reason when the sequence paused itself (the pwsh version reads the marker and ignores it).
    """
    from phasekit.lessons import to_json

    file = pause_file(config)
    os.makedirs(os.path.dirname(file), exist_ok=True)
    state: dict[str, Any] = {"since": round_trip_now(), "target": target, "command": command}
    if reason:
        state["reason"] = reason
    if argv:
        state["argv"] = list(argv)
    with open(file, "wb") as f:
        f.write(to_json(state).encode("utf-8", errors="replace"))


def process_command_line(pid: int) -> str:
    """
    Get-ProcessCommandLine: Win32_Process.CommandLine on Windows ('' for a process this user
    cannot read), /proc/<pid>/cmdline with its NULs as spaces on Linux, `ps -ww -o args=` on
    macOS, '' without one.
    """
    if sys.platform == "win32":
        return auto_module._command_line(pid) or ""
    path = f"/proc/{pid}/cmdline"
    if not os.path.exists(path):
        if sys.platform != "darwin":
            return ""
        # macOS has no /proc: ps gives the same words, joined by spaces, unshortened (-ww).
        # Without it a pause recorded no command, and resume could not start the runner again.
        try:
            done = subprocess.run(["ps", "-ww", "-o", "args=", "-p", str(pid)], stdin=subprocess.DEVNULL,
                                  capture_output=True, timeout=30, check=False)
        except (OSError, subprocess.SubprocessError):
            return ""
        return done.stdout.decode("utf-8", errors="replace").strip() if done.returncode == 0 else ""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return ""
    if not raw:
        return ""
    parts = [p.decode("utf-8", errors="replace") for p in raw.rstrip(b"\0").split(b"\0")]
    return subprocess.list2cmdline(parts) if any(parts) else ""


def split_command_line_args(command_line: str) -> str:
    """
    Split-CommandLineArgs: a command line without its executable, which is what a relaunch hands
    the same executable. The executable is either quoted or ends at the first space.
    """
    s = command_line.lstrip()
    if s.startswith('"'):
        end = s.find('"', 1)
        if end < 0:
            return ""
        return s[end + 1:].strip()
    space = s.find(" ")
    if space < 0:
        return ""
    return s[space + 1:].strip()


_MODULE = re.compile(r"(?:^|\s)-m\s+phasekit(?:\s|$)", re.IGNORECASE)
_PWSH_SCRIPT = re.compile(r'(?:^|\s)(?:"[^"]*phasekit\.ps1"|[^\s"]*phasekit\.ps1)(?:\s+(?P<rest>.*))?$', re.IGNORECASE)


def resume_arguments(command_line: str) -> tuple[str, bool]:
    """
    Get-ResumeArguments: what a resume hands this Python to start the paused runner again, and
    whether the runner was the other implementation's. The arguments of the command line it was
    started with (split_command_line_args); but a runner pwsh started - `pwsh -File
    ...\\phasekit.ps1 auto ...` - cannot be handed to Python as it is: its phasekit arguments go
    after `-m phasekit` instead, the way start_detached starts a runner, so the sequence carries
    on in this implementation. A project can switch implementation while paused (invariant 4,
    PLAN.md 4.1).
    """
    arg_line = split_command_line_args(command_line)
    # A Python runner runs the phasekit module; only a command line that does not, and names
    # bin/phasekit.ps1, is the other implementation's.
    m = None if _MODULE.search(arg_line) else _PWSH_SCRIPT.search(arg_line)
    if m is None:
        return arg_line, False
    rest = (m.group("rest") or "").strip()
    return "-m phasekit" + (" " + rest if rest else ""), True


def stop_process_tree(pid: int) -> None:
    """Stop-ProcessTree: the process and everything under it (agent.stop_process_tree)."""
    agent_module.stop_process_tree(pid)


def git_running() -> bool:
    """`[bool] (Get-Process git)`: is a process named git running anywhere on this machine?"""
    for row in agent_module._processes():
        name = row.name.lower()
        if name.endswith(".exe"):
            name = name[:-4]
        if name == "git":
            return True
    return False


def remove_stale_git_lock(repo_dir: str, git_is_running: bool | None = None) -> bool:
    """
    Remove-StaleGitLock: delegates to `phasekit.git.remove_stale_git_lock`, checking
    `git_running()` when `git_is_running` is not specified.
    """
    from phasekit import git as git_module

    running = git_running() if git_is_running is None else git_is_running
    return git_module.remove_stale_git_lock(repo_dir, is_git_running=running)


# ---------------------------------------------------------------------------
# The watchdog's check
# ---------------------------------------------------------------------------
#
# A mark still on disk whose process is gone means one thing only - the run was killed - since
# a sequence that finished and one that stopped on purpose both clear it. That is the single
# case worth restarting. Three deaths inside three hours is a fault no relaunch will fix.


def watchdog_file(config: Config) -> str:
    """Get-WatchdogFile."""
    return join_path(config.log_dir, "auto-watchdog.json")


@dataclass
class WatchdogVerdict:
    """
    What Invoke-WatchdogCheck decides:

        idle       no mark - finished, stopped on purpose, or never started
        running    the runner is alive
        elsewhere  the mark belongs to another machine, which says nothing here
        restart    the mark is here and its process is gone: relaunch it
        given-up   it has been relaunched too often, too recently, to keep trying
    """

    action: str
    why: str
    restarts: int
    target: str | None = None


def watchdog_check(config: Config, max_restarts: int = 3, window_minutes: int = 180,
                   now: datetime | None = None) -> WatchdogVerdict:
    """
    Invoke-WatchdogCheck: reads the sequence's state and decides, recording a restart when it
    calls for one. It never launches anything; the caller does.
    """
    import json

    now = now or datetime.now()
    file = watchdog_file(config)
    history: list[datetime] = []
    if os.path.exists(file):
        try:
            with open(file, encoding="utf-8-sig") as f:
                raw = json.load(f)
            restarts = raw.get("restarts") if isinstance(raw, dict) else None
            for r in restarts if isinstance(restarts, list) else [restarts]:
                with contextlib.suppress(ValueError, OverflowError):
                    history.append(auto_module._json_datetime(r))
        except (OSError, ValueError):
            pass
    # Anything older than the window is not evidence of anything.
    recent = [h for h in history if (now - h).total_seconds() / 60 < window_minutes]

    state = auto_module.runner_state(config)
    if state is None:
        return WatchdogVerdict("idle", "no sequence is running here", len(recent))
    if state.alive:
        return WatchdogVerdict("running", f"process {state.pid} is on {state.target}", len(recent))
    if not state.here:
        return WatchdogVerdict("elsewhere", f"the mark belongs to {state.machine}", len(recent))

    if len(recent) >= max_restarts:
        return WatchdogVerdict("given-up", f"restarted {len(recent)} times in the last {window_minutes} minutes "
                               "and it keeps dying", len(recent), state.target)

    from phasekit.lessons import to_json

    recent.append(now)
    os.makedirs(os.path.dirname(file), exist_ok=True)
    with open(file, "wb") as f:
        f.write(to_json({"restarts": [round_trip_now(r) for r in recent]}).encode("utf-8"))
    return WatchdogVerdict("restart", f"process {state.pid} was killed while on {state.target}", len(recent),
                           state.target)


# ---------------------------------------------------------------------------
# Starting this Python again
# ---------------------------------------------------------------------------

def _console_python(path: str) -> str:
    """pythonw.exe's python.exe beside it: a runner needs a console, for itself and its git."""
    if sys.platform == "win32" and os.path.basename(path).lower() == "pythonw.exe":
        console = os.path.join(os.path.dirname(path), "python.exe")
        if os.path.exists(console):
            return console
    return path


def interpreter() -> tuple[str, dict[str, str]]:
    """
    `(Get-Process -Id $PID).Path`, for Python: the executable that starts this same Python, and
    what its environment needs. A virtual environment's python.exe on Windows is a launcher that
    starts the base interpreter as a child of its own, so the process started would not be the
    runner: its pid would not be the one the runner's mark names, and the console would belong
    to the launcher. The base interpreter is started instead, with __PYVENV_LAUNCHER__ naming the
    environment's python.exe, as the launcher itself does: one process, in the environment.
    """
    exe = _console_python(sys.executable)
    base = _console_python(getattr(sys, "_base_executable", "") or "")
    if (sys.platform == "win32" and base and os.path.exists(base)
            and os.path.normcase(os.path.abspath(base)) != os.path.normcase(os.path.abspath(exe))):
        return base, {"__PYVENV_LAUNCHER__": exe}
    return exe, {}


def parse_arguments(arguments: str) -> list[str]:
    """
    How .NET splits ProcessStartInfo.Arguments into argv off Windows (ParseArgumentsIntoList),
    the rules of the Windows C runtime: quotes group, backslashes escape only a quote, and
    two quotes inside quotes are one.
    """
    results: list[str] = []
    i, n = 0, len(arguments)
    while i < n:
        while i < n and arguments[i] in " \t":
            i += 1
        if i == n:
            break
        current: list[str] = []
        in_quotes = False
        while i < n:
            slashes = 0
            while i < n and arguments[i] == "\\":
                i += 1
                slashes += 1
            if slashes:
                if i >= n or arguments[i] != '"':
                    current.append("\\" * slashes)
                else:
                    current.append("\\" * (slashes // 2))
                    if slashes % 2:
                        current.append('"')
                        i += 1
                continue
            c = arguments[i]
            if c == '"':
                if in_quotes and i < n - 1 and arguments[i + 1] == '"':
                    current.append('"')
                    i += 1
                else:
                    in_quotes = not in_quotes
                i += 1
                continue
            if c in " \t" and not in_quotes:
                break
            current.append(c)
            i += 1
        results.append("".join(current))
    return results


def start_hidden(exe: str, arguments: str, env: dict[str, str]) -> subprocess.Popen[bytes]:
    """
    `Start-Process -FilePath $exe -ArgumentList $arguments -WindowStyle Hidden -PassThru`: the
    arguments are one string, passed as they are. On Windows the process gets a console of its
    own, hidden, as Start-Process gives it; elsewhere there is no window to hide, and .NET
    splits the string by the Windows rules before it starts the process. Elsewhere, too, the
    process gets /dev/null for its streams and a session of its own (Start-Unattached): it
    neither writes into the terminal it left, nor holds open the caller's pipe, nor ends
    with that terminal.
    """
    if sys.platform == "win32":
        info = subprocess.STARTUPINFO()  # type: ignore[attr-defined,unused-ignore]
        info.dwFlags |= subprocess.STARTF_USESHOWWINDOW  # type: ignore[attr-defined,unused-ignore]
        info.wShowWindow = 0  # SW_HIDE
        line = subprocess.list2cmdline([exe]) + (" " + arguments if arguments else "")
        return subprocess.Popen(line, env=env, close_fds=True, startupinfo=info,
                                creationflags=subprocess.CREATE_NEW_CONSOLE)  # type: ignore[attr-defined,unused-ignore]
    return subprocess.Popen([exe, *parse_arguments(arguments)], env=env, close_fds=True, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


# ---------------------------------------------------------------------------
# -Detach
# ---------------------------------------------------------------------------

def forward_args(command: str, args: Any) -> list[str]:
    """
    What bin/phasekit.ps1's dispatch hands a detached child: the same command minus -Detach.
    Only these parameters travel, each when it is set (a 0 is not): -DryRun, -Force, -Full and
    the rest are left behind, as pwsh leaves them.
    """
    fwd = [command]
    if args.phase:
        fwd.append(args.phase)
    for name, value in (("Text", args.text), ("File", args.file), ("Config", args.config), ("Model", args.model),
                        ("Effort", args.effort), ("Session", args.session)):
        if value:
            fwd += [f"-{name}", value]
    for name, number in (("MaxRetries", args.max_retries), ("WaitMinutes", args.wait_minutes)):
        if number:
            fwd += [f"-{name}", str(number)]
    if args.targets:
        fwd += ["-Targets", args.targets]
    if args.push:
        fwd.append("-Push")
    if args.no_branch:
        fwd.append("-NoBranch")
    if getattr(args, "force", False):
        fwd.append("-Force")
    return fwd


def start_detached(forward: list[str]) -> int:
    """
    Start-Detached: relaunches this command in an independent process. PHASEKIT_DETACHED stops
    the child from detaching again. Arguments are quoted via subprocess.list2cmdline so spaces,
    quotes, backslashes and empty arguments survive round-tripping.
    """
    exe, extra = interpreter()
    arguments = subprocess.list2cmdline(["-m", "phasekit", *forward])
    env = dict(os.environ, **extra)
    env["PHASEKIT_DETACHED"] = "1"
    proc = start_hidden(exe, arguments, env)

    # A child that dies instantly is the normal failure here, and it dies silently because its
    # window is hidden. Confirm it is actually alive before promising it is.
    time.sleep(3)
    if proc.poll() is not None:
        write_host("")
        write_host(f"The detached process exited immediately (code {proc.returncode}).")
        write_host("Run the same command without -Detach to see why.")
        return 1

    write_host("")
    write_host(f"Detached: pid {proc.pid}. It keeps running if you close this window.")
    write_host("Watch it:  phasekit logs -Follow")
    write_host(f"Stop it:   {config_module.stop_pid_hint(proc.pid)}")
    return 0


# ---------------------------------------------------------------------------
# pause and resume
# ---------------------------------------------------------------------------

def _add_content(path: str, line: str) -> None:
    """Add-Content -ErrorAction SilentlyContinue: one line, the platform's line break."""
    with contextlib.suppress(OSError), open(path, "a", encoding="utf-8", newline="") as f:
        f.write(line + os.linesep)


def _remove(path: str) -> None:
    """Remove-Item -LiteralPath -ErrorAction SilentlyContinue."""
    with contextlib.suppress(OSError):
        os.remove(path)


def _argv_rest(argv: Sequence[str] | None) -> list[str]:
    if not argv:
        return []
    if len(argv) >= 3 and argv[1] == "-m" and argv[2].lower() == "phasekit":
        return list(argv[3:])
    return list(argv[1:])


def _pause_command(runner: auto_module.RunnerState) -> str:
    if runner.argv:
        if len(runner.argv) >= 3 and runner.argv[1] == "-m":
            return subprocess.list2cmdline(runner.argv)
        exe, _ = interpreter()
        return subprocess.list2cmdline([exe, "-m", "phasekit", *runner.argv[1:]])
    return process_command_line(runner.pid)


def invoke_pause(cfg: Config) -> int:
    """
    Invoke-Pause: stops the sequence now and keeps it stopped - across a reboot, the logon task
    and the watchdog - until `phasekit resume`.
    """
    runner = auto_module.runner_state(cfg)
    already = pause_state(cfg)
    write_host("")

    if runner is not None and runner.alive:
        set_pause_state(cfg, runner.target, _pause_command(runner), argv=runner.argv)
        stop_process_tree(runner.pid)
        # A command the agent sent to the background hangs from a shell that has already exited,
        # so the tree above never reached it - and it keeps the ports the next gate needs.
        orphans = (auto_module.orphaned_work(runner.started, [cfg.code_dir, cfg.code_dir.replace("\\", "/")])
                   if runner.started else [])
        for o in orphans:
            stop_process_tree(o.pid)
        if orphans:
            write_host(f"  Also stopped {len(orphans)} process tree(s) it had left running in the background.")
        # Deliberate, so it must not read as a killed run - the one thing the watchdog restarts.
        _remove(auto_module.runner_file(cfg))
        _add_content(auto_module.auto_journal_file(cfg),
                     f"{datetime.now():%H:%M:%S}  PAUSED at {runner.target} - phasekit resume carries on")
        write_host(f"  Paused at {runner.target}. The runner (process {runner.pid}) and everything it started "
                   "are stopped.")
    elif already is not None:
        where = f" at {already.target}" if already.target else ""
        write_host(f"  Already paused{where}. Nothing restarts it until:  phasekit resume")
        write_host("")
        return 0
    else:
        # Nothing running now, but the logon task or the watchdog could start it later - a dead
        # runner's mark is exactly what the watchdog restarts. The marker holds them.
        set_pause_state(cfg, runner.target if runner is not None else "", "")
        _remove(auto_module.runner_file(cfg))
        write_host("  No sequence is running. It is paused anyway, so nothing starts it on its own.")

    write_host("  Nothing is lost: the branch, the files on disk and the conversation stay as they are.")
    write_host("  Safe to close the lid or shut down. To carry on:  phasekit resume")
    write_host("")
    return 0


RESUME_TASK = "phasekit-resume"


def resume_task_name(cfg: Config) -> str:
    """
    The logon task "resumeAtLogon" registers for this sequence: one per project, named after
    its folder and its config, so a second project's registration does not replace the first's.
    """
    folder = os.path.basename(cfg.code_dir.rstrip("\\/"))
    project = re.sub(r"[^A-Za-z0-9]+", "-", folder).strip("-").lower()[:40] or "project"
    config = os.path.normcase(os.path.abspath(cfg.config_path))
    return f"{RESUME_TASK}-{project}-{hashlib.sha1(config.encode('utf-8')).hexdigest()[:6]}"


def _resume_task_for(cfg: Config, platform: str, task: str) -> bool:
    """Whether the logon task `task` is registered and resumes this sequence."""
    if platform == "windows":
        return _scheduled_resume_task(cfg, task)
    folder = _launch_agents_dir() if platform == "macos" else _systemd_user_dir()
    file = os.path.join(folder, f"{task}.plist" if platform == "macos" else f"{task}.service")
    try:
        with open(file, "rb") as f:
            raw = f.read()
    except OSError:
        return False
    target = os.path.normcase(os.path.abspath(cfg.config_path))
    if platform == "macos":
        try:
            data = plistlib.loads(raw)
            prog_args = data.get("ProgramArguments", []) if isinstance(data, dict) else []
            return any(
                isinstance(a, str) and a and os.path.normcase(os.path.abspath(a)) == target
                for a in prog_args
            )
        except Exception:
            pass
    text = raw.decode("utf-8", errors="replace")
    return cfg.config_path in text or target in os.path.normcase(text)


def _scheduled_resume_task(cfg: Config, task: str = RESUME_TASK) -> bool:
    """
    `Get-ScheduledTask -TaskName <task>` whose first action's arguments name this sequence's
    config, on Windows only.
    """
    if sys.platform != "win32":
        return False
    xml = _schtasks_xml(task)
    if xml is None:
        return False
    m = re.search(r"<Exec>.*?<Arguments>(.*?)</Arguments>", xml, re.DOTALL)
    if not m:
        return False
    from xml.sax.saxutils import unescape

    args_text = unescape(m.group(1), {"&quot;": '"', "&apos;": "'"})
    target = os.path.normcase(os.path.abspath(cfg.config_path))
    return any(
        tok and os.path.normcase(os.path.abspath(tok)) == target for tok in parse_arguments(args_text)
    ) or target in os.path.normcase(args_text)


def invoke_resume(cfg: Config) -> int:
    """
    Invoke-Resume: ends a pause and starts the sequence again, detached. The target it stopped
    on is picked up the way `auto` picks up any unfinished one: its conversation, resumed over
    the work on its branch.
    """
    write_host("")
    runner = auto_module.runner_state(cfg)
    if runner is not None and runner.alive:
        write_host(f"  The sequence is already running - process {runner.pid}, on {runner.target}.")
        write_host("")
        return 0

    pause = pause_state(cfg)
    if remove_stale_git_lock(cfg.code_dir):
        write_host("  Removed a .git/index.lock left by the stopped run.")
    # The runner this starts reads which target the pause stopped at work, so that target's
    # conversation is resumed even when nothing it did shows on the branch.
    if pause is not None and pause.target:
        with contextlib.suppress(OSError), open(resumed_target_file(cfg), "w", encoding="utf-8") as f:
            f.write(pause.target + "\n")
    _remove(pause_file(cfg))

    # Through the logon task when there is one for this sequence: it parents the runner to the
    # scheduler, so the run survives the terminal - and the session - that typed this.
    task = next((t for t in (resume_task_name(cfg), RESUME_TASK) if _scheduled_resume_task(cfg, t)), None)
    saved_rest = _argv_rest(pause.argv) if pause is not None else []
    if task is not None:
        _run_quiet(["schtasks", "/Run", "/TN", task])
        how = f"the {task} task"
    elif pause is not None and (saved_rest or split_command_line_args(pause.command)):
        if saved_rest:
            arguments = subprocess.list2cmdline(["-m", "phasekit", *saved_rest])
            other = False
        else:
            arguments, other = resume_arguments(pause.command)
        if other:
            write_host("  The paused runner was the pwsh implementation's: this one carries on, with its arguments.")
        exe, extra = interpreter()
        env = dict(os.environ, **extra)
        env["PHASEKIT_DETACHED"] = "1"
        start_hidden(exe, arguments, env)
        how = "the command the paused runner was started with"
    else:
        write_host("  The pause is lifted, but nothing records how this sequence was started. Start it as usual:")
        write_host("    phasekit auto -Push -Detach")
        write_host("")
        return 1

    # The task detaches once more before the runner announces itself, so give it a moment
    # rather than reporting a start that simply has not happened yet.
    deadline = time.monotonic() + 40
    while True:
        time.sleep(2)
        runner = auto_module.runner_state(cfg)
        if (runner is not None and runner.alive) or time.monotonic() >= deadline:
            break

    if runner is not None and runner.alive:
        write_host(f"  Resumed through {how} - process {runner.pid}, on {runner.target}.")
        write_host("  Watch it:  phasekit dashboard -Watch")
        write_host("")
        return 0
    write_host(f"  Started through {how}, but no runner has announced itself yet.")
    write_host("  Check  phasekit status  in a minute; the journal is logs/auto-progress.log.")
    write_host("")
    return 1


# ---------------------------------------------------------------------------
# The scheduler: Task Scheduler, launchd, systemd
# ---------------------------------------------------------------------------

def _run_quiet(argv: list[str]) -> subprocess.CompletedProcess[bytes] | None:
    """A native command, its output captured, no window; None when it cannot start."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        return subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=120, check=False,
                              creationflags=flags)
    except (OSError, subprocess.SubprocessError):
        return None


def _decode(raw: bytes) -> str:
    """What schtasks, launchctl or systemctl printed: UTF-16 with its BOM, UTF-8, else the console's code page."""
    if raw.startswith(b"\xff\xfe"):
        return raw.decode("utf-16", errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("mbcs" if sys.platform == "win32" else "latin-1", errors="replace")


def _schtasks_xml(name: str) -> str | None:
    """`schtasks /Query /TN <name> /XML`: the task's definition, None when there is no such task."""
    done = _run_quiet(["schtasks", "/Query", "/TN", name, "/XML"])
    if done is None or done.returncode != 0:
        return None
    return _decode(done.stdout)


def _schtasks_row(name: str) -> list[str] | None:
    """
    The first row of `schtasks /Query /TN <name> /V /FO CSV /NH`. Its headers are in the
    system's language, so the columns are taken by position: 2 next run, 3 status, 5 last run,
    6 last result, 8 task to run.
    """
    import csv

    done = _run_quiet(["schtasks", "/Query", "/TN", name, "/V", "/FO", "CSV", "/NH"])
    if done is None or done.returncode != 0:
        return None
    rows = [r for r in csv.reader(_decode(done.stdout).splitlines()) if r]
    return rows[0] if rows and len(rows[0]) > 8 else None


def _user() -> str:
    """$env:USERNAME, else the login name."""
    return os.environ.get("USERNAME") or os.environ.get("USER") or getpass.getuser()


def _xml_text(value: str) -> str:
    return xml_escape(value, {'"': "&quot;"})


def task_xml(*, description: str, trigger: str, command: str, arguments: str, working_dir: str,
             execution_limit: str) -> str:
    """
    The Task Scheduler definition Register-ScheduledTask makes of the scripts' action, trigger
    and settings: the current user, only while logged on, no elevation and no stored password;
    on batteries too, started late when the moment was missed, one instance at a time.
    """
    user = f"{os.environ.get('USERDOMAIN', socket.gethostname())}\\{_user()}"
    lines = [
        '<?xml version="1.0" encoding="UTF-16"?>',
        '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">',
        "  <RegistrationInfo>",
        f"    <Description>{_xml_text(description)}</Description>",
        "  </RegistrationInfo>",
        "  <Triggers>",
        *[f"    {line}" for line in trigger.replace("{user}", _xml_text(user)).splitlines()],
        "  </Triggers>",
        "  <Principals>",
        '    <Principal id="Author">',
        f"      <UserId>{_xml_text(user)}</UserId>",
        "      <LogonType>InteractiveToken</LogonType>",
        "      <RunLevel>LeastPrivilege</RunLevel>",
        "    </Principal>",
        "  </Principals>",
        "  <Settings>",
        "    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>",
        "    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>",
        "    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>",
        "    <StartWhenAvailable>true</StartWhenAvailable>",
        f"    <ExecutionTimeLimit>{execution_limit}</ExecutionTimeLimit>",
        "  </Settings>",
        '  <Actions Context="Author">',
        "    <Exec>",
        f"      <Command>{_xml_text(command)}</Command>",
        f"      <Arguments>{_xml_text(arguments)}</Arguments>",
        f"      <WorkingDirectory>{_xml_text(working_dir)}</WorkingDirectory>",
        "    </Exec>",
        "  </Actions>",
        "</Task>",
    ]
    return "\r\n".join(lines) + "\r\n"


def _systemd_quote(arg: str) -> str:
    """One word of a systemd command line or assignment: quoted when it must be, % and $ doubled."""
    arg = arg.replace("%", "%%").replace("$", "$$")
    if arg and not re.search(r"[\s\"'\\;]", arg):
        return arg
    return '"' + arg.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _launch_agents_dir() -> str:
    return os.path.join(os.path.expanduser("~"), "Library", "LaunchAgents")


def _systemd_user_dir() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "systemd", "user")


def _tool_python() -> str:
    """
    The interpreter a scheduled task starts. On Windows pythonw.exe, beside python.exe, so the
    task opens no console window; elsewhere this one.
    """
    exe = sys.executable
    if sys.platform == "win32":
        windowless = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.exists(windowless):
            return windowless
    return exe


def _platform_name() -> str:
    if sys.platform == "win32":
        return "windows"
    return "macos" if sys.platform == "darwin" else "linux"


@dataclass
class Registration:
    """What -Install registers: the files written and the commands run, in order."""

    files: list[tuple[str, str]]  # path, content
    commands: list[list[str]]
    xml: str | None = None  # the Task Scheduler definition, handed to schtasks through a temporary file


def _print_registration(reg: Registration, what: str) -> None:
    write_host("")
    write_host(f"  Dry run: nothing is registered. {what} would:")
    for path, content in reg.files:
        write_host("")
        write_host(f"  write {path}:")
        write_host("")
        for line in content.splitlines():
            write_host(f"    {line}")
    if reg.xml is not None:
        write_host("")
        write_host("  hand Task Scheduler this definition:")
        write_host("")
        for line in reg.xml.splitlines():
            write_host(f"    {line}")
    for argv in reg.commands:
        write_host("")
        write_host(f"  run   {subprocess.list2cmdline(argv)}")
    write_host("")


def _apply_registration(reg: Registration) -> None:
    """Writes the files and runs the commands; the first command that fails is the error."""
    for path, content in reg.files:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
    xml_file = None
    try:
        if reg.xml is not None:
            fd, xml_file = tempfile.mkstemp(prefix="phasekit-task-", suffix=".xml")
            with os.fdopen(fd, "wb") as f:
                f.write(b"\xff\xfe" + reg.xml.encode("utf-16-le"))
        for argv in reg.commands:
            argv = [xml_file if a == "{xml}" and xml_file else a for a in argv]
            done = _run_quiet(argv)
            if done is None:
                raise RuntimeError(f"{argv[0]} could not be started")
            if done.returncode != 0:
                said = (_decode(done.stdout) + _decode(done.stderr)).strip()
                raise RuntimeError(f"{subprocess.list2cmdline(argv)} failed (exit {done.returncode}): {said}")
    finally:
        if xml_file:
            with contextlib.suppress(OSError):
                os.remove(xml_file)


# ---------------------------------------------------------------------------
# The tools' command line
# ---------------------------------------------------------------------------

class ToolError(Exception):
    """A throw of the scripts: its message on stderr, exit 1."""


def _parse_tool_args(argv: Sequence[str], switches: Sequence[str], values: dict[str, Any]) -> dict[str, Any]:
    """
    The scripts' parameters, spelled as pwsh takes them (-Install, -Config <path>), any case,
    or the Python way (--install, --config <path>, --config=<path>). Defaults come in `values`;
    "_given" holds the names the command line set itself.
    """
    names = {n.lower(): n for n in [*switches, *values]}
    kebab = {re.sub(r"(?<!^)(?=[A-Z])", "-", n).lower(): n for n in [*switches, *values]}
    out: dict[str, Any] = {n: False for n in switches}
    out.update(values)
    given_names: set[str] = set()
    out["_given"] = given_names
    i = 0
    while i < len(argv):
        token = argv[i]
        i += 1
        given = None
        if token.startswith("--"):
            key, _, inline = token[2:].partition("=")
            name = kebab.get(key.lower())
            given = inline if "=" in token else None
        elif token.startswith("-"):
            name = names.get(token[1:].lower())
        else:
            raise ToolError(f"A positional parameter cannot be found that accepts argument '{token}'.")
        if name is None:
            raise ToolError(f"A parameter cannot be found that matches parameter name '{token.lstrip('-')}'.")
        given_names.add(name)
        if name in switches:
            out[name] = True
            continue
        if given is None:
            if i >= len(argv):
                kind = "System.Int32" if isinstance(values[name], int) else "System.String"
                raise ToolError(f"Missing an argument for parameter '{name}'. Specify a parameter of type "
                                f"'{kind}' and try again.")
            given = argv[i]
            i += 1
        if isinstance(values[name], int):
            try:
                out[name] = int(given)
            except ValueError:
                raise ToolError(f"Cannot process argument transformation on parameter '{name}'. Cannot convert "
                                f'value "{given}" to type "System.Int32".') from None
        else:
            out[name] = given
    return out


def _resolve_config(path: str) -> Config:
    """`Get-PhaseKitConfig -Path (Resolve-Path $Config).Path`."""
    if not os.path.exists(path):
        raise ToolError(f"Cannot find path '{os.path.abspath(path)}' because it does not exist.")
    try:
        return config_module.load_config(os.path.abspath(path))
    except config_module.ConfigError as exc:
        raise ToolError(str(exc)) from None


def _check_platform(opts: dict[str, Any]) -> str:
    """-Platform: the running system's by default; another one only for a dry run."""
    wanted = str(opts.get("Platform") or _platform_name()).lower()
    if wanted not in ("windows", "macos", "linux"):
        raise ToolError(f"-Platform is windows, macos or linux, not '{opts['Platform']}'.")
    if wanted != _platform_name() and not opts["DryRun"]:
        raise ToolError(f"-Platform {wanted} is for a dry run only: this is {_platform_name()}. Add -DryRun.")
    return wanted


def _module_command() -> list[str]:
    return ["-m", "phasekit.resilience"]


# --- watchdog ---------------------------------------------------------------

WATCHDOG_DESCRIPTION = ("Restarts a phasekit sequence whose runner was killed. Ignores one that finished or "
                        "stopped on purpose.")


def watchdog_once(cfg: Config, push: bool, max_restarts: int, window_minutes: int) -> int:
    """`watchdog.ps1 -Once`: one check now, what the scheduled task runs."""
    verdict = watchdog_check(cfg, max_restarts, window_minutes)
    stamp = f"{datetime.now():%Y-%m-%d %H:%M}"

    # Only the two verdicts that mean something are written down.
    if verdict.action in ("restart", "given-up"):
        line = f"{stamp}  {verdict.action:<9} {verdict.why}"
        with open(join_path(cfg.log_dir, "watchdog.log"), "a", encoding="utf-8", newline="") as f:
            f.write(line + os.linesep)

    if verdict.action == "restart":
        write_host(f"{stamp}  restarting: {verdict.why}")
        argv = ["auto"]
        if push:
            argv.append("-Push")
        targets = last_targets(cfg.log_dir)
        if targets:
            argv += ["-Targets", targets]
        argv += ["-Detach", "-NoFollow", "-Config", cfg.config_path]
        from phasekit import cli

        code = cli.main(argv)
        if code != 0:
            err_line = f"{stamp}  restart failed (exit {code})"
            write_host(err_line)
            with open(join_path(cfg.log_dir, "watchdog.log"), "a", encoding="utf-8", newline="") as f:
                f.write(err_line + os.linesep)
            return code
    elif verdict.action == "given-up":
        # Written once, next to the stop note a runner would have left.
        note = join_path(cfg.log_dir, "watchdog-gave-up.txt")
        if not os.path.exists(note):
            body = [
                "The watchdog stopped restarting this sequence",
                stamp,
                "",
                f"Why: {verdict.why}",
                f"Last target: {verdict.target}",
                "",
                "Something is killing the runner rather than stopping it, so starting it again would",
                "spend a session to arrive at the same place. Read the newest log in this directory,",
                "fix what it names, then:",
                "",
                "  phasekit auto -Push -Detach",
                "",
                "Delete this file to let the watchdog try again.",
            ]
            with open(note, "w", encoding="utf-8", newline="") as f:
                f.write(os.linesep.join(body) + os.linesep)
            from phasekit import limits

            gave_up = f"The runner keeps being killed on {verdict.target}. See watchdog-gave-up.txt."
            limits.notify_owner(cfg, "phasekit: the watchdog gave up", gave_up, kind="attention")
        write_host(f"{stamp}  given up: {verdict.why}")
    else:
        write_host(f"{stamp}  {verdict.action}: {verdict.why}")
    return 0


def watchdog_registration(cfg: Config, task_name: str, push: bool, every_minutes: int, max_restarts: int,
                          window_minutes: int) -> Registration:
    """What `watchdog -Install` registers on Windows: the check every `every_minutes`, from a minute from now."""
    args = [*_module_command(), "watchdog", "-Once"]
    if push:
        args.append("-Push")
    args += ["-MaxRestarts", str(max_restarts), "-WindowMinutes", str(window_minutes), "-Config", cfg.config_path]
    start = (datetime.now() + timedelta(minutes=1)).replace(microsecond=0).isoformat()
    # Ten years rather than forever: the sentinel is rejected by some builds of the scheduler.
    trigger = "\n".join([
        "<TimeTrigger>",
        "  <Repetition>",
        f"    <Interval>PT{every_minutes}M</Interval>",
        "    <Duration>P3650D</Duration>",
        "    <StopAtDurationEnd>false</StopAtDurationEnd>",
        "  </Repetition>",
        f"  <StartBoundary>{start}</StartBoundary>",
        "  <Enabled>true</Enabled>",
        "</TimeTrigger>",
    ])
    xml = task_xml(description=WATCHDOG_DESCRIPTION, trigger=trigger, command=_tool_python(),
                   arguments=subprocess.list2cmdline(args), working_dir=cfg.working_dir, execution_limit="PT10M")
    return Registration([], [["schtasks", "/Create", "/TN", task_name, "/XML", "{xml}", "/F"]], xml)


def _cron_hint() -> None:
    write_host("")
    write_host("Registering the check is Task Scheduler here, and this is not Windows.")
    write_host("The check itself is portable - drive it from cron or a systemd timer:")
    write_host("")
    write_host(f"  */15 * * * *  {sys.executable} -m phasekit.resilience watchdog -Once -Config <config>")
    write_host("")


def watchdog_main(argv: Sequence[str]) -> int:
    """tools/watchdog.ps1: -Install, -Uninstall, -Status, -Once."""
    opts = _parse_tool_args(argv, ["Install", "Uninstall", "Status", "Once", "Push", "DryRun"],
                            {"Config": "", "TaskName": "phasekit-watchdog", "EveryMinutes": 15, "MaxRestarts": 3,
                             "WindowMinutes": 180, "Platform": ""})
    platform = _check_platform(opts)
    task = opts["TaskName"]
    if platform != "windows" and (opts["Install"] or opts["Uninstall"] or opts["Status"]):
        _cron_hint()
        return 1

    if opts["Once"]:
        if not opts["Config"]:
            raise ToolError("Which sequence? Pass -Config path\\to\\phasekit.json")
        cfg = _resolve_config(opts["Config"])
        return watchdog_once(cfg, opts["Push"], opts["MaxRestarts"], opts["WindowMinutes"])

    if opts["Status"]:
        row = _schtasks_row(task)
        if row is None:
            write_host(f"Not registered ({task}).")
        else:
            write_host("")
            write_host(f"  {task}")
            write_host(f"  State     : {row[3]}")
            write_host(f"  Last run  : {row[5]}  (result {row[6]})")
            write_host(f"  Next run  : {row[2]}")
        if opts["Config"]:
            cfg = _resolve_config(opts["Config"])
            state = auto_module.runner_state(cfg)
            if state is None:
                where = "nothing running"
            elif state.alive:
                where = f"alive - process {state.pid} on {state.target}"
            elif not state.here:
                where = f"a mark left by {state.machine}"
            else:
                where = f"DEAD - process {state.pid} died on {state.target}"
            write_host(f"  Sequence  : {where}")
            log = join_path(cfg.log_dir, "watchdog.log")
            if os.path.exists(log):
                write_host("")
                write_host("  What it has done:")
                with open(log, encoding="utf-8-sig", errors="replace") as f:
                    for line in f.read().splitlines()[-5:]:
                        write_host(f"    {line}")
        write_host("")
        return 0

    if opts["Uninstall"]:
        return _uninstall_task(task, opts["DryRun"])

    if not opts["Install"]:
        write_host("Pass -Install, -Uninstall, -Status or -Once.")
        return 1
    if not opts["Config"]:
        raise ToolError("Which sequence? Pass -Config path\\to\\phasekit.json")
    cfg = _resolve_config(opts["Config"])
    reg = watchdog_registration(cfg, task, opts["Push"], opts["EveryMinutes"], opts["MaxRestarts"],
                                opts["WindowMinutes"])
    if opts["DryRun"]:
        _print_registration(reg, f"Registering {task} (Windows Task Scheduler)")
        return 0
    _apply_registration(reg)
    write_host("")
    write_host(f"Registered {task}.")
    write_host(f"  Runs      : every {opts['EveryMinutes']} min, while {_user()} is logged on")
    write_host(f"  Sequence  : {cfg.config_path}")
    write_host(f"  Restarts  : only a runner that was killed, at most {opts['MaxRestarts']} in "
               f"{opts['WindowMinutes']} min")
    write_host("")
    write_host(f'See it:     python -m phasekit.resilience watchdog -Status -Config "{cfg.config_path}"')
    write_host("Remove it:  python -m phasekit.resilience watchdog -Uninstall")
    return 0


def _uninstall_task(task: str, dry_run: bool) -> int:
    """-Uninstall on Windows: the task removed, or nothing to remove."""
    if _schtasks_xml(task) is None:
        write_host(f"Nothing to remove ({task}).")
        return 0
    command = ["schtasks", "/Delete", "/TN", task, "/F"]
    if dry_run:
        _print_registration(Registration([], [command]), f"Removing {task}")
        return 0
    _apply_registration(Registration([], [command]))
    write_host(f"Removed {task}.")
    return 0


# --- resume-at-logon -----------------------------------------------------------

RESUME_DESCRIPTION = "Resumes an unfinished phasekit sequence after a reboot. Does nothing once it has finished."


def targets_file(log_dir: str) -> str:
    """Where `phasekit auto -Targets` writes its list, so a relaunch walks the same targets."""
    return join_path(log_dir, "auto-targets.txt")


def remember_targets(log_dir: str, targets: str) -> None:
    """Written by every `phasekit auto`: the -Targets list, or no file when the whole sequence runs."""
    file = targets_file(log_dir)
    if targets.strip():
        os.makedirs(log_dir, exist_ok=True)
        with open(file, "w", encoding="utf-8", newline="") as f:
            f.write(targets.strip() + "\n")
    else:
        with contextlib.suppress(OSError):
            os.remove(file)


def last_targets(log_dir: str) -> str:
    """The -Targets of the last `phasekit auto` here, "" when it walked the whole sequence."""
    try:
        with open(targets_file(log_dir), encoding="utf-8-sig") as f:
            return f.read().strip()
    except OSError:
        return ""


def logon_arguments(config: str, push: bool) -> list[str]:
    """
    The `phasekit auto` the logon task starts. A sequence started with -Targets is carried on
    with the same list: without it, a reboot would turn a run of three targets into a walk of
    the whole autoSequence.
    """
    argv = ["auto"]
    if push:
        argv.append("-Push")
    targets = last_targets(_resolve_config(config).log_dir) if os.path.exists(config) else ""
    if targets:
        argv += ["-Targets", targets]
    return [*argv, "-Detach", "-NoFollow", "-Config", config]


def logon_run(done: str, config: str, push: bool, delay_minutes: int, dry_run: bool = False) -> int:
    """
    What the logon task runs: nothing once the sequence has finished (auto-finished.txt is the
    guard, so it does not spawn a run at every logon for the rest of the machine's life), else
    `phasekit auto -Detach -NoFollow`, with the -Targets the sequence was started with. A pause
    holds too: `auto` refuses to start over it. launchd and systemd have no delay of their own,
    so their units ask for it here; the Windows task's trigger has one, so it asks for none and
    this starts at once. -DryRun prints the command instead of starting it.
    """
    if delay_minutes > 0:
        time.sleep(delay_minutes * 60)
    if os.path.exists(done):
        return 0
    argv = logon_arguments(config, push)
    if dry_run:
        write_host("")
        write_host("  Dry run: nothing starts. The logon task would run:")
        write_host(f"    phasekit {subprocess.list2cmdline(argv)}")
        write_host("")
        return 0
    from phasekit import cli

    return cli.main(argv)


def register_resume_at_logon(cfg: Config, push: bool, dry_run: bool) -> None:
    """
    "resumeAtLogon": true. `phasekit auto` registers the logon task itself, for this
    sequence, every time it starts (registering again replaces it), so the person never has to
    remember to. A registration that fails is a warning: the sequence runs all the same.
    """
    platform = _platform_name()
    task = resume_task_name(cfg)
    reg = resume_registration(cfg, platform, task, push, 2)
    if dry_run:
        _print_registration(reg, f"resumeAtLogon: registering {task}")
        return
    try:
        _apply_registration(reg)
    except (RuntimeError, OSError) as exc:
        write_host(f"  resumeAtLogon: the logon task could not be registered ({exc}).")
        write_host("  The sequence runs, but a reboot will stop it until you start it again.")
        return
    write_host(f"  resumeAtLogon: {task} registered, so a reboot carries this sequence on.")
    # Before each project had its own, every project registered the one phasekit-resume task:
    # when it is this sequence's, it would start the sequence a second time at logon.
    if _resume_task_for(cfg, platform, RESUME_TASK):
        with contextlib.suppress(RuntimeError, OSError):
            _resume_uninstall(platform, RESUME_TASK, False)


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


def resume_registration(cfg: Config, platform: str, task_name: str, push: bool, delay_minutes: int) -> Registration:
    """What `resume-at-logon -Install` registers: the logon task, the launchd agent or the systemd unit."""
    done = join_path(cfg.log_dir, "auto-finished.txt")
    run = [*_module_command(), "resume-at-logon", "-Run", "-Done", done, "-Config", cfg.config_path]
    if push:
        run.append("-Push")
    if platform == "windows":
        trigger = "\n".join([
            "<LogonTrigger>",
            "  <Enabled>true</Enabled>",
            "  <UserId>{user}</UserId>",
            f"  <Delay>PT{delay_minutes}M</Delay>",
            "</LogonTrigger>",
        ])
        xml = task_xml(description=RESUME_DESCRIPTION, trigger=trigger, command=_tool_python(),
                       arguments=subprocess.list2cmdline(run), working_dir=cfg.working_dir, execution_limit="PT0S")
        return Registration([], [["schtasks", "/Create", "/TN", task_name, "/XML", "{xml}", "/F"]], xml)

    run += ["-DelayMinutes", str(delay_minutes)]
    path = os.environ.get("PATH", "")
    if platform == "macos":
        # Written, not loaded: launchd loads the agents of this folder at the next logon. Loading
        # it now would run it now (RunAtLoad). AbandonProcessGroup keeps the detached runner
        # alive once the command that started it ends.
        plist = plistlib.dumps({
            "Label": task_name,
            "ProgramArguments": [sys.executable, *run],
            "WorkingDirectory": cfg.working_dir,
            "RunAtLoad": True,
            "AbandonProcessGroup": True,
            "EnvironmentVariables": {"PATH": path},
        }).decode("utf-8")
        return Registration([(os.path.join(_launch_agents_dir(), f"{task_name}.plist"), plist)], [])

    # systemd: started with the user's manager, at logon. KillMode=process keeps the detached
    # runner alive once the command that started it ends.
    unit = "\n".join([
        "[Unit]",
        f"Description={RESUME_DESCRIPTION}",
        "",
        "[Service]",
        "Type=simple",
        "KillMode=process",
        f"WorkingDirectory={_systemd_quote(cfg.working_dir)}",
        f"Environment={_systemd_quote('PATH=' + path)}",
        "ExecStart=" + " ".join(_systemd_quote(a) for a in [sys.executable, *run]),
        "",
        "[Install]",
        "WantedBy=default.target",
        "",
    ])
    file = os.path.join(_systemd_user_dir(), f"{task_name}.service")
    return Registration([(file, unit)], [["systemctl", "--user", "daemon-reload"],
                                         ["systemctl", "--user", "enable", f"{task_name}.service"]])


def _resume_status(platform: str, task: str) -> int:
    if platform == "windows":
        row = _schtasks_row(task)
        if row is None:
            write_host(f"Not registered ({task}).")
            return 0
        write_host("")
        write_host(f"  {task}")
        write_host(f"  State     : {row[3]}")
        write_host(f"  Last run  : {row[5]}  (result {row[6]})")
        write_host(f"  Action    : {row[8]}")
        write_host("")
        return 0
    if platform == "macos":
        file = os.path.join(_launch_agents_dir(), f"{task}.plist")
        if not os.path.exists(file):
            write_host(f"Not registered ({task}).")
            return 0
        with open(file, "rb") as f:
            agent = plistlib.load(f)
        loaded = _run_quiet(["launchctl", "list", task])
        write_host("")
        write_host(f"  {task}")
        is_loaded = loaded is not None and loaded.returncode == 0
        write_host(f"  State     : {'loaded' if is_loaded else 'runs at the next logon'}")
        write_host(f"  Action    : {subprocess.list2cmdline(agent.get('ProgramArguments', []))}")
        write_host(f"  File      : {file}")
        write_host("")
        return 0
    file = os.path.join(_systemd_user_dir(), f"{task}.service")
    if not os.path.exists(file):
        write_host(f"Not registered ({task}).")
        return 0
    enabled = _run_quiet(["systemctl", "--user", "is-enabled", f"{task}.service"])
    shown = _run_quiet(["systemctl", "--user", "show", f"{task}.service", "-p", "ExecMainStartTimestamp",
                        "-p", "ExecMainStatus"])
    props = dict(line.partition("=")[::2] for line in _decode(shown.stdout).splitlines()) if shown else {}
    with open(file, encoding="utf-8") as f:
        start = next((line[len("ExecStart="):] for line in f.read().splitlines() if line.startswith("ExecStart=")), "")
    write_host("")
    write_host(f"  {task}")
    write_host(f"  State     : {_decode(enabled.stdout).strip() if enabled else 'unknown'}")
    write_host(f"  Last run  : {props.get('ExecMainStartTimestamp', '')}  (result {props.get('ExecMainStatus', '')})")
    write_host(f"  Action    : {start}")
    write_host("")
    return 0


def _resume_uninstall(platform: str, task: str, dry_run: bool) -> int:
    if platform == "windows":
        return _uninstall_task(task, dry_run)
    if platform == "macos":
        file = os.path.join(_launch_agents_dir(), f"{task}.plist")
        commands = [["launchctl", "bootout", f"gui/{os.getuid() if hasattr(os, 'getuid') else 0}/{task}"]]
    else:
        file = os.path.join(_systemd_user_dir(), f"{task}.service")
        commands = [["systemctl", "--user", "disable", f"{task}.service"], ["systemctl", "--user", "daemon-reload"]]
    if not os.path.exists(file):
        write_host(f"Nothing to remove ({task}).")
        return 0
    if dry_run:
        write_host("")
        write_host(f"  Dry run: nothing is removed. Removing {task} would:")
        write_host("")
        write_host(f"  run   {subprocess.list2cmdline(commands[0])}")
        write_host(f"  delete {file}")
        for argv in commands[1:]:
            write_host(f"  run   {subprocess.list2cmdline(argv)}")
        write_host("")
        return 0
    # Not loaded, or not enabled, is nothing to undo: the file is what registers it.
    _run_quiet(commands[0])
    os.remove(file)
    for argv in commands[1:]:
        _run_quiet(argv)
    write_host(f"Removed {task}.")
    return 0


def resume_at_logon_main(argv: Sequence[str]) -> int:
    """tools/resume-at-logon.ps1: -Install, -Uninstall, -Status; -Run is what the registered task runs."""
    opts = _parse_tool_args(argv, ["Install", "Uninstall", "Status", "Push", "DryRun", "Run"],
                            {"Config": "", "TaskName": RESUME_TASK, "DelayMinutes": 2, "Platform": "", "Done": ""})
    if opts["Run"]:
        if not opts["Config"] or not opts["Done"]:
            raise ToolError("-Run is what the registered task runs: it needs -Done and -Config.")
        # The wait is only the one the unit asks for. The 2-minute default is -Install's, and on
        # Windows the trigger already waits it.
        delay = opts["DelayMinutes"] if "DelayMinutes" in opts["_given"] else 0
        return logon_run(opts["Done"], opts["Config"], opts["Push"], delay, opts["DryRun"])

    platform = _check_platform(opts)
    task = opts["TaskName"]
    if opts["Status"]:
        return _resume_status(platform, task)
    if opts["Uninstall"]:
        return _resume_uninstall(platform, task, opts["DryRun"])
    if not opts["Install"]:
        write_host("Pass -Install, -Uninstall or -Status.")
        return 1
    if not opts["Config"]:
        raise ToolError("Which sequence? Pass -Config path\\to\\phasekit.json")
    cfg = _resolve_config(opts["Config"])
    reg = resume_registration(cfg, platform, task, opts["Push"], opts["DelayMinutes"])
    scheduler = {"windows": "Windows Task Scheduler", "macos": "a launchd agent",
                 "linux": "a systemd user unit"}[platform]
    if opts["DryRun"]:
        _print_registration(reg, f"Registering {task} ({scheduler})")
        return 0
    _apply_registration(reg)
    write_host("")
    write_host(f"Registered {task}.")
    write_host(f"  Runs      : at logon of {_user()}, after {opts['DelayMinutes']} min")
    write_host(f"  Sequence  : {cfg.config_path}")
    write_host(f"  Stops when: {join_path(cfg.log_dir, 'auto-finished.txt')} exists")
    write_host("")
    write_host("Remove it:  python -m phasekit.resilience resume-at-logon -Uninstall")
    return 0


TOOLS = {"watchdog": watchdog_main, "resume-at-logon": resume_at_logon_main}


def main(argv: Sequence[str] | None = None) -> int:
    """`python -m phasekit.resilience watchdog|resume-at-logon <parameters>`."""
    argv = list(sys.argv[1:] if argv is None else argv)
    # A scheduled task on Windows runs pythonw.exe, which has no console to write to.
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, _devnull())
    if not argv or argv[0].lower() not in TOOLS:
        print("Usage: python -m phasekit.resilience watchdog|resume-at-logon <parameters>", file=sys.stderr)
        return 2
    try:
        return TOOLS[argv[0].lower()](argv[1:])
    except (ToolError, RuntimeError, OSError) as exc:
        sys.stdout.flush()
        print(str(exc), file=sys.stderr, flush=True)
        return 1


def _devnull() -> IO[str]:
    # Kept open for the life of the process.
    return open(os.devnull, "w", encoding="utf-8")


if __name__ == "__main__":
    # Through the package's own copy of this module, not a second one named __main__.
    from phasekit.resilience import main as _main

    raise SystemExit(_main())
