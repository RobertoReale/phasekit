"""
The contract of `phasekit gates` (PLAN.md 2.4): the project's gates run without an agent, one
line per gate, then the verdict; exit 0 when every gate passed, 1 otherwise.

Mirrors the gate paths of legacy/pwsh/tests/verify.tests.ps1 and legacy/pwsh/tests/resilience.tests.ps1: a gate passes
on exit 0 and fails on anything else, a gate whose directory is missing fails without running,
`retries` runs a failing gate again and says so, and a gate run by hand writes no journal. The
`slow` flag is pinned through `merge` in test_verify.py, the only place it changes what runs.

Gates by path (PLAN.md 1.17, legacy/pwsh/tests/gate-paths.tests.ps1): on a task branch a gate with `paths`
is skipped, and says so, when no file the branch changed (committed, staged, unstaged or
untracked) falls under them; every gate runs on main, with -All, with PHASEKIT_FULL_GATES=1 and
when git cannot name the changes; a merge skips the same way, records a skipped gate as passed,
and runs everything at a checkpoint of fast verify mode.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import GOOD_GATE, add_plan, git, write

pytestmark = pytest.mark.area("gates")


def set_config(repo: Path, **settings) -> None:
    cfg = json.loads((repo / "phasekit.json").read_text(encoding="utf-8"))
    cfg.update(settings)
    write(repo / "phasekit.json", json.dumps(cfg, indent=2) + "\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "settings")


def gate_line(word: str, name: str, rest: str) -> str:
    return "  {0:<5} {1:<22} {2}".format(word, name, rest)


# Appends a line to runs.txt on every attempt, so a test can count the attempts, and fails.
COUNTING = "Add-Content -LiteralPath runs.txt -Value x; $global:LASTEXITCODE = 3"
# Fails the first time it runs, passes from then on.
FLAKY = ("if (Test-Path flaky.txt) { $global:LASTEXITCODE = 0 } "
         "else { Set-Content -LiteralPath flaky.txt -Value x; $global:LASTEXITCODE = 4 }")


def test_a_gate_that_exits_zero_passes(empty_repo, phasekit):
    add_plan(empty_repo, good=True)
    r = phasekit("gates")
    assert r.code == 0, r.output
    assert gate_line("PASS", "good", GOOD_GATE["run"]) in r.lines
    assert "All gates green." in r.lines


def test_a_gate_that_exits_non_zero_fails(repo, phasekit):
    r = phasekit("gates")
    assert r.code == 1, r.output
    assert gate_line("FAIL", "good", GOOD_GATE["run"] + "  (exit 1)") in r.lines
    assert "1 gate(s) failing." in r.lines


def test_every_gate_runs_and_each_failure_counts(repo, phasekit):
    set_config(repo, gates=[GOOD_GATE, {"name": "other", "cwd": ".", "run": "$global:LASTEXITCODE = 7"},
                            {"name": "fine", "cwd": ".", "run": "$global:LASTEXITCODE = 0"}])
    r = phasekit("gates")
    assert r.code == 1, r.output
    assert gate_line("FAIL", "good", GOOD_GATE["run"] + "  (exit 1)") in r.lines
    assert gate_line("FAIL", "other", "$global:LASTEXITCODE = 7  (exit 7)") in r.lines
    assert gate_line("PASS", "fine", "$global:LASTEXITCODE = 0") in r.lines
    assert "2 gate(s) failing." in r.lines


def test_a_gate_with_no_command_fails(repo, phasekit):
    # Invoke-Expression cannot bind a missing or empty command and throws; the catch makes it
    # exit 1. A shell would run an empty command and exit 0.
    set_config(repo, gates=[{"name": "norun", "cwd": "."}, {"name": "emptyrun", "cwd": ".", "run": ""}])
    r = phasekit("gates")
    assert r.code == 1, r.output
    assert gate_line("FAIL", "norun", "  (exit 1)") in r.lines, r.output
    assert gate_line("FAIL", "emptyrun", "  (exit 1)") in r.lines, r.output
    assert "2 gate(s) failing." in r.lines


def test_a_gate_runs_in_its_cwd(repo, phasekit):
    write(repo / "sub" / "marker.txt", "x\n")
    set_config(repo, gates=[{"name": "here", "cwd": "sub",
                             "run": "if (Test-Path marker.txt) { $global:LASTEXITCODE = 0 } else { $global:LASTEXITCODE = 1 }"}])
    r = phasekit("gates")
    assert r.code == 0, r.output


def test_a_gate_whose_directory_is_missing_fails_without_running(repo, phasekit):
    set_config(repo, gates=[{"name": "nowhere", "cwd": "missing", "run": COUNTING}])
    r = phasekit("gates")
    assert r.code == 1, r.output
    assert any(line.startswith(gate_line("FAIL", "nowhere", "directory not found: ")) for line in r.lines), r.output
    assert "1 gate(s) failing." in r.lines
    assert not (repo / "runs.txt").exists()


def test_without_retries_a_failing_gate_runs_once(repo, phasekit):
    set_config(repo, gates=[{"name": "count", "cwd": ".", "run": COUNTING}])
    r = phasekit("gates")
    assert r.code == 1, r.output
    assert (repo / "runs.txt").read_text(encoding="utf-8").split() == ["x"]
    assert not any("FLAKY" in line for line in r.lines)


def test_retries_runs_a_failing_gate_again_and_says_so(repo, phasekit):
    set_config(repo, gates=[{"name": "count", "cwd": ".", "run": COUNTING, "retries": 2}])
    r = phasekit("gates")
    assert r.code == 1, r.output
    assert (repo / "runs.txt").read_text(encoding="utf-8").split() == ["x", "x", "x"]
    assert gate_line("FLAKY", "count", "exit 3 on attempt 1 of 3 - running it again") in r.lines
    assert gate_line("FLAKY", "count", "exit 3 on attempt 2 of 3 - running it again") in r.lines
    assert gate_line("FAIL", "count", COUNTING + "  (exit 3)") in r.lines


def test_a_gate_past_its_time_limit_is_stopped_with_what_it_started_and_fails_once(repo, phasekit):
    import os
    import sys
    import threading
    import time

    from conftest import seen

    # The sleeper is a grandchild (the shell starts it): stopping only the shell would leave it.
    sleeper = (f'"{sys.executable}" -c "import os, time; open(\'runs.txt\', \'a\').write(\'x\'); '
               f'open(\'sleeper.pid\', \'w\').write(str(os.getpid())); time.sleep(600)"')
    shell = "cmd" if os.name == "nt" else "sh"
    set_config(repo, gates=[{"name": "hang", "cwd": ".", "shell": shell, "run": sleeper,
                             "timeoutMinutes": 0.05, "retries": 2}])
    result = {}
    started = time.monotonic()
    runner = threading.Thread(target=lambda: result.update(r=phasekit("gates")))
    runner.start()
    pid_file = repo / "sleeper.pid"
    while not (pid_file.exists() and pid_file.read_text(encoding="utf-8").strip()) and runner.is_alive():
        time.sleep(0.1)
    proc = seen(int(pid_file.read_text(encoding="utf-8")))
    runner.join(240)
    assert not runner.is_alive(), "phasekit gates did not return"
    r = result["r"]
    assert time.monotonic() - started < 120, r.output
    assert r.code == 1, r.output
    assert gate_line("FAIL", "hang", sleeper + "  (exit 124)") in r.lines, r.output
    assert any("phasekit stopped this gate after 0.05 min, its time limit" in l for l in r.lines), r.output
    # Not retried: another attempt would only hang as long again.
    assert (repo / "runs.txt").read_text(encoding="utf-8") == "x"
    assert not any("FLAKY" in l for l in r.lines), r.output
    deadline = time.monotonic() + 30
    while proc.alive and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not proc.alive, "the gate's own child outlived it"


def test_a_gate_that_passes_on_a_retry_passes_and_says_on_which_attempt(repo, phasekit):
    set_config(repo, gates=[{"name": "flaky", "cwd": ".", "run": FLAKY, "retries": 1}])
    r = phasekit("gates")
    assert r.code == 0, r.output
    assert gate_line("FLAKY", "flaky", "exit 4 on attempt 1 of 2 - running it again") in r.lines
    assert gate_line("PASS", "flaky", FLAKY + "  (passed on attempt 2 of 2)") in r.lines
    assert "All gates green." in r.lines


def test_the_same_flaky_gate_without_retries_fails(repo, phasekit):
    set_config(repo, gates=[{"name": "flaky", "cwd": ".", "run": FLAKY}])
    r = phasekit("gates")
    assert r.code == 1, r.output
    assert gate_line("FAIL", "flaky", FLAKY + "  (exit 4)") in r.lines


def test_a_failure_the_machine_slept_through_runs_again_and_is_not_counted(repo, phasekit):
    # No retries: the suspension alone earns the second run, and the gate passes on it.
    set_config(repo, gates=[{"name": "flaky", "cwd": ".", "run": FLAKY}])
    r = phasekit("gates", env={"PHASEKIT_TEST_SUSPEND": "600"})
    assert r.code == 0, r.output
    assert gate_line("SLEPT", "flaky", "exit 4, and the machine was asleep for 10 min while it ran "
                                       "- running it again (not counted)") in r.lines, r.output
    assert gate_line("PASS", "flaky", FLAKY) in r.lines, r.output
    assert not any("FLAKY" in line for line in r.lines), r.output


def test_a_gate_that_fails_after_every_suspension_fails_in_the_end(repo, phasekit):
    set_config(repo, gates=[{"name": "count", "cwd": ".", "run": COUNTING}])
    r = phasekit("gates", env={"PHASEKIT_TEST_SUSPEND": "600"})
    assert r.code == 1, r.output
    # The first run and three more, then its failure stands.
    assert (repo / "runs.txt").read_text(encoding="utf-8").split() == ["x", "x", "x", "x"]
    assert sum("SLEPT" in line for line in r.lines) == 3, r.output
    assert gate_line("FAIL", "count", COUNTING + "  (exit 3)") in r.lines


def test_a_short_pause_of_the_clock_is_not_a_suspension(repo, phasekit):
    set_config(repo, gates=[{"name": "flaky", "cwd": ".", "run": FLAKY}])
    r = phasekit("gates", env={"PHASEKIT_TEST_SUSPEND": "5"})
    assert r.code == 1, r.output
    assert not any("SLEPT" in line for line in r.lines), r.output


def test_gates_run_by_hand_write_no_journal(repo, phasekit, state):
    phasekit("gates")
    assert state.journal() is None


def test_a_slow_gate_runs_when_the_gates_are_run_by_hand(repo, phasekit):
    # `slow` defers a gate only on a merge in fast verify mode; `phasekit gates` runs them all.
    set_config(repo, verify="fast", autoSequence=["A.1", "A.2"],
               gates=[{"name": "slow", "cwd": ".", "run": COUNTING, "slow": True}])
    r = phasekit("gates")
    assert r.code == 1, r.output
    assert (repo / "runs.txt").exists()


# --- gates by path (PLAN.md 1.17) ------------------------------------------------------

SKIPPED = "(nothing changed under its paths)"
TASK_BRANCH = "plan/phase-A.1"


def marker_gate(sandbox: Path, name: str, paths: list[str] | None = None) -> dict:
    """A gate that passes and leaves its name in sandbox/ran.txt, outside the repository."""
    gate: dict = {"name": name, "cwd": ".", "run": f"Add-Content -LiteralPath '{sandbox / 'ran.txt'}' -Value {name}"}
    if paths is not None:
        gate["paths"] = paths
    return gate


def ran(sandbox: Path) -> list[str]:
    """The gates that ran since the last call, in order."""
    p = sandbox / "ran.txt"
    if not p.exists():
        return []
    names = p.read_text(encoding="utf-8-sig").split()
    p.unlink()
    return names


def docs_project(repo: Path, sandbox: Path, branch: bool = True, **settings) -> None:
    """A "docs" gate with paths docs/ and an "always" gate with none; docs/guide.md on main."""
    write(repo / "docs" / "guide.md", "guide\n")
    set_config(repo, gates=[marker_gate(sandbox, "docs", ["docs/"]), marker_gate(sandbox, "always")], **settings)
    if branch:
        git(repo, "checkout", "-q", "-b", TASK_BRANCH)


def test_a_gate_with_paths_the_branch_did_not_touch_is_skipped_and_one_without_runs(repo, sandbox, phasekit):
    docs_project(repo, sandbox)
    write(repo / "src" / "app.txt", "app\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "outside")
    r = phasekit("gates")
    assert r.code == 0, r.output
    assert gate_line("SKIP", "docs", SKIPPED) in r.lines, r.output
    assert "All gates green." in r.lines
    assert ran(sandbox) == ["always"]


@pytest.mark.parametrize("how", ["committed", "staged", "unstaged", "untracked", "deleted", "moved out"])
def test_a_change_under_its_paths_runs_it(repo, sandbox, phasekit, how):
    docs_project(repo, sandbox)
    if how == "deleted":
        git(repo, "rm", "-q", "docs/guide.md")
    elif how == "moved out":
        git(repo, "mv", "docs/guide.md", "guide.md")
    elif how == "unstaged":
        write(repo / "docs" / "guide.md", "edited\n")
    else:
        write(repo / "docs" / "new.md", "new\n")
    if how in ("committed", "staged"):
        git(repo, "add", "-A")
    if how in ("committed", "deleted", "moved out"):
        git(repo, "commit", "-q", "-m", "inside")
    r = phasekit("gates")
    assert r.code == 0, r.output
    assert not any(line.startswith("  SKIP") for line in r.lines), r.output
    assert ran(sandbox) == ["docs", "always"]


def test_every_gate_runs_on_the_main_branch(repo, sandbox, phasekit):
    docs_project(repo, sandbox, branch=False)
    r = phasekit("gates")
    assert r.code == 0, r.output
    assert ran(sandbox) == ["docs", "always"]


def test_every_gate_runs_on_a_detached_head(repo, sandbox, phasekit):
    docs_project(repo, sandbox)
    git(repo, "checkout", "-q", "--detach")
    assert phasekit("gates").code == 0
    assert ran(sandbox) == ["docs", "always"]


def test_all_runs_every_gate(repo, sandbox, phasekit):
    docs_project(repo, sandbox)
    r = phasekit("gates", "-All")
    assert r.code == 0, r.output
    assert not any(line.startswith("  SKIP") for line in r.lines), r.output
    assert ran(sandbox) == ["docs", "always"]


def test_phasekit_full_gates_runs_every_gate(repo, sandbox, phasekit):
    docs_project(repo, sandbox)
    assert phasekit("gates", env={"PHASEKIT_FULL_GATES": "1"}).code == 0
    assert ran(sandbox) == ["docs", "always"]


def test_when_git_cannot_name_the_changes_every_gate_runs(repo, sandbox, phasekit):
    docs_project(repo, sandbox, mainBranch="no-such-branch")
    assert phasekit("gates").code == 0
    assert ran(sandbox) == ["docs", "always"]


@pytest.mark.parametrize(("paths", "changed", "runs"), [
    (["tests/", "!tests/contract/"], "tests/contract/test_x.py", False),
    (["tests/", "!tests/contract/"], "tests/fakes/claude.py", True),
    (["*.md"], "docs/a.md", False),
    (["**/*.md"], "docs/a/b.md", True),
    (["src/**/x.py"], "src/x.py", True),
    (["a?.txt"], "ab.txt", True),
    (["Docs\\"], "docs/A.md", True),
    (["!docs/"], "src/a.py", True),
    (["!docs/"], "docs/a.md", False),
])
def test_the_globs(repo, sandbox, phasekit, paths, changed, runs):
    set_config(repo, gates=[marker_gate(sandbox, "g", paths)])
    git(repo, "checkout", "-q", "-b", TASK_BRANCH)
    write(repo / changed, "x\n")
    r = phasekit("gates")
    assert r.code == 0, r.output
    assert ran(sandbox) == (["g"] if runs else []), r.output
    assert (gate_line("SKIP", "g", SKIPPED) in r.lines) is not runs, r.output


def test_a_merge_skips_a_gate_the_agent_did_not_reach_and_runs_one_it_did(repo, sandbox, phasekit, state):
    # The fake agent writes work.txt and commits: the "work" gate's paths, not the "docs" one's.
    set_config(repo, gates=[marker_gate(sandbox, "docs", ["docs/"]), marker_gate(sandbox, "work", ["work.txt"])])
    assert phasekit("run", "A.1").code == 0
    r = phasekit("merge", "A.1", "-Force")
    assert r.code == 0, r.output
    assert gate_line("SKIP", "docs", SKIPPED) in r.lines, r.output
    assert ran(sandbox) == ["work"]
    assert "Merged into main." in r.lines
    # Skipped because the change could not reach it: it counts as passed on this tree.
    assert len(state.gates_green()["each"]) == 2


def test_a_checkpoint_of_fast_verify_mode_runs_every_gate(repo, sandbox, phasekit):
    # A.1 is the last target of the sequence, so a checkpoint.
    set_config(repo, verify="fast", autoSequence=["A.1"],
               gates=[marker_gate(sandbox, "docs", ["docs/"]), marker_gate(sandbox, "work", ["work.txt"])])
    assert phasekit("run", "A.1").code == 0
    r = phasekit("merge", "A.1", "-Force")
    assert r.code == 0, r.output
    assert not any(line.startswith("  SKIP") for line in r.lines), r.output
    assert ran(sandbox) == ["docs", "work"]


def test_absolute_cwd_and_bracket_directory_gates_run(repo, sandbox, phasekit):
    abs_dir = sandbox / "external-gate-dir"
    write(abs_dir / "ext.txt", "ok\n")
    bracket_dir = repo / "app" / "[id]"
    write(bracket_dir / "item.txt", "ok\n")
    write(repo / "app" / "i" / "wrong.txt", "nope\n")
    set_config(
        repo,
        gates=[
            {
                "name": "abs",
                "cwd": str(abs_dir),
                "run": "if (Test-Path ext.txt) { $global:LASTEXITCODE = 0 } else { $global:LASTEXITCODE = 1 }",
            },
            {
                "name": "bracket",
                "cwd": "app/[id]",
                "run": "if (Test-Path item.txt) { $global:LASTEXITCODE = 0 } else { $global:LASTEXITCODE = 1 }",
            },
        ],
    )
    r = phasekit("gates")
    assert r.code == 0, r.output
    assert "All gates green." in r.lines, r.output


def test_configurable_gate_shell_runs_sh_and_native(repo, phasekit):
    import os
    import shutil

    gates_cfg: list[dict[str, str]] = [{"name": "nat", "cwd": ".", "run": "echo ok"}]
    if os.name != "nt" or shutil.which("sh"):
        gates_cfg.append({"name": "posixsh", "cwd": ".", "shell": "sh", "run": 'FOO=bar; test "$FOO" = bar'})
    if os.name == "nt":
        gates_cfg.append({"name": "wincmd", "cwd": ".", "shell": "cmd", "run": "if 1==1 exit 0"})
    set_config(repo, shell="native", gates=gates_cfg)
    r = phasekit("gates")
    assert r.code == 0, r.output
    assert "All gates green." in r.lines, r.output
