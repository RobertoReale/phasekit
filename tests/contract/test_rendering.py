"""
The contract of what a user reads (PLAN.md 2.7): `phasekit logs`, `phasekit logs -Full` and
`phasekit dashboard`, pinned character for character by golden files.

Mirrors legacy/pwsh/tests/stream.tests.ps1 (the compact and the detailed view of a stream), whose cases
check pieces of a rendered line; these check the whole screen.

The inputs are recorded stream logs, trimmed and anonymised, in tests/contract/rendering/:
claude.log and claude-failed.log (Claude Code's stream-json), agy.log and agy-quota.log
(Antigravity's events and the plain lines around them). The expected screens are in
tests/contract/rendering/golden/. To rewrite them after a deliberate change of rendering:

    PK_UPDATE_GOLDEN=1 uv run --extra dev python -m pytest -q tests/contract/test_rendering.py

then read the diff: it is the change a user will see.

Nothing here depends on the day or the time zone the tests run in:

- PHASEKIT_NOW freezes the clock at 2026-06-10 10:30 on this machine's wall clock.
- A fixture's "timestamp" (and a rate limit's "resetsAt") is written in UTC and stands for
  the same wall-clock time here: the test rewrites it with this machine's offset, so the
  times on screen are the fixture's own, in any zone.
- Log times are set from local wall-clock times.
- The sandbox's path is replaced with <repo> in the dashboard's one line that names a file,
  and that file's path is written with / on every system.

Nor on the code page: phasekit writes a redirected stdout in UTF-8 (conftest.decode_stdout).
Dashes are folded to "-" on both sides, as they were while the PowerShell version, which wrote
them as "-", was checked against the same files. The golden files are UTF-8.
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import IO

import pytest

from conftest import DEFAULT_TIMEOUT, decode_stdout, git, guard_fakes, init_repo, run_bounded, write

FIXTURES = Path(__file__).with_name("rendering")
GOLDEN = FIXTURES / "golden"
UPDATE = os.environ.get("PK_UPDATE_GOLDEN") == "1"

# The frozen "now", as a wall-clock time on this machine. Far from any DST change.
NOW = datetime(2026, 6, 10, 10, 30, 0)

STAMP = re.compile(r'"timestamp":"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?)Z"')
RESETS = re.compile(r'"resetsAt":(\d+)')
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def local_iso(wall: datetime) -> str:
    """A wall-clock time on this machine as an ISO 8601 instant with its offset."""
    return wall.astimezone().isoformat()


def localise(text: str) -> str:
    """The fixture's UTC times, moved to the same wall-clock times in this machine's zone."""
    def stamp(m: re.Match[str]) -> str:
        wall = datetime.fromisoformat(m.group(1))
        return f'"timestamp":"{local_iso(wall)}"'

    def resets(m: re.Match[str]) -> str:
        wall = datetime.fromtimestamp(int(m.group(1)), timezone.utc).replace(tzinfo=None)
        return f'"resetsAt":{int(wall.timestamp())}'

    return RESETS.sub(resets, STAMP.sub(stamp, text))


def fixture(name: str) -> str:
    return localise((FIXTURES / name).read_text(encoding="utf-8"))


def put_log(path: Path, text: str, written: datetime) -> Path:
    """A log as phasekit leaves it, last written at `written` (local wall clock)."""
    write(path, text)
    at = written.timestamp()
    os.utime(path, (at, at))
    return path


def frozen(**extra: str | None) -> dict[str, str | None]:
    return {"PHASEKIT_NOW": local_iso(NOW), **extra}


def render(phasekit, *args: str, env: dict[str, str | None]) -> tuple[int, str]:
    """
    Runs phasekit as the `phasekit` fixture does, and decodes its stdout as the implementation
    wrote it (conftest.decode_stdout). Dashes folded, LF line endings.
    """
    full_env = phasekit.environment(env)
    guard_fakes(full_env)
    code, out, _ = run_bounded(phasekit.command + list(args), cwd=phasekit.cwd, env=full_env, timeout=600)
    text = decode_stdout(out).replace("\r\n", "\n")
    return code, text.replace("—", "-").replace("–", "-")


def check_golden(name: str, got: str) -> None:
    assert not ANSI.search(got), f"{name}: the output carries terminal escapes"
    path = GOLDEN / name
    if UPDATE:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(got.encode("utf-8"))
        return
    assert path.exists(), f"no golden file {path.name}: run with PK_UPDATE_GOLDEN=1 to write it"
    want = path.read_bytes().decode("utf-8").replace("\r\n", "\n")
    assert got == want, f"{name} differs from its golden file"


def setup_logs_repo(repo: Path) -> Path:
    write(repo / "phasekit.json", '{\n  "plan": "PLAN.md",\n  "notify": false\n}\n')
    write(repo / ".gitignore", ".phasekit/\n")
    return repo / ".phasekit" / "logs"


def drain(pipe: IO[bytes]) -> tuple[bytearray, threading.Thread]:
    """Reads a pipe to its end on a thread, so the test can look at what has come so far."""
    got = bytearray()

    def pump() -> None:
        while chunk := pipe.read1(4096):  # type: ignore[attr-defined]
            got.extend(chunk)

    thread = threading.Thread(target=pump, daemon=True)
    thread.start()
    return got, thread


# ---------------------------------------------------------------------------
# logs and logs -Full
# ---------------------------------------------------------------------------

LOGS = [
    # golden name stem, fixture, log name, last written (local wall clock)
    ("claude", "claude.log", "phase-A.1-20260610-094500.log", datetime(2026, 6, 10, 9, 54, 16)),
    ("claude-failed", "claude-failed.log", "phase-A.1-20260610-102800.log", datetime(2026, 6, 10, 10, 28, 1)),
    ("agy", "agy.log", "phase-A.2-20260610-100000.log", datetime(2026, 6, 10, 10, 26, 40)),
    ("agy-quota", "agy-quota.log", "phase-A.3-20260610-101500.log", datetime(2026, 6, 10, 10, 16, 5)),
]


@pytest.mark.area("streams")
@pytest.mark.parametrize("full", [False, True], ids=["compact", "full"])
@pytest.mark.parametrize("stem,source,log_name,written", LOGS, ids=[x[0] for x in LOGS])
def test_logs_renders_a_recorded_stream(empty_repo, phasekit, stem, source, log_name, written, full):
    logs = setup_logs_repo(empty_repo)
    put_log(logs / log_name, fixture(source), written)

    code, out = render(phasekit, "logs", *(["-Full"] if full else []), env=frozen())

    assert code == 0, out
    check_golden(f"logs-{stem}{'-full' if full else ''}.txt", out)


@pytest.mark.area("streams")
def test_logs_reads_the_same_whatever_the_day(empty_repo, phasekit):
    # The same log, read with the clock frozen a year later: only the age moves.
    logs = setup_logs_repo(empty_repo)
    put_log(logs / "phase-A.2-20260610-100000.log", fixture("agy.log"), datetime(2026, 6, 10, 10, 26, 40))

    now = render(phasekit, "logs", env=frozen())[1]
    later = render(phasekit, "logs", env=frozen(PHASEKIT_NOW=local_iso(datetime(2027, 6, 10, 10, 30, 0))))[1]

    def without_age(text: str) -> str:
        return "\n".join(line for line in text.splitlines() if "min ago" not in line and "for a while" not in line)

    assert "(3 min ago)" in now
    assert "(525603 min ago)" in later
    assert without_age(now) == without_age(later)


# ---------------------------------------------------------------------------
# dashboard
# ---------------------------------------------------------------------------

PLAN = """# Plan

## 1. PHASE A - Checkout

### A.1 - Cap the quantity

**Problem.** A cart can hold any quantity of one item.

**Done when.** add() never goes above MAX_QTY.

### A.2 - Totals with tax

**Problem.** The cart total leaves tax out.

**Done when.** the total includes tax.

### A.3 - Pay by card

**Problem.** Only cash on delivery is offered.

**Done when.** a card payment completes.

## 2. Ledger

- [x] A.1 cap the quantity
- [ ] A.2 totals with tax
- [ ] A.3 pay by card
"""


def dashboard_repo(sandbox: Path) -> tuple[Path, Path]:
    repo = init_repo(sandbox / "repo")
    write(repo / "PLAN.md", PLAN)
    write(repo / "PROMPTS.md", "# Prompts\n\n## task\n\nDo {{TASK}}.\n")
    write(repo / ".gitignore", ".phasekit/\n")
    write(repo / "phasekit.json", (
        '{\n  "plan": "PLAN.md",\n  "prompts": "PROMPTS.md",\n  "model": "sonnet",\n  "effort": "medium",\n'
        '  "notify": false,\n  "lessons": false,\n  "handoff": false,\n'
        '  "autoSequence": ["A.1", "A.2", { "target": "A.3", "model": "opus", "effort": "high" }]\n}\n'))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "plan")
    logs = repo / ".phasekit" / "logs"
    # A.1: done, one attempt of 40 minutes, priced.
    put_log(logs / "phase-A.1-20260610-091500.log", fixture("claude.log"), datetime(2026, 6, 10, 9, 55, 0))
    return repo, logs


def in_progress(text: str) -> str:
    """claude.log as a run still going: everything before its result."""
    return "\n".join(line for line in text.splitlines() if '"type":"result"' not in line) + "\n"


def check_dashboard(name: str, phasekit, repo: Path) -> None:
    code, out = render(phasekit, "dashboard", env=frozen())
    assert code == 0, out
    out = re.sub(r"<repo>\S*", lambda m: m.group(0).replace("\\", "/"), out.replace(str(repo), "<repo>"))
    check_golden(name, out)


@pytest.mark.area("forecast", "runs")
def test_dashboard_mid_sequence(sandbox, phasekit):
    # A.1 landed, A.2 is being worked on by a runner on another machine, A.3 is queued.
    repo, logs = dashboard_repo(sandbox)
    put_log(logs / "phase-A.2-20260610-100000.log", in_progress(fixture("claude.log")), datetime(2026, 6, 10, 10, 28, 30))
    write(logs / "auto-running.json", (
        '{"pid":4242,"machine":"build-box","pidStart":"2026-06-10T09:14:58","target":"A.2",'
        '"started":"2026-06-10T09:14:58"}\n'))

    check_dashboard("dashboard-running.txt", phasekit, repo)


@pytest.mark.area("forecast", "runs")
def test_dashboard_stopped_and_killed(sandbox, phasekit):
    # A.2 went quiet half an hour ago, the run says why it stopped, and the process that
    # claimed the sequence on this machine is gone.
    repo, logs = dashboard_repo(sandbox)
    put_log(logs / "phase-A.2-20260610-094000.log", in_progress(fixture("claude.log")), datetime(2026, 6, 10, 9, 58, 0))
    write(logs / "auto-running.json", (
        '{"pid":2147483644,"machine":"%s","pidStart":"2026-06-10T09:14:58","target":"A.2",'
        '"started":"2026-06-10T09:14:58"}\n' % socket.gethostname()))
    stop = logs / "auto-stopped.txt"
    write(stop, "Stopped at A.2.\nWhy: the gates stayed red after 2 fix rounds.\n")
    at = datetime(2026, 6, 10, 10, 0, 0).timestamp()
    os.utime(stop, (at, at))

    check_dashboard("dashboard-stopped.txt", phasekit, repo)


@pytest.mark.area("forecast", "runs")
def test_dashboard_finished(sandbox, phasekit):
    # Every target landed: nothing left, nothing running, the finish note.
    repo, logs = dashboard_repo(sandbox)
    write(repo / "PLAN.md", PLAN.replace("- [ ] A.2", "- [x] A.2").replace("- [ ] A.3", "- [x] A.3"))
    git(repo, "commit", "-q", "-am", "done")
    put_log(logs / "phase-A.2-20260610-095600.log", fixture("claude.log"), datetime(2026, 6, 10, 10, 6, 0))
    time.sleep(0.01)
    put_log(logs / "phase-A.3-20260610-100700.log", fixture("agy.log"), datetime(2026, 6, 10, 10, 21, 0))
    write(logs / "auto-finished.txt", "Finished: A.1, A.2, A.3.\n")
    at = datetime(2026, 6, 10, 10, 22, 0).timestamp()
    os.utime(logs / "auto-finished.txt", (at, at))

    check_dashboard("dashboard-finished.txt", phasekit, repo)


# Two rate_limit_event lines shaped as Claude Code sends them with every request since
# 2026-11-18 (PLAN.md 1.12): both allowance windows in unifiedWindows, under a top level that
# names only the five-hour one and gives no share. The five-hour window resets at 12:00, the
# weekly one on Saturday 13/06 at 12:00, on this machine's wall clock.
def unified_event(five: float, week: float) -> str:
    five_at, week_at = int(datetime(2026, 6, 10, 12, 0).timestamp()), int(datetime(2026, 6, 13, 12, 0).timestamp())
    return ('{"type":"rate_limit_event","rate_limit_info":{"status":"allowed",'
            f'"resetsAt":{five_at},"rateLimitType":"five_hour","overageStatus":"allowed","isUsingOverage":false,'
            f'"unifiedWindows":{{"five_hour":{{"utilization":{five},"resetsAt":{five_at},"status":"allowed"}},'
            f'"seven_day":{{"utilization":{week},"resetsAt":{week_at},"status":"allowed"}}}}}},'
            '"uuid":"0c1d2e3f-0000-4000-8000-000000000099","session_id":"5e6fb40d-de60-4057-a589-2495874c0fae"}')


def utc_stamp(wall: datetime) -> str:
    """A line's timestamp as Claude Code writes it, in UTC with a Z, for a wall-clock time here."""
    return wall.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


@pytest.mark.area("forecast", "limits", "runs")
def test_dashboard_shows_both_windows_from_the_latest_reading(sandbox, phasekit):
    # A.1's log read the five-hour window alone at 31%; A.2's, later, read both windows twice.
    # The reading shown is the latest, with the time of its line, not of the log.
    repo, logs = dashboard_repo(sandbox)
    a2 = "\n".join([
        "[phasekit] account main",
        '{"type":"assistant","timestamp":"%s","message":{"content":[]}}' % utc_stamp(datetime(2026, 6, 10, 10, 10, 0)),
        unified_event(0.5, 0.1),
        '{"type":"assistant","timestamp":"%s","message":{"content":[]}}' % utc_stamp(datetime(2026, 6, 10, 10, 20, 15)),
        unified_event(0.62, 0.14),
    ]) + "\n"
    put_log(logs / "phase-A.2-20260610-100500.log", a2, datetime(2026, 6, 10, 10, 26, 0))
    code, out = render(phasekit, "dashboard", env=frozen())
    assert code == 0, out
    # The dashboard draws each window as a bar, on a line of its own.
    lines = out.splitlines()
    at = next(i for i, line in enumerate(lines) if line.startswith("  accounts "))
    assert lines[at:at + 2] == ["  accounts   main   5h   ██████░░░░  62%  resets Wed 10/06/2026 12:00",
                                "                    week █░░░░░░░░░  14%  resets Sat 13/06/2026 12:00   read 10/06/2026 10:20"], out


@pytest.mark.area("forecast", "runs")
def test_a_paused_sequence_is_paused_not_running(sandbox, phasekit):
    # `phasekit pause` stopped the runner with A.2 committed on its branch, its log written
    # three minutes ago: nothing is merging or running, and nothing unmarked is either.
    repo, logs = dashboard_repo(sandbox)
    git(repo, "checkout", "-q", "-b", "plan/phase-A.2")
    write(repo / "totals.txt", "with tax\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "totals")
    git(repo, "checkout", "-q", "main")
    put_log(logs / "phase-A.2-20260610-100000.log", in_progress(fixture("claude.log")), datetime(2026, 6, 10, 10, 27, 0))
    write(logs / "auto-paused.json", '{"since":"%s","target":"A.2","command":"auto"}\n'
          % local_iso(datetime(2026, 6, 10, 10, 26, 0)))
    code, out = render(phasekit, "dashboard", env=frozen())
    assert code == 0, out
    lines = out.splitlines()
    assert "  runner    PAUSED at A.2 since 10/06/2026 10:26 - phasekit resume carries on" in lines, out
    now = [line for line in lines if line.startswith("  now ")]
    assert len(now) == 1 and now[0].startswith("  now       A.2") and now[0].endswith("committed, not merged"), out
    assert "something is running" not in out, out
    assert "running 3m" not in out, out


def shared_readings(phasekit, readings: dict[str, dict[str, tuple[float, datetime, datetime]]]) -> Path:
    """account-readings.json in PHASEKIT_HOME: account -> window -> (share, resets, read at)."""
    body = {name: {"login": "", "windows": {w: {"used": used, "resetsAt": resets.timestamp(), "readAt": at.timestamp()}
                                            for w, (used, resets, at) in windows.items()}}
            for name, windows in readings.items()}
    path = phasekit.home / "account-readings.json"
    write(path, json.dumps(body))
    return path


@pytest.mark.area("forecast", "limits", "runs")
def test_the_dashboard_shows_every_account_from_the_shared_readings(sandbox, phasekit):
    # main was read by this project's run; b by another project's (the shared store), long
    # enough ago to be old; c, an account with a login, never.
    repo, logs = dashboard_repo(sandbox)
    for d in (".claude", ".claude-b", ".claude-c"):
        write(phasekit.home / "accounts" / d / ".credentials.json", "{}")
    put_log(logs / "phase-A.2-20260610-100500.log", "\n".join([
        "[phasekit] account main",
        '{"type":"assistant","timestamp":"%s","message":{"content":[]}}' % utc_stamp(datetime(2026, 6, 10, 10, 20, 15)),
        unified_event(1.0, 0.4),
    ]) + "\n", datetime(2026, 6, 10, 10, 26, 0))
    store = shared_readings(phasekit, {"b": {"seven_day": (0.89, datetime(2026, 6, 11, 5, 0), datetime(2026, 6, 10, 6, 0)),
                                             # A window that has reset since says so: its share
                                             # since is not known, as nothing read it after.
                                             "five_hour": (0.7, datetime(2026, 6, 10, 9, 0), datetime(2026, 6, 10, 6, 0))}})
    code, out = render(phasekit, "dashboard", env=frozen())
    assert code == 0, out
    lines = out.splitlines()
    at = next(i for i, line in enumerate(lines) if line.startswith("  accounts "))
    assert lines[at - 2:at + 7] == [
        "  since     10/06/2026 09:15   (1h 15m elapsed)",
        "",
        "  accounts * main   5h   ██████████ 100%  resets Wed 10/06/2026 12:00",
        "                    week ████░░░░░░  40%  resets Sat 13/06/2026 12:00   read 10/06/2026 10:20",
        "             b      5h   ░░░░░░░░░░   --  reset Wed 10/06/2026 09:00, not read since",
        "                    week █████████░  89%  resets Thu 11/06/2026 05:00   read 10/06/2026 06:00, old: may be higher now",
        "             c      no reading yet",
        "            read every account now:  phasekit account -Live   (a tiny Haiku call each)",
        "",
    ], out
    # This project's reading of main is shared with the others in turn.
    shared = json.loads(store.read_text(encoding="utf-8"))
    assert shared["main"]["windows"]["five_hour"]["used"] == 1.0, shared
    assert shared["b"]["windows"]["seven_day"]["used"] == 0.89, shared


@pytest.mark.area("forecast", "limits", "runs")
def test_directories_logged_in_to_one_subscription_are_one_allowance(sandbox, phasekit):
    # main and b hold the same login: one line, their readings merged (main's five hours from
    # A.1's log, b's week from the shared store). c read its five-hour window before that
    # window's reset at 09:00, then read its week at 10:00 with no five-hour window: nothing has
    # been used in the five hours since the reset.
    repo, _ = dashboard_repo(sandbox)
    for d in (".claude", ".claude-b"):
        write(phasekit.home / "accounts" / d / ".credentials.json", "{}")
        write(phasekit.home / "accounts" / d / ".claude.json",
              '{"oauthAccount": {"accountUuid": "one-login", "emailAddress": "ada@example.com"}}')
    write(phasekit.home / "accounts" / ".claude-c" / ".credentials.json", "{}")
    shared_readings(phasekit, {
        "b": {"seven_day": (0.3, datetime(2026, 6, 13, 12, 0), datetime(2026, 6, 10, 10, 0))},
        "c": {"five_hour": (0.9, datetime(2026, 6, 10, 9, 0), datetime(2026, 6, 10, 8, 0)),
              "seven_day": (0.1, datetime(2026, 6, 13, 12, 0), datetime(2026, 6, 10, 10, 0))},
    })
    code, out = render(phasekit, "dashboard", env=frozen())
    assert code == 0, out
    lines = out.splitlines()
    at = next(i for i, line in enumerate(lines) if line.startswith("  accounts "))
    assert lines[at:at + 4] == [
        "  accounts * ada@example.com (main, b) 5h   ███░░░░░░░  31%  resets Wed 10/06/2026 12:00",
        "                                       week ███░░░░░░░  30%  resets Sat 13/06/2026 12:00   read 10/06/2026 10:00, old: may be higher now",
        "             c                         5h   ░░░░░░░░░░   0%  reset Wed 10/06/2026 09:00",
        "                                       week █░░░░░░░░░  10%  resets Sat 13/06/2026 12:00   read 10/06/2026 10:00, old: may be higher now",
    ], out


def wait_marker(logs: Path, name: str, body: dict[str, object]) -> None:
    write(logs / name, json.dumps(body) + "\n")


@pytest.mark.area("forecast", "runs")
def test_a_run_waiting_for_the_owner_says_so_and_how_to_answer(sandbox, phasekit):
    # "escalationTimeoutHours": the runner waits for an answer at A.2. Its process is alive
    # (this test's own), so the wait is live.
    repo, logs = dashboard_repo(sandbox)
    put_log(logs / "phase-A.2-20260610-100000.log", in_progress(fixture("claude.log")), datetime(2026, 6, 10, 10, 5, 0))
    wait_marker(logs, "auto-waiting.json", {"target": "A.2", "until": "2026-06-10T14:30:00", "pid": os.getpid()})
    code, out = render(phasekit, "dashboard", env=frozen())
    assert code == 0, out
    lines = out.splitlines()
    at = next(i for i, line in enumerate(lines) if line.startswith("  now "))
    assert lines[at] == "  now       A.2   totals with tax                             waiting for you", out
    assert lines[at + 1] == '            answer by 10/06/2026 14:30:  phasekit reply A.2 -Text "..."', out
    assert lines[at + 2].startswith("            the question: ") and lines[at + 2].endswith("auto-waiting.txt"), out
    assert "quiet for" not in out, out


@pytest.mark.area("forecast", "limits", "runs")
def test_a_run_waiting_out_a_usage_limit_says_when_it_resumes(sandbox, phasekit):
    repo, logs = dashboard_repo(sandbox)
    write(phasekit.home / "accounts" / ".claude" / ".credentials.json", "{}")
    write(phasekit.home / "accounts" / ".claude" / ".claude.json",
          '{"oauthAccount": {"accountUuid": "u-main", "emailAddress": "ada@example.com"}}')
    put_log(logs / "phase-A.2-20260610-100000.log", in_progress(fixture("claude.log")), datetime(2026, 6, 10, 10, 5, 0))
    wait_marker(logs, "auto-limit-wait.json", {"target": "A.2", "reason": "limit", "account": "main",
                                               "until": "2026-06-10T11:15:00", "pid": os.getpid(),
                                               "machine": socket.gethostname()})
    code, out = render(phasekit, "dashboard", env=frozen())
    assert code == 0, out
    lines = out.splitlines()
    at = next(i for i, line in enumerate(lines) if line.startswith("  now "))
    assert lines[at] == "  now       A.2   totals with tax                             waiting for a reset", out
    assert lines[at + 1] == "            usage limit on ada@example.com: resumes ~10/06/2026 11:15 (in 45m)", out
    code, status = render(phasekit, "status", env=frozen())
    assert code == 0, status
    assert "the run at A.2 waits out a usage limit, resuming ~10/06/2026 11:15" in status, status


@pytest.mark.area("forecast", "limits", "runs")
def test_a_wait_that_another_account_ends_says_when_and_under_which(sandbox, phasekit):
    # Every account spent: main's reset at 11:15, but b is back at 10:45 and the run carries on
    # under it then. Python version only.
    repo, logs = dashboard_repo(sandbox)
    for d, email in ((".claude", "ada@example.com"), (".claude-b", "bob@example.com")):
        write(phasekit.home / "accounts" / d / ".credentials.json", "{}")
        write(phasekit.home / "accounts" / d / ".claude.json",
              '{"oauthAccount": {"accountUuid": "u-%s", "emailAddress": "%s"}}' % (d, email))
    put_log(logs / "phase-A.2-20260610-100000.log", in_progress(fixture("claude.log")), datetime(2026, 6, 10, 10, 5, 0))
    wait_marker(logs, "auto-limit-wait.json", {"target": "A.2", "reason": "limit", "account": "main",
                                               "until": "2026-06-10T11:15:00", "switchTo": "b",
                                               "switchAt": "2026-06-10T10:45:00", "pid": os.getpid(),
                                               "machine": socket.gethostname()})
    code, out = render(phasekit, "dashboard", env=frozen())
    assert code == 0, out
    lines = out.splitlines()
    at = next(i for i, line in enumerate(lines) if line.startswith("  now "))
    assert lines[at + 1] == ("            usage limit on ada@example.com: resumes ~10/06/2026 10:45 under "
                             "bob@example.com (in 15m)"), out
    code, status = render(phasekit, "status", env=frozen())
    assert code == 0, status
    assert "the run at A.2 waits out a usage limit, resuming ~10/06/2026 10:45 under account b" in status, status


@pytest.mark.area("forecast", "limits", "runs")
def test_a_fallback_wait_says_whose_quota_and_which_account_ends_it(sandbox, phasekit):
    # The fallback's quota is back at 11:15, b at 10:45, and the run goes back to Claude then.
    repo, logs = dashboard_repo(sandbox)
    put_log(logs / "phase-A.2-20260610-100000.log", in_progress(fixture("claude.log")), datetime(2026, 6, 10, 10, 5, 0))
    wait_marker(logs, "auto-limit-wait.json", {"target": "A.2", "reason": "limit", "account": "",
                                               "quota": "Antigravity (agy)",
                                               "until": "2026-06-10T11:15:00", "switchTo": "b",
                                               "switchAt": "2026-06-10T10:45:00", "pid": os.getpid(),
                                               "machine": socket.gethostname()})
    code, out = render(phasekit, "dashboard", env=frozen())
    assert code == 0, out
    assert ("            usage limit on Antigravity (agy): resumes ~10/06/2026 10:45 under b (in 15m)"
            in out.splitlines()), out


@pytest.mark.area("forecast", "limits", "runs")
def test_the_dashboard_shows_the_accounts_of_the_run_going_on_not_the_windows(sandbox, phasekit):
    """
    2026-12-31: a run started with a PHASEKIT_HOME and PHASEKIT_CLAUDE_HOME of its own. A dashboard
    typed in another window showed that window's accounts, and `phasekit account` chose among them
    with nothing saying that the run would not see the choice. Python version only.
    """
    repo, logs = dashboard_repo(sandbox)
    studio = sandbox / "studio"
    for home, uuid, email in ((phasekit.home / "accounts", "u-ada", "ada@example.com"),
                              (studio / "accounts", "u-bob", "bob@example.com")):
        write(home / ".claude" / ".credentials.json", "{}")
        write(home / ".claude" / ".claude.json",
              '{"oauthAccount": {"accountUuid": "%s", "emailAddress": "%s"}}' % (uuid, email))
    put_log(logs / "phase-A.2-20260610-100000.log", in_progress(fixture("claude.log")), datetime(2026, 6, 10, 10, 5, 0))
    wait_marker(logs, "auto-limit-wait.json", {"target": "A.2", "reason": "limit", "account": "main",
                                               "until": "2026-06-10T11:15:00", "pid": os.getpid(),
                                               "machine": socket.gethostname()})
    from phasekit.agent import process_start

    started = process_start(os.getpid())
    assert started is not None
    mark = {"pid": os.getpid(), "machine": socket.gethostname(), "target": "A.2",
            "pidStart": datetime.fromtimestamp(started).isoformat(), "started": "2026-06-10T09:14:58",
            "env": {"PHASEKIT_HOME": str(studio), "PHASEKIT_CLAUDE_HOME": str(studio / "accounts")}}
    write(logs / "auto-running.json", json.dumps(mark) + "\n")

    code, out = render(phasekit, "dashboard", env=frozen())
    assert code == 0, out
    assert "usage limit on bob@example.com: resumes" in out and "ada@example.com" not in out, out
    note = "NOTE: the run going on in this project uses other accounts than the ones above."
    for command in (("account",), ("account", "main")):
        code, out = render(phasekit, *command, env=frozen())
        assert code == 0 and note in out, out
        assert f"PHASEKIT_HOME={studio}" in out, out
    assert (phasekit.home / "account").exists() and not (studio / "account").exists()

    # The same accounts as this window's, or no run going on: nothing to say.
    mark["env"] = {"PHASEKIT_HOME": str(phasekit.home), "PHASEKIT_CLAUDE_HOME": str(phasekit.home / "accounts"),
                   "CLAUDE_CONFIG_DIR": "/elsewhere"}
    write(logs / "auto-running.json", json.dumps(mark) + "\n")
    code, out = render(phasekit, "account", env=frozen())
    assert code == 0 and "NOTE:" not in out, out


@pytest.mark.area("forecast", "runs")
def test_a_wait_marker_left_by_a_process_that_is_gone_is_ignored(sandbox, phasekit):
    # A runner killed mid-wait leaves its marker: nothing waits any more.
    repo, logs = dashboard_repo(sandbox)
    put_log(logs / "phase-A.2-20260610-100000.log", in_progress(fixture("claude.log")), datetime(2026, 6, 10, 10, 5, 0))
    wait_marker(logs, "auto-limit-wait.json", {"target": "A.2", "reason": "limit", "account": "main",
                                               "until": "2026-06-10T11:15:00", "pid": 2147483644,
                                               "machine": socket.gethostname()})
    code, out = render(phasekit, "dashboard", env=frozen())
    assert code == 0, out
    assert "waiting" not in out, out
    assert "quiet for 25m" in out, out


@pytest.mark.area("forecast", "runs")
def test_a_finished_sequence_says_where_it_was_hard(sandbox, phasekit):
    # A.2 took two attempts and two reviews, A.3 asked the arbiter: the summary under FINISHED
    # names them, and A.2's cell in the phase bar is the darker one.
    repo, logs = dashboard_repo(sandbox)
    write(repo / "PLAN.md", PLAN.replace("- [ ] A.2", "- [x] A.2").replace("- [ ] A.3", "- [x] A.3"))
    git(repo, "commit", "-q", "-am", "done")
    put_log(logs / "phase-A.2-20260610-095600.log", fixture("claude.log"), datetime(2026, 6, 10, 10, 0, 0))
    put_log(logs / "phase-A.2-20260610-100100.log", fixture("claude.log"), datetime(2026, 6, 10, 10, 6, 0))
    for stamp in ("100000", "100700"):
        put_log(logs / f"review-A.2-20260610-{stamp}.log", "{}\n", datetime(2026, 6, 10, 10, 7, 0))
    put_log(logs / "phase-A.3-20260610-100700.log", fixture("agy.log"), datetime(2026, 6, 10, 10, 21, 0))
    put_log(logs / "arbiter-A.3-20260610-101500.log", "{}\n", datetime(2026, 6, 10, 10, 16, 0))
    write(logs / "auto-finished.txt", "Finished: A.1, A.2, A.3.\n")
    at = datetime(2026, 6, 10, 10, 22, 0).timestamp()
    os.utime(logs / "auto-finished.txt", (at, at))
    code, out = render(phasekit, "dashboard", env=frozen())
    assert code == 0, out
    lines = out.splitlines()
    assert "  ran       10/06/2026 09:15 to 10/06/2026 10:22   (1h 7m)" in lines, out
    assert "  A █▓█ 3/3" in lines, out
    assert "            ▓ landed after more than one attempt" in lines, out
    assert "  retried   A.2 x2" in lines, out
    assert "  reviewed  A.2 x2" in lines, out
    assert "  arbiter   asked at A.3" in lines, out
    assert any(line.startswith("  used      ") for line in lines), out


@pytest.mark.area("forecast", "runs")
def test_a_target_stopped_minutes_ago_is_not_running(sandbox, phasekit):
    # The run stopped at A.2 a minute ago, its log written just before: with no runner left,
    # nothing runs it, and nothing unmarked is running either.
    repo, logs = dashboard_repo(sandbox)
    put_log(logs / "phase-A.2-20260610-100000.log", in_progress(fixture("claude.log")), datetime(2026, 6, 10, 10, 28, 0))
    stop = logs / "auto-stopped.txt"
    write(stop, "Stopped at A.2.\nWhy: the independent review rejected A.2 (after 2 fix rounds).\n")
    at = datetime(2026, 6, 10, 10, 29, 0).timestamp()
    os.utime(stop, (at, at))
    code, out = render(phasekit, "dashboard", env=frozen())
    assert code == 0, out
    now = [line for line in out.splitlines() if line.startswith("  now ")]
    assert len(now) == 1 and now[0].endswith("quiet for 2m"), out
    assert "unmarked" not in out and "running 2m" not in out, out
    assert "  STOPPED   10/06/2026 10:29" in out, out


@pytest.mark.area("forecast", "limits", "runs")
def test_dashboard_shows_exact_reset_date_for_allowance_and_set_aside(sandbox, phasekit):
    # Both the allowance line (5h and week) and a set-aside account show the full day/month/year.
    repo, logs = dashboard_repo(sandbox)
    for d in (".claude", ".claude-b"):
        write(phasekit.home / "accounts" / d / ".credentials.json", "{}")
    # Priced log for A.1 (already ticked) with timestamps and both windows, so forecast + allowance render.
    a1 = "\n".join([
        "[phasekit] account main",
        '{"type":"system","subtype":"init","session_id":"s"}',
        '{"type":"assistant","request_id":"r1","timestamp":"%s","message":{"usage":{"input_tokens":10,"cache_creation_input_tokens":100,"cache_read_input_tokens":1000,"output_tokens":1}}}'
        % utc_stamp(datetime(2026, 6, 10, 9, 20, 0)),
        '{"type":"assistant","request_id":"r2","timestamp":"%s","message":{"usage":{"input_tokens":10,"cache_creation_input_tokens":100,"cache_read_input_tokens":2000,"output_tokens":1}}}'
        % utc_stamp(datetime(2026, 6, 10, 9, 30, 0)),
        unified_event(0.25, 0.14),
        '{"type":"result","subtype":"success","num_turns":1,"total_cost_usd":2.4,"timestamp":"%s","usage":{"input_tokens":20,"cache_creation_input_tokens":200,"cache_read_input_tokens":3000,"output_tokens":500}}'
        % utc_stamp(datetime(2026, 6, 10, 9, 40, 0)),
    ]) + "\n"
    put_log(logs / "phase-A.1-20260610-091500.log", a1, datetime(2026, 6, 10, 9, 40, 0))
    write(phasekit.home / "account-limits.json",
          json.dumps({"b": {"until": local_iso(datetime(2026, 6, 11, 4, 52, 0)), "login": None}}))
    code, out = render(phasekit, "dashboard", env=frozen())
    assert code == 0, out
    allowance = [line for line in out.splitlines() if line.startswith("  allowance ")]
    assert len(allowance) == 1, out
    assert "5h 25% used, resets Wed 10/06/2026 12:00" in allowance[0], allowance[0]
    assert "week 14% used, resets Sat 13/06/2026 12:00" in allowance[0], allowance[0]
    assert any("set aside until Thu 11/06/2026 04:52" in line for line in out.splitlines()), out


@pytest.mark.area("forecast", "limits", "runs")
def test_user_can_choose_date_format_in_config_and_cli(sandbox, phasekit):
    repo, logs = dashboard_repo(sandbox)
    for d in (".claude", ".claude-b"):
        write(phasekit.home / "accounts" / d / ".credentials.json", "{}")
    a1 = "\n".join([
        "[phasekit] account main",
        '{"type":"system","subtype":"init","session_id":"s"}',
        '{"type":"assistant","request_id":"r1","timestamp":"%s","message":{"usage":{"input_tokens":10,"cache_creation_input_tokens":100,"cache_read_input_tokens":1000,"output_tokens":1}}}'
        % utc_stamp(datetime(2026, 6, 10, 9, 20, 0)),
        '{"type":"assistant","request_id":"r2","timestamp":"%s","message":{"usage":{"input_tokens":10,"cache_creation_input_tokens":100,"cache_read_input_tokens":2000,"output_tokens":1}}}'
        % utc_stamp(datetime(2026, 6, 10, 9, 30, 0)),
        unified_event(0.25, 0.14),
        '{"type":"result","subtype":"success","num_turns":1,"total_cost_usd":2.4,"timestamp":"%s","usage":{"input_tokens":20,"cache_creation_input_tokens":200,"cache_read_input_tokens":3000,"output_tokens":500}}'
        % utc_stamp(datetime(2026, 6, 10, 9, 40, 0)),
    ]) + "\n"
    put_log(logs / "phase-A.1-20260610-091500.log", a1, datetime(2026, 6, 10, 9, 40, 0))
    write(phasekit.home / "account-limits.json",
          json.dumps({"b": {"until": local_iso(datetime(2026, 6, 11, 4, 52, 0)), "login": None}}))
    stop = logs / "auto-stopped.txt"
    write(stop, "Stopped at A.2.\nWhy: gate failed.\n")
    at = datetime(2026, 6, 10, 10, 0, 0).timestamp()
    os.utime(stop, (at, at))

    # 1. Preset "iso" in phasekit.json applies to every date on the dashboard.
    cfg = json.loads((repo / "phasekit.json").read_text(encoding="utf-8"))
    cfg["dateFormat"] = "iso"
    write(repo / "phasekit.json", json.dumps(cfg, indent=2) + "\n")

    code, out = render(phasekit, "dashboard", env=frozen())
    assert code == 0, out
    assert "2026-06-10 10:30" in out, out
    assert "  ran       2026-06-10 09:15 to 2026-06-10 10:00" in out, out
    assert "  STOPPED   2026-06-10 10:00" in out, out
    assert "forecast  would end ~Wed 2026-06-10 11:26" in out, out
    assert "5h 25% used, resets Wed 2026-06-10 12:00" in out, out
    assert "week 14% used, resets Sat 2026-06-13 12:00" in out, out
    assert "resets Wed 2026-06-10 12:00" in out, out
    assert "read 2026-06-10 09:30" in out, out
    assert "set aside until Thu 2026-06-11 04:52" in out, out

    # 2. CLI -DateFormat overrides phasekit.json (preset "mdy" on forecast and custom pattern on dashboard/account).
    code, f_out = render(phasekit, "forecast", "-DateFormat", "mdy", env=frozen())
    assert code == 0, f_out
    assert "resets Wed 06/10/2026 12:00" in f_out, f_out
    assert "resets Sat 06/13/2026 12:00" in f_out, f_out

    code, c_out = render(phasekit, "dashboard", "-DateFormat", "dd.MM.yyyy HH:mm", env=frozen())
    assert code == 0, c_out
    assert "10.06.2026 10:30" in c_out, c_out
    assert "resets 10.06.2026 12:00" in c_out, c_out
    assert "set aside until 11.06.2026 04:52" in c_out, c_out

    code, a_out = render(phasekit, "account", "-DateFormat", "mdy", env=frozen())
    assert code == 0, a_out
    assert "resets Wed 06/10/2026 12:00" in a_out, a_out
    assert "read 06/10/2026 09:30" in a_out, a_out

    # 3. Invalid -DateFormat fails cleanly.
    r = phasekit("dashboard", "-DateFormat", "invalid", env=frozen())
    assert r.code != 0
    assert "dateFormat" in r.output, r.output


@pytest.mark.area("streams")
def test_logs_ignores_auto_progress_and_watchdog_logs(empty_repo, phasekit):
    logs = setup_logs_repo(empty_repo)
    put_log(logs / "phase-A.1-20260610-094500.log", fixture("claude.log"), datetime(2026, 6, 10, 9, 54, 16))
    time.sleep(0.02)
    put_log(logs / "auto-progress.log", "10:29:00  A.1 : merged\n", datetime(2026, 6, 10, 10, 29, 0))
    put_log(logs / "watchdog.log", "10:29:05  idle\n", datetime(2026, 6, 10, 10, 29, 5))

    code, out = render(phasekit, "logs", env=frozen())
    assert code == 0, out
    assert "phase-A.1-20260610-094500.log" in out, out
    assert "auto-progress.log" not in out, out
    assert "watchdog.log" not in out, out


@pytest.mark.area("streams")
def test_logs_follow_handles_partial_lines_split_utf8_and_invalid_journal_bytes(empty_repo, phasekit):
    logs = setup_logs_repo(empty_repo)
    phase_log = logs / "phase-A.1-20260610-100000.log"
    journal = logs / "auto-progress.log"
    write(phase_log,
          '{"type":"system","subtype":"init","session_id":"s1","cwd":"."}\n'
          '{"type":"assistant","timestamp":"2026-06-10T10:00:00.000Z","message":{"content":[{"type":"text","text":"part')
    write(journal, "10:00:00  boot\n")

    full_env = phasekit.environment()
    guard_fakes(full_env)
    proc = subprocess.Popen(
        phasekit.command + ["logs", "-Follow"],
        cwd=phasekit.cwd,
        env=full_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert proc.stdout is not None and proc.stderr is not None
    out, out_reader = drain(proc.stdout)
    err, err_reader = drain(proc.stderr)
    try:
        # The follower counts an end marker only if it is newer than its own start, and it
        # prints the phase log's header after that start and before its first read. Wait for
        # the header, not for a fixed time: under load, start-up alone can outlast any sleep.
        header = f"  {phase_log.name}".encode("ascii")
        deadline = time.monotonic() + DEFAULT_TIMEOUT
        while header not in out:
            if proc.poll() is not None or time.monotonic() > deadline:
                pytest.fail(f"logs -Follow printed no header for {phase_log.name} (exit {proc.poll()}) "
                            f"within {DEFAULT_TIMEOUT:g} s; stdout={bytes(out)!r} stderr={bytes(err)!r}",
                            pytrace=False)
            time.sleep(0.05)
        with open(phase_log, "ab") as f:
            f.write(b'ial line \xf0\x9f')
        time.sleep(1.3)
        with open(phase_log, "ab") as f:
            f.write(b'\x98\x80 done"}]}}\n')
        with open(journal, "ab") as f:
            f.write(b"10:00:01  entry \xff\xfe ok\n")
        time.sleep(1.5)
        write(logs / "auto-finished.txt", "Finished.\n")
        proc.wait(timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
        out_reader.join(timeout=10)
        err_reader.join(timeout=10)

    out_text = decode_stdout(bytes(out))
    err_text = decode_stdout(bytes(err))
    assert proc.returncode == 0, f"stdout={out_text!r}\nstderr={err_text!r}"
    assert out_text.count("partial line") == 1, out_text
    assert "done" in out_text, out_text
    assert "😀 done" in out_text, out_text
    assert out_text.count("10:00:01  entry") == 1, out_text


@pytest.mark.area("streams")
def test_logs_follow_shows_early_stop_note_without_phase_log(empty_repo, phasekit):
    logs = setup_logs_repo(empty_repo)
    full_env = phasekit.environment()
    guard_fakes(full_env)
    proc = subprocess.Popen(
        phasekit.command + ["logs", "-Follow"],
        cwd=phasekit.cwd,
        env=full_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        time.sleep(2.0)
        write(logs / "auto-progress.log", "10:00:00  A.1 : could not start: dirty\n")
        stop = logs / "auto-stopped.txt"
        write(stop, "A.1 could not start: working tree is dirty\n")
        future = time.time() + 15.0
        os.utime(stop, (future, future))
        out_bytes, err_bytes = proc.communicate(timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)

    out_text = decode_stdout(out_bytes)
    err_text = decode_stdout(err_bytes)
    assert proc.returncode == 1, f"stdout={out_text!r}\nstderr={err_text!r}"
    assert "working tree is dirty" in out_text, out_text
    assert "No log appeared in 60s" not in out_text, out_text
