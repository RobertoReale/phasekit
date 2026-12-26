"""
The contract of the independent reviewer (PLAN.md 2.4): its verdicts PASS, FAIL, TAMPERED and
INCONCLUSIVE, with one reviewer and with several, on demand (`phasekit review`) and inside
`auto`, and an Antigravity reviewer refused a command and resumed once (1.8).

Mirrors legacy/pwsh/tests/review.tests.ps1, legacy/pwsh/tests/review-verdict.tests.ps1, legacy/pwsh/tests/review-trust.tests.ps1
and legacy/pwsh/tests/antigravity-readonly.tests.ps1. The reviewer is the fake claude (or the fake agy for
an "agy:" model): it answers PK_REVIEWS' next verdict, NONE for no verdict line at all, and
PK_TAMPER=1 makes it write a file, which a read-only reviewer must never do.

Several reviewers give one verdict: TAMPERED if any changed the repository (and the rest are
not asked), FAIL if any rejected the work (with each rejecting reviewer's findings, named), PASS
if one passed it and none rejected it, INCONCLUSIVE if none could say. In `auto` an
INCONCLUSIVE review leaves the decision to the gates; FAIL and TAMPERED stop it.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

from conftest import add_plan, contains_in_order, git, write

pytestmark = pytest.mark.area("review")

BRANCH = "plan/phase-A.1"
CLAUDE_FINDING = "1. work.txt:1 - the work is wrong - the task says so"
AGY_FINDING = "1. work.txt:1 - wrong - the task says so"


def set_config(repo: Path, **settings) -> None:
    cfg = json.loads((repo / "phasekit.json").read_text(encoding="utf-8"))
    cfg.update(settings)
    write(repo / "phasekit.json", json.dumps(cfg, indent=2) + "\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "settings")


def work_branch(repo: Path) -> None:
    git(repo, "checkout", "-q", "-b", BRANCH)
    write(repo / "work.txt", "work\n")
    plan = repo / "PLAN.md"
    plan.write_text(plan.read_text(encoding="utf-8").replace("- [ ] A.1 ", "- [x] A.1 "), encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "feat: A.1")


def merged(repo: Path) -> bool:
    return "Merge branch" in git(repo, "log", "main", "--oneline")


def calls(phasekit) -> list[str]:
    return phasekit.fake_file("calls.txt").splitlines()


def review(phasekit, **env):
    return phasekit("review", "A.1", env={k: str(v) for k, v in env.items()})


# --- one reviewer, on demand -----------------------------------------------------------


def test_review_needs_a_target(repo, phasekit):
    r = phasekit("review")
    assert r.code != 0
    assert "Which target? e.g.  phasekit review 4.2" in r.output


def test_a_passing_review(repo, phasekit):
    work_branch(repo)
    r = review(phasekit, PK_REVIEWS="PASS")
    assert r.code == 0, r.output
    assert "  Independent review of A.1  (opus / high, read-only)" in r.lines
    assert "  Review verdict: PASS" in r.lines
    assert calls(phasekit) == ["review opus high"]


def test_a_failing_review_prints_its_findings(repo, phasekit):
    work_branch(repo)
    r = review(phasekit, PK_REVIEWS="FAIL")
    assert r.code == 1, r.output
    assert "  Review verdict: FAIL" in r.lines
    assert CLAUDE_FINDING in r.lines


def test_a_review_with_no_verdict_is_inconclusive(repo, phasekit):
    work_branch(repo)
    r = review(phasekit, PK_REVIEWS="NONE")
    assert r.code == 1, r.output
    assert "  Review verdict: INCONCLUSIVE" in r.lines


def test_a_reviewer_that_changes_the_repository_is_tampered(repo, phasekit):
    work_branch(repo)
    r = review(phasekit, PK_TAMPER=1, PK_REVIEWS="PASS")
    assert r.code == 1, r.output
    assert "the repository changed while the read-only reviewer ran" in r.lines
    assert "  Review verdict: PASS" not in r.lines


def test_the_reviewer_model_and_effort_come_from_the_config(repo, phasekit):
    set_config(repo, reviewModel="sonnet", reviewEffort="low")
    work_branch(repo)
    r = review(phasekit, PK_REVIEWS="PASS")
    assert r.code == 0, r.output
    assert "  Independent review of A.1  (sonnet / low, read-only)" in r.lines
    assert calls(phasekit) == ["review sonnet low"]


def test_the_reviewer_is_asked_for_a_verdict_line(repo, phasekit):
    work_branch(repo)
    review(phasekit, PK_REVIEWS="PASS")
    prompt = phasekit.fake_file("prompts.txt")
    assert "End your final message with a line that reads exactly VERDICT: PASS or VERDICT: FAIL." in prompt


def test_the_reviewer_is_asked_about_every_clause_of_the_done_when(repo, phasekit):
    work_branch(repo)
    review(phasekit, PK_REVIEWS="PASS")
    prompt = phasekit.fake_file("prompts.txt")
    assert 'the "Done when" section' in prompt, prompt
    for state in ("MET", "NOT MET", "NOT CHECKED"):
        assert f"DONE WHEN: {state} - " in prompt, prompt
    # A plan in another language names its own label.
    set_config(repo, planSections=["Problema", "Fatto quando"])
    review(phasekit, PK_REVIEWS="PASS")
    assert 'the "Fatto quando" section' in phasekit.fake_file("prompts.txt")


def test_a_review_changes_nothing(repo, phasekit):
    work_branch(repo)
    head = git(repo, "rev-parse", "HEAD")
    review(phasekit, PK_REVIEWS="FAIL")
    assert git(repo, "rev-parse", "HEAD") == head
    assert git(repo, "status", "--porcelain").strip() == ""
    assert not merged(repo)


# --- several reviewers -----------------------------------------------------------------


def two_reviewers(repo: Path) -> None:
    set_config(repo, reviewModel=["opus", "sonnet"])
    work_branch(repo)


def test_several_reviewers_are_asked_in_turn(repo, phasekit):
    two_reviewers(repo)
    r = review(phasekit, PK_REVIEWS="PASS,PASS")
    assert r.code == 0, r.output
    assert calls(phasekit) == ["review opus high", "review sonnet high"]


def test_one_rejection_among_several_fails_and_names_its_reviewer(repo, phasekit):
    two_reviewers(repo)
    r = review(phasekit, PK_REVIEWS="PASS,FAIL")
    assert r.code == 1, r.output
    assert "[reviewer sonnet]" in r.lines
    assert "[reviewer opus]" not in r.lines
    assert CLAUDE_FINDING in r.lines


def test_every_rejection_is_reported(repo, phasekit):
    two_reviewers(repo)
    r = review(phasekit, PK_REVIEWS="FAIL,FAIL")
    assert r.code == 1, r.output
    assert "[reviewer opus]" in r.lines
    assert "[reviewer sonnet]" in r.lines


def test_a_pass_and_no_verdict_passes(repo, phasekit):
    two_reviewers(repo)
    r = review(phasekit, PK_REVIEWS="PASS,NONE")
    assert r.code == 0, r.output


def test_no_verdict_from_any_reviewer_is_inconclusive(repo, phasekit):
    two_reviewers(repo)
    r = review(phasekit, PK_REVIEWS="NONE,NONE")
    assert r.code == 1, r.output
    assert "opus: ; sonnet:" in r.output


def test_a_tampering_reviewer_ends_the_review(repo, phasekit):
    two_reviewers(repo)
    r = review(phasekit, PK_TAMPER=1, PK_REVIEWS="PASS,PASS")
    assert r.code == 1, r.output
    assert calls(phasekit) == ["review opus high"]
    assert "the repository changed while the read-only reviewer ran" in r.lines


# --- an Antigravity reviewer -----------------------------------------------------------


def test_an_agy_reviewer_runs_read_only(repo, phasekit):
    set_config(repo, reviewModel="agy:gemini-fake")
    work_branch(repo)
    r = review(phasekit, PK_REVIEWS="FAIL")
    assert r.code == 1, r.output
    assert calls(phasekit) == ["agy-review gemini-fake plan"]
    assert AGY_FINDING in r.lines


# The six commands measured against agy 1.5.11 (PLAN.md 1.8), with what agy did with each, then
# what the rule is for: nothing that writes, runs another program, pipes, redirects or
# substitutes. The same list as "the allow rule" of legacy/pwsh/tests/antigravity-readonly.tests.ps1. agy
# matches a command() rule against the whole command line, and Python's re reads this regex as
# .NET does.
MEASURED = {
    "git log --oneline -1": True,
    "git status; git log --stat -1": True,
    "git status && git log --oneline -1": True,
    'git log -1 --format="%h %s"': True,
    "git diff --output-indicator-new=+": True,
    "git diff --output-indicator-old=-": True,
    "git diff -- main.py": True,
    "git log --oneline -1; Get-Date -Format yyyy": False,
    "git log --oneline -1 | Select-Object -First 1": False,
    "git commit -m x": False,
    "git status > out.txt": False,
    "git log $(Remove-Item x)": False,
    "git show `whoami`": False,
    "git log; git push": False,
    "Remove-Item -Recurse .; git status": False,
    "git status\ngit push": False,
    "git diff --output=x": False,
    "git diff --output x": False,
    "git log --output=x": False,
    "git show --output=x": False,
    'git diff "--output=x"': False,
    'git diff --"output"=x': False,
}


def test_the_agy_reviewers_rule_allows_the_measured_read_only_chains_and_nothing_else(repo, phasekit):
    set_config(repo, reviewModel="agy:gemini-fake")
    work_branch(repo)
    review(phasekit, PK_REVIEWS="PASS")
    sent = [json.loads(line) for line in phasekit.fake_file("settings.txt").splitlines() if line.strip()]
    assert len(sent) == 1, sent
    rules = sent[0]["permissions"]["allow"]
    assert len(rules) == 1 and rules[0].startswith("command(regex:") and rules[0].endswith(")"), rules
    rule = rules[0][len("command(regex:"):-1]
    assert rule.startswith("^") and rule.endswith("$"), rule
    assert {command: re.search(rule, command) is not None for command in MEASURED} == MEASURED, rule


def test_an_agy_reviewer_refused_a_command_is_resumed_once(repo, phasekit):
    set_config(repo, reviewModel="agy:gemini-fake")
    work_branch(repo)
    r = review(phasekit, PK_AGY_DENY=1, PK_REVIEWS="FAIL")
    assert calls(phasekit) == ["agy-review gemini-fake plan", "agy-review gemini-fake plan"]
    assert r.code == 1, r.output
    assert "  Review verdict: FAIL" in r.lines
    assert AGY_FINDING in r.lines
    second = phasekit.fake_file("prompts.txt").split("=== agy-review\n")[2]
    assert "Your command was refused: Select-String" in second
    assert "give your verdict" in second


def test_an_agy_reviewer_refused_twice_is_not_resumed_again(repo, phasekit):
    set_config(repo, reviewModel="agy:gemini-fake")
    work_branch(repo)
    r = review(phasekit, PK_AGY_DENY=2, PK_REVIEWS="FAIL")
    assert calls(phasekit) == ["agy-review gemini-fake plan", "agy-review gemini-fake plan"]
    assert r.code == 1, r.output
    assert "  Review verdict: INCONCLUSIVE" in r.lines
    assert "the reviewer was refused a command, resumed once, and still gave no verdict" in r.lines


def test_a_claude_and_an_agy_reviewer_together(repo, phasekit):
    set_config(repo, reviewModel=["opus", "agy:gemini-fake"])
    work_branch(repo)
    r = review(phasekit, PK_REVIEWS="PASS", PK_AGY_REVIEWS="FAIL")
    assert r.code == 1, r.output
    assert calls(phasekit) == ["review opus high", "agy-review gemini-fake plan"]
    assert "[reviewer agy:gemini-fake]" in r.lines


# A reviewer that cannot even start (PLAN.md 1.11). Measured on 2026-11-18: an agy reviewer
# given a 40,000-character diff on its command line failed with "The filename or extension is
# too long", and that error erased the Claude reviewer's verdict. Prompts now go through a file,
# so the same failure is made here with a model name past Windows' 32,767-character command line:
# a valid "agy:<id>", which nothing checks against `agy models` before a review starts.
UNSTARTABLE = "agy:" + "x" * 40000


@pytest.mark.skipif(os.name != "nt", reason="the 32,767-character command line is Windows'")
def test_a_reviewer_that_fails_to_start_does_not_erase_another_reviewers_verdict(repo, phasekit):
    set_config(repo, reviewModel=["sonnet", UNSTARTABLE])
    work_branch(repo)
    r = review(phasekit, PK_REVIEWS="PASS")
    assert r.code == 0, r.output[:4000]
    assert calls(phasekit) == ["review sonnet high"]
    assert "  Review verdict: PASS" in r.lines, r.output[:4000]

    (phasekit.fake_dir / "calls.txt").unlink()
    r = review(phasekit, PK_REVIEWS="FAIL")
    assert r.code == 1, r.output[:4000]
    assert calls(phasekit) == ["review sonnet high"]
    assert "  Review verdict: FAIL" in r.lines, r.output[:4000]
    assert CLAUDE_FINDING in r.lines, r.output[:4000]


@pytest.mark.skipif(os.name != "nt", reason="the 32,767-character command line is Windows'")
def test_a_lone_reviewer_that_fails_to_start_is_inconclusive_with_the_error(repo, phasekit):
    set_config(repo, reviewModel=UNSTARTABLE)
    work_branch(repo)
    r = review(phasekit, PK_REVIEWS="PASS")
    shown = re.sub("x{50,}", "<x>", r.output)
    assert r.code == 1, shown
    assert calls(phasekit) == []
    # The error is the finding, and the reviewer's log keeps it.
    assert any(line.startswith("  [phasekit] The reviewer failed: ") for line in r.lines), shown
    assert any(line.startswith("the reviewer failed: ") for line in r.lines), shown
    logs = list((repo / ".phasekit" / "logs").glob("review-A.1-*.log"))
    assert len(logs) == 1, logs
    assert "The reviewer failed: " in logs[0].read_text(encoding="utf-8-sig", errors="replace")


# --- inside auto -----------------------------------------------------------------------

# `auto` is the sequence (PLAN.md 3.14), and it runs targets (3.13): these tests also wait for
# those areas under --impl python.


def auto(phasekit, **env):
    return phasekit("auto", env={k: str(v) for k, v in env.items()})


@pytest.mark.area("runs", "sequence")
def test_auto_merges_on_a_passing_review(empty_repo, phasekit, state):
    add_plan(empty_repo, settings={"review": True}, good=True)
    r = auto(phasekit, PK_REVIEWS="PASS")
    assert r.code == 0, r.output
    assert calls(phasekit) == ["run sonnet medium", "review opus high"]
    assert merged(empty_repo)
    assert contains_in_order(state.journal(), [
        "A.1 : independent review", "A.1 : review PASS", "A.1 : merging - the gates run first"]), state.journal()


@pytest.mark.area("runs", "sequence")
def test_auto_stops_on_a_failing_review(empty_repo, phasekit, state):
    add_plan(empty_repo, settings={"review": True}, good=True)
    r = auto(phasekit, PK_REVIEWS="FAIL")
    assert r.code == 1, r.output
    assert calls(phasekit) == ["run sonnet medium", "review opus high"]
    assert not merged(empty_repo)
    note = state.stopped()
    assert note.startswith("Unattended sequence stopped at A.1\n")
    assert "Why: the independent review rejected A.1\n" in note
    assert "--- review findings ---\n" + CLAUDE_FINDING in note
    assert "What to do: Read the findings and the review log (" in note
    assert "phasekit reply A.1 -File <answer>" in note
    assert any("A.1 : review FAIL" in line for line in state.journal())


@pytest.mark.area("runs", "sequence")
def test_auto_stops_on_a_pass_over_a_done_when_that_is_not_met(empty_repo, phasekit, state):
    # 2026-12-24: a task whose Done when was false was reviewed PASS, merged and ticked.
    add_plan(empty_repo, settings={"review": True}, good=True)
    r = auto(phasekit, PK_REVIEWS="UNMET")
    assert r.code == 1, r.output
    assert calls(phasekit) == ["run sonnet medium", "review opus high"]
    assert not merged(empty_repo)
    note = state.stopped()
    assert "Why: the independent review rejected A.1\n" in note, note
    assert "DONE WHEN: NOT MET - the last review is PASS - work.txt:1 says FAIL" in note, note
    assert "DONE WHEN: MET" not in note, note


@pytest.mark.area("runs", "sequence")
def test_auto_stops_on_a_tampered_review(empty_repo, phasekit, state):
    add_plan(empty_repo, settings={"review": True}, good=True)
    r = auto(phasekit, PK_TAMPER=1, PK_REVIEWS="PASS")
    assert r.code == 1, r.output
    assert not merged(empty_repo)
    note = state.stopped()
    assert "Why: the repository changed while the read-only reviewer ran\n" in note
    assert "--- review log ---" in note
    assert any("A.1 : review TAMPERED" in line for line in state.journal())


@pytest.mark.area("runs", "sequence")
def test_auto_leaves_an_inconclusive_review_to_the_gates(empty_repo, phasekit, state):
    add_plan(empty_repo, settings={"review": True}, good=True)
    r = auto(phasekit, PK_REVIEWS="NONE")
    assert r.code == 0, r.output
    assert merged(empty_repo)
    assert any("A.1 : review inconclusive - the gates decide alone" in line for line in state.journal())


@pytest.mark.area("runs", "sequence")
def test_auto_inconclusive_review_and_failing_gates_stop(repo, phasekit, state):
    set_config(repo, review=True)
    r = auto(phasekit, PK_REVIEWS="NONE")
    assert r.code == 1, r.output
    assert not merged(repo)
    assert "gate(s) failing" in state.stopped()


@pytest.mark.area("runs", "sequence")
def test_auto_without_review_asks_no_reviewer(empty_repo, phasekit):
    add_plan(empty_repo, good=True)
    r = auto(phasekit)
    assert r.code == 0, r.output
    assert calls(phasekit) == ["run sonnet medium"]


@pytest.mark.area("runs", "sequence")
def test_auto_agy_reviewer_refused_once_is_resumed_and_its_verdict_counts(repo, phasekit, state):
    set_config(repo, review=True, reviewModel="agy:gemini-fake")
    r = auto(phasekit, PK_AGY_DENY=1, PK_REVIEWS="FAIL")
    assert calls(phasekit) == ["run sonnet medium", "agy-review gemini-fake plan", "agy-review gemini-fake plan"]
    assert r.code == 1, r.output
    assert not merged(repo)
    assert AGY_FINDING in state.stopped()
    assert any("A.1 : the review was refused a command - resumed once" in line for line in state.journal())


@pytest.mark.area("runs", "sequence")
def test_auto_agy_reviewer_refused_twice_leaves_it_to_the_gates(empty_repo, phasekit, state):
    add_plan(empty_repo, settings={"review": True, "reviewModel": "agy:gemini-fake"}, good=True)
    r = auto(phasekit, PK_AGY_DENY=2, PK_REVIEWS="FAIL")
    assert calls(phasekit) == ["run sonnet medium", "agy-review gemini-fake plan", "agy-review gemini-fake plan"]
    assert r.code == 0, r.output
    assert merged(empty_repo)
    assert any("A.1 : review inconclusive - the gates decide alone" in line for line in state.journal())


@pytest.mark.area("runs", "sequence")
def test_auto_two_reviewers_reject_then_pass_after_a_fix_round(empty_repo, phasekit):
    add_plan(empty_repo, settings={"review": True, "reviewModel": ["opus", "agy:gemini-fake"], "fixRounds": ["same"]},
             good=True)
    r = auto(phasekit, PK_REVIEWS="PASS,PASS", PK_AGY_REVIEWS="FAIL,PASS")
    assert r.code == 0, r.output
    assert calls(phasekit) == ["run sonnet medium", "review opus high", "agy-review gemini-fake plan",
                               "resume sonnet medium", "review opus high", "agy-review gemini-fake plan"]
    assert merged(empty_repo)
    prompts = phasekit.fake_file("prompts.txt")
    assert "[reviewer agy:gemini-fake]" in prompts
    assert "An independent reviewer read your work on A.1 and rejected it." in prompts
