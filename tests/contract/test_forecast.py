"""
The contract of what the logs say about cost and time (PLAN.md 2.5): `phasekit spend`, the cost
of each target read back out of its logs, and `phasekit forecast`, when the sequence ends, with
`-Json` for another tool to read.

Mirrors tests/usage.tests.ps1 (the API-price figure counted once per process, every request
counted, the peak context), tests/pace.tests.ps1 (a target's attempts are its logs,
phase-<target>-<yyyyMMdd-HHmmss>.log) and tests/forecast.tests.ps1 (the summary's fields, and
an unavailable one when no finished target has a priced log).

The logs are written by hand in the stream-json shape Claude Code writes: the subject is what
these commands read, not what a run writes.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from conftest import git, write

pytestmark = pytest.mark.area("forecast")

ISO = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d"
SUMMARY_KEYS = ["available", "samples", "quick", "typical", "slow", "workMinutes", "fiveHour", "sevenDay",
                "remaining", "total"]
WINDOW_KEYS = ["used", "resetsAt", "sizeUsd", "readings"]


def req(rid: str, fresh: int, read: int, write_: int, out: int, at: str | None = None) -> str:
    line = {"type": "assistant", "request_id": rid, "message": {"usage": {
        "input_tokens": fresh, "cache_creation_input_tokens": write_, "cache_read_input_tokens": read,
        "output_tokens": out}}}
    if at:
        line["timestamp"] = at
    return json.dumps(line, separators=(",", ":"))


def res(usd: float, fresh: int, read: int, write_: int, out: int, at: str | None = None) -> str:
    line = {"type": "result", "subtype": "success", "num_turns": 1, "total_cost_usd": usd, "usage": {
        "input_tokens": fresh, "cache_creation_input_tokens": write_, "cache_read_input_tokens": read,
        "output_tokens": out}}
    if at:
        line["timestamp"] = at
    return json.dumps(line, separators=(",", ":"))


INIT = '{"type":"system","subtype":"init","session_id":"s"}'

# usage.tests.ps1's log: two processes, a third still running. $1.20 is the first process's
# running total, so the price is 1.20 + 0.50; four requests; the largest context is r4's.
ONE_LOG = [
    "[phasekit] account main",
    INIT, req("r1", 10, 1000, 100, 1), res(1.00, 10, 1000, 100, 700),
    INIT, req("r2", 5, 2000, 50, 1), res(1.20, 5, 2000, 50, 300),
    "[phasekit] account b",
    INIT, req("r3", 1, 500, 0, 1), res(0.50, 1, 500, 0, 100),
    "[phasekit] Resuming the same conversation after the stall (attempt 1 of 2).",
    req("r4", 7, 4000, 10, 9),
]


def two_targets(repo: Path, first_done: bool) -> Path:
    """A plan of A.1 and A.2, both in the sequence; A.1 ticked (and so landed) when first_done."""
    box = "x" if first_done else " "
    write(repo / "PLAN.md", "# Plan\n\n## 1. PHASE A - Only\n\n"
          "### A.1 - Add a setting\n\n**Problem.** Users want to choose the interval.\n\n**Done when.** stored.\n\n"
          "### A.2 - Read the setting\n\n**Problem.** Nothing reads it.\n\n**Done when.** read.\n\n"
          f"## 2. Ledger\n\n- [{box}] A.1 add the setting\n- [ ] A.2 read it\n")
    write(repo / "PROMPTS.md", "# Prompts\n\n## task\n\nDo {{TASK}}.\n")
    write(repo / ".gitignore", ".phasekit/\n")
    cfg = {"plan": "PLAN.md", "prompts": "PROMPTS.md", "model": "sonnet", "effort": "medium",
           "notify": False, "lessons": False, "handoff": False, "gates": [], "autoSequence": ["A.1", "A.2"]}
    write(repo / "phasekit.json", json.dumps(cfg, indent=2) + "\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "plan")
    return repo


def log(state, target: str, stamp: str, lines: list[str]) -> None:
    write(state.log_dir / f"phase-{target}-{stamp}.log", "\n".join(lines) + "\n")


def spend_row(output: str, target: str) -> list[str] | None:
    """A target's row of `phasekit spend`: attempts, requests, peak, weighted, API price."""
    for line in output.splitlines():
        cells = line.split()
        if cells[:1] == [target] and len(cells) == 6:
            return cells[1:]
    return None


# --- phasekit spend -----------------------------------------------------------------------


def test_spend_reads_a_targets_cost_back_out_of_its_log(repo, phasekit, state):
    log(state, "A.1", "20261117-100000", ONE_LOG)
    r = phasekit("spend")
    assert r.code == 0, r.output
    row = spend_row(r.output, "A.1")
    assert row is not None, r.output
    attempts, requests, peak, weighted, price = row
    assert (attempts, requests, peak, price) == ("1", "4", "4k", "$1.70"), row
    assert re.fullmatch(r"\d+[.,]\dM", weighted), weighted
    assert re.search(r"1 targets measured", r.output), r.output
    assert "at API prices in total" in r.output


def test_spend_counts_every_attempt_of_a_target(repo, phasekit, state):
    log(state, "A.1", "20261117-100000", ONE_LOG)
    log(state, "A.1", "20261117-120000", [INIT, req("r9", 3, 9000, 0, 2), res(0.30, 3, 9000, 0, 40)])
    row = spend_row(phasekit("spend").output, "A.1")
    assert row is not None
    attempts, requests, peak, _, price = row
    # Two logs are two attempts, and both were paid for; the peak is the larger context.
    assert (attempts, requests, peak, price) == ("2", "5", "9k", "$2.00"), row


def test_spend_with_no_log_measures_nothing(repo, phasekit):
    r = phasekit("spend")
    assert r.code == 0, r.output
    assert spend_row(r.output, "A.1") is None
    assert re.search(r"0 targets measured", r.output), r.output


# --- phasekit forecast --------------------------------------------------------------------


def forecast_json(phasekit) -> dict:
    r = phasekit("forecast", "-Json")
    assert r.code == 0, r.output
    return json.loads(r.stdout)


def test_forecast_json_without_a_finished_target_is_unavailable(repo, phasekit):
    s = forecast_json(phasekit)
    assert list(s) == SUMMARY_KEYS, s
    assert s["available"] is False
    assert (s["samples"], s["quick"], s["typical"], s["slow"], s["workMinutes"]) == (0, None, None, None, None)
    for window in ("fiveHour", "sevenDay"):
        assert s[window] == {"used": None, "resetsAt": None, "sizeUsd": None, "readings": 0}, s[window]
    assert (s["remaining"], s["total"]) == (1, 1)


def one_finished_target(empty_repo, state) -> None:
    """A.1 landed two hours ago after twenty minutes of agent work; A.2 is left."""
    two_targets(empty_repo, first_done=True)
    start = datetime.now(timezone.utc) - timedelta(hours=2)
    at = [(start + timedelta(minutes=5 * i)).strftime("%Y-%m-%dT%H:%M:%S.000Z") for i in range(5)]
    log(state, "A.1", (start.astimezone()).strftime("%Y%m%d-%H%M%S"), [
        INIT,
        req("r1", 10, 1000, 100, 1, at[0]), req("r2", 10, 2000, 100, 1, at[1]),
        req("r3", 10, 3000, 100, 1, at[2]), req("r4", 10, 4000, 100, 1, at[3]),
        res(2.40, 40, 10000, 400, 900, at[4]),
    ])


def python_only(phasekit) -> None:
    if phasekit.impl != "python":
        pytest.skip("the legacy pwsh dashboard keeps its wording")


def test_with_nothing_running_the_forecast_is_for_a_start_now(empty_repo, phasekit, state):
    python_only(phasekit)
    one_finished_target(empty_repo, state)
    r = phasekit("forecast")
    assert r.code == 0, r.output
    assert re.search(r"^  forecast  would end ~\w{3} \d\d/\d\d/\d{4} \d\d:\d\d if started now - nothing is running",
                     r.output, re.MULTILINE), r.output
    r = phasekit("dashboard")
    assert "if started now - nothing is running" in r.output, r.output


def test_with_a_runner_the_forecast_is_at_the_typical_pace(empty_repo, phasekit, state):
    python_only(phasekit)
    one_finished_target(empty_repo, state)
    # A runner marked on another machine: this one cannot tell it is gone, so it counts.
    write(state.log_dir / "auto-running.json", (
        '{"pid":4242,"machine":"build-box","pidStart":"2026-06-10T09:14:58","target":"A.2",'
        '"started":"2026-06-10T09:14:58"}\n'))
    r = phasekit("dashboard")
    assert re.search(r"^  forecast  ends ~\w{3} \d\d/\d\d/\d{4} \d\d:\d\d at the typical pace", r.output, re.MULTILINE), r.output
    assert "nothing is running" not in r.output, r.output


def test_the_dashboard_counts_the_gates_review_and_merge_into_what_is_left(empty_repo, phasekit, state):
    python_only(phasekit)
    one_finished_target(empty_repo, state)
    r = phasekit("dashboard")
    # Twenty minutes of agent work; with fewer than three gaps to measure, eight minutes between
    # targets. One target left: the typical target and what is left are the same 28 minutes.
    assert "  pace      typical target 28m: 20m agent, 8m gates, review and merge   (from 1 target)" in r.lines, r.output
    assert "            ~28m at the typical pace" in r.lines, r.output
    assert any(line.startswith("            ~") and "at the pace so far:" in line
               and line.endswith("per target, sleep, stops and waits included") for line in r.lines), r.output


def test_a_branch_left_committed_by_a_stop_is_not_merging(empty_repo, phasekit, state):
    python_only(phasekit)
    one_finished_target(empty_repo, state)
    # A.2 committed on its branch, the gates failed, the sequence stopped and no runner is left.
    git(empty_repo, "checkout", "-q", "-b", "plan/phase-A.2")
    write(empty_repo / "setting.txt", "read\n")
    git(empty_repo, "add", "-A")
    git(empty_repo, "commit", "-q", "-m", "read the setting")
    git(empty_repo, "checkout", "-q", "main")
    write(state.log_dir / "auto-stopped.txt", "Stopped at A.2.\nWhy: 1 gate(s) failing on the branch.\n")
    r = phasekit("dashboard")
    assert r.code == 0, r.output
    now = [line for line in r.lines if line.startswith("  now ")]
    assert len(now) == 1 and now[0].startswith("  now       A.2") and now[0].endswith("committed, not merged"), r.output
    assert "merging" not in r.output, r.output
    assert "something is running" not in r.output, r.output
    assert "if started now - nothing is running" in r.output, r.output
    assert any(line.startswith("  STOPPED") for line in r.lines), r.output


def test_a_run_that_finished_its_targets_says_what_it_left_out(empty_repo, phasekit, state):
    python_only(phasekit)
    one_finished_target(empty_repo, state)
    write(state.log_dir / "auto-finished.txt", "Finished: A.1.\n")
    r = phasekit("dashboard")
    assert ("  FINISHED  the last run walked every target it was given; the target left was not in it."
            in r.lines), r.output


def test_a_tier_named_without_an_effort_is_no_exception_to_the_defaults(empty_repo, phasekit):
    python_only(phasekit)
    two_targets(empty_repo, first_done=False)
    cfg = json.loads((empty_repo / "phasekit.json").read_text(encoding="utf-8"))
    # "standard": "sonnet" runs on the configured effort, medium: the default, not an exception.
    cfg.update(tiers={"standard": "sonnet", "hard": "sonnet/high"},
               autoSequence=[{"target": "A.1", "tier": "standard"}, {"target": "A.2", "tier": "hard"}])
    write(empty_repo / "phasekit.json", json.dumps(cfg, indent=2) + "\n")
    git(empty_repo, "commit", "-q", "-am", "tiers")
    r = phasekit("dashboard")
    assert r.code == 0, r.output
    assert "  model     sonnet / effort medium   except A.2 sonnet/high" in r.lines, r.output


def test_forecast_json_from_a_finished_target(empty_repo, phasekit, state):
    one_finished_target(empty_repo, state)
    s = forecast_json(phasekit)
    assert list(s) == SUMMARY_KEYS, s
    assert s["available"] is True, s
    assert s["samples"] == 1
    for when in ("quick", "typical", "slow"):
        assert re.fullmatch(ISO, s[when]), s
    assert s["quick"] <= s["typical"] <= s["slow"], s
    # Four gaps of five minutes between the log's timestamps: twenty active minutes.
    assert isinstance(s["workMinutes"], (int, float)) and s["workMinutes"] > 0, s
    for window in ("fiveHour", "sevenDay"):
        assert list(s[window]) == WINDOW_KEYS, s[window]
    assert (s["remaining"], s["total"]) == (1, 2)


def test_forecast_says_so_when_there_is_nothing_to_measure(repo, phasekit):
    r = phasekit("forecast")
    assert r.code == 0, r.output
    assert "No estimate yet: no finished target has a priced log to measure." in r.output


def test_forecast_says_so_when_nothing_is_left(empty_repo, phasekit):
    two_targets(empty_repo, first_done=True)
    git(empty_repo, "checkout", "-q", "-b", "edit")
    text = (empty_repo / "PLAN.md").read_text(encoding="utf-8").replace("- [ ] A.2", "- [x] A.2")
    write(empty_repo / "PLAN.md", text)
    git(empty_repo, "commit", "-q", "-am", "tick")
    git(empty_repo, "checkout", "-q", "main")
    git(empty_repo, "merge", "-q", "--ff-only", "edit")
    git(empty_repo, "branch", "-q", "-d", "edit")
    r = phasekit("forecast")
    assert r.code == 0, r.output
    assert "Nothing left: every target in the sequence has landed." in r.output
    s = forecast_json(phasekit)
    assert s["available"] is False and (s["remaining"], s["total"]) == (0, 2), s
