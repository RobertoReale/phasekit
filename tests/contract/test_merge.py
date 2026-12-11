"""
The contract of a target's branch and its way into main (PLAN.md 2.4): `run`, `check`, `merge`,
the ledger tick, `requireCleanTree`, and `finish` on a branch left by a conversation that is gone.

Mirrors the run paths of legacy/pwsh/tests/resilience.tests.ps1 (the merge preconditions, the stale empty
branch, the unfinished work finished by a fresh session) and legacy/pwsh/tests/verify.tests.ps1 (the merge
runs the gates on the branch as it stands and records them green). The agent is the fake
claude: `run` writes work.txt, ticks A.1 and commits.

`check` and `merge` read the same preconditions (Test-PhaseReady): the branch exists and is
checked out, the tree is clean, the branch has a commit, and every ledger box for or under the
target is ticked (its own box, plus any sub-boxes under it).
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from conftest import add_plan, git, guard_fakes, write

pytestmark = pytest.mark.area("runs", "git", "plan")

BRANCH = "plan/phase-A.1"


def set_config(repo: Path, **settings) -> None:
    cfg = json.loads((repo / "phasekit.json").read_text(encoding="utf-8"))
    cfg.update(settings)
    write(repo / "phasekit.json", json.dumps(cfg, indent=2) + "\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "settings")


def tick(repo: Path, task: str = "A.1") -> None:
    plan = repo / "PLAN.md"
    plan.write_text(plan.read_text(encoding="utf-8").replace(f"- [ ] {task} ", f"- [x] {task} "), encoding="utf-8")


def work_branch(repo: Path, branch: str = BRANCH, ticked: bool = True, commit: bool = True) -> None:
    """A target's branch as an agent leaves it: work.txt, the ledger box, one commit."""
    git(repo, "checkout", "-q", "-b", branch)
    write(repo / "work.txt", "work\n")
    if ticked:
        tick(repo)
    if commit:
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "feat: A.1")


def current(repo: Path) -> str:
    return git(repo, "branch", "--show-current").strip()


def merged(repo: Path) -> bool:
    return "Merge branch" in git(repo, "log", "main", "--oneline")


def blocked(problem: str) -> str:
    return f"  BLOCKED  {problem}"


def ready_line(r, target: str = "A.1") -> bool:
    return any(line.startswith(f"  Phase {target} is ready to merge (gates not run") for line in r.lines)


# --- check -----------------------------------------------------------------------------


def test_check_before_the_branch_exists(repo, phasekit):
    r = phasekit("check", "A.1")
    assert r.code == 1, r.output
    assert blocked(f"branch {BRANCH} does not exist") in r.lines


def test_check_a_finished_branch(repo, phasekit):
    work_branch(repo)
    r = phasekit("check", "A.1")
    assert r.code == 0, r.output
    assert ready_line(r), r.output


def test_check_runs_no_gate(repo, phasekit):
    # The good gate fails here (no good.txt); check says ready all the same.
    work_branch(repo)
    r = phasekit("check", "A.1")
    assert r.code == 0, r.output
    assert not any(line.startswith("  FAIL") for line in r.lines)


def test_check_from_another_branch(repo, phasekit):
    work_branch(repo)
    git(repo, "checkout", "-q", "main")
    r = phasekit("check", "A.1")
    assert r.code == 1, r.output
    assert blocked(f"not on {BRANCH} (currently on main)") in r.lines


def test_check_with_uncommitted_changes(repo, phasekit):
    work_branch(repo)
    write(repo / "more.txt", "more\n")
    r = phasekit("check", "A.1")
    assert r.code == 1, r.output
    assert any(line.startswith(blocked("1 uncommitted change(s) ")) and "a task ended without committing" in line
               for line in r.lines), r.output


def test_check_an_empty_branch(repo, phasekit):
    git(repo, "checkout", "-q", "-b", BRANCH)
    r = phasekit("check", "A.1")
    assert r.code == 1, r.output
    assert blocked("the branch has no commits on it") in r.lines


def test_check_reports_every_problem(repo, phasekit):
    git(repo, "checkout", "-q", "-b", BRANCH)
    git(repo, "checkout", "-q", "main")
    write(repo / "more.txt", "more\n")
    r = phasekit("check", "A.1")
    assert r.code == 1, r.output
    problems = [line for line in r.lines if line.startswith("  BLOCKED  ")]
    assert len(problems) == 4, r.output
    assert problems[0] == blocked(f"not on {BRANCH} (currently on main)")
    assert problems[2] == blocked("the branch has no commits on it")
    assert problems[3] == blocked("1 task(s) in this phase not ticked: A.1 the only task")


# --- the ledger tick -------------------------------------------------------------------


def test_a_phase_with_an_unticked_task_is_blocked(repo, phasekit):
    work_branch(repo, branch="plan/phase-A", ticked=False)
    r = phasekit("check", "A")
    assert r.code == 1, r.output
    assert blocked("1 task(s) in this phase not ticked: A.1 the only task") in r.lines


def test_a_phase_with_every_task_ticked_is_ready(repo, phasekit):
    work_branch(repo, branch="plan/phase-A")
    r = phasekit("check", "A")
    assert r.code == 0, r.output
    assert ready_line(r, "A"), r.output


def test_a_target_with_an_unticked_sub_task_is_blocked(empty_repo, phasekit):
    add_plan(empty_repo)
    plan = empty_repo / "PLAN.md"
    plan.write_text(plan.read_text(encoding="utf-8") + "- [x] A.1.1 the first half\n- [ ] A.1.2 the second half\n",
                    encoding="utf-8")
    git(empty_repo, "commit", "-q", "-am", "sub-tasks")
    work_branch(empty_repo)
    r = phasekit("check", "A.1")
    assert r.code == 1, r.output
    assert blocked("1 task(s) in this phase not ticked: A.1.2 the second half") in r.lines


def test_a_task_level_target_is_blocked_by_its_own_unticked_box(repo, phasekit):
    work_branch(repo, ticked=False)
    r = phasekit("check", "A.1")
    assert r.code == 1, r.output
    assert blocked("1 task(s) in this phase not ticked: A.1 the only task") in r.lines, r.output


def test_a_task_level_target_does_not_collide_with_longer_prefix_ids(repo, phasekit):
    plan = repo / "PLAN.md"
    plan.write_text(plan.read_text(encoding="utf-8") + "- [ ] A.10 tenth task\n", encoding="utf-8")
    git(repo, "commit", "-q", "-am", "add A.10")
    work_branch(repo, ticked=True)
    r = phasekit("check", "A.1")
    assert r.code == 0, r.output
    assert ready_line(r), r.output


# `auto` arrives with the sequence (3.14).
@pytest.mark.area("sequence")
def test_auto_skips_a_target_ticked_on_main_with_no_branch(repo, phasekit, state):
    tick(repo)
    git(repo, "commit", "-q", "-am", "A.1 done")
    r = phasekit("auto")
    assert r.code == 0, r.output
    assert "    [done] A.1    sonnet/medium" in r.lines
    assert phasekit.fake_file("calls.txt") == ""


# `auto` arrives with the sequence (3.14).
@pytest.mark.area("sequence")
def test_auto_runs_a_target_ticked_over_an_empty_branch(repo, phasekit, state):
    # A ticked box over a branch that never got a commit is the ledger disagreeing with the
    # repository: not done (resilience.tests.ps1, "a ticked ledger over a branch that never
    # got a commit").
    tick(repo)
    git(repo, "commit", "-q", "-am", "A.1 ticked")
    git(repo, "branch", BRANCH)
    r = phasekit("auto", env={"PK_FAKE_DIR": str(phasekit.fake_dir)})
    assert "    [    ] A.1    sonnet/medium" in r.lines, r.output
    assert phasekit.fake_file("calls.txt").splitlines()[0] == "run sonnet medium"


# --- merge -----------------------------------------------------------------------------


def test_merge_a_finished_branch_on_green_gates(empty_repo, phasekit, state):
    add_plan(empty_repo, good=True)
    work_branch(empty_repo)
    r = phasekit("merge", "A.1", "-Force")
    assert r.code == 0, r.output
    assert f"  Merging {BRANCH} into main" in r.lines
    assert "  1 commit(s) on the branch:" in r.lines
    assert "Merged into main." in r.lines
    assert merged(empty_repo)
    assert current(empty_repo) == "main"
    assert state.ledger()["A.1"] is True


def test_merge_records_the_gates_green_on_the_branch_tree(empty_repo, phasekit, state):
    add_plan(empty_repo, good=True)
    work_branch(empty_repo)
    tree = git(empty_repo, "rev-parse", "HEAD^{tree}").strip()
    phasekit("merge", "A.1", "-Force")
    green = state.gates_green()
    assert green is not None
    assert green["tree"] == tree
    assert len(green["each"]) == 1


def test_merge_refuses_on_a_failing_gate(repo, phasekit, state):
    work_branch(repo)
    r = phasekit("merge", "A.1", "-Force")
    assert r.code == 1, r.output
    assert "Not merging." in r.lines
    assert "  1 gate(s) failing on this branch." in r.lines
    assert "Finish the phase first:  phasekit continue A.1" in r.lines
    assert not merged(repo)
    assert current(repo) == BRANCH
    assert state.gates_green() is None


def test_merge_refuses_on_a_blocked_branch_and_says_why(empty_repo, phasekit, state):
    add_plan(empty_repo, good=True)
    work_branch(empty_repo)
    git(empty_repo, "checkout", "-q", "main")
    r = phasekit("merge", "A.1", "-Force")
    assert r.code == 1, r.output
    assert blocked(f"not on {BRANCH} (currently on main)") in r.lines
    assert "Not merging." in r.lines
    assert not any("gate(s) failing" in line for line in r.lines)
    assert not merged(empty_repo)
    assert state.gates_green() is None


def test_merge_without_force_on_a_closed_stdin_refuses(empty_repo, phasekit):
    add_plan(empty_repo, good=True)
    work_branch(empty_repo)
    main_before = git(empty_repo, "rev-parse", "main").strip()
    r = phasekit("merge", "A.1")
    assert "Everything checks out. Review the diff before you say yes:" in r.lines, r.output
    assert r.code == 1, r.output
    assert "Left alone." in r.lines, r.output
    assert "Merged into main." not in r.lines, r.output
    assert git(empty_repo, "rev-parse", "main").strip() == main_before
    assert not merged(empty_repo)


def test_merge_without_force_refuses_empty_answer_and_accepts_yes(empty_repo, phasekit):
    add_plan(empty_repo, good=True)
    work_branch(empty_repo)
    full_env = phasekit.environment()
    guard_fakes(full_env)

    empty = subprocess.run(phasekit.command + ["merge", "A.1"], cwd=phasekit.cwd, env=full_env,
                           input=b"\n", capture_output=True, timeout=60, check=False)
    empty_out = empty.stdout.decode("utf-8", errors="replace")
    assert empty.returncode == 1, empty_out
    assert "Left alone." in empty_out, empty_out
    assert not merged(empty_repo)

    yes = subprocess.run(phasekit.command + ["merge", "A.1"], cwd=phasekit.cwd, env=full_env,
                         input=b"y\n", capture_output=True, timeout=60, check=False)
    yes_out = yes.stdout.decode("utf-8", errors="replace")
    assert yes.returncode == 0, yes_out
    assert "Merged into main." in yes_out, yes_out
    assert merged(empty_repo)


# --- run -------------------------------------------------------------------------------


def test_run_starts_the_branch_and_the_agent_commits_on_it(repo, phasekit, state):
    r = phasekit("run", "A.1")
    assert r.code == 0, r.output
    assert phasekit.fake_file("calls.txt").splitlines() == ["run sonnet medium"]
    assert current(repo) == BRANCH
    assert git(repo, "log", "--format=%s", f"main..{BRANCH}").splitlines() == ["feat: A.1"]
    assert state.ledger()["A.1"] is True
    assert state.session("A.1")
    assert len(state.logs("phase", "A.1")) == 1


def test_run_then_check_then_merge(empty_repo, phasekit):
    add_plan(empty_repo, good=True)
    assert phasekit("run", "A.1").code == 0
    assert phasekit("check", "A.1").code == 0
    r = phasekit("merge", "A.1", "-Force")
    assert r.code == 0, r.output
    assert merged(empty_repo)


def test_run_restarts_a_stale_empty_branch_from_main(repo, phasekit):
    git(repo, "branch", BRANCH)
    write(repo / "later.txt", "merged since\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "later on main")
    r = phasekit("run", "A.1")
    assert r.code == 0, r.output
    assert current(repo) == BRANCH
    assert (repo / "later.txt").exists()


# --- requireCleanTree ------------------------------------------------------------------


def test_run_refuses_a_dirty_tree_by_default(repo, phasekit):
    write(repo / "stray.txt", "left over\n")
    r = phasekit("run", "A.1")
    assert r.code != 0, r.output
    assert "The working tree is not clean. Commit or stash before starting a phase:" in r.lines
    assert "If this is leftover work from an interrupted run, use:  phasekit continue A.1" in r.lines
    assert "If it is A.1's own work, left by a conversation that is gone:  phasekit finish A.1" in r.lines
    assert "the working tree is not clean, so A.1 cannot be started fresh" in r.output
    assert phasekit.fake_file("calls.txt") == ""
    assert current(repo) == "main"


def test_require_clean_tree_false_runs_on_a_dirty_tree(repo, phasekit):
    set_config(repo, requireCleanTree=False)
    write(repo / "stray.txt", "left over\n")
    r = phasekit("run", "A.1")
    assert r.code == 0, r.output
    assert phasekit.fake_file("calls.txt").splitlines() == ["run sonnet medium"]
    assert current(repo) == BRANCH


# `auto` arrives with the sequence (3.14).
@pytest.mark.area("sequence")
def test_auto_stops_on_a_dirty_tree_with_a_note(repo, phasekit, state):
    write(repo / "stray.txt", "left over\n")
    r = phasekit("auto")
    assert r.code == 1, r.output
    assert phasekit.fake_file("calls.txt") == ""
    note = state.stopped()
    assert note is not None, r.output
    assert note.startswith("Unattended sequence stopped at A.1\n")
    assert "the working tree is not clean" in note


# --- finish ----------------------------------------------------------------------------


def lost_conversation(repo: Path) -> None:
    """A.1's branch with its work uncommitted, the shell back on main, no session left."""
    work_branch(repo, commit=False)
    git(repo, "checkout", "-q", "main")


def test_finish_picks_up_work_left_by_a_lost_conversation(repo, phasekit, state):
    lost_conversation(repo)
    assert state.session("A.1") is None
    r = phasekit("finish", "A.1")
    assert r.code == 0, r.output
    assert f"  Back onto {BRANCH} (was on main)" in r.lines
    # A fresh conversation, not a resume: there is nothing to resume.
    assert phasekit.fake_file("calls.txt").splitlines() == ["run sonnet medium"]
    prompt = phasekit.fake_file("prompts.txt")
    assert "An earlier attempt at A.1 ended without committing, and its conversation is gone" in prompt
    assert "tick the A.1 row in the" in prompt
    assert current(repo) == BRANCH
    assert git(repo, "status", "--porcelain").strip() == ""
    assert git(repo, "log", "--format=%s", f"main..{BRANCH}").splitlines() == ["feat: A.1"]


def test_finish_works_on_the_branch_already_checked_out(repo, phasekit):
    work_branch(repo, commit=False)
    r = phasekit("finish", "A.1")
    assert r.code == 0, r.output
    assert not any(line.startswith("  Back onto") for line in r.lines)
    assert phasekit.fake_file("calls.txt").splitlines() == ["run sonnet medium"]


def test_finished_work_then_merges(empty_repo, phasekit):
    add_plan(empty_repo, good=True)
    lost_conversation(empty_repo)
    assert phasekit("finish", "A.1").code == 0
    assert phasekit("check", "A.1").code == 0
    assert phasekit("merge", "A.1", "-Force").code == 0
    assert merged(empty_repo)


def test_reply_needs_something_to_say(repo, phasekit):
    r = phasekit("reply", "A.1")
    assert r.code != 0
    assert 'Nothing to say. Pass -Text "..." or -File path.' in r.output
    assert phasekit.fake_file("calls.txt") == ""


def test_merge_exits_nonzero_when_git_checkout_main_fails(empty_repo, phasekit):
    # A gate leaves an untracked file that collides with a file tracked on main: checkout
    # main exits non-zero, merge must refuse and leave main untouched.
    add_plan(
        empty_repo,
        {
            "gates": [
                {
                    "name": "make_conflict",
                    "cwd": ".",
                    "run": "Set-Content -LiteralPath 'conflict.txt' -Value 'from-gate'; $global:LASTEXITCODE = 0",
                }
            ]
        },
    )
    work_branch(empty_repo)
    git(empty_repo, "checkout", "-q", "main")
    write(empty_repo / "conflict.txt", "tracked-on-main\n")
    git(empty_repo, "add", "-A")
    git(empty_repo, "commit", "-q", "-m", "main adds conflict.txt")
    main_tip = git(empty_repo, "rev-parse", "main").strip()
    git(empty_repo, "checkout", "-q", BRANCH)

    r = phasekit("merge", "A.1", "-Force")
    assert r.code != 0, r.output
    assert "Merged into main." not in r.output, r.output
    assert f"Failed to check out main (exit {r.code})" in r.output, r.output
    assert git(empty_repo, "rev-parse", "main").strip() == main_tip
    assert not merged(empty_repo)


def test_run_fails_when_branch_checkout_fails_during_stale_repoint(empty_repo, phasekit):
    add_plan(empty_repo, {"requireCleanTree": False})
    git(empty_repo, "branch", BRANCH)
    write(empty_repo / "conflict.txt", "tracked-on-main\n")
    git(empty_repo, "add", "-A")
    git(empty_repo, "commit", "-q", "-m", "main adds conflict.txt")
    git(empty_repo, "checkout", "-q", BRANCH)
    write(empty_repo / "conflict.txt", "untracked-on-branch\n")

    r = phasekit("run", "A.1")
    assert r.code != 0, r.output
    assert "git checkout main failed" in r.output, r.output
    assert phasekit.fake_file("calls.txt") == ""
