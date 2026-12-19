"""
Contract tests for phasekit driven by another program (TODO 2026-12-19): `resume -NoStart`, which
lifts a pause and starts nothing; "pauseGroup", which pauses and resumes several projects as one;
and `draft -File`, which writes a plan from a report's issue index and checks that no issue is
lost. The plan-writing session is the fake claude's `draft` kind (tests/README.md, PK_DRAFT).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import PhaseKit, State, add_plan, git, init_repo, write

REPORT = """# Verdict

Two issues hold.

## Issue index

ISSUE | SE-01 | P0 | here
ISSUE | SE-02 | P2 | here
ISSUE | XX-09 | P1 | elsewhere
"""


def calls(phasekit: PhaseKit) -> list[str]:
    text = phasekit.fake_file("calls.txt")
    return [] if not text else text.splitlines()


# ===========================================================================
# resume -NoStart
# ===========================================================================

@pytest.mark.area("resilience")
def test_resume_no_start_lifts_the_pause_and_auto_carries_the_target_on(repo, phasekit, state):
    marker = state.log_dir / "auto-paused.json"
    write(marker, json.dumps({"since": "2026-12-19T10:00:00.0000000+01:00", "target": "A.1",
                              "command": "python -m phasekit auto -Push", "argv": ["phasekit", "auto", "-Push"],
                              "env": {"PHASEKIT_HOME": "/elsewhere"}}))
    r = phasekit("resume", "-NoStart")
    assert r.code == 0, r.output
    assert "  The pause is lifted; nothing was started. A.1 carries on in its own conversation." in r.lines, r.output
    assert "  Start it with:  phasekit auto -Push" in r.lines, r.output
    assert "  It ran with other accounts than this window has. Start it with the same:" in r.lines, r.output
    assert state.pause() is None and state.runner() is None
    assert calls(phasekit) == []
    assert (state.log_dir / "auto-resumed.txt").read_text(encoding="utf-8").strip() == "A.1"


# ===========================================================================
# "pauseGroup"
# ===========================================================================

@pytest.mark.area("resilience", "config")
def test_a_pause_group_holds_every_project_and_resume_lifts_the_idle_ones(repo, phasekit, sandbox):
    other = add_plan(init_repo(sandbox / "other"), {"pauseGroup": ["../repo"]})
    config = json.loads((repo / "phasekit.json").read_text(encoding="utf-8"))
    write(repo / "phasekit.json", json.dumps({**config, "pauseGroup": ["../other"]}, indent=2))
    mine, theirs = State(repo), State(other)

    r = phasekit("pause")
    assert r.code == 0, r.output
    assert "  Pausing 2 projects of the group (repo, other)." in r.lines, r.output
    assert mine.pause() is not None and theirs.pause() is not None
    # The next project a program would start now finds its pause, and starts nothing.
    r = phasekit("auto", cwd=other)
    assert r.code == 0, r.output
    assert any("This sequence is paused." in line for line in r.lines), r.output
    assert calls(phasekit) == []

    # From the other project: neither was running, so each is only lifted.
    r = phasekit("resume", cwd=other)
    assert r.code == 0, r.output
    assert r.output.count("nothing was started: it was not running when it paused.") == 2, r.output
    assert mine.pause() is None and theirs.pause() is None
    assert calls(phasekit) == []


@pytest.mark.area("config")
def test_a_pause_group_that_is_not_a_list_of_paths_is_refused(repo, phasekit):
    config = json.loads((repo / "phasekit.json").read_text(encoding="utf-8"))
    write(repo / "phasekit.json", json.dumps({**config, "pauseGroup": [3]}))
    r = phasekit("pause")
    assert r.code == 1
    assert '"pauseGroup" must be a list of paths' in r.output, r.output


# ===========================================================================
# draft -File <report>
# ===========================================================================

def report(sandbox: Path) -> Path:
    path = sandbox / "audit" / "FINAL.md"
    write(path, REPORT)
    return path


@pytest.mark.area("draft", "plan")
def test_draft_from_a_report_covers_its_issues_and_commits_nothing(repo, phasekit, sandbox, state):
    head = git(repo, "rev-parse", "HEAD")
    r = phasekit("draft", "-File", str(report(sandbox)), "-Issues", "here")
    assert r.code == 0, r.output
    assert "  Issues to cover: 2  (SE-01, SE-02)" in r.lines, r.output
    assert "  The plan covers all 2 issue(s): in 1 task(s)." in r.lines, r.output
    assert [c.split(" ")[0] for c in calls(phasekit)] == ["draft"]
    assert calls(phasekit)[0] == "draft opus xhigh"
    prompt = phasekit.fake_file("prompts.txt")
    assert "- `SE-01` (P0, here)" in prompt and "XX-09" not in prompt
    assert git(repo, "rev-parse", "HEAD") == head
    assert "B.1" in state.config()["autoSequence"]
    assert "### B.1" in (repo / "PLAN.md").read_text(encoding="utf-8")


@pytest.mark.area("draft", "plan")
def test_draft_sends_the_problems_back_in_the_same_conversation(repo, phasekit, sandbox):
    r = phasekit("draft", "-File", str(report(sandbox)), env={"PK_DRAFT": "miss,commit"})
    assert r.code == 0, r.output
    assert "  Round 1: 2 problem(s) with the plan" in r.lines, r.output
    assert any("issue XX-09 (P1, elsewhere) is quoted in no task" in line for line in r.lines), r.output
    assert "  The plan covers all 3 issue(s): in 1 task(s), 1 not planned (XX-09)." in r.lines, r.output
    assert [c.split(" ")[0] for c in calls(phasekit)] == ["draft", "draft-fix"]
    fix = phasekit.fake_file("prompts.txt").split("=== draft-fix\n")[1]
    assert "you made a commit" in fix and "XX-09" in fix
    assert git(repo, "log", "-1", "--format=%s").strip() == "plan"  # the session's commit was undone


@pytest.mark.area("draft", "plan")
def test_draft_gives_up_after_three_rounds_and_says_what_is_wrong(repo, phasekit, sandbox):
    r = phasekit("draft", "-File", str(report(sandbox)), env={"PK_DRAFT": "touch"})
    assert r.code == 1, r.output
    assert any("these files must not change; put them back as they were: notes.txt" in line
               for line in r.lines), r.output
    assert "  The plan does not pass the checks after 3 rounds. Nothing is committed; fix it by hand" in r.lines
    assert len(calls(phasekit)) == 3


@pytest.mark.area("draft")
def test_draft_refuses_a_tree_with_other_changes_and_a_report_with_no_index(repo, phasekit, sandbox):
    write(repo / "notes.txt", "mine")
    r = phasekit("draft", "-File", str(report(sandbox)))
    assert r.code == 1
    assert "commit or stash these first" in r.output and "notes.txt" in r.output, r.output
    (repo / "notes.txt").unlink()

    write(sandbox / "plain.md", "# Findings\n\nSomething is wrong.\n")
    r = phasekit("draft", "-File", str(sandbox / "plain.md"))
    assert r.code == 1
    assert "the report has no issue index" in r.output, r.output
    r = phasekit("draft", "-File", str(sandbox / "plain.md"), "-Issues", "A-1", "-DryRun")
    assert r.code == 0, r.output
    assert "- `A-1`" in r.output
    assert calls(phasekit) == []
