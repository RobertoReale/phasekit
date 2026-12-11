"""
The contract of the arbiter (PLAN.md 2.4): with `"arbiter": true`, a target that stops with a
question in `auto` is put to a read-only reviewer that answers technical questions in the
owner's place (ANSWER: recorded in decisions.md and sent back in the target's conversation) or
leaves them to the owner (ESCALATE: the stop note carries its view). Once per target.

Mirrors legacy/pwsh/tests/arbiter.tests.ps1, legacy/pwsh/tests/arbiter-edge.tests.ps1 and the arbiter case of
legacy/pwsh/tests/antigravity-readonly.tests.ps1. The fake claude asks on its first run (PK_ASK=1) and
the arbiter decides as PK_ARBITER says; TAMPER makes it write a file, which voids its decision.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from conftest import add_plan, contains_in_order, git, write

pytestmark = pytest.mark.area("review", "sequence")

QUESTION = "Option (a) or option (b)?"
ANSWER = ("Take option (a): the plan supports it and nothing visible changes. "
          "Finish the task, run the gates, commit.")


def project(repo: Path, **settings) -> None:
    add_plan(repo, settings={"arbiter": True, **settings}, good=True)


def auto(phasekit, **env):
    return phasekit("auto", env={k: str(v) for k, v in env.items()})


def calls(phasekit) -> list[str]:
    text = phasekit.fake_file("calls.txt")
    return [] if text is None else text.splitlines()


def merged(repo: Path) -> bool:
    return "Merge branch" in git(repo, "log", "main", "--oneline")


def journal_has(state, text: str) -> bool:
    return any(text in line for line in state.journal() or [])


# --- off -------------------------------------------------------------------------------


def test_off_by_default_a_question_reaches_a_person(empty_repo, phasekit, state):
    add_plan(empty_repo, good=True)
    r = auto(phasekit, PK_ASK=1)
    assert r.code == 1, r.output
    assert calls(phasekit) == ["run sonnet medium"]
    assert not merged(empty_repo)
    note = state.stopped()
    assert "--- what the agent said last ---" in note
    assert QUESTION in note
    assert "phasekit reply A.1 -Text \"your answer\"" in note
    assert not journal_has(state, "arbiter")
    assert state.decisions() is None


# --- ANSWER ----------------------------------------------------------------------------


def test_an_answer_is_sent_back_and_the_target_lands(empty_repo, phasekit, state):
    project(empty_repo)
    r = auto(phasekit, PK_ASK=1, PK_ARBITER="ANSWER")
    assert r.code == 0, r.output
    assert calls(phasekit) == ["run sonnet medium", "arbiter opus high", "resume sonnet medium"]
    assert merged(empty_repo)
    assert "  The arbiter reads A.1's question  (opus/high, read-only)" in r.lines
    assert "  The arbiter: ANSWER" in r.lines
    assert state.stopped() is None


def test_the_arbiter_is_given_the_question_and_its_rules(empty_repo, phasekit):
    project(empty_repo)
    auto(phasekit, PK_ASK=1, PK_ARBITER="ANSWER")
    prompt = phasekit.fake_file("prompts.txt").split("=== arbiter\n")[1].split("\n=== ")[0]
    assert "You are the ARBITER" in prompt
    assert QUESTION in prompt
    assert "Users want to choose the interval." in prompt
    assert "lowers no bar" in prompt
    assert "When in doubt, escalate" in prompt


def test_the_agent_is_told_who_answered(empty_repo, phasekit):
    project(empty_repo)
    auto(phasekit, PK_ASK=1, PK_ARBITER="ANSWER")
    resume = phasekit.fake_file("prompts.txt").split("=== resume\n")[1]
    assert resume.startswith("Answer to your question, from the arbiter: phasekit's independent reviewer")
    assert "decisions.md" in resume
    assert ANSWER in resume


def test_an_answer_is_recorded_in_decisions_md(empty_repo, phasekit, state):
    project(empty_repo)
    auto(phasekit, PK_ASK=1, PK_ARBITER="ANSWER")
    text = state.decisions()
    assert text is not None
    assert text.startswith("# Decisions taken by the arbiter\n\nEach entry is a question an agent stopped on")
    assert re.search(r"^## \d{4}-\d\d-\d\d \d\d:\d\d  A\.1  \(opus/high\)$", text, re.MULTILINE), text
    assert "**The agent asked:**" in text
    assert any(line.startswith("> ") and QUESTION in line for line in text.splitlines()), text
    assert "**The arbiter answered:**\n\n" + ANSWER in text
    assert len(re.findall(r"^## ", text, re.MULTILINE)) == 1


def test_an_answer_is_journalled(empty_repo, phasekit, state):
    project(empty_repo)
    auto(phasekit, PK_ASK=1, PK_ARBITER="ANSWER")
    assert contains_in_order(state.journal(), [
        "A.1 : stopped with a question - the arbiter reads it",
        "A.1 : the arbiter answered (decisions.md) - the agent carries on",
    ]), state.journal()


def test_the_arbiter_model_and_effort_come_from_the_config(empty_repo, phasekit, state):
    project(empty_repo, arbiterModel="sonnet", arbiterEffort="low")
    r = auto(phasekit, PK_ASK=1, PK_ARBITER="ANSWER")
    assert r.code == 0, r.output
    assert calls(phasekit)[1] == "arbiter sonnet low"
    assert "  A.1  (sonnet/low)" in state.decisions()


def test_an_arbiter_model_with_a_typo_is_refused(empty_repo, phasekit):
    project(empty_repo, arbiterModel="opus 4")
    r = phasekit("gates")
    assert r.code != 0
    assert "phasekit.json: \"arbiterModel\" is 'opus 4', which is not a model name." in r.output


# --- ESCALATE, no decision, a tampering arbiter ----------------------------------------


def test_an_escalation_stops_with_the_arbiters_view(empty_repo, phasekit, state):
    project(empty_repo)
    r = auto(phasekit, PK_ASK=1, PK_ARBITER="ESCALATE")
    assert r.code == 1, r.output
    assert calls(phasekit) == ["run sonnet medium", "arbiter opus high"]
    assert not merged(empty_repo)
    assert "  The arbiter: ESCALATE" in r.lines
    note = state.stopped()
    assert "--- the arbiter, for the owner ---" in note
    assert "Recommend (b)." in note
    assert "--- what the agent said last ---" in note
    assert state.decisions() is None
    assert journal_has(state, "A.1 : the arbiter leaves it to the owner")


def test_no_decision_leaves_the_stop_to_a_person(empty_repo, phasekit, state):
    project(empty_repo)
    r = auto(phasekit, PK_ASK=1, PK_ARBITER="NONE")
    assert r.code == 1, r.output
    assert calls(phasekit) == ["run sonnet medium", "arbiter opus high"]
    assert "  The arbiter: NONE" in r.lines
    assert journal_has(state, "A.1 : the arbiter gave no decision")
    assert "the arbiter, for the owner" not in state.stopped()
    assert state.decisions() is None


def test_a_tampering_arbiter_is_not_listened_to(empty_repo, phasekit, state):
    project(empty_repo)
    r = auto(phasekit, PK_ASK=1, PK_ARBITER="TAMPER")
    assert r.code == 1, r.output
    assert calls(phasekit) == ["run sonnet medium", "arbiter opus high"]
    assert "  The repository changed while the read-only arbiter ran - its decision is void." in r.lines
    assert journal_has(state, "A.1 : the arbiter gave no decision")
    assert state.decisions() is None
    assert not merged(empty_repo)


# --- once per target, and in a fix round -----------------------------------------------


def test_the_arbiter_is_asked_once_per_target(empty_repo, phasekit, state):
    # The answer reaches the agent, which still commits nothing: the stop goes to a person,
    # not back to the arbiter. work.txt on main makes the fake's reply a real one.
    project(empty_repo)
    write(empty_repo / "work.txt", "already\n")
    git(empty_repo, "add", "-A")
    git(empty_repo, "commit", "-q", "-m", "work.txt")
    r = auto(phasekit, PK_ASK=1, PK_ARBITER="ANSWER", PK_FIX_AT=2)
    assert r.code == 1, r.output
    assert calls(phasekit) == ["run sonnet medium", "arbiter opus high", "resume sonnet medium"]
    assert not merged(empty_repo)
    assert sum("the arbiter reads it" in line for line in state.journal()) == 1
    assert len(re.findall(r"^## ", state.decisions(), re.MULTILINE)) == 1
    note = state.stopped()
    assert note.startswith("Unattended sequence stopped at A.1\n")
    assert "the arbiter, for the owner" not in note


def test_a_question_in_a_fix_round_is_answered_too(empty_repo, phasekit, state):
    project(empty_repo, review=True, fixRounds=["same"])
    r = auto(phasekit, PK_REVIEWS="FAIL,PASS", PK_ASK_ON_FIX=1)
    assert r.code == 0, r.output
    assert calls(phasekit) == ["run sonnet medium", "review opus high", "resume sonnet medium",
                               "arbiter opus high", "resume sonnet medium", "review opus high"]
    assert merged(empty_repo)
    arbiter = phasekit.fake_file("prompts.txt").split("=== arbiter\n")[1].split("\n=== ")[0]
    assert "after fix round 1: " in arbiter
    assert len(re.findall(r"^## ", state.decisions(), re.MULTILINE)) == 1


# --- an Antigravity arbiter ------------------------------------------------------------


def test_an_agy_arbiter_refused_a_command_is_resumed_once(empty_repo, phasekit, state):
    project(empty_repo, arbiterModel="agy:gemini-fake")
    r = auto(phasekit, PK_ASK=1, PK_AGY_DENY=1)
    assert r.code == 0, r.output
    assert calls(phasekit) == ["run sonnet medium", "agy-arbiter gemini-fake plan", "agy-arbiter gemini-fake plan",
                               "resume sonnet medium"]
    assert merged(empty_repo)
    assert journal_has(state, "A.1 : the arbiter was refused a command - resumed once")
    assert journal_has(state, "A.1 : the arbiter answered")
    assert "  A.1  (agy:gemini-fake)" in state.decisions()
