"""
The gates: the Python counterpart of the gate functions of legacy/pwsh/lib/PhaseKit.ps1 (PLAN.md 3.5).

`Invoke-Gates` runs each gate's command with `Invoke-Expression`, inside the pwsh process. A gate
is written in PowerShell syntax (`$global:LASTEXITCODE = 3`, `Test-Path`, `if (...) {...}`), so
Python hands it to a `pwsh` child when pwsh is on PATH: a small wrapper script that does exactly
what the body of the pwsh loop does (reset `$LASTEXITCODE`, `Invoke-Expression ... 2>&1`, read
`$?` and `$LASTEXITCODE`, catch a terminating error) and leaves the exit code and the captured
output in a temporary file. Without pwsh the command goes to the platform shell (`cmd.exe` on
Windows, `/bin/sh` elsewhere) and its exit code is the gate's. docs/port-notes.md, "3.5 Gates".
"""

from __future__ import annotations

import base64
import contextlib
import glob
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from phasekit import clock, testhooks
from phasekit.config import Config, _is_rooted, parse_datetime, ps_str, ps_truthy
from phasekit.git import git, main_branch
from phasekit.models import SequenceError, auto_sequence
from phasekit.plan import gate_fingerprint, gates_fingerprint

# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------

def write_host(text: str) -> None:
    """Write-Host: one line on stdout, as UTF-8 whatever the console's code page."""
    sys.stdout.flush()
    sys.stdout.buffer.write((text + "\n").encode("utf-8"))
    sys.stdout.buffer.flush()


# The journal of a running sequence (`$script:AutoJournal`). None outside a sequence, which is
# what keeps a hand-run `phasekit gates` from writing into the record of a run that is not
# happening. The sequence commands set it when they are ported.
AUTO_JOURNAL: str | None = None


def close_auto_journal() -> None:
    """Close-AutoJournal: clear the active auto-progress journal target."""
    global AUTO_JOURNAL
    AUTO_JOURNAL = None


def reset_gate_state() -> None:
    """Reset the active auto-progress journal and stored gate failures."""
    close_auto_journal()
    LAST_GATE_FAILURES.clear()


def write_auto_progress(message: str) -> None:
    """Write-AutoProgress: one `HH:mm:ss  message` line into the journal, silent without one."""
    if not AUTO_JOURNAL:
        return
    try:
        with open(AUTO_JOURNAL, "a", encoding="utf-8", newline="") as f:
            f.write(f"{datetime.now():%H:%M:%S}  {message}{os.linesep}")
    except OSError:
        # The journal is a convenience for whoever is watching. A locked file must not be
        # able to stop the sequence it is describing.
        pass


# ---------------------------------------------------------------------------
# Failure lines
# ---------------------------------------------------------------------------

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
# The vocabulary of the runners the gates are pointed at (Select-FailureLines).
_FAILURE_MARKER = re.compile("|".join((
    r"^\s*(FAIL|FAILED)\b",
    r"^\s*[0-9]+\)\s",
    r"^\s*E\s{2,}",
    r"^\s*(x|×)\s+\S",  # noqa: RUF001 - the multiplication sign, as in the original
    r"AssertionError",
    r"^\s*Error:",
    r"\berror\s+TS[0-9]+",
    r"-\s+error:",
    r"^\s*Found [0-9]+ error",
    r"Traceback \(most recent call last\)",
    r"^\s*(-\s+Expected|\+\s+Received)",
    r"^\s*Unhandled [Ee]rror",
)), re.IGNORECASE)


def select_failure_lines(output: list[Any] | str | None, tail: int = 8, before: int = 1,
                         after: int = 6, max_lines: int = 40) -> str:
    """
    Select-FailureLines: the lines of a gate's output that say what went wrong (each failure
    marker with a little context), plus the last `tail` lines, colour codes removed.
    """
    items = [output] if isinstance(output, str) else list(output or [])
    lines = [ps_str(x) for x in items if x is not None]
    if not lines:
        return ""
    plain = [_ANSI.sub("", line) for line in lines]
    hits = [i for i, line in enumerate(plain) if _FAILURE_MARKER.search(line)]
    if not hits:
        return "\n".join(plain[-tail:] if tail > 0 else [])
    keep: set[int] = set()
    for i in hits:
        keep.update(range(max(0, i - before), min(len(plain) - 1, i + after) + 1))
    keep.update(range(max(0, len(plain) - tail), len(plain)))
    out: list[str] = []
    prev = -1
    for i in sorted(keep):
        if len(out) >= max_lines:
            out.append("  ... (more above)")
            break
        if prev >= 0 and i > prev + 1:
            out.append("  ...")
        out.append(plain[i])
        prev = i
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Running one command
# ---------------------------------------------------------------------------

# The body of the pwsh loop of Invoke-Gates, run in a pwsh child. The command and the result
# file come in environment variables, which are removed before the command runs; the result
# file holds the exit code, then each captured output item as `[string]`, NUL-separated.
# `$ErrorActionPreference = 'Stop'` is the one legacy/pwsh/bin/phasekit.ps1 and legacy/pwsh/lib/PhaseKit.ps1 set: a
# cmdlet's non-terminating error then lands in the catch, as it does in the original.
_WRAPPER = r"""
$__pkRun = $env:PHASEKIT_GATE_RUN
$__pkResult = $env:PHASEKIT_GATE_RESULT
Remove-Item -LiteralPath Env:PHASEKIT_GATE_RUN, Env:PHASEKIT_GATE_RESULT -ErrorAction SilentlyContinue
$ErrorActionPreference = 'Stop'
$__pkPrior = $null
try {
    $__pkPrior = [Console]::OutputEncoding
    [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
}
catch { $__pkPrior = $null }
try {
    $global:LASTEXITCODE = 0
    $__pkOut = Invoke-Expression $__pkRun 2>&1
    $__pkOk = $?
    $__pkCode = if ($null -ne $LASTEXITCODE) { $LASTEXITCODE } elseif ($__pkOk) { 0 } else { 1 }
} catch {
    $__pkOut = $_.Exception.Message
    $__pkCode = 1
}
$__pkLines = @(@("$__pkCode") + @($__pkOut | Where-Object { $null -ne $_ } | ForEach-Object { [string] $_ }))
[System.IO.File]::WriteAllText($__pkResult, ($__pkLines -join [char] 0), [System.Text.UTF8Encoding]::new($false))
if ($__pkPrior) { try { [Console]::OutputEncoding = $__pkPrior } catch { } }
exit 0
"""


def _encoded(script: str) -> str:
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def pwsh_executable() -> str | None:
    """The pwsh a gate runs in, or None: the gate then goes to the platform shell."""
    return shutil.which("pwsh")


def _signed(code: int) -> int:
    """A Windows exit code as pwsh reads it: 32-bit signed."""
    return code - 2**32 if code >= 2**31 else code


# A gate that runs longer than this is stopped and fails ("timeoutMinutes" sets it per gate, 0 is
# no limit). Without one, a gate that never ends - a deadlocked test, a server waiting on a port,
# a watch mode - held an unattended sequence for ever, and nothing said so.
GATE_TIMEOUT_MINUTES = 120.0
# The exit code of a gate stopped at its limit, as GNU timeout's.
GATE_TIMED_OUT = 124


def gate_timeout_minutes(gate: Any) -> float | None:
    """A gate's time limit in minutes ("timeoutMinutes", else the default), or None for no limit."""
    raw = _field(gate, "timeoutMinutes")
    minutes = GATE_TIMEOUT_MINUTES if raw is None or raw == "" else float(ps_str(raw))
    return minutes if minutes > 0 else None


def timed_out_line(minutes: float) -> str:
    """The last line of a gate stopped at its limit."""
    return (f"phasekit stopped this gate after {minutes:g} min, its time limit, with everything it "
            'started (raise "timeoutMinutes" on the gate, or 0 for no limit)')


def _wait_bounded(proc: subprocess.Popen[bytes], minutes: float | None) -> bool:
    """
    Wait for a gate's process; past `minutes` of time awake, stop it and its whole tree. Whether
    it ended by itself. A machine asleep in between does not use up the limit (phasekit.clock).
    """
    if minutes is None:
        proc.wait()
        return True
    start = clock.awake()
    while True:
        try:
            proc.wait(timeout=1.0)
            return True
        except subprocess.TimeoutExpired:
            if clock.awake() - start < minutes * 60:
                continue
        from phasekit import agent  # agent imports this module

        agent.stop_process_tree(proc.pid)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=30)
        return False


def _run_pwsh(pwsh: str, run: Any, cwd: str, minutes: float | None = None) -> tuple[int, list[str]]:
    fd, result = tempfile.mkstemp(prefix="phasekit-gate-", suffix=".txt")
    os.close(fd)
    try:
        env = dict(os.environ)
        env["PHASEKIT_GATE_RESULT"] = result
        env.pop("PHASEKIT_GATE_RUN", None)
        if run is not None:
            env["PHASEKIT_GATE_RUN"] = ps_str(run)
        try:
            # -OutputFormat Text: with redirected streams pwsh would otherwise send the
            # host and error streams as CLIXML.
            args = [pwsh, "-NoProfile", "-NonInteractive", "-OutputFormat", "Text",
                    "-EncodedCommand", _encoded(_WRAPPER)]
            proc = subprocess.Popen(args, cwd=cwd, env=env, stdin=subprocess.DEVNULL)
        except OSError as exc:
            return 1, [str(exc)]
        if not _wait_bounded(proc, minutes):
            assert minutes is not None
            return GATE_TIMED_OUT, [timed_out_line(minutes)]
        try:
            with open(result, encoding="utf-8", newline="") as f:
                text = f.read()
        except OSError:
            text = ""
        if not text:
            # The wrapper never got to write: pwsh itself failed.
            return (_signed(proc.returncode) or 1), []
        parts = text.split("\0")
        try:
            code = int(parts[0])
        except ValueError:
            code = 1
        return code, parts[1:]
    finally:
        with contextlib.suppress(OSError):
            os.remove(result)


def _run_captured(command: str | list[str], cwd: str, minutes: float | None, *,
                  shell: bool = False) -> tuple[int, list[str]]:
    """
    A gate's command with stdout and stderr together, written to a temporary file rather than
    a pipe: a server the gate left running in the background keeps a pipe open, and reading it
    to the end then never returns; a file is read once the gate itself has ended.
    """
    with tempfile.TemporaryFile() as out:
        try:
            proc = subprocess.Popen(command, shell=shell, cwd=cwd, stdin=subprocess.DEVNULL, stdout=out,
                                    stderr=subprocess.STDOUT)
        except OSError as exc:
            return 1, [str(exc)]
        finished = _wait_bounded(proc, minutes)
        out.seek(0)
        lines = out.read().decode("utf-8", errors="replace").splitlines()
    if not finished:
        assert minutes is not None
        return GATE_TIMED_OUT, [*lines, timed_out_line(minutes)]
    return _signed(proc.returncode), lines


def _run_argv(argv: list[str], cwd: str, minutes: float | None = None) -> tuple[int, list[str]]:
    return _run_captured(argv, cwd, minutes)


def _run_sh(run: Any, cwd: str, minutes: float | None = None) -> tuple[int, list[str]]:
    unbound = _unbindable(run)
    if unbound:
        return 1, [unbound]
    sh = "/bin/sh" if os.path.exists("/bin/sh") else shutil.which("sh")
    if not sh:
        return 1, ["sh is not installed (required by gate shell='sh')."]
    return _run_argv([sh, "-c", ps_str(run)], cwd, minutes)


def _run_cmd(run: Any, cwd: str, minutes: float | None = None) -> tuple[int, list[str]]:
    unbound = _unbindable(run)
    if unbound:
        return 1, [unbound]
    if sys.platform == "win32":
        return _run_in_shell(ps_str(run), cwd, minutes)
    cmd = shutil.which("cmd") or shutil.which("cmd.exe")
    if not cmd:
        return 1, ["cmd is not installed (required by gate shell='cmd')."]
    return _run_argv([cmd, "/d", "/c", ps_str(run)], cwd, minutes)


def run_command(run: Any, cwd: str, shell: str = "auto", minutes: float | None = None) -> tuple[int, list[str]]:
    """
    One attempt of a gate: (exit code, output items), dispatched according to `shell`
    ("auto", "native", "pwsh", "sh", or "cmd"). Past `minutes` the gate is stopped and fails with
    GATE_TIMED_OUT; None is no limit.
    """
    sys.stdout.flush()
    mode = (shell or "auto").strip().lower()
    if mode == "pwsh":
        pwsh = pwsh_executable()
        if pwsh is None:
            return 1, ["pwsh is not installed (required by gate shell='pwsh')."]
        return _run_pwsh(pwsh, run, cwd, minutes)
    if mode == "sh":
        return _run_sh(run, cwd, minutes)
    if mode == "cmd":
        return _run_cmd(run, cwd, minutes)
    if mode == "native":
        if sys.platform != "win32":
            return _run_sh(run, cwd, minutes)
        pwsh = pwsh_executable()
        return _run_pwsh(pwsh, run, cwd, minutes) if pwsh is not None else _run_cmd(run, cwd, minutes)
    if mode == "auto":
        pwsh = pwsh_executable()
        if pwsh is not None:
            return _run_pwsh(pwsh, run, cwd, minutes)
        unbound = _unbindable(run)
        if unbound:
            return 1, [unbound]
        return _run_in_shell(ps_str(run), cwd, minutes)
    return 1, [f"Unsupported gate shell: '{shell}'."]


def _unbindable(run: Any) -> str | None:
    """
    The message `Invoke-Expression` throws for a `run` it cannot bind, which the catch of
    Invoke-Gates turns into exit 1; None when the command can run. A shell would run an empty
    command and exit 0, so the platform-shell path checks first.
    """
    if run is None:
        return "Cannot bind argument to parameter 'Command' because it is null."
    if ps_str(run) == "":
        return "Cannot bind argument to parameter 'Command' because it is an empty string."
    return None


def _run_in_shell(run: str, cwd: str, minutes: float | None = None) -> tuple[int, list[str]]:
    return _run_captured(run, cwd, minutes, shell=True)


# ---------------------------------------------------------------------------
# Invoke-Gates
# ---------------------------------------------------------------------------

@dataclass
class GateFailure:
    """One entry of `$script:LastGateFailures`."""

    name: Any
    code: int
    tail: str


# What the last run_gates found, kept so a caller can say WHICH gate failed.
LAST_GATE_FAILURES: list[GateFailure] = []


def _field(gate: Any, name: str) -> Any:
    return gate.get(name) if isinstance(gate, dict) else None


def join_path(parent: str, child: str) -> str:
    """Join-Path: the child is appended even when it is rooted; on Windows `/` becomes `\\`."""
    if os.sep == "\\":
        parent, child = parent.replace("/", "\\"), child.replace("/", "\\")
    seps = "\\/" if os.sep == "\\" else "/"
    return parent.rstrip(seps) + os.sep + child.lstrip(seps)


def resolve_gate_cwd(config: Config, cwd_given: Any) -> str:
    """Resolve a gate's `cwd` relative to `config_dir` unless it is already rooted."""
    if not ps_truthy(cwd_given):
        return config.working_dir
    raw_cwd = ps_str(cwd_given)
    if os.path.isabs(raw_cwd) or _is_rooted(raw_cwd):
        return os.path.normpath(raw_cwd)
    return join_path(config.config_dir, raw_cwd)


def _test_path(path: str) -> str | None:
    """`Test-Path $path`: literal path first, then glob wildcards."""
    if os.path.exists(path):
        return path
    if any(c in path for c in "*?["):
        hits = sorted(glob.glob(path))
        return hits[0] if hits else None
    return None


def _retries(gate: Any) -> int:
    """`if ($g.retries -gt 0) { [int] $g.retries }`, else 0."""
    value = _field(gate, "retries")
    if value is None or isinstance(value, (list, dict)):
        return 0
    try:
        number = float(value) if not isinstance(value, bool) else float(int(value))
    except (TypeError, ValueError):
        return 0
    return round(number) if math.isfinite(number) and number > 0 else 0


# ---------------------------------------------------------------------------
# Gates by path (PLAN.md 1.17)
# ---------------------------------------------------------------------------

def gate_paths(gate: Any) -> list[str]:
    """Get-GatePaths: the globs a gate's "paths" lists, as strings. None: the gate always runs."""
    value = _field(gate, "paths")
    if not ps_truthy(value):
        return []
    return [ps_str(v) for v in (value if isinstance(value, list) else [value])
            if v is not None and ps_str(v).strip()]


def gate_path_regex(pattern: str) -> str:
    """
    ConvertTo-GatePathRegex: one glob of a gate's "paths" as a regular expression over a path
    relative to the repository root, with forward slashes. `**` crosses folders (`**/` also
    matches no folder), `*` and `?` stay inside one, a trailing slash means the folder and all
    under it, every other character is itself. A backslash is a slash, a leading `./` or `/` is
    dropped. '' for a glob that names nothing.
    """
    g = pattern.replace("\\", "/").strip()
    g = re.sub(r"^(\./|/)+", "", g)
    if not g:
        return ""
    if g.endswith("/"):
        g += "**"
    out = ["^"]
    i = 0
    while i < len(g):
        c = g[i]
        nxt = g[i + 1] if i + 1 < len(g) else ""
        after = g[i + 2] if i + 2 < len(g) else ""
        if c == "*" and nxt == "*":
            if after == "/":
                out.append("(?:.*/)?")
                i += 3
            else:
                out.append(".*")
                i += 2
        elif c == "*":
            out.append("[^/]*")
            i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(c))
            i += 1
    out.append(r"\Z")
    return "".join(out)


def gate_paths_changed(paths: list[str], files: list[str]) -> bool:
    """
    Test-GatePathsChanged: whether any of `files` falls under the globs in `paths`, letter case
    aside. The last glob that matches a file decides, and one starting with "!" takes it back
    out. With only "!" globs every other file counts; with no usable glob the answer is yes.
    """
    rules: list[tuple[bool, re.Pattern[str]]] = []
    for p in paths:
        text = ps_str(p).strip()
        exclude = text.startswith("!")
        if exclude:
            text = text[1:]
        source = gate_path_regex(text)
        if source:
            rules.append((exclude, re.compile(source, re.IGNORECASE)))
    if not rules:
        return True
    default = not any(not exclude for exclude, _ in rules)
    for f in files:
        if not f:
            continue
        path = f.replace("\\", "/")
        inside = default
        for exclude, rx in rules:
            if rx.search(path):
                inside = not exclude
        if inside:
            return True
    return False


def _git_names(repo: str, *args: str) -> list[str] | None:
    """The NUL-separated file names a `git ... -z` prints, or None when git fails."""
    try:
        done = subprocess.run(["git", "-C", repo, *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              stdin=subprocess.DEVNULL, check=False)
    except OSError:
        return None
    if done.returncode != 0:
        return None
    return done.stdout.decode("utf-8", errors="replace").split("\0")


def gate_changes(config: Config) -> list[str] | None:
    """
    Get-GateChanges: the files this task branch changed since it left the main branch, relative
    to the repository root (committed, staged, unstaged, untracked; a rename by both names).
    None means "run every gate": PHASEKIT_FULL_GATES=1, the main branch or a detached HEAD, or
    git unable to name them. An empty list means nothing changed.
    """
    if os.environ.get("PHASEKIT_FULL_GATES") == "1":
        return None
    repo = config.code_dir
    try:
        head = git(repo, "rev-parse", "--abbrev-ref", "HEAD", quiet=True)
        branch = " ".join(head.lines).strip()
        if head.code != 0 or not branch or _same(branch, "HEAD"):
            return None
        main = main_branch(config)
        if _same(branch, main):
            return None
        found = git(repo, "merge-base", main, "HEAD", quiet=True)
        base = " ".join(found.lines).strip()
        if found.code != 0 or not base:
            return None
        tracked = _git_names(repo, "diff", "--name-only", "--no-renames", "-z", base)
        if tracked is None:
            return None
        untracked = _git_names(repo, "ls-files", "--others", "--exclude-standard", "--full-name", "-z")
        if untracked is None:
            return None
        return [f for f in tracked + untracked if f]
    except Exception:  # pwsh's catch of everything: when git cannot tell, every gate runs
        return None


# A gate the machine slept through: how long a suspension has to last to count, and how many
# times such a gate is run again before its failure stands.
SUSPEND_MIN_SECONDS = 30.0
SUSPEND_RERUNS = 3


class SuspendWatch:
    """
    How long the machine was suspended (sleep, hibernation) while a command ran: how much more
    a clock that counts sleep advanced than one that does not (phasekit.clock), when that is at
    least SUSPEND_MIN_SECONDS. A clock set by hand does not count.
    For tests only (tests/README.md): PHASEKIT_TEST_SUSPEND=<seconds> reports that suspension.
    """

    def __init__(self) -> None:
        self.slept = 0.0
        self._start = (0.0, 0.0)

    def __enter__(self) -> SuspendWatch:
        self._start = (clock.with_sleep(), clock.awake())
        return self

    def __exit__(self, *_exc: object) -> None:
        with_sleep, awake = self._start
        gap = (clock.with_sleep() - with_sleep) - (clock.awake() - awake)
        if gap >= SUSPEND_MIN_SECONDS:
            self.slept += gap
        self.slept += testhooks.suspended_seconds()


def run_gates(config: Config, gates: list[Any] | None = None, by_path: bool = False) -> int:
    """
    Invoke-Gates: runs the project's gates (or `gates`, the subset fast verify mode picked) and
    returns how many failed. The failures are left in LAST_GATE_FAILURES. `by_path` (-ByPath)
    skips a gate with "paths" when the task branch changed nothing under them.
    """
    LAST_GATE_FAILURES.clear()
    chosen = gates if gates is not None else config.gates
    todo = [g for g in chosen if ps_truthy(g)]
    if not todo:
        write_host("No gates to run for this target." if gates is not None else "No gates defined in phasekit.json.")
        return 0

    failed = 0
    write_auto_progress(f"gates: {len(todo)} to run")
    # Asked once, and only when a gate has paths: a project without them never calls git here.
    changes: list[str] | None = None
    asked = False
    for g in todo:
        name = ps_str(_field(g, "name"))
        paths = gate_paths(g)
        if by_path and paths:
            if not asked:
                changes = gate_changes(config)
                asked = True
            if changes is not None and not gate_paths_changed(paths, changes):
                write_host(f"  SKIP  {name:<22} (nothing changed under its paths)")
                write_auto_progress(f"  SKIP  {name} (nothing changed under its paths)")
                continue
        run = _field(g, "run")
        gate_shell = _field(g, "shell")
        shell = (
            ps_str(gate_shell).strip().lower()
            if ps_truthy(gate_shell)
            else (ps_str(config.shell).strip().lower() or "auto")
        )
        cwd = resolve_gate_cwd(config, _field(g, "cwd"))
        where = _test_path(cwd)
        if where is None:
            write_host(f"  FAIL  {name:<22} directory not found: {cwd}")
            failed += 1
            LAST_GATE_FAILURES.append(GateFailure(name, -1, f"directory not found: {cwd}"))
            continue

        # Opt-in: a failing test is not worth retrying blindly, and every retry is printed.
        attempts = 1 + _retries(g)
        attempt = 1
        asleep_reruns = 0
        code, out = 0, list[str]()
        minutes = gate_timeout_minutes(g)
        while attempt <= attempts:
            with SuspendWatch() as watch:
                code, out = run_command(run, where, shell=shell, minutes=minutes)
            if code == 0:
                break
            # A gate stopped at its limit hangs: another attempt would only wait as long again.
            if minutes is not None and out and out[-1] == timed_out_line(minutes):
                break
            # A suite that measures real time cannot pass across a suspension, and its failure
            # says nothing about the code: run it again, and leave `retries` untouched.
            if watch.slept >= SUSPEND_MIN_SECONDS and asleep_reruns < SUSPEND_RERUNS:
                asleep_reruns += 1
                minutes = max(1, round(watch.slept / 60))
                write_host(f"  SLEPT {name:<22} exit {code}, and the machine was asleep for {minutes} min "
                           f"while it ran - running it again (not counted)")
                write_auto_progress(f"  SLEPT {name} (exit {code}; the machine slept {minutes} min during it) "
                                    "- running it again")
                continue
            if attempt < attempts:
                write_host(f"  FLAKY {name:<22} exit {code} on attempt {attempt} of {attempts} - running it again")
                write_auto_progress(f"  FLAKY {name} (exit {code} on attempt {attempt} of {attempts})")
                last = select_failure_lines(out)
                if last.strip():
                    write_host(last)
            attempt += 1

        if code == 0:
            note = f"  (passed on attempt {attempt} of {attempts})" if attempt > 1 else ""
            write_host(f"  PASS  {name:<22} {ps_str(run)}{note}")
            write_auto_progress(f"  PASS  {name}{note}")
        else:
            failed += 1
            write_auto_progress(f"  FAIL  {name} (exit {code})")
            write_host(f"  FAIL  {name:<22} {ps_str(run)}  (exit {code})")
            last = select_failure_lines(out)
            if last.strip():
                write_host(last)
            LAST_GATE_FAILURES.append(GateFailure(name, code, last))
    return failed


def last_gate_failures() -> list[GateFailure]:
    """Get-LastGateFailures: the failures the last run_gates found, in the order they ran."""
    return list(LAST_GATE_FAILURES)


def format_gate_failures(failures: list[GateFailure] | None) -> str:
    """Format-GateFailures: the failing gates as one line, for a stop note."""
    f = [x for x in (failures or []) if x]
    if not f:
        return "the merge preconditions failed on the branch"
    named = ", ".join(f"{ps_str(x.name)} (exit {x.code})" for x in f)
    return f"{len(f)} gate(s) failing on the branch: {named}"


# ---------------------------------------------------------------------------
# Slow gates, milestones, checkpoints
# ---------------------------------------------------------------------------

def is_slow_gate(gate: Any) -> bool:
    """Test-SlowGate."""
    return isinstance(gate, dict) and "slow" in gate and ps_truthy(gate["slow"])


_MILESTONE = re.compile(r"^(.+)\.[^.]+$", re.DOTALL)


def milestone(target: str) -> str:
    """Get-Milestone: the target without its last dot-separated part; no dot, the target itself."""
    m = _MILESTONE.match(target)
    return m.group(1) if m else target


def _same(a: str, b: str) -> bool:
    return a.casefold() == b.casefold()


@dataclass
class CheckpointInfo:
    checkpoint: bool
    next: str


def checkpoint_info(config: Config, phase: str) -> CheckpointInfo:
    """
    Get-CheckpointInfo: whether this target is a checkpoint (every gate runs, slow ones
    included), and which target is the next checkpoint when it is not.
    """
    yes = CheckpointInfo(True, phase)
    if config.verify != "fast":
        return yes
    try:
        sequence = auto_sequence(config)
    except SequenceError:
        return yes
    index = next((i for i, e in enumerate(sequence) if _same(e.target, phase)), -1)
    if index < 0:
        return yes
    for i in range(index, len(sequence)):
        here = sequence[i]
        last = i == len(sequence) - 1
        closes = last or here.checkpoint or not _same(milestone(here.target), milestone(sequence[i + 1].target))
        if closes:
            return CheckpointInfo(i == index, here.target)
    return yes


@dataclass
class GatePlan:
    run: list[Any]
    deferred: list[Any]
    checkpoint: bool
    next: str


def gate_plan(config: Config, phase: str) -> GatePlan:
    """Get-GatePlan: the gates this target merges on, and the ones it leaves to the next checkpoint."""
    every = [g for g in config.gates if ps_truthy(g)]
    info = checkpoint_info(config, phase)
    if info.checkpoint:
        return GatePlan(every, [], True, info.next)
    return GatePlan([g for g in every if not is_slow_gate(g)], [g for g in every if is_slow_gate(g)],
                    False, info.next)


# ---------------------------------------------------------------------------
# The green-gates record
# ---------------------------------------------------------------------------

def green_gates_file(config: Config) -> str:
    """Get-GreenGatesFile."""
    return os.path.join(config.log_dir, "gates-green.json")


def _tree(config: Config) -> str:
    return git(config.code_dir, "rev-parse", "HEAD^{tree}", quiet=True).text.strip()


def _dirty(config: Config) -> bool:
    return any(line for line in git(config.code_dir, "status", "--porcelain", quiet=True).lines)


def round_trip_now(at: datetime | None = None) -> str:
    """`(Get-Date).ToString('o')`: local time, seven fractional digits and the offset."""
    local = (datetime.now() if at is None else at).astimezone()
    offset = local.strftime("%z")
    return f"{local:%Y-%m-%dT%H:%M:%S}.{local.microsecond:06d}0{offset[:3]}:{offset[3:]}"


def save_green_gates(config: Config, gates: list[Any] | None = None) -> None:
    """
    Save-GreenGates: records which gates passed on the tree checked out now (all of them unless
    `gates` names fewer). Nothing is written without a tree or with a dirty one.
    """
    if gates is None:
        gates = list(config.gates)
    tree = _tree(config)
    if not tree:
        return
    if _dirty(config):
        return
    os.makedirs(config.log_dir, exist_ok=True)
    record = {
        "tree": tree,
        "gates": gates_fingerprint(config),
        "each": [gate_fingerprint(g) for g in gates if ps_truthy(g)],
        "at": round_trip_now(),
    }
    # ConvertTo-Json breaks its lines with the system newline, and Set-Content ends the file with
    # one. json.dumps escapes every newline inside a string, so each "\n" left is a line break.
    text = json.dumps(record, indent=2, ensure_ascii=False).replace("\n", os.linesep)
    with open(green_gates_file(config), "w", encoding="utf-8", newline="") as f:
        f.write(text + os.linesep)


def _local_time(value: Any) -> str:
    """`([datetime] $green.at).ToString('yyyy-MM-dd HH:mm')`, or the value as written."""
    when = parse_datetime(value)
    return f"{when:%Y-%m-%d %H:%M}" if when else ps_str(value)


def green_gates_note(config: Config, phase: str | None = None) -> str:
    """
    Get-GreenGatesNote: the prompt paragraph that spares an agent the gate run before it starts,
    only when the gates passed on exactly this tree, with exactly this gate list, and nothing
    has changed since. Anything else is ''.
    """
    if not config.skip_verified_gates:
        return ""
    path = green_gates_file(config)
    if not os.path.exists(path):
        return ""
    try:
        with open(path, encoding="utf-8-sig") as f:
            green = json.load(f)
    except (OSError, ValueError):
        return ""
    if not isinstance(green, dict):
        return ""
    tree = _tree(config)
    if not tree or not _same(ps_str(green.get("tree")), tree):
        return ""
    plan = gate_plan(config, phase) if phase else None
    needed = list(plan.run) if plan else [g for g in config.gates if ps_truthy(g)]
    partial = bool(plan and plan.deferred)
    if "each" in green and ps_truthy(green["each"]):
        each = green["each"] if isinstance(green["each"], list) else [green["each"]]
        passed = {ps_str(x).casefold() for x in each}
        if any(gate_fingerprint(g).casefold() not in passed for g in needed):
            return ""
    elif not _same(ps_str(green.get("gates")), gates_fingerprint(config)):
        return ""
    if _dirty(config):
        return ""
    when = _local_time(green.get("at"))
    short = tree[:10]
    if partial:
        which = "every gate this target needs (" + ", ".join(ps_str(_field(g, "name")) for g in needed) + ")"
    else:
        which = "every gate in phasekit.json"
    return (f"ALREADY VERIFIED: phasekit ran {which} at {when} on exactly the tree "
            f"you start from (tree {short}), as the last step before merging the previous target, and "
            "all of them passed. Nothing has changed since. Wherever the instructions below tell you "
            "to run the gates BEFORE you start work (a CHECK FIRST item, for example), report that "
            "item as passed by this note and do not run them. Every instruction to run the gates "
            "before you COMMIT still applies in full.\n\n")
