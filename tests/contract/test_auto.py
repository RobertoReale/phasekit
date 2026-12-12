"""
The contract of `phasekit auto` as a sequence (PLAN.md 2.4): what it writes while it runs (the
journal, auto-progress.log), what it leaves when it ends (auto-finished.txt, or the stop note
auto-stopped.txt), the doctor pre-flight that keeps it from starting (1.9), the fix rounds of
`fixRounds`, and the run paths of a target that ends badly.

Mirrors the run paths of legacy/pwsh/tests/resilience.tests.ps1 (a target that ended without committing is
answered once, in the same conversation; a target whose conversation is gone gets no fix round),
the run-level effects of legacy/pwsh/tests/classify.tests.ps1 (a question stops without a retry, an expired
login stops at once), the pre-flight cases of legacy/pwsh/tests/doctor.tests.ps1 and the fix rounds of
legacy/pwsh/tests/models.tests.ps1.

The project's one gate passes once good.txt exists. Without `good=True` the fake's run leaves it
out, so the gate fails and a fix round (where the fake writes good.txt) is what makes it pass.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from conftest import add_plan, contains_in_order, git, write

pytestmark = pytest.mark.area("sequence", "resilience")

GATE_FAILING = "1 gate(s) failing on the branch: good (exit 1)"
STAMP = r"\d{4}-\d\d-\d\d \d\d:\d\d"


def auto(phasekit, **env):
    return phasekit("auto", env={k: str(v) for k, v in env.items()})


def calls(phasekit) -> list[str]:
    text = phasekit.fake_file("calls.txt")
    return [] if text is None else text.splitlines()


def merged(repo: Path) -> bool:
    return "Merge branch" in git(repo, "log", "main", "--oneline")


def prompt_of(phasekit, kind: str, n: int = 1) -> str:
    """The n-th prompt of that kind the fakes were given."""
    return phasekit.fake_file("prompts.txt").split(f"=== {kind}\n")[n].split("\n=== ")[0]


# --- a sequence that lands: the finish note and the journal ----------------------------


def test_a_sequence_that_lands_leaves_the_finish_note(empty_repo, phasekit, state):
    add_plan(empty_repo, good=True)
    r = auto(phasekit)
    assert r.code == 0, r.output
    assert calls(phasekit) == ["run sonnet medium"]
    assert merged(empty_repo)
    assert re.fullmatch(rf"Unattended sequence complete\n{STAMP}\n\nEvery target ran, verified and merged\.\n?",
                        state.finished()), state.finished()
    assert state.stopped() is None
    assert "Sequence complete. Every target ran, verified and merged." in r.lines


@pytest.mark.parametrize(("config", "env", "expected"), [
    ({}, {}, "0"),
    ({"stallMinutes": 0}, {}, "unset"),
    ({}, {"CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS": "1800000"}, "1800000"),
], ids=["guard-on", "guard-off", "user-set"])
def test_background_work_is_left_to_the_stall_guard_not_cut_off_at_ten_minutes(empty_repo, phasekit, config, env,
                                                                                expected):
    """
    `claude -p` stops background subagents ten minutes after its last turn and still reports
    success. With the stall guard on, phasekit lifts that cap; with the guard off, or with a
    value the user set, Claude Code's own wait stays.
    """
    add_plan(empty_repo, config, good=True)
    r = auto(phasekit, **env)
    assert r.code == 0, r.output
    assert (phasekit.fake_file("bgwait.txt") or "").splitlines() == [expected]


@pytest.mark.parametrize(("config", "expected"), [
    ({}, "bypassPermissions"),
    ({"permissionMode": "Auto"}, "auto"),
], ids=["default", "auto"])
def test_a_session_runs_in_the_permission_mode_the_config_names(empty_repo, phasekit, config, expected):
    """
    `"permissionMode"`: a session that writes code runs without checks (bypassPermissions) or
    with Claude Code's classifier reviewing each action (auto). The reviewer is not one of
    them: it is held to its read-only tools either way.
    """
    add_plan(empty_repo, {**config, "review": True, "reviewModel": "opus"}, good=True)
    r = auto(phasekit)
    assert r.code == 0, r.output
    modes = (phasekit.fake_file("permission.txt") or "").splitlines()
    assert modes == [f"run {expected}", "review default"], modes


def test_the_journal_records_each_step_in_order(empty_repo, phasekit, state):
    add_plan(empty_repo, good=True)
    assert auto(phasekit).code == 0
    journal = state.journal()
    assert journal is not None
    assert re.fullmatch(r"\d\d:\d\d:\d\d  sequence started", journal[0]), journal
    # Each line is the time, two spaces, the entry; a gate's entry is indented under the merge.
    odd = [line for line in journal if not re.match(r"\d\d:\d\d:\d\d  (\S|  (PASS|FAIL|FLAKY|DEFER) )", line)]
    assert not odd, odd
    assert contains_in_order(journal, [
        "A.1 starting",
        "A.1 : running the agent on sonnet/medium (",
        "A.1 : the agent ended with exit 0",
        "A.1 : verify passed",
        "A.1 : merging - the gates run first",
        "    PASS  good",
        "A.1 : merged",
        "sequence complete - every target ran, verified and merged",
    ]), journal
    assert journal[-1].endswith("  sequence complete - every target ran, verified and merged")


def test_each_sequence_starts_its_journal_afresh(empty_repo, phasekit, state):
    add_plan(empty_repo, good=True)
    assert auto(phasekit).code == 0
    first = state.journal()
    assert auto(phasekit).code == 0
    second = state.journal()
    assert second is not None
    assert sum(line.endswith("  sequence started") for line in second) == 1, second
    assert not any("A.1 : running the agent" in line for line in second), second
    assert len(second) < len(first)


# --- a sequence that stops: the stop note ----------------------------------------------


def test_a_failing_gate_stops_the_sequence_with_a_note(empty_repo, phasekit, state):
    add_plan(empty_repo)
    r = auto(phasekit)
    assert r.code == 1, r.output
    assert calls(phasekit) == ["run sonnet medium"]
    assert not merged(empty_repo)
    note = state.stopped()
    assert note is not None
    assert re.match(rf"Unattended sequence stopped at A\.1\n{STAMP}\n\nWhy: {re.escape(GATE_FAILING)}\n", note), note
    assert "\n--- good (exit 1) ---\n" in note
    assert "What to do: phasekit merge A.1   to see what blocked it" in note
    assert state.finished() is None
    assert any(line.endswith("    FAIL  good (exit 1)") for line in state.journal()), state.journal()
    assert state.journal()[-1].endswith(f"  STOPPED at A.1 - {GATE_FAILING}"), state.journal()
    assert any("STOPPED at A.1" in line for line in r.lines), r.output


def test_a_question_stops_the_sequence_without_a_retry(empty_repo, phasekit, state):
    # classify: a question needs a person; a resume would only have it asked again.
    add_plan(empty_repo, good=True)
    r = auto(phasekit, PK_ASK=1)
    assert r.code == 1, r.output
    assert calls(phasekit) == ["run sonnet medium"]
    note = state.stopped()
    assert note.startswith("Unattended sequence stopped at A.1\n")
    assert "Option (a) or option (b)?" in note
    assert "phasekit reply A.1 -Text \"your answer\"" in note


def test_an_expired_login_stops_the_sequence_at_once(empty_repo, phasekit, state):
    # classify: an expired login is a person's to fix; no resume, reply or fix round helps.
    add_plan(empty_repo, good=True)
    r = auto(phasekit, PK_CLAUDE_AUTH_ACCOUNTS=".claude")
    assert r.code == 1, r.output
    assert calls(phasekit) == ["run sonnet medium"]
    assert not merged(empty_repo)
    note = state.stopped()
    assert re.search(r"^Why: the Claude login of account \S+ has expired$", note, re.MULTILINE), note
    assert "Nothing of A.1 is lost: its branch and its conversation are kept." in note


# --- the doctor pre-flight -------------------------------------------------------------


def test_a_doctor_error_keeps_the_sequence_from_starting(empty_repo, phasekit, state):
    add_plan(empty_repo, settings={"limitFallback": ["agy:no-such-model"]}, good=True)
    r = auto(phasekit)
    assert r.code == 1, r.output
    assert calls(phasekit) == []
    assert not merged(empty_repo)
    assert "plan/phase-A.1" not in git(empty_repo, "branch", "--list")
    note = state.stopped()
    assert note.startswith("Unattended sequence stopped at (pre-flight)\n"), note
    assert re.search(r"^Why: phasekit doctor found \d+ error\(s\), before any target ran$", note, re.MULTILINE), note
    assert "\n--- phasekit doctor ---\n" in note
    assert "no-such-model" in note
    assert "agy models" in note
    assert '("preflight": false skips this check)' in note


def test_preflight_false_lets_the_same_project_run(empty_repo, phasekit, state):
    add_plan(empty_repo, settings={"limitFallback": ["agy:no-such-model"], "preflight": False}, good=True)
    r = auto(phasekit)
    assert r.code == 0, r.output
    assert merged(empty_repo)
    assert state.stopped() is None


# --- fixRounds -------------------------------------------------------------------------


def test_a_fix_round_resumes_the_conversation_with_the_failure(empty_repo, phasekit, state):
    add_plan(empty_repo, settings={"fixRounds": ["same"]})
    r = auto(phasekit)
    assert r.code == 0, r.output
    assert calls(phasekit) == ["run sonnet medium", "resume sonnet medium"]
    assert merged(empty_repo)
    resume = prompt_of(phasekit, "resume")
    assert resume.startswith("phasekit ran the gates on your branch before merging A.1, and they failed:"), resume
    assert "This is fix round 1 of 1." in resume
    assert any(line.startswith("  A.1 was rejected (gates) - fix round 1 of 1, ") for line in r.lines), r.output
    assert any("A.1 : rejected by the gates - fix round 1 of 1 (" in line for line in state.journal())


def test_without_fix_rounds_a_rejection_stops_at_once(empty_repo, phasekit, state):
    add_plan(empty_repo)
    assert auto(phasekit).code == 1
    assert "fix round" not in state.stopped()


def test_when_the_fix_rounds_run_out_the_note_says_how_many(empty_repo, phasekit, state):
    add_plan(empty_repo, settings={"fixRounds": ["same"]})
    r = auto(phasekit, PK_FIX_AT=2)
    assert r.code == 1, r.output
    assert calls(phasekit) == ["run sonnet medium", "resume sonnet medium"]
    assert not merged(empty_repo)
    assert f"Why: {GATE_FAILING} (after 1 fix round(s))\n" in state.stopped(), state.stopped()


def test_each_fix_round_runs_on_its_own_model(empty_repo, phasekit):
    add_plan(empty_repo, settings={"fixRounds": ["same", "opus/xhigh"]})
    r = auto(phasekit, PK_FIX_AT=2)
    assert r.code == 0, r.output
    assert calls(phasekit) == ["run sonnet medium", "resume sonnet medium", "resume opus xhigh"]
    assert merged(empty_repo)
    assert "This is fix round 2 of 2." in prompt_of(phasekit, "resume", 2)


def test_no_fix_round_is_held_when_the_conversation_is_gone(empty_repo, phasekit, state):
    # The gate deletes the target's session file, then fails: there is nothing to resume.
    session = (state.log_dir / "phase-A.1.session").as_posix()
    gate = {"name": "good", "cwd": ".",
            "run": f"Remove-Item -LiteralPath '{session}' -ErrorAction SilentlyContinue; $global:LASTEXITCODE = 1"}
    add_plan(empty_repo, settings={"fixRounds": ["same"], "gates": [gate]})
    r = auto(phasekit)
    assert r.code == 1, r.output
    assert calls(phasekit) == ["run sonnet medium"]
    assert ("Why: 1 gate(s) failing on the branch: good (exit 1), and its conversation is gone, "
            "so no fix round can be held\n") in state.stopped(), state.stopped()


# --- resilience: a target that ended without committing --------------------------------


def test_a_target_that_ended_without_committing_is_answered_once(empty_repo, phasekit, state):
    # A one-shot pre-commit hook refuses the run's commit and removes itself, so the work is
    # left on disk on a branch with no commits; the answer's resume commits it.
    add_plan(empty_repo, good=True)
    hook = empty_repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_bytes(b"#!/bin/sh\nrm -f .git/hooks/pre-commit\nexit 1\n")
    hook.chmod(0o755)  # git skips a hook that is not executable: on Linux and macOS, this one
    r = auto(phasekit)
    assert r.code == 0, r.output
    assert calls(phasekit) == ["run sonnet medium", "resume sonnet medium"]
    assert merged(empty_repo)
    assert "  A.1 ended without committing - answering it once, in the same conversation." in r.lines, r.output
    assert any("A.1 : ended without committing - reply" in line for line in state.journal()), state.journal()
    resume = prompt_of(phasekit, "resume")
    assert "A.1" in resume
    assert "Nothing is lost" in resume
    assert "FOREGROUND" in resume


def test_a_target_that_ends_without_committing_twice_stops(empty_repo, phasekit, state):
    # The answer is given once: a resume that commits nothing either reaches a person.
    add_plan(empty_repo, good=True)
    hook = empty_repo / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_bytes(b"#!/bin/sh\nexit 1\n")
    hook.chmod(0o755)
    r = auto(phasekit)
    assert r.code == 1, r.output
    assert calls(phasekit) == ["run sonnet medium", "resume sonnet medium"]
    assert not merged(empty_repo)
    assert sum("ended without committing - reply" in line for line in state.journal()) == 1
    assert state.stopped().startswith("Unattended sequence stopped at A.1\n")


# --- a sequence of several targets (PLAN.md 4.7) -----------------------------------------

THREE = "\n\n".join(
    f"### A.{n} - {title}\n\n**Problem.** {problem}\n\n**Done when.** {done}"
    for n, title, problem, done in (
        (1, "Add a setting", "Users want to choose the interval.", "the setting is stored and read."),
        (2, "Read it back", "The setting is never read.", "the interval follows the setting."),
        (3, "Show it", "Nobody can see the setting.", "the setting is shown."),
    ))


@pytest.mark.area("review", "models", "streams", "runs")
def test_a_sequence_of_three_targets_merges_each_in_turn(empty_repo, phasekit, state):
    # Each target on its own branch, reviewed by an agy reviewer: A.1's is refused a command
    # and resumed once (1.8), A.2's rejects the work and a fix round in the same conversation
    # mends it, A.3's passes. Every branch is merged, in order, and every box is ticked.
    add_plan(empty_repo, {"autoSequence": ["A.1", "A.2", "A.3"], "review": True,
                          "reviewModel": "agy:gemini-fake", "fixRounds": ["same"]}, section=THREE, good=True)
    plan = empty_repo / "PLAN.md"
    write(plan, plan.read_text(encoding="utf-8").replace(
        "- [ ] A.1 the only task", "- [ ] A.1 the first\n- [ ] A.2 the second\n- [ ] A.3 the third"))
    git(empty_repo, "commit", "-q", "-am", "three targets")
    r = auto(phasekit, PK_AGY_DENY=1, PK_REVIEWS="PASS,FAIL")
    assert r.code == 0, r.output
    review = "agy-review gemini-fake plan"
    assert calls(phasekit) == ["run sonnet medium", review, review,
                               "run sonnet medium", review, "resume sonnet medium", review,
                               "run sonnet medium", review]
    merges = git(empty_repo, "log", "main", "--merges", "--format=%s").splitlines()
    assert merges == [f"Merge branch 'plan/phase-A.{n}'" for n in (3, 2, 1)], merges
    assert state.ledger() == {"A.1": True, "A.2": True, "A.3": True}
    assert contains_in_order(state.journal(), [
        "walking 3 target(s): A.1, A.2, A.3",
        "A.1 : the review was refused a command - resumed once",
        "A.1 : merged",
        "A.2 : merged",
        "A.3 : merged",
        "sequence complete - every target ran, verified and merged",
    ], lambda line, want: want in line), state.journal()
    assert state.finished() is not None and state.stopped() is None


def test_auto_dry_run_is_strictly_side_effect_free(empty_repo, phasekit, state):
    import http.server
    import threading

    received: list[str] = []

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            received.append(self.path)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/notify"
        add_plan(empty_repo, {"notify": True, "notifyUrl": url}, good=True)
        stopped_before = "Unattended sequence stopped at A.1\nprior stop\n"
        journal_before = "12:00:00  prior journal line\n"
        stop_path = state.log_dir / "auto-stopped.txt"
        journal_path = state.log_dir / "auto-progress.log"
        write(stop_path, stopped_before)
        write(journal_path, journal_before)

        r = phasekit("auto", "-DryRun")
        assert r.code == 0, r.output
        assert "Sequence complete." not in r.output, r.output
        assert "Dry run complete. Nothing ran or changed (1 target(s))." in r.lines, r.output
        assert stop_path.read_text(encoding="utf-8") == stopped_before
        assert journal_path.read_text(encoding="utf-8") == journal_before
        assert state.finished() is None
        assert state.runner() is None
        assert received == []
        assert "\a" not in r.output
        assert calls(phasekit) == []
    finally:
        server.shutdown()


def test_a_dry_run_with_detach_runs_here_and_starts_nothing(empty_repo, phasekit, state):
    # The detached child was handed the command without -DryRun: a real sequence, in the background.
    add_plan(empty_repo, {}, good=True)
    r = phasekit("auto", "-DryRun", "-Detach", "-NoFollow")
    assert r.code == 0, r.output
    assert "  -DryRun runs here, in this terminal, and changes nothing: -Detach is ignored." in r.lines, r.output
    assert "Dry run complete. Nothing ran or changed (1 target(s))." in r.lines, r.output
    assert not any(l.startswith("Detached: pid") for l in r.lines), r.output
    assert state.runner() is None
    assert calls(phasekit) == []
