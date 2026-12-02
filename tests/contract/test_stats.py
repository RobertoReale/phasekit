"""
The contract of three Python-only additions:

- `phasekit stats` (and the stats.json / stats.txt a finished sequence leaves): tokens by kind,
  API price, time, code and review rounds, read back from the logs and the merge commits;
- "pauseAfter" on an autoSequence entry: the sequence pauses once that target has landed, for a
  person to check the product as a whole, and `resume` (here `auto -Force`) carries on;
- doctor's warning about a PowerShell profile whose `phasekit` shadows the install.

The legacy pwsh version has none of them, so every test here is skipped for it.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from conftest import add_plan, contains_in_order, git, write

pytestmark = pytest.mark.area("sequence", "resilience", "forecast")

TWO = "\n\n".join(
    f"### A.{n} - {title}\n\n**Problem.** {problem}\n\n**Done when.** {done}"
    for n, title, problem, done in (
        (1, "Add a setting", "Users want to choose the interval.", "the setting is stored."),
        (2, "Read it back", "The setting is never read.", "the interval follows the setting."),
    ))


@pytest.fixture(autouse=True)
def python_only(phasekit) -> None:
    if phasekit.impl != "python":
        pytest.skip("stats, pauseAfter and the profile check are the Python version's")


def two_targets(repo: Path, settings: dict | None = None) -> Path:
    add_plan(repo, {"autoSequence": ["A.1", "A.2"], **(settings or {})}, section=TWO, good=True)
    plan = repo / "PLAN.md"
    write(plan, plan.read_text(encoding="utf-8").replace("- [ ] A.1 the only task",
                                                         "- [ ] A.1 the first\n- [ ] A.2 the second"))
    git(repo, "commit", "-q", "-am", "two targets")
    return repo


def calls(phasekit) -> list[str]:
    text = phasekit.fake_file("calls.txt")
    return [] if text is None else text.splitlines()


# --- pauseAfter ---------------------------------------------------------------------------


def test_pause_after_stops_for_the_owners_check_and_force_carries_on(empty_repo, phasekit, state):
    two_targets(empty_repo, {"autoSequence": [{"target": "A.1", "pauseAfter": "run it on real data"}, "A.2"]})
    r = phasekit("auto")
    assert r.code == 0, r.output
    assert calls(phasekit) == ["run sonnet medium"], calls(phasekit)
    assert state.ledger() == {"A.1": True, "A.2": False}
    assert "PAUSED after A.1, as its pauseAfter asks." in r.lines, r.output
    assert "  Check: run it on real data" in r.lines, r.output
    marker = state.pause()
    assert marker["target"] == "A.2" and marker["reason"] == "after A.1: run it on real data", marker
    assert "phasekit" in marker["command"] and "auto" in marker["command"], marker
    assert state.finished() is None and state.stopped() is None and state.runner() is None
    assert contains_in_order(state.journal(), [
        "A.1 : merged",
        "PAUSED after A.1 for the owner's check: run it on real data",
        "stats: 1 of 2 targets done",
        "phasekit resume carries on with A.2",
    ], lambda line, want: want in line), state.journal()

    # A paused sequence is not started again by a plain auto (nor the logon task or watchdog).
    again = phasekit("auto")
    assert again.code == 0 and calls(phasekit) == ["run sonnet medium"], again.output
    assert any("This sequence is paused at A.2" in line for line in again.lines), again.output
    status = phasekit("status")
    assert "              for the owner's check after A.1: run it on real data" in status.lines, status.output

    # Carried on: A.1 is done, so it is skipped and does not pause again; A.2 lands.
    done = phasekit("auto", "-Force")
    assert done.code == 0, done.output
    assert calls(phasekit) == ["run sonnet medium", "run sonnet medium"], calls(phasekit)
    assert state.ledger() == {"A.1": True, "A.2": True}
    assert state.pause() is None and state.finished() is not None


def test_pause_after_on_the_last_target_lets_the_sequence_finish(empty_repo, phasekit, state):
    add_plan(empty_repo, {"autoSequence": [{"target": "A.1", "pauseAfter": True}]}, good=True)
    r = phasekit("auto")
    assert r.code == 0, r.output
    assert state.pause() is None and state.finished() is not None


def test_the_listing_marks_where_the_sequence_will_pause(empty_repo, phasekit):
    two_targets(empty_repo, {"autoSequence": [{"target": "A.1", "pauseAfter": True}, "A.2"]})
    r = phasekit("auto", "-DryRun")
    assert r.code == 0, r.output
    line = next(line for line in r.lines if line.lstrip().startswith("[") and " A.1 " in line)
    assert line.endswith("[pauses after, for the owner's check]"), line
    assert not any("PAUSED" in line for line in r.lines), r.output


@pytest.mark.parametrize("value", [3, "", "   ", ["x"]])
def test_a_pause_after_that_is_neither_true_nor_words_is_refused(empty_repo, phasekit, value):
    two_targets(empty_repo, {"autoSequence": [{"target": "A.1", "pauseAfter": value}, "A.2"]})
    r = phasekit("lint")
    assert r.code == 1, r.output
    assert "autoSequence entry A.1 has pauseAfter" in r.output, r.output


# --- the statistics a finished sequence leaves ---------------------------------------------


def test_a_finished_sequence_saves_its_statistics(empty_repo, phasekit, state):
    add_plan(empty_repo, good=True)
    r = phasekit("auto")
    assert r.code == 0, r.output
    saved = json.loads((state.log_dir / "stats.json").read_text(encoding="utf-8"))
    assert (saved["targets"], saved["done"]) == (1, 1), saved
    assert saved["perTarget"][0]["target"] == "A.1" and saved["perTarget"][0]["attempts"] == 1, saved
    assert saved["code"]["merges"] == 1, saved
    text = (state.log_dir / "stats.txt").read_text(encoding="utf-8")
    assert "  progress  1 of 1 targets done, 0 started, 0 queued" in text.splitlines(), text
    assert any(line.startswith("stats: 1 of 1 targets done") for line in
               (re.sub(r"^\d\d:\d\d:\d\d  ", "", j) for j in state.journal())), state.journal()
    assert "  progress  1 of 1 targets done, 0 started, 0 queued" in r.lines, r.output


# --- phasekit stats, read back from logs and git ---------------------------------------------


def req(rid: str, fresh: int, read: int, write_: int, out: int) -> str:
    return json.dumps({"type": "assistant", "request_id": rid, "message": {"usage": {
        "input_tokens": fresh, "cache_creation_input_tokens": write_, "cache_read_input_tokens": read,
        "output_tokens": out}}}, separators=(",", ":"))


def res(usd: float) -> str:
    return json.dumps({"type": "result", "subtype": "success", "total_cost_usd": usd}, separators=(",", ":"))


INIT = '{"type":"system","subtype":"init","session_id":"s"}'


def land_by_hand(repo: Path, target: str) -> None:
    """The target's branch, one commit (a 3-line file and its ledger box), merged with --no-ff."""
    git(repo, "checkout", "-q", "-b", f"plan/phase-{target}")
    write(repo / f"{target}.txt", "one\ntwo\nthree\n")
    plan = repo / "PLAN.md"
    write(plan, plan.read_text(encoding="utf-8").replace(f"- [ ] {target} ", f"- [x] {target} "))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", f"do {target}")
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "-m", f"Merge branch 'plan/phase-{target}'", f"plan/phase-{target}")


def test_stats_reads_tokens_time_and_code_back(empty_repo, phasekit, state):
    two_targets(empty_repo)
    land_by_hand(empty_repo, "A.1")
    logs = state.log_dir
    write(logs / "phase-A.1-20261117-100000.log", "\n".join([
        INIT, req("r1", 100, 1000, 10, 50), req("r2", 20, 3000, 0, 30), res(1.25)]) + "\n")
    write(logs / "phase-A.1-20261117-110000.log", "\n".join([INIT, req("r3", 5, 500, 0, 5), res(0.25)]) + "\n")
    write(logs / "review-A.1-20261117-111000.log", "\n".join([INIT, req("v1", 7, 70, 0, 3), res(0.10)]) + "\n")
    write(logs / "phase-A.2-20261117-120000.log", "\n".join([INIT, req("r4", 1, 1, 1, 1)]) + "\n")

    r = phasekit("stats", "-Json")
    assert r.code == 0, r.output
    s = json.loads(r.stdout)
    assert (s["targets"], s["done"], s["started"]) == (2, 1, 1), s
    a1, a2 = s["perTarget"]
    assert (a1["target"], a1["done"], a1["attempts"], a1["reviews"]) == ("A.1", True, 2, 1), a1
    # Every attempt and the review: 125+20+5+7 new in, 4570 read, 10+1 written, 88 out.
    assert a1["tokens"] == {"requests": 4, "input": 132, "cacheRead": 4570, "cacheWrite": 10, "output": 88,
                            "total": 4800, "usd": 1.6}, a1["tokens"]
    # One commit: a new 3-line file and the ledger box (one line out, one in).
    assert a1["code"] == {"commits": 1, "files": 2, "insertions": 4, "deletions": 1}, a1["code"]
    assert (a2["done"], a2["attempts"], a2["code"]) == (False, 1, None), a2
    assert s["tokens"]["review"]["requests"] == 1 and s["tokens"]["agent"]["requests"] == 4, s["tokens"]
    assert s["quality"] == {"reviewed": 1, "firstPass": 1, "fixRounds": 0, "restarts": 1, "arbiterCalls": 0,
                            "lessons": 0, "lenient": False}, s["quality"]

    r = phasekit("stats")
    assert r.code == 0, r.output
    assert "  progress  1 of 2 targets done, 1 started, 0 queued" in r.lines, r.output
    assert "  code      1 merge(s): 1 commit(s), 2 file change(s), +4 -1 lines" in r.lines, r.output
    assert any(line.startswith("  tokens    4.8k in 5 requests") for line in r.lines), r.output
    assert any("~$1.60 at API prices (agent $1.50, review $0.10)" in line for line in r.lines), r.output
    # A duration may hold a space ("2h 5m"): the row is read from both ends.
    row = next(line for line in r.lines if line.startswith("  A.1 "))
    assert re.match(r"  A\.1\s+done\s", row) and re.search(r"\s2\s+1\s+4\.8k\s+\$1\.60\s+\+4 -1$", row), row
    assert "NOTE" not in r.output


def test_stats_with_nothing_run_says_so(repo, phasekit):
    r = phasekit("stats")
    assert r.code == 0, r.output
    assert "  progress  0 of 1 targets done, 0 started, 1 queued" in r.lines, r.output
    assert "  Nothing has run yet: no phase, review or arbiter log to read." in r.lines, r.output


def test_stats_remarks_on_a_reviewer_that_never_objects(empty_repo, phasekit, state):
    # Five targets ticked by hand, each reviewed once: every review passed on the first round.
    targets = [f"A.{n}" for n in range(1, 6)]
    add_plan(empty_repo, {"autoSequence": targets}, good=True)
    plan = empty_repo / "PLAN.md"
    write(plan, plan.read_text(encoding="utf-8").replace("- [ ] A.1 the only task",
                                                         "\n".join(f"- [x] {t} task" for t in targets)))
    git(empty_repo, "commit", "-q", "-am", "five done")
    for n, t in enumerate(targets):
        write(state.log_dir / f"phase-{t}-20261117-10{n}000.log", INIT + "\n" + req(f"r{n}", 1, 1, 1, 1) + "\n")
        write(state.log_dir / f"review-{t}-20261117-10{n}500.log", INIT + "\n" + req(f"v{n}", 1, 1, 1, 1) + "\n")
    s = json.loads(phasekit("stats", "-Json").stdout)
    assert s["quality"]["lenient"] is True and s["quality"]["firstPass"] == 5, s["quality"]
    r = phasekit("stats")
    assert any(line.startswith("  NOTE      every review passed on the first round.") for line in r.lines), r.output


# --- doctor: a profile that shadows the install ----------------------------------------------


@pytest.mark.parametrize("definition", [
    "function phasekit {\n    & 'C:\\old\\phasekit\\bin\\phasekit.ps1' @args\n}\n",
    "Set-Alias phasekit C:\\old\\phasekit\\bin\\phasekit.ps1\n",
    "New-Alias -Name 'phasekit' -Value C:\\old\\bin\\phasekit.ps1\n",
])
def test_doctor_warns_about_a_profile_that_shadows_the_install(repo, phasekit, sandbox, definition):
    profile = sandbox / "profile.ps1"
    write(profile, "# my profile\nSet-Location ~\n" + definition)
    r = phasekit("doctor", env={"PHASEKIT_PWSH_PROFILES": str(profile)})
    found = [line for line in r.lines if "pwsh profile" in line]
    assert len(found) == 1 and found[0].lstrip().startswith("WARNING"), r.output
    assert f"{profile}:3 defines `phasekit`" in r.output, r.output
    assert "phasekit.exe" in r.output, r.output


@pytest.mark.parametrize("text", [
    "# phasekit lives elsewhere now\nfunction phasekit-dev { }\nSet-Alias pk phasekit.exe\n",
    "",
])
def test_doctor_is_quiet_about_a_profile_that_does_not(repo, phasekit, sandbox, text):
    profile = sandbox / "profile.ps1"
    write(profile, text)
    r = phasekit("doctor", env={"PHASEKIT_PWSH_PROFILES": str(profile)})
    assert "pwsh profile" not in r.output, r.output
