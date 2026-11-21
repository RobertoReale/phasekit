"""
The contract of `phasekit gates` (PLAN.md 2.4): the project's gates run without an agent, one
line per gate, then the verdict; exit 0 when every gate passed, 1 otherwise.

Mirrors the gate paths of tests/verify.tests.ps1 and tests/resilience.tests.ps1: a gate passes
on exit 0 and fails on anything else, a gate whose directory is missing fails without running,
`retries` runs a failing gate again and says so, and a gate run by hand writes no journal. The
`slow` flag is pinned through `merge` in test_verify.py, the only place it changes what runs.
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
