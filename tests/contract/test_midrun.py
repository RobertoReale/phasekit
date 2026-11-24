"""
A passing error mid-run resumes the conversation instead of stopping the sequence (PLAN.md
1.16). Mirrors tests/midrun.tests.ps1, and tests/logshare.tests.ps1 for the holder of the log.

The fake claude (tests/fakes/claude.py) makes the runner's read fail: PK_STREAM_FAULT prints
STREAM_FAULT, which a runner with PHASEKIT_TEST_STREAM_FAULT set to it cannot read, the way
it could not read past "Stream was not readable"; PK_LOG_HOLD holds the runner's log the way
that error's holder did. A single run (`phasekit run`) needs the runs area, which Python has
from PLAN.md 3.13; the resumes of a sequence need the sequence area too (3.14).
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from conftest import add_plan, contains_in_order, git, write

WINDOWS = pytest.mark.skipif(os.name != "nt", reason="a share mode is a Windows thing")
# The line PK_STREAM_FAULT prints: STREAM_FAULT in tests/fakes/claude.py.
STREAM_FAULT = '{"type":"system","subtype":"stream_fault"}'
HEADER = "[phasekit] The run stopped on an error: Stream was not readable."


def alive(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    ok = k.GetExitCodeProcess(h, ctypes.byref(code))
    k.CloseHandle(h)
    return bool(ok) and code.value == 259  # STILL_ACTIVE


def kill(pids) -> None:
    for pid in pids:
        if pid and alive(pid):
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)] if os.name == "nt" else ["kill", "-9", str(pid)],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=False)


def fault(phasekit, *args: str, faults: str = "1", **env):
    full = {"PK_STREAM_FAULT": faults, "PHASEKIT_TEST_STREAM_FAULT": STREAM_FAULT}
    full.update({k: str(v) for k, v in env.items()})
    return phasekit(*args, env=full)


def kinds(phasekit) -> list[str]:
    return [line.split(" ")[0] for line in phasekit.fake_file("calls.txt").splitlines() if line.strip()]


def fault_pids(phasekit) -> list[int]:
    return [int(line.split()[1]) for line in phasekit.fake_file("pids.txt").splitlines() if line.startswith("fault ")]


def merged(repo: Path) -> bool:
    return "Merge branch" in git(repo, "log", "main", "--oneline")


def log_lines(state, name: str) -> list[str]:
    return (state.log_dir / name).read_text(encoding="utf-8-sig", errors="replace").splitlines()


def session_of(lines: list[str]) -> str | None:
    """The session_id of a log's init event."""
    for line in lines:
        if line.startswith("{") and '"subtype":"init"' in line:
            return json.loads(line).get("session_id")
    return None


def the_error(lines: list[str]) -> list[str]:
    """The notes from HEADER to the end of the log: the whole error, as the log keeps it."""
    assert HEADER in lines, lines[-20:]
    rest = lines[lines.index(HEADER) + 1:]
    return [line for line in rest if line.startswith("[phasekit]   ")]


@pytest.mark.area("streams", "runs")
def test_an_error_mid_stream_stops_the_agent_and_the_log_says_where_it_was_thrown(empty_repo, phasekit, state):
    add_plan(empty_repo, good=True)
    pids: list[int] = []
    try:
        r = fault(phasekit, "run", "A.1")
        pids = fault_pids(phasekit)
        assert r.code == 1, r.output
        assert "Stream was not readable." in r.output, r.output
        # The agent was stopped with the error, not left working with nobody reading it.
        assert len(pids) == 1, pids
        assert not alive(pids[0])
        # Not waited out either: an agent nobody stopped writes outlasted.txt when its 90 s end.
        assert phasekit.fake_file("outlasted.txt") == ""
        lines = log_lines(state, state.logs("phase", "A.1")[-1])
        assert any("Reading part 20 of the sources." in line for line in lines)
        assert STREAM_FAULT not in lines
        # The whole error, with where it was thrown: a .NET stack and the script's in pwsh,
        # the traceback in Python. Both name the lines.
        error = the_error(lines)
        assert any("Stream was not readable." in line for line in error), error
        assert any(re.search(r"line \d+", line) for line in error), error
        assert kinds(phasekit) == ["run"]
    finally:
        kill(pids)


@WINDOWS
@pytest.mark.area("streams", "runs")
def test_a_holder_of_the_log_that_shares_only_writing_does_not_stop_the_run(empty_repo, phasekit, state):
    # The cause: Add-Content met such a holder with "Stream was not readable", and the runner
    # stopped (2.6, 3.11, 1.15). Every line printed while it held the log is logged.
    add_plan(empty_repo, good=True)
    r = phasekit("run", "A.1", env={"PK_LOG_HOLD": "1"})
    assert r.code == 0, r.output
    assert phasekit.fake_file("held.txt").split() == ["run", "1", "held"]
    lines = log_lines(state, state.logs("phase", "A.1")[-1])
    assert sum(1 for line in lines if re.search(r'"text":"Held line \d+\."', line)) == 200
    assert HEADER not in lines
    assert "feat: A.1" in git(empty_repo, "log", "--oneline", "-1")


@pytest.mark.area("streams", "runs", "sequence", "resilience")
def test_an_error_mid_stream_is_resumed_in_the_same_conversation_and_the_target_merges(empty_repo, phasekit, state):
    add_plan(empty_repo, good=True)
    pids: list[int] = []
    try:
        r = fault(phasekit, "auto")
        pids = fault_pids(phasekit)
        assert r.code == 0, r.output
        assert kinds(phasekit)[:2] == ["run", "resume"], kinds(phasekit)
        logs = state.logs("phase", "A.1")
        assert len(logs) == 2, logs
        first, second = (log_lines(state, name) for name in logs)
        assert session_of(first) and session_of(second) == session_of(first)
        assert the_error(first)
        journal = state.journal() or []
        assert any(re.search(r"  A\.1 : stopped mid-run on an error \(1 of 3\): Stream was not readable\. - the agent is "
                             r"stopped; resuming the same conversation in 30 s, at ~\d\d:\d\d:\d\d$", line)
                   for line in journal), journal
        assert contains_in_order(journal, ["A.1 : stopped mid-run on an error (1 of 3)", "A.1 : merged"],
                                 lambda line, want: want in line), journal
        assert pids and not any(alive(p) for p in pids)
        assert merged(empty_repo)
        assert state.stopped() is None
    finally:
        kill(pids)


@pytest.mark.area("streams", "runs", "sequence", "resilience")
def test_a_third_error_mid_stream_is_the_stop_with_the_whole_error(empty_repo, phasekit, state):
    add_plan(empty_repo, good=True)
    pids: list[int] = []
    try:
        r = fault(phasekit, "auto", faults="1,1,1")
        pids = fault_pids(phasekit)
        assert r.code == 1, r.output
        assert kinds(phasekit) == ["run", "resume", "resume"], kinds(phasekit)
        journal = state.journal() or []
        assert contains_in_order(journal, [
            "A.1 : stopped mid-run on an error (1 of 3): Stream was not readable. - the agent is stopped; "
            "resuming the same conversation in 30 s",
            "A.1 : stopped mid-run on an error (2 of 3): Stream was not readable. - the agent is stopped; "
            "resuming the same conversation in 2 min",
            "A.1 : stopped mid-run on an error (3 of 3): Stream was not readable. - not resumed again",
            "STOPPED at A.1 - A.1 stopped mid-run on an error: Stream was not readable.",
        ], lambda line, want: want in line), journal
        stop = state.stopped() or ""
        assert "Why: A.1 stopped mid-run on an error: Stream was not readable." in stop, stop
        assert "--- the error, in full ---" in stop, stop
        # Each attempt's log holds its error, with where it was thrown.
        for name in state.logs("phase", "A.1"):
            assert any(re.search(r"line \d+", line) for line in the_error(log_lines(state, name))), name
        # No agent outlived its error: the first would have written outlasted.txt at 90 s.
        assert len(pids) == 3 and not any(alive(p) for p in pids)
        assert phasekit.fake_file("outlasted.txt") == ""
        assert not merged(empty_repo)
        assert state.runner() is None
    finally:
        kill(pids)


@pytest.mark.area("sequence", "resilience", "runs")
def test_a_refusal_to_start_is_still_could_not_start_with_no_retry(empty_repo, phasekit, state):
    add_plan(empty_repo, good=True)
    write(empty_repo / "stray.txt", "left behind\n")
    r = fault(phasekit, "auto")
    assert r.code == 1, r.output
    stop = state.stopped() or ""
    assert "Why: A.1 could not start: the working tree is not clean" in stop, stop
    assert "the error, in full" not in stop, stop
    assert kinds(phasekit) == []
    journal = state.journal() or []
    assert any(line.endswith("  A.1 : could not start: the working tree is not clean, so A.1 cannot be started fresh")
               for line in journal), journal
    assert not any("resuming the same conversation" in line for line in journal), journal
