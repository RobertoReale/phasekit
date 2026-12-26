"""
How a run ended: the readings of a run that ended badly (`Test-DeadSession`,
`Test-TransientFailure`, `Test-UnfinishedWorkStop`, `Test-NativeCommand`, `Get-RunFailureStop`,
`Get-RunErrorWait`), from which the sequence decides what to do with the target. The `test_*`
functions are those pwsh `Test-*` functions, not tests.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass

from phasekit import git as git_module
from phasekit.lessons import ieq

_DEAD_SESSION = re.compile(r"No conversation found with session ID", re.IGNORECASE)

# A 50x as a JSON value counts only under a key that names a status ("status", "statusCode",
# "api_error_status"): "resume_live_check_ms":502 is a timing, and made a refused account look
# like the network (2026-12-23). The first pattern is such a key, the second goes before a
# number and the third after it, to leave out any other key's value and any "502 ms".
STATUS_FIELD = r'status(?:_?code)?\\?"\s*:\s*50[234]\b'
NOT_A_JSON_VALUE = r'(?<!":)(?<!": )'
NOT_MILLISECONDS = r"(?!\s*(?:ms|milliseconds?)\b)"

# A gateway status is a number on its own: never the digits inside a session id
# ("fed2c591-4503-..."), a fraction of a second or a longer number, which made a crash look
# like the network.
_TRANSIENT = re.compile(r"api error|stalled mid-stream|connection (reset|closed|error)|ECONNRESET|ETIMEDOUT|"
                        rf"socket hang up|{STATUS_FIELD}|"
                        rf"{NOT_A_JSON_VALUE}(?<![\w.+-])50[234](?![\w.:+-]){NOT_MILLISECONDS}|overloaded",
                        re.IGNORECASE)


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
