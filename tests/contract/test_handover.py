"""
State hand-over between the implementations (PLAN.md 4.1, invariant 4): a sequence started by
one implementation, stopped in each state a person can find it in, is carried on by the other.

The states:

- mid-target: the runner is killed while its agent works, leaving its mark, the pinned
  conversation, the branch and uncommitted work on disk (a reboot, a closed laptop);
- waiting out a usage limit: the runner is killed during the wait, with the spent account
  written down in PHASEKIT_HOME;
- paused: `phasekit pause` stopped the runner and wrote the pause marker, with the command
  line the runner was started with;
- stopped with a question: the stop note asks for `phasekit reply`, and the conversation that
  asked is pinned.

The first implementation is the one --impl names, the second is the other one, so the two
contract gates run the hand-over in both directions: pwsh to Python under --impl pwsh, Python
to pwsh under --impl python. Both implementations work in the same repository, with the same
PHASEKIT_HOME and the same fakes, so the second sees exactly what the first left on disk.

Which implementation made an agent call is read from the fake's flags.txt: every run and
resume gets the SessionStart hook (PLAN.md 1.15), whose command names the executable of the
implementation that started it.
"""

from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path

import pytest

from conftest import (IMPLS, PhaseKit, add_plan, contains_in_order, git, guard_fakes, item_areas, kill_tree,
                      read_ported, write)

pytestmark = pytest.mark.area("sequence", "resilience", "runs", "streams")

FINISHED = "Every target ran, verified and merged"
QUESTION = "Option (a) or option (b)?"


# ---------------------------------------------------------------------------
# Two implementations on one project
# ---------------------------------------------------------------------------

@pytest.fixture
def first(phasekit: PhaseKit) -> PhaseKit:
    """The implementation that starts the sequence: the one --impl names."""
    return phasekit


@pytest.fixture
def second(request: pytest.FixtureRequest, phasekit: PhaseKit) -> PhaseKit:
    """
    The other implementation, on the same repository, fakes and PHASEKIT_HOME. One of the two is
    always Python, so a test runs only when Python has every area it needs, whichever --impl.
    """
    missing = sorted(item_areas(request.node) - read_ported())
    if missing:
        pytest.skip(f"Python does not have {', '.join(missing)} yet (tests/contract/ported.txt)")
    other = next(i for i in IMPLS if i != phasekit.impl)
    return PhaseKit(other, phasekit.cwd, phasekit.fake_dir.parent)


def start(pk: PhaseKit, *args: str, **env: object) -> subprocess.Popen:
    """
    `phasekit <args>` started and left running, in a process tree of its own so a test can kill
    it the way a reboot would. Its output goes to a file beside the fakes' records.
    """
    full = pk.environment({k: str(v) for k, v in env.items()})
    guard_fakes(full)
    # The child keeps a handle of its own: this one closes once it has started.
    with open(pk.fake_dir / f"{pk.impl}-{args[0]}.out", "wb") as out:
        return subprocess.Popen(pk.command + list(args), cwd=str(pk.cwd), env=full, stdin=subprocess.DEVNULL,
                                stdout=out, stderr=subprocess.STDOUT, start_new_session=(os.name != "nt"))


def output_of(pk: PhaseKit, verb: str) -> str:
    p = pk.fake_dir / f"{pk.impl}-{verb}.out"
    return p.read_bytes().decode("utf-8", errors="replace").replace("\r\n", "\n") if p.exists() else ""


def wait_for(what: str, predicate, proc: subprocess.Popen | None = None, timeout: float = 300,
             detail: str = "") -> None:
    """
    Until predicate() holds; a failure, not a hang, when it does not, or when proc ends first.
    `detail` (what the command before said, say) goes into the failure.
    """
    deadline = time.monotonic() + timeout
    while not predicate():
        if proc is not None and proc.poll() is not None:
            pytest.fail(f"the run ended (exit {proc.returncode}) before {what}\n{detail}", pytrace=False)
        if time.monotonic() > deadline:
            pytest.fail(f"waited {timeout:g} s for {what}\n{detail}", pytrace=False)
        time.sleep(1)


def kill(proc: subprocess.Popen) -> None:
    """The runner and everything it started, killed at once: no chance to tidy up."""
    kill_tree(proc)
    try:
        proc.wait(timeout=60)
    except subprocess.TimeoutExpired:
        pass


def alive(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    import ctypes
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    ok = k.GetExitCodeProcess(h, ctypes.byref(code))
    k.CloseHandle(h)
    return bool(ok) and code.value == 259  # STILL_ACTIVE


def kill_pids(pids) -> None:
    for pid in pids:
        if pid and alive(pid):
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)] if os.name == "nt" else ["kill", "-9", str(pid)],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=False)


# ---------------------------------------------------------------------------
# What the fakes and the repository say
# ---------------------------------------------------------------------------

def calls(pk: PhaseKit) -> list[str]:
    text = pk.fake_file("calls.txt")
    return [] if not text else text.splitlines()


def kinds(pk: PhaseKit) -> list[str]:
    return [c.split(" ")[0] for c in calls(pk)]


def made_by(pk: PhaseKit) -> list[str]:
    """
    Which implementation made each run and resume, in order: the SessionStart hook's command in
    flags.txt runs bin/phasekit.ps1 for pwsh and `-m phasekit` for Python.
    """
    who = []
    for line in pk.fake_file("flags.txt").splitlines():
        if not line.startswith(("run ", "resume ")):
            continue
        settings = line.split(" settings=", 1)[-1]
        if "phasekit.ps1" in settings:
            who.append("pwsh")
        elif re.search(r"\s-m\s+phasekit\s", settings):
            who.append("python")
        else:
            who.append("?")
    return who


def prompt_of(pk: PhaseKit, kind: str, n: int = 1) -> str:
    return pk.fake_file("prompts.txt").split(f"=== {kind}\n")[n].split("\n=== ")[0]


def merged(repo: Path) -> bool:
    return "Merge branch" in git(repo, "log", "main", "--oneline")


def branch(repo: Path) -> str:
    return git(repo, "branch", "--show-current").strip()


def undashed(lines: list[str]) -> list[str]:
    """Each em dash as "-": pwsh writes one either way, depending on the console's code page."""
    return [line.replace("—", "-") for line in lines]


def phase_logs(state) -> str:
    return "\n".join((state.log_dir / name).read_text(encoding="utf-8-sig", errors="replace")
                     for name in state.logs("phase", "A.1"))


def resumed_sessions(state) -> list[str]:
    """The session ids of the fake's init lines in the phase logs: a resume's is the pinned one."""
    return re.findall(r'"subtype":"init","session_id":"([^"]+)"', phase_logs(state))


def add_accounts(pk: PhaseKit, *dirs: str) -> None:
    """Account directories with a login in them (test_limits.py)."""
    for d in dirs or (".claude", ".claude-b"):
        write(pk.home / "accounts" / d / ".credentials.json", "{}")


def account_row(pk: PhaseKit, name: str) -> str:
    r = pk("account")
    assert r.code == 0, r.output
    for line in r.lines:
        m = re.match(r"^\s*\*?\s*(\S+)\s+\S", line)
        if m and m.group(1) == name and ("\\.claude" in line or "/.claude" in line):
            return " ".join(line.split())
    pytest.fail(f"no row for account {name} in:\n{r.output}", pytrace=False)


def finished_cleanly(state, repo: Path) -> None:
    assert state.finished() is not None, state.stopped()
    assert state.stopped() is None, state.stopped()
    assert state.runner() is None, state.runner()
    assert merged(repo)
    assert state.ledger() == {"A.1": True}, state.ledger()


# ---------------------------------------------------------------------------
# Mid-target: the runner killed while its agent works
# ---------------------------------------------------------------------------

def test_a_target_cut_off_mid_run_is_resumed_in_the_same_conversation_by_the_other(empty_repo, first, second, state):
    # No stall guard: the agent writes a draft, says hello, and works on for fifteen minutes.
    add_plan(empty_repo, {"stallMinutes": 0}, good=True)
    proc = start(first, "auto", PK_STALL="hang", PK_STALL_SECONDS=900, PK_BUSY_WRITE=1)
    try:
        wait_for("the agent to start its work and the runner to pin its conversation",
                 lambda: state.session("A.1") and (empty_repo / "draft.txt").exists(), proc)
    finally:
        kill(proc)
    pinned = state.session("A.1")
    # What a killed runner leaves: its mark, the pin, the branch and the work on disk.
    assert state.runner() is not None, output_of(first, "auto")
    assert state.runner()["target"] == "A.1"
    assert branch(empty_repo) == "plan/phase-A.1"
    assert "draft.txt" in git(empty_repo, "status", "--porcelain")
    assert state.finished() is None and state.stopped() is None
    assert kinds(first) == ["run"]

    r = second("auto")
    assert r.code == 0, r.output
    assert ("  A.1 was already started (uncommitted work on disk) - resuming that session, not restarting the phase."
            in undashed(r.lines)), r.output
    # The same conversation, carried on by the second implementation.
    assert kinds(first) == ["run", "resume"], calls(first)
    # (The first's run was killed before the fake wrote its flags.)
    assert made_by(first) == [second.impl], first.fake_file("flags.txt")
    assert pinned in resumed_sessions(state), phase_logs(state)
    assert any("A.1 : resuming the agent on sonnet/medium (" in line for line in state.journal()), state.journal()
    finished_cleanly(state, empty_repo)
    assert "draft.txt" in git(empty_repo, "ls-tree", "-r", "--name-only", "main")


# ---------------------------------------------------------------------------
# Waiting out a usage limit: the runner killed during the wait
# ---------------------------------------------------------------------------

WAIT = re.compile(r"A\.1 : Usage limit reached\. Waiting \d+ min ")


@pytest.mark.area("limits")
def test_a_limit_wait_cut_off_is_carried_on_by_the_other_on_another_account(empty_repo, first, second, state):
    add_plan(empty_repo, {"usageLimit": {"waitMinutes": 45}}, good=True)
    add_accounts(first)
    proc = start(first, "auto", PK_CLAUDE_LIMIT_ACCOUNTS=".claude")
    try:
        wait_for("the runner to wait out the limit", lambda: any(WAIT.search(line) for line in state.journal() or []), proc)
    finally:
        kill(proc)
    # What the wait leaves: the spent account written down, the mark of a runner that was
    # killed, and a target that has not committed anything.
    assert "main" in (state.account_limits() or {}), state.account_limits()
    assert state.runner() is not None, output_of(first, "auto")
    assert state.finished() is None and state.stopped() is None
    assert calls(first) == ["run sonnet medium"]

    # The second reads the first's record of the spent account, and ends the wait the way a
    # person would: with another account.
    assert "(allowance spent, back ~" in account_row(second, "main")
    r = second("account", "b")
    assert r.code == 0, r.output
    assert state.account() == "b"
    r = second("auto", env={"PK_CLAUDE_LIMIT_ACCOUNTS": ".claude"})
    assert r.code == 0, r.output
    assert first.fake_file("accounts.txt").splitlines() == [".claude", ".claude-b"]
    # Nothing was committed before the limit, so the target starts afresh on b.
    assert kinds(first) == ["run", "run"], calls(first)
    # (The first's run ended on the limit before the fake wrote its flags.)
    assert made_by(first) == [second.impl], first.fake_file("flags.txt")
    assert "main" in state.account_limits()
    finished_cleanly(state, empty_repo)


# ---------------------------------------------------------------------------
# Paused
# ---------------------------------------------------------------------------

def test_a_pause_by_one_holds_the_other_and_its_resume_carries_on_in_the_other(empty_repo, first, second, state):
    add_plan(empty_repo, {"stallMinutes": 0}, good=True)
    leftovers: list[int] = []
    try:
        r = first("auto", "-Detach", "-NoFollow",
                  env={"PK_STALL": "hang", "PK_STALL_SECONDS": "900", "PK_BUSY_WRITE": "1"})
        assert r.code == 0, r.output
        m = re.search(r"Detached: pid (\d+)\.", r.output)
        assert m, r.output
        runner = int(m.group(1))
        leftovers.append(runner)
        wait_for("the detached runner's agent to start its work",
                 lambda: ((state.runner() or {}).get("pid") == runner and state.session("A.1")
                          and (empty_repo / "draft.txt").exists()))

        r = first("pause")
        assert r.code == 0, r.output
        assert f"  Paused at A.1. The runner (process {runner}) and everything it started are stopped." in r.lines, r.output
        wait_for("the paused runner to end", lambda: not alive(runner), timeout=60)
        marker = state.pause()
        assert marker["target"] == "A.1" and " auto" in marker["command"], marker
        pinned = state.session("A.1")
        assert state.runner() is None

        # The second holds to the first's pause...
        r = second("auto")
        assert r.code == 0, r.output
        assert any("This sequence is paused at A.1. Nothing starts it until:  phasekit resume" in line
                   for line in r.lines), r.output
        assert kinds(first) == ["run"], calls(first)
        r = second("pause")
        assert "  Already paused at A.1. Nothing restarts it until:  phasekit resume" in r.lines, r.output

        # ...and lifts it: the runner it starts is its own, with the paused runner's arguments.
        r = second("resume")
        assert state.pause() is None
        was = {"pwsh": "pwsh", "python": "Python"}[first.impl]
        assert f"  The paused runner was the {was} implementation's: this one carries on, with its arguments." in r.lines, r.output
        m = re.search(r"  Resumed through the command the paused runner was started with - process (\d+), "
                      r"on (A\.1|\(starting\))\.", r.output)
        if m:
            assert r.code == 0, r.output
            leftovers.append(int(m.group(1)))
        else:
            # Resume waits 40 s for the new runner's mark; on a loaded machine it can come later.
            assert r.code == 1, r.output
            assert ("  Started through the command the paused runner was started with, but no runner has "
                    "announced itself yet.") in r.lines, r.output

        def ended() -> bool:
            mark = state.runner()
            if mark:
                leftovers.append(int(mark["pid"]))
            return state.finished() is not None or state.stopped() is not None
        wait_for("the resumed sequence to end", ended,
                 detail=f"--- resume said ---\n{r.output}--- the pause marker was ---\n{marker}")
        wait_for("the resumed runner to exit", lambda: not any(alive(p) for p in leftovers), timeout=60)
        # The conversation the pause stopped, resumed over the work on the branch.
        assert kinds(first) == ["run", "resume"], calls(first)
        # (The first's run was stopped before the fake wrote its flags.)
        assert made_by(first) == [second.impl], first.fake_file("flags.txt")
        assert pinned in resumed_sessions(state), phase_logs(state)
        finished_cleanly(state, empty_repo)
    finally:
        kill_pids(leftovers)


# ---------------------------------------------------------------------------
# Stopped with a question
# ---------------------------------------------------------------------------

def test_a_question_asked_under_one_is_answered_and_merged_under_the_other(empty_repo, first, second, state):
    add_plan(empty_repo, good=True)
    r = first("auto", env={"PK_ASK": "1"})
    assert r.code == 1, r.output
    note = state.stopped()
    assert note is not None and note.startswith("Unattended sequence stopped at A.1\n"), note
    assert QUESTION in note
    assert 'phasekit reply A.1 -Text "your answer"' in note
    pinned = state.session("A.1")
    assert pinned, "the conversation that asked is not pinned"
    assert calls(first) == ["run sonnet medium"]

    r = second("reply", "A.1", "-Text", "Take option (a).")
    assert r.code == 0, r.output
    assert kinds(first) == ["run", "resume"], calls(first)
    assert made_by(first) == [first.impl, second.impl], first.fake_file("flags.txt")
    assert "Take option (a)." in prompt_of(first, "resume")
    assert pinned in resumed_sessions(state), phase_logs(state)
    assert state.session("A.1") == pinned

    r = second("auto")
    assert r.code == 0, r.output
    finished_cleanly(state, empty_repo)
    assert contains_in_order(state.journal(), ["A.1 starting", "A.1 : merged"]), state.journal()


def test_continue_and_reply_without_pinned_session_keep_c_flag_separate(empty_repo, phasekit):
    add_plan(empty_repo, good=True)

    dry_cont = phasekit("continue", "A.1", "-DryRun")
    assert dry_cont.code == 0, dry_cont.output
    assert "-c-p" not in dry_cont.output, dry_cont.output
    assert "claude -c -p " in dry_cont.output, dry_cont.output

    dry_reply = phasekit("reply", "A.1", "-Text", "hello fallback", "-DryRun")
    assert dry_reply.code == 0, dry_reply.output
    assert "-c-p" not in dry_reply.output, dry_reply.output
    assert "claude -c -p hello fallback --permission-mode" in dry_reply.output, dry_reply.output

    live = phasekit("reply", "A.1", "-Text", "hello fallback")
    assert live.code == 0, live.output
    assert "No pinned session id" in live.output, live.output
    assert calls(phasekit) == ["run sonnet medium"], calls(phasekit)
    assert prompt_of(phasekit, "run").strip() == "hello fallback"
    assert made_by(phasekit) == [phasekit.impl], phasekit.fake_file("flags.txt")
