"""
The contract of `verify` (PLAN.md 2.4): which gates a merge runs, in "full" and "fast" mode, and
where the checkpoints fall.

Mirrors legacy/pwsh/tests/verify.tests.ps1. In "full" mode (the default) every merge runs every gate. In
"fast" mode a merge away from a checkpoint leaves the slow gates (`"slow": true`) to the next
checkpoint and says so; a target is a checkpoint when it is the last of autoSequence, when the
next target is in another milestone (the id without its last dot part), when its entry says
`"checkpoint": true`, or when autoSequence does not list it. The agent is told the same in its
prompt, and a merge records which gates passed so the next target is spared measuring them again.

The slow gate here fails, so a merge that runs it is refused: that is how a test sees it ran.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import GOOD_GATE, add_plan, git, write

pytestmark = pytest.mark.area("gates", "sequence")

SLOW = {"name": "slow", "cwd": ".", "run": "$global:LASTEXITCODE = 5", "slow": True}
DEFER_A2 = "  DEFER  slow  (fast verify mode: they run at A.2)"
SLOW_FAIL = "  {0:<5} {1:<22} {2}".format("FAIL", "slow", SLOW["run"] + "  (exit 5)")


def setup(repo: Path, sequence=None, **settings) -> None:
    """A plan with A.1 to A.3 and B.1, the good gate and the slow one, good.txt in place."""
    add_plan(repo, good=True)
    plan = repo / "PLAN.md"
    plan.write_text(plan.read_text(encoding="utf-8") + "- [ ] A.2 the second task\n- [ ] A.3 the third task\n"
                    "- [ ] B.1 the next milestone\n", encoding="utf-8")
    cfg = json.loads((repo / "phasekit.json").read_text(encoding="utf-8"))
    cfg["gates"] = [GOOD_GATE, SLOW]
    if sequence is not None:
        cfg["autoSequence"] = sequence
    cfg.update(settings)
    write(repo / "phasekit.json", json.dumps(cfg, indent=2) + "\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "verify setup")


def work_branch(repo: Path, target: str = "A.1") -> None:
    git(repo, "checkout", "-q", "-b", f"plan/phase-{target}")
    write(repo / "work.txt", f"{target}\n")
    plan = repo / "PLAN.md"
    plan.write_text(plan.read_text(encoding="utf-8").replace(f"- [ ] {target} ", f"- [x] {target} "), encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", f"feat: {target}")


def merged(repo: Path) -> bool:
    return "Merge branch" in git(repo, "log", "main", "--oneline")


def assert_slow_ran(r, repo: Path) -> None:
    assert SLOW_FAIL in r.lines, r.output
    assert not any(line.startswith("  DEFER") for line in r.lines), r.output
    assert r.code == 1
    assert "  1 gate(s) failing on this branch." in r.lines
    assert not merged(repo)


def assert_slow_deferred(r, repo: Path, line: str = DEFER_A2) -> None:
    assert line in r.lines, r.output
    assert not any(" slow " in x and x.startswith("  FAIL") for x in r.lines), r.output
    assert r.code == 0, r.output
    assert merged(repo)


# --- full ------------------------------------------------------------------------------


def test_full_is_the_default_and_every_gate_runs(empty_repo, phasekit):
    setup(empty_repo, sequence=["A.1", "A.2"])
    work_branch(empty_repo)
    assert_slow_ran(phasekit("merge", "A.1", "-Force"), empty_repo)


def test_full_named_runs_every_gate(empty_repo, phasekit):
    setup(empty_repo, sequence=["A.1", "A.2"], verify="full")
    work_branch(empty_repo)
    assert_slow_ran(phasekit("merge", "A.1", "-Force"), empty_repo)


# --- fast and its checkpoints ----------------------------------------------------------


def test_fast_away_from_a_checkpoint_defers_the_slow_gates(empty_repo, phasekit):
    setup(empty_repo, sequence=["A.1", "A.2"], verify="fast")
    work_branch(empty_repo)
    r = phasekit("merge", "A.1", "-Force")
    assert_slow_deferred(r, empty_repo)
    assert "  {0:<5} {1:<22} {2}".format("PASS", "good", GOOD_GATE["run"]) in r.lines


def test_fast_is_read_case_insensitively(empty_repo, phasekit):
    setup(empty_repo, sequence=["A.1", "A.2"], verify="FAST")
    work_branch(empty_repo)
    assert_slow_deferred(phasekit("merge", "A.1", "-Force"), empty_repo)


def test_a_deferring_merge_names_the_milestone_last_target(empty_repo, phasekit):
    setup(empty_repo, sequence=["A.1", "A.2", "A.3", "B.1"], verify="fast")
    work_branch(empty_repo)
    assert_slow_deferred(phasekit("merge", "A.1", "-Force"), empty_repo,
                         "  DEFER  slow  (fast verify mode: they run at A.3)")


def test_an_entry_marked_checkpoint_closes_the_stretch_before_it(empty_repo, phasekit):
    setup(empty_repo, sequence=["A.1", {"target": "A.2", "checkpoint": True}, "A.3"], verify="fast")
    work_branch(empty_repo)
    assert_slow_deferred(phasekit("merge", "A.1", "-Force"), empty_repo)


def test_an_entry_marked_checkpoint_is_one(empty_repo, phasekit):
    setup(empty_repo, sequence=[{"target": "A.1", "checkpoint": True}, "A.2"], verify="fast")
    work_branch(empty_repo)
    assert_slow_ran(phasekit("merge", "A.1", "-Force"), empty_repo)


def test_the_last_target_of_a_milestone_is_one(empty_repo, phasekit):
    setup(empty_repo, sequence=["A.1", "B.1"], verify="fast")
    work_branch(empty_repo)
    assert_slow_ran(phasekit("merge", "A.1", "-Force"), empty_repo)


def test_the_last_target_of_the_sequence_is_one(empty_repo, phasekit):
    setup(empty_repo, sequence=["A.2", "A.1"], verify="fast")
    work_branch(empty_repo)
    assert_slow_ran(phasekit("merge", "A.1", "-Force"), empty_repo)


def test_a_target_the_sequence_does_not_list_is_one(empty_repo, phasekit):
    setup(empty_repo, sequence=["A.2", "A.3"], verify="fast")
    work_branch(empty_repo)
    assert_slow_ran(phasekit("merge", "A.1", "-Force"), empty_repo)


def test_a_typo_in_verify_is_refused(empty_repo, phasekit):
    setup(empty_repo, verify="quick")
    r = phasekit("gates")
    assert r.code != 0
    assert '''phasekit.json: "verify" is 'quick'. It must be "full" or "fast".''' in r.output


# --- what a merge records, and what the agent is told ----------------------------------


def test_a_deferring_merge_records_only_the_gates_it_ran(empty_repo, phasekit, state):
    setup(empty_repo, sequence=["A.1", "A.2"], verify="fast")
    work_branch(empty_repo)
    phasekit("merge", "A.1", "-Force")
    green = state.gates_green()
    assert green is not None
    assert len(green["each"]) == 1


def test_a_checkpoint_merge_records_every_gate(empty_repo, phasekit, state):
    setup(empty_repo, sequence=["A.1", "A.2"], verify="fast")
    cfg = json.loads((empty_repo / "phasekit.json").read_text(encoding="utf-8"))
    cfg["gates"] = [GOOD_GATE, dict(SLOW, run="$global:LASTEXITCODE = 0")]
    cfg["autoSequence"] = ["A.2", "A.1"]
    write(empty_repo / "phasekit.json", json.dumps(cfg, indent=2) + "\n")
    git(empty_repo, "commit", "-q", "-am", "a slow gate that passes")
    work_branch(empty_repo)
    r = phasekit("merge", "A.1", "-Force")
    assert r.code == 0, r.output
    assert len(state.gates_green()["each"]) == 2


def test_fast_mode_tells_a_deferring_target_which_gates_to_leave_out(empty_repo, phasekit):
    setup(empty_repo, sequence=["A.1", "A.2"], verify="fast")
    assert phasekit("run", "A.1").code == 0
    prompt = phasekit.fake_file("prompts.txt")
    assert 'FAST VERIFY MODE: phasekit will not run these slow gates before merging A.1: "slow". They run at A.2' in prompt
    assert "CHECKPOINT:" not in prompt


def test_fast_mode_tells_a_checkpoint_that_every_gate_runs(empty_repo, phasekit):
    setup(empty_repo, sequence=["A.2", "A.1"], verify="fast")
    assert phasekit("run", "A.1").code == 0
    prompt = phasekit.fake_file("prompts.txt")
    assert "CHECKPOINT: this run is in fast verify mode and A.1 closes its milestone" in prompt
    assert "FAST VERIFY MODE" not in prompt


def test_full_mode_says_nothing_about_it(empty_repo, phasekit):
    setup(empty_repo, sequence=["A.1", "A.2"])
    assert phasekit("run", "A.1").code == 0
    prompt = phasekit.fake_file("prompts.txt")
    assert "FAST VERIFY MODE" not in prompt
    assert "CHECKPOINT:" not in prompt


def test_the_next_target_is_told_the_gates_already_passed_on_its_tree(empty_repo, phasekit):
    setup(empty_repo, sequence=["A.1", "A.2", "A.3"], verify="fast")
    work_branch(empty_repo)
    assert phasekit("merge", "A.1", "-Force").code == 0
    assert phasekit("run", "A.2").code == 0
    prompt = phasekit.fake_file("prompts.txt")
    assert "ALREADY VERIFIED: phasekit ran every gate this target needs (good) at " in prompt


def test_quick_gates_green_do_not_cover_a_checkpoint(empty_repo, phasekit):
    # A.2 closes the sequence, so it needs the slow gate too, which A.1's merge did not run.
    setup(empty_repo, sequence=["A.1", "A.2"], verify="fast")
    work_branch(empty_repo)
    assert phasekit("merge", "A.1", "-Force").code == 0
    assert phasekit("run", "A.2").code == 0
    assert "ALREADY VERIFIED" not in phasekit.fake_file("prompts.txt")


def test_nothing_is_said_when_the_tree_moved_since(empty_repo, phasekit):
    setup(empty_repo, sequence=["A.1", "A.2"], verify="fast")
    work_branch(empty_repo)
    assert phasekit("merge", "A.1", "-Force").code == 0
    write(empty_repo / "later.txt", "later\n")
    git(empty_repo, "add", "-A")
    git(empty_repo, "commit", "-q", "-m", "later")
    assert phasekit("run", "A.2").code == 0
    assert "ALREADY VERIFIED" not in phasekit.fake_file("prompts.txt")
