"""
The harness of the behaviour contract (PLAN.md 2.2).

A contract test drives the `phasekit` command as a black box and checks only what a user or a
project can observe: exit codes, stdout, files, git state. The same test drives either
implementation:

    uv run --extra dev python -m pytest -q -n auto tests/contract --impl pwsh
    uv run --extra dev python -m pytest -q -n auto tests/contract --impl python

What it gives a test:

- `--impl pwsh|python` (default: PHASEKIT_IMPL, else pwsh) picks the command the `phasekit`
  fixture runs: `pwsh -NoProfile -File bin/phasekit.ps1` or `python -m phasekit`.
- `@pytest.mark.area(...)` names every port area a test needs (AREAS). With --impl python a
  test runs only when all of its areas are listed in ported.txt; the others are deselected,
  and a run that selects nothing is green.
- `empty_repo` (a git repository with one commit and nothing else) and `repo` (the same with a
  minimal plan), each in the test's own temporary folder, so the tests run in parallel.
- The Python fakes of tests/fakes first on PATH for every call, and a guard that fails the test
  before the call when `claude` or `agy` would resolve anywhere else (invariant 5).
- `State`, which reads the files of invariant 4 the way phasekit writes them.

Tests call commands with the pwsh flag spelling (`-DryRun`, `-Json`); the Python CLI accepts
it as well (PLAN.md 3.1). Standard library and pytest only.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

import pytest

ROOT = Path(__file__).resolve().parents[2]
FAKES = ROOT / "tests" / "fakes"
TEMPLATES = ROOT / "templates"
PORTED = Path(__file__).with_name("ported.txt")

IMPLS = ("pwsh", "python")

# The areas of PLAN.md Phase 3, one per port task (3.2 to 3.16).
AREAS = (
    "config", "plan", "git", "gates", "lessons", "prompt", "models", "streams", "limits",
    "forecast", "review", "runs", "sequence", "resilience", "draft",
)

# The environment variables the fakes read (tests/README.md). Each call starts with none of
# them set, so a value left in the caller's environment never steers a test.
FAKE_VARS = (
    "PK_FAKE_DIR", "PK_REVIEWS", "PK_FIX_AT", "PK_TAMPER", "PK_ASK", "PK_ASK_ON_FIX",
    "PK_ARBITER", "PK_CLAUDE_LIMIT", "PK_CLAUDE_LIMIT_ACCOUNTS", "PK_CLAUDE_LIMIT_KINDS",
    "PK_CLAUDE_AUTH_ACCOUNTS", "PK_CLAUDE_LOGGED_OUT", "PK_AGY_MODELS", "PK_AGY_LIMIT",
    "PK_AGY_REVIEWS", "PK_AGY_DENY", "PK_FAKES", "PK_FAKE_VIA_CMD",
    "PK_STALL", "PK_STALL_SECONDS", "PK_CRASH", "PK_DEAD_SESSION", "PK_TRANSIENT", "PK_ORPHAN",
    "PK_FINAL", "PK_AGY_AUTH", "PK_AGY_AUTH_SECONDS", "PK_AGY_RESET", "PK_CLAUDE_LIMIT_MODELS",
    "PK_CLAUDE_LIMIT_LOGINS", "PK_COMPACT", "PK_COMPACT_WRITE", "PK_BUSY", "PK_BUSY_WRITE", "PK_LOOP_SECONDS",
    "PK_STREAM_FAULT", "PK_LOG_HOLD", "PK_SESSION_ID", "PK_PROBE", "PK_FAKE_LOGIN",
)

# How long one phasekit call may take before its process tree is killed and the test fails.
# PK_CONTRACT_TIMEOUT (seconds) shortens it, to find a call that does not end.
DEFAULT_TIMEOUT = float(os.environ.get("PK_CONTRACT_TIMEOUT") or 600)


# ---------------------------------------------------------------------------
# Options, markers, selection
# ---------------------------------------------------------------------------

def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--impl",
        choices=IMPLS,
        default=os.environ.get("PHASEKIT_IMPL") or "pwsh",
        help="the implementation the contract drives: pwsh (bin/phasekit.ps1) or python "
             "(python -m phasekit). Default: PHASEKIT_IMPL, else pwsh.",
    )


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers",
        "area(*names): the port areas a contract test needs (" + ", ".join(AREAS) + "). "
        "With --impl python it runs only when all of them are in tests/contract/ported.txt.",
    )
    impl = config.getoption("--impl")
    if impl not in IMPLS:
        # A default from PHASEKIT_IMPL is not checked by argparse's choices.
        raise pytest.UsageError(f"--impl (or PHASEKIT_IMPL) must be pwsh or python, not {impl!r}")


def read_ported(path: Path = PORTED) -> set[str]:
    """The areas listed in ported.txt: one per line; blank lines and # comments are skipped."""
    names = set()
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line not in AREAS:
            raise pytest.UsageError(f"{path.name}: {line!r} is not an area ({', '.join(AREAS)})")
        names.add(line)
    return names


def item_areas(item: pytest.Item) -> set[str]:
    names: set[str] = set()
    for mark in item.iter_markers("area"):
        names.update(mark.args)
    return names


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    problems = []
    for item in items:
        names = item_areas(item)
        if not names:
            problems.append(f"{item.nodeid}: no @pytest.mark.area(...)")
        unknown = sorted(n for n in names if n not in AREAS)
        if unknown:
            problems.append(f"{item.nodeid}: unknown area {', '.join(unknown)}")
    if problems:
        raise pytest.UsageError("every contract test names its areas (" + ", ".join(AREAS) + "):\n  "
                                + "\n  ".join(problems))

    if config.getoption("--impl") != "python":
        return
    ported = read_ported()
    keep, drop = [], []
    for item in items:
        (keep if item_areas(item) <= ported else drop).append(item)
    if drop:
        config.hook.pytest_deselected(items=drop)
        items[:] = keep


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    # With --impl python, nothing selected means nothing is ported yet: green, not exit 5.
    if session.config.getoption("--impl") == "python" and exitstatus == pytest.ExitCode.NO_TESTS_COLLECTED:
        session.exitstatus = pytest.ExitCode.OK


# ---------------------------------------------------------------------------
# The guard: no call reaches a real claude or agy (invariant 5)
# ---------------------------------------------------------------------------

def _is_command(path: Path) -> bool:
    if not path.is_file():
        return False
    return os.name == "nt" or path.suffix == ".ps1" or os.access(path, os.X_OK)


def resolve_command(name: str, path_value: str) -> Path | None:
    """
    Where a caller looking `name` up on this PATH would land: the first PATH folder holding
    `name.ps1` (pwsh resolves a script before an executable in the same folder), or `name`
    with one of PATHEXT's extensions on Windows, or an executable `name` elsewhere.
    """
    exts = [""]
    if os.name == "nt":
        exts = [e for e in os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";") if e]
    for folder in path_value.split(os.pathsep):
        if not folder.strip():
            continue
        base = Path(folder.strip().strip('"'))
        for candidate in [base / f"{name}.ps1"] + [base / f"{name}{e}" for e in exts]:
            if _is_command(candidate):
                return candidate
    return None


def _inside_fakes(path: str | Path | None) -> bool:
    if not path:
        return False
    try:
        return Path(path).resolve().parent == FAKES.resolve()
    except OSError:
        return False


def guard_fakes(env: Mapping[str, str]) -> None:
    """Fail the test, before anything runs, if `claude` or `agy` would not be a fake."""
    path_value = env.get("PATH", "")
    for name in ("claude", "agy"):
        hits = {"PATH lookup": resolve_command(name, path_value),
                "shutil.which": shutil.which(name, path=path_value)}
        for how, hit in hits.items():
            if not _inside_fakes(hit):
                pytest.fail(f"invariant 5: `{name}` would resolve to {hit or 'nothing on PATH'} "
                            f"({how}), not to the fake in {FAKES}. A contract test must never "
                            f"reach a real claude or agy.", pytrace=False)


# ---------------------------------------------------------------------------
# Running phasekit
# ---------------------------------------------------------------------------

@dataclass
class Result:
    args: list[str]
    code: int
    stdout: str
    stderr: str

    @property
    def output(self) -> str:
        """stdout then stderr, as a person at a terminal sees both."""
        return self.stdout + self.stderr

    @property
    def lines(self) -> list[str]:
        return self.output.splitlines()


ESCAPES = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
ERROR_GUTTER = re.compile(r"\n {5}\| ")


def unwrap_pwsh_errors(stderr: str) -> str:
    """
    An error pwsh does not catch is written in its ConciseView: coloured, and wrapped at the
    console's width, each piece after a "     | " gutter. Without a terminal - Linux and macOS
    under this harness - that width is 80 whatever COLUMNS says (measured, pwsh 7.5), and a
    message longer than that is cut into pieces a test cannot find; a Windows console is wider.
    The colours go and the pieces are joined again with the space the wrap took: the words
    are pwsh's, unchanged.
    """
    return ERROR_GUTTER.sub(" ", ESCAPES.sub("", stderr))


def impl_command(impl: str) -> list[str]:
    if impl == "pwsh":
        pwsh = shutil.which("pwsh") or "pwsh"
        return [pwsh, "-NoProfile", "-File", str(ROOT / "bin" / "phasekit.ps1")]
    return [sys.executable, "-m", "phasekit"]


def kill_tree(proc: subprocess.Popen) -> None:
    """
    Kill a process and everything it started. Killing only the direct child is not enough: a
    grandchild (a fake, a gate, git, a nested pwsh) keeps the inherited stdout and stderr open,
    and reading them to the end then never returns.
    """
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=60)
        else:
            os.killpg(proc.pid, 9)  # its own group (start_new_session=True), even once it exited
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        proc.kill()
    except OSError:
        pass


# ---------------------------------------------------------------------------
# A process the test learned of by its pid (a detached runner, a fake agent)
# ---------------------------------------------------------------------------
# Windows hands a pid on to a new process within seconds on a busy machine: a pid alone, looked
# up later, can be anybody's, and killing "the runner" in a test's clean-up can then kill an
# unrelated process tree. A pid is therefore paired with when its process started.

def process_start(pid: int) -> int | None:
    """
    When the live process `pid` started, as a number to compare, or None when no running
    process has that pid. Windows: its creation time, a FILETIME. Linux: field 22 of
    /proc/<pid>/stat (starttime, in clock ticks since boot), and a zombie counts as gone, as in
    phasekit.agent._proc_start. macOS and other POSIX: `ps -o lstart=` in whole epoch seconds.
    The same number tests/fakes/_fake.py's process_start writes for the same process.
    """
    if pid <= 0:
        return None
    if sys.platform == "linux":
        try:
            with open(f"/proc/{pid}/stat", "rb") as f:
                tail = f.read().rsplit(b")", 1)[1].split()
            if tail[0] == b"Z":
                return None
            return int(tail[19])  # field 22, starttime
        except (OSError, IndexError, ValueError):
            return None
    if os.name != "nt":
        return _lstart(pid)
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32")
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return None
    try:
        code = wintypes.DWORD()
        if not k.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != 259:  # STILL_ACTIVE
            return None
        times = [wintypes.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(h, *(ctypes.byref(t) for t in times)):
            return None
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    finally:
        k.CloseHandle(h)


def _lstart(pid: int) -> int | None:
    """When process `pid` started by `ps -o lstart=`, in whole epoch seconds, or None when ps shows none."""
    try:
        done = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], stdin=subprocess.DEVNULL,
                              capture_output=True, env=dict(os.environ, LC_ALL="C"), timeout=30)
        text = " ".join(done.stdout.decode("ascii", "replace").split())
        return int(time.mktime(time.strptime(text, "%a %b %d %H:%M:%S %Y")))
    except (OSError, subprocess.SubprocessError, ValueError, OverflowError):
        return None


@dataclass(frozen=True)
class Proc:
    """
    A process by its pid and its start (process_start). A start of None: the process was gone
    when the test learned its pid, so whatever has that pid now is another process. A start of
    0: unknown (a fake could not read it), so the pid alone tells.
    """
    pid: int
    start: int | None

    @property
    def alive(self) -> bool:
        if self.start is None:
            return False
        now = process_start(self.pid)
        return now is not None and (self.start == 0 or now == self.start)


def seen(pid: int) -> Proc:
    """The process `pid` as it is now: call it when the pid is learned, while it still runs."""
    return Proc(pid, process_start(pid))


def marked(mark: Mapping[str, Any] | None) -> Proc | None:
    """
    The runner a mark (auto-running.json) names, as a Proc: its process only while that process
    started when the mark's pidStart says (within 2 s, as the runner itself checks a mark).
    None with no mark or no pid in it.
    """
    if not mark or not isinstance(mark.get("pid"), int):
        return None
    pid = mark["pid"]
    now = process_start(pid)
    if now is None or os.name != "nt":
        return Proc(pid, now)
    m = re.fullmatch(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)?", str(mark.get("pidStart") or ""))
    if not m:
        return Proc(pid, None)
    base, fraction, zone = m.groups()
    at = datetime.fromisoformat(base + "." + (fraction or "0")[:6].ljust(6, "0") + ("+00:00" if zone == "Z" else zone or ""))
    started = (now - 116444736000000000) / 1e7  # FILETIME: 100 ns since 1601
    return Proc(pid, now if abs(started - at.timestamp()) < 2 else None)


def recorded(line: str) -> Proc:
    """A process a fake wrote down as "<kind> <pid> <start>" (tests/fakes/_fake.py, own_start)."""
    parts = line.split()
    return Proc(int(parts[1]), int(parts[2]))


def kill_procs(procs: Iterable[Proc | None]) -> None:
    """Kill each process, and what it started, that is still the one the test meant."""
    for p in procs:
        if p is not None and p.alive:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)] if os.name == "nt" else ["kill", "-9", str(p.pid)],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=False)


def run_bounded(argv: list[str], *, cwd: Path, env: Mapping[str, str], timeout: float) -> tuple[int, bytes, bytes]:
    """
    Run argv to its end, capturing stdout and stderr, and fail the test (not hang it) when it
    takes longer than `timeout` seconds: the whole process tree is killed, the output so far is
    collected within a few more seconds, and the failure names the command.
    """
    proc = subprocess.Popen(argv, cwd=str(cwd), env=dict(env), stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            start_new_session=(os.name != "nt"))
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_tree(proc)
        try:
            out, err = proc.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            out, err = b"", b"(the output could not be collected: something outside the tree holds it)"
        tail = (out + err).decode("utf-8", errors="replace").replace("\r\n", "\n")[-3000:]
        pytest.fail(f"timed out after {timeout:g} s, and its process tree was killed: "
                    f"{subprocess.list2cmdline(argv)}\n--- the end of its output ---\n{tail}", pytrace=False)
    except BaseException:
        kill_tree(proc)
        raise
    return proc.returncode, out, err


def oem_code_page() -> str:
    """The system's OEM code page (cp850, cp437...), a console's default; UTF-8 off Windows."""
    if sys.platform != "win32":
        return "utf-8"
    import ctypes
    return f"cp{ctypes.windll.kernel32.GetOEMCP()}"


def decode_stdout(impl: str, raw: bytes) -> str:
    """
    What an implementation wrote to a redirected stdout, as text. The Python port writes UTF-8.
    pwsh writes in its console's code page, and that code page is not fixed for a whole run:
    phasekit switches the console to UTF-8 while an agent or a gate runs (Invoke-Agent and
    Invoke-Gates in lib/PhaseKit.ps1), and processes started from a shell with no console share
    one. So a pwsh can start in either code page, depending on what another worker is doing, and
    asking a pwsh for its code page races the same way. Bytes that are valid UTF-8 are read as
    UTF-8; anything else is read in the OEM code page, which no process can switch (an OEM code
    page's box and accented characters are never valid UTF-8).
    """
    if impl != "pwsh":
        return raw.decode("utf-8", errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode(oem_code_page(), errors="replace")


class PhaseKit:
    """
    Runs the implementation under test. `phasekit("lint")` runs it in the test's repository
    with the test's own environment: the fakes first on PATH, PK_FAKE_DIR, PHASEKIT_HOME and
    PHASEKIT_CLAUDE_HOME in the test's folder, CLAUDE_CONFIG_DIR unset, and none of the
    fakes' variables except those the test passes in `env`.
    """

    def __init__(self, impl: str, cwd: Path, sandbox: Path) -> None:
        self.impl = impl
        self.command = impl_command(impl)
        self.cwd = cwd
        self.fake_dir = sandbox / "fake"
        self.home = sandbox / "home"
        self.fake_dir.mkdir(parents=True, exist_ok=True)
        self.home.mkdir(parents=True, exist_ok=True)

    def environment(self, env: Mapping[str, str | None] | None = None) -> dict[str, str]:
        base = {k: v for k, v in os.environ.items() if k not in FAKE_VARS}
        # PHASEKIT_DETACHED: set when the gate runs inside a detached sequence, where it would
        # keep every test's -Detach in the foreground. PHASEKIT_NOW: a frozen clock is a test's
        # own choice (test_rendering.py), never one left in the caller's shell; so is a line
        # that makes the runner's read fail (PHASEKIT_TEST_STREAM_FAULT, test_midrun.py), and so
        # is running every gate whatever changed (PHASEKIT_FULL_GATES, test_gates.py), and a
        # suspension made up for a gate (PHASEKIT_TEST_SUSPEND, test_gates.py).
        for k in ("CLAUDE_CONFIG_DIR", "PHASEKIT_HOME", "PHASEKIT_CLAUDE_HOME", "PHASEKIT_IMPL",
                  "PHASEKIT_DETACHED", "PHASEKIT_NOW", "PHASEKIT_TEST_STREAM_FAULT", "PK_CONTRACT_TIMEOUT",
                  "PHASEKIT_FULL_GATES", "PHASEKIT_TEST_SUSPEND"):
            base.pop(k, None)
        base["PATH"] = str(FAKES) + os.pathsep + os.environ.get("PATH", "")
        base["PK_FAKE_DIR"] = str(self.fake_dir)
        base["PK_PYTHON"] = sys.executable
        base["PHASEKIT_HOME"] = str(self.home)
        base["PHASEKIT_CLAUDE_HOME"] = str(self.home / "accounts")
        base["PYTHONIOENCODING"] = "utf-8"
        # The legacy note bin/phasekit.ps1 prints to stderr since 2.0.0 is pwsh's alone, not
        # shared behaviour: hidden here, checked by tests/version.tests.ps1. A test can pass
        # None to see it.
        base["PHASEKIT_NO_LEGACY_NOTE"] = "1"
        # The PowerShell profiles doctor reads for a `phasekit` that shadows the install: none,
        # so the profile of whoever runs the suite never shows up in a test (test_doctor.py
        # points it at a profile of its own).
        base["PHASEKIT_PWSH_PROFILES"] = ""
        for k, v in (env or {}).items():
            if v is None:
                base.pop(k, None)
            else:
                base[k] = v
        return base

    def __call__(self, *args: str, cwd: Path | None = None, env: Mapping[str, str | None] | None = None,
                 timeout: float = DEFAULT_TIMEOUT) -> Result:
        full_env = self.environment(env)
        guard_fakes(full_env)
        argv = self.command + [str(a) for a in args]
        code, out, err = run_bounded(argv, cwd=cwd or self.cwd, env=full_env, timeout=timeout)
        decode = lambda b: b.decode("utf-8", errors="replace").replace("\r\n", "\n")  # noqa: E731
        stderr = decode(err)
        if self.impl == "pwsh":
            stderr = unwrap_pwsh_errors(stderr)
        return Result(argv, code, decode(out), stderr)

    def fake_file(self, name: str) -> str:
        """A file the fakes record into (calls.txt, prompts.txt, ...), '' when absent."""
        p = self.fake_dir / name
        return p.read_text(encoding="utf-8") if p.exists() else ""


# ---------------------------------------------------------------------------
# Repositories
# ---------------------------------------------------------------------------

# The SessionStart hook every run that writes code gets (PLAN.md 1.15): the last argument of
# a dry run's command. Its command names each implementation's own executable, so the tests that
# compare command lines leave it out (without_hook); test_loopguard.py checks it.
HOOK_ARG = re.compile(r' --settings \{"hooks":\{"SessionStart":.*\}$')


def without_hook(command: str) -> str:
    """A dry run's command line without the trailing --settings hook argument."""
    return HOOK_ARG.sub("", command)


def git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", check=True)
    return proc.stdout


def write(path: Path, text: str) -> None:
    """A text file as Set-Content writes one: UTF-8 without a BOM, LF line endings."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def init_repo(repo: Path) -> Path:
    """A git repository on `main` with the test's own identity and one commit."""
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True, capture_output=True)
    for key, value in (("user.email", "test@example.invalid"), ("user.name", "test"),
                       ("commit.gpgsign", "false"), ("core.autocrlf", "false")):
        git(repo, "config", key, value)
    write(repo / "README.md", "# A project\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "start")
    return repo


PLAIN_SECTION = ("### A.1 - Add a setting\n\n**Problem.** Users want to choose the interval.\n\n"
                 "**Done when.** the setting is stored and read.")

# The gate of the pwsh tests' projects (tests/models.setup.ps1): green once good.txt exists,
# which the fakes write on a fix round.
GOOD_GATE = {"name": "good", "cwd": ".",
             "run": "if (Test-Path good.txt) { $global:LASTEXITCODE = 0 } else { $global:LASTEXITCODE = 1 }"}


def add_plan(repo: Path, settings: Mapping[str, Any] | None = None, section: str = PLAIN_SECTION,
             good: bool = False) -> Path:
    """
    The minimal plan the pwsh tests use (tests/models.setup.ps1, New-Project): one phase A with
    one task A.1, its ledger box, a PROMPTS.md, and a phasekit.json with the "good" gate and
    `settings` laid over it. Committed.
    """
    write(repo / "PLAN.md", f"# Plan\n\n## 1. PHASE A - Only\n\n{section}\n\n## 2. Ledger\n\n- [ ] A.1 the only task\n")
    write(repo / "PROMPTS.md", "# Prompts\n\n## task\n\nDo {{TASK}}.\n")
    write(repo / ".gitignore", ".phasekit/\n")
    write(repo / "CLAUDE.md", "# Project rules\n")
    if good:
        write(repo / "good.txt", "good\n")
    cfg: dict[str, Any] = {
        "plan": "PLAN.md", "prompts": "PROMPTS.md", "model": "sonnet", "effort": "medium",
        "notify": False, "lessons": False, "handoff": False,
        "gates": [dict(GOOD_GATE)], "autoSequence": ["A.1"],
    }
    cfg.update(settings or {})
    write(repo / "phasekit.json", json.dumps(cfg, indent=2) + "\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "plan")
    return repo


@pytest.fixture
def impl(request: pytest.FixtureRequest) -> str:
    return str(request.config.getoption("--impl"))


@pytest.fixture
def sandbox(tmp_path: Path) -> Path:
    """The test's own folder: the repository, the fakes' records and phasekit's home are in it."""
    return tmp_path


@pytest.fixture
def empty_repo(sandbox: Path) -> Path:
    """A fresh git repository: one commit, a README, no plan."""
    return init_repo(sandbox / "repo")


@pytest.fixture
def repo(empty_repo: Path) -> Path:
    """A git repository with an initial commit and the minimal plan of add_plan."""
    return add_plan(empty_repo)


@pytest.fixture
def phasekit(impl: str, sandbox: Path) -> PhaseKit:
    """Runs the implementation under test in the test's repository (sandbox/repo)."""
    return PhaseKit(impl, sandbox / "repo", sandbox)


# ---------------------------------------------------------------------------
# State files (invariant 4)
# ---------------------------------------------------------------------------

LEDGER_LINE = re.compile(r"^\s*- \[( |x|X)\]\s+(?P<id>[A-Za-z0-9]+\.\d+)\b")


class State:
    """
    Reads what phasekit leaves on disk, in the formats invariant 4 keeps fixed: phasekit.json,
    the ledger, PROMPTS.md blocks, lessons.json, the journal, the runner, pause, watchdog and
    session files, decisions.md, the stop and finish notes, and the log names. Paths follow
    phasekit.json (`plan`, `prompts`, `logDir`) and its defaults. A missing file reads as None.
    """

    def __init__(self, repo: Path, home: Path | None = None) -> None:
        self.repo = repo
        self.home = home

    # phasekit.json and the paths it names
    def config(self) -> dict[str, Any]:
        return json.loads((self.repo / "phasekit.json").read_text(encoding="utf-8-sig"))

    def _setting(self, key: str, default: str) -> str:
        try:
            return str(self.config().get(key) or default)
        except FileNotFoundError:
            return default

    @property
    def log_dir(self) -> Path:
        return self.repo / self._setting("logDir", ".phasekit/logs")

    def _text(self, path: Path) -> str | None:
        # A live runner rewrites its state files by replacing them; on Windows a file being
        # replaced refuses to open (access denied) for a moment. Read again then.
        for attempt in range(20):
            try:
                return path.read_text(encoding="utf-8-sig")
            except FileNotFoundError:
                return None
            except PermissionError:
                if sys.platform != "win32" or attempt == 19:
                    raise
                time.sleep(0.05)
        return None

    def _json(self, path: Path) -> Any:
        text = self._text(path)
        return None if text is None else json.loads(text)

    # PLAN.md and PROMPTS.md
    def ledger(self) -> dict[str, bool]:
        """Every ledger box in the plan: target id -> ticked."""
        text = self._text(self.repo / self._setting("plan", "PLAN.md")) or ""
        boxes: dict[str, bool] = {}
        for line in text.splitlines():
            m = LEDGER_LINE.match(line)
            if m:
                boxes[m.group("id")] = m.group(1) in ("x", "X")
        return boxes

    def prompt_block(self, phase: str) -> str | None:
        """The fenced block under `## Phase <phase>` (or `## <phase>`), as Read-PhasePrompt finds it."""
        text = self._text(self.repo / self._setting("prompts", "PROMPTS.md"))
        if text is None:
            return None
        lines = text.splitlines()
        heading = re.compile(r"^##\s+(Phase\s+)?" + re.escape(phase) + r"(?=$|\s|[:\u2014\u2013-])")
        start = next((i for i, line in enumerate(lines) if heading.match(line)), -1)
        if start < 0:
            return None
        body: list[str] = []
        fenced = False
        for line in lines[start + 1:]:
            if not fenced and re.match(r"^##\s", line):
                break
            if re.match(r"^\s*```", line):
                if fenced:
                    break
                fenced = True
                continue
            if fenced:
                body.append(line)
        return "\n".join(body).strip() if body else None

    # files in logDir
    def lessons(self) -> Any:
        return self._json(self.log_dir / "lessons.json")

    def journal(self) -> list[str] | None:
        text = self._text(self.log_dir / "auto-progress.log")
        return None if text is None else text.splitlines()

    def runner(self) -> Any:
        return self._json(self.log_dir / "auto-running.json")

    def pause(self) -> Any:
        return self._json(self.log_dir / "auto-paused.json")

    def watchdog(self) -> Any:
        return self._json(self.log_dir / "auto-watchdog.json")

    def gates_green(self) -> Any:
        return self._json(self.log_dir / "gates-green.json")

    def session(self, phase: str) -> str | None:
        text = self._text(self.log_dir / f"phase-{_safe(phase)}.session")
        return None if text is None else text.strip()

    def decisions(self) -> str | None:
        return self._text(self.log_dir / "decisions.md")

    def stopped(self) -> str | None:
        return self._text(self.log_dir / "auto-stopped.txt")

    def finished(self) -> str | None:
        return self._text(self.log_dir / "auto-finished.txt")

    def logs(self, kind: str = "phase", target: str | None = None) -> list[str]:
        """Log names, sorted: `<kind>-<target>-<yyyyMMdd-HHmmss>[-n].log` (kind: phase, review, arbiter)."""
        pattern = f"{kind}-{_safe(target)}-*.log" if target else f"{kind}-*.log"
        return sorted(p.name for p in self.log_dir.glob(pattern)) if self.log_dir.exists() else []

    # files in PHASEKIT_HOME
    def account(self) -> str | None:
        if self.home is None:
            return None
        text = self._text(self.home / "account")
        return None if text is None else text.strip()

    def account_limits(self) -> Any:
        return None if self.home is None else self._json(self.home / "account-limits.json")


def _safe(name: str | None) -> str:
    # A target as phasekit spells it in a file name ($Phase -replace '[^\w.-]', '_').
    return re.sub(r"[^\w.-]", "_", name or "")


@pytest.fixture
def state(sandbox: Path, phasekit: PhaseKit) -> State:
    """The state files of the test's repository and of its PHASEKIT_HOME."""
    return State(sandbox / "repo", phasekit.home)


def read_lines(text: str | None) -> list[str]:
    return [] if text is None else text.splitlines()


def contains_in_order(lines: Iterable[str], expected: Iterable[str], match: Callable[[str, str], bool] | None = None) -> bool:
    """Each expected item appears in `lines`, in this order (by default as a substring)."""
    match = match or (lambda line, want: want in line)
    it = iter(lines)
    return all(any(match(line, want) for line in it) for want in expected)
