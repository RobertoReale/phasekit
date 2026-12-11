"""
The contract of the model layer (PLAN.md 2.5): which model and effort a target runs on (`tiers`,
`autoTier`, an entry's own `model`, `tier` and `effort`), the settings refused before anything
runs, and the agy backend as the fake agy records it.

Mirrors legacy/pwsh/tests/models.tests.ps1 (the tier read from the plan, the tier table, the entry overrides,
the refusals, a sequence run on the tier's agy model) and legacy/pwsh/tests/antigravity.tests.ps1 (a target
run on agy, an agy reviewer, a fix round handed to agy).

`phasekit models` prints, for each target of the sequence, the model and effort it will run on
and why; it runs nothing, so the choice is checked there. The agy translation is checked through
what the fake agy records: calls.txt has its `--model` and `--mode` ("agy-<kind> <model>
<mode>"), settings.txt its `--settings` JSON. The fakes do not record the rest of the argv, so
the flags agy is not given (--permission-mode, --effort, --allowedTools and the rest) are pinned
in-process by antigravity.tests.ps1 only (docs/port-notes.md, 2.5).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from conftest import add_plan, git

pytestmark = pytest.mark.area("models")

HARD = ("### A.1 - Reconcile the tracker\n\n**Problem.** A race condition between restore and discard "
        "breaks an invariant and loses data.\n\n**Done when.** the race is gone.")
MECHANICAL = ("### A.1 - Refresh the README\n\n**Problem.** The README documentation and the screenshots "
              "are out of date.\n\n**Done when.** they match the code.")
TIERS = {"mechanical": "agy:gemini-3.8-flash-medium", "standard": "sonnet/high", "hard": "opus/max"}


def auto(phasekit, **env):
    return phasekit("auto", env={k: str(v) for k, v in env.items()})


def calls(phasekit) -> list[str]:
    text = phasekit.fake_file("calls.txt")
    return [] if text is None else text.splitlines()


def merged(repo: Path) -> bool:
    return "Merge branch" in git(repo, "log", "main", "--oneline")


def choice(phasekit) -> str:
    """The line `phasekit models` prints for A.1: target, model label, why."""
    r = phasekit("models")
    assert r.code == 0, r.output
    line = next((x for x in r.lines if x.strip().startswith("A.1 ")), None)
    assert line is not None, r.output
    return " ".join(line.split())


def settings_sent(phasekit) -> list[dict]:
    """Every --settings JSON the fake agy was given, in order."""
    text = phasekit.fake_file("settings.txt") or ""
    return [json.loads(line) for line in text.splitlines() if line.strip()]


# --- the tier a target runs on ------------------------------------------------------------


@pytest.mark.parametrize(("section", "label", "why"), [
    (HARD, "opus/max", "hard (auto: "),
    (MECHANICAL, "agy:gemini-3.8-flash-medium", "mechanical (auto: mentions readme, documentation, screenshots"),
    (None, "sonnet/high", "standard (auto: "),
])
def test_auto_tier_reads_the_tier_from_the_plan(empty_repo, phasekit, section, label, why):
    kwargs = {"section": section} if section else {}
    add_plan(empty_repo, {"autoTier": True, "tiers": TIERS}, **kwargs)
    line = choice(phasekit)
    assert line.startswith(f"A.1 {label} {why}"), line


def test_auto_tier_without_a_tier_table_raises_the_effort_of_a_hard_task(empty_repo, phasekit):
    add_plan(empty_repo, {"autoTier": True, "model": "opus"}, section=HARD)
    assert choice(phasekit).startswith("A.1 opus/xhigh hard (auto: "), choice(phasekit)


def test_auto_tier_without_a_tier_table_runs_a_mechanical_task_on_sonnet(empty_repo, phasekit):
    add_plan(empty_repo, {"autoTier": True, "model": "opus", "effort": "high"}, section=MECHANICAL)
    assert choice(phasekit).startswith("A.1 sonnet/medium mechanical (auto: "), choice(phasekit)


def test_without_auto_tier_the_default_model_runs(empty_repo, phasekit):
    add_plan(empty_repo, {"tiers": TIERS}, section=HARD)
    assert choice(phasekit) == "A.1 sonnet/medium default"


def test_a_tier_named_on_the_entry_applies_without_auto_tier(empty_repo, phasekit):
    add_plan(empty_repo, {"tiers": TIERS, "autoSequence": [{"target": "A.1", "tier": "hard"}]})
    assert choice(phasekit) == "A.1 opus/max hard (tier set on the entry)"


def test_the_entry_model_beats_its_tier(empty_repo, phasekit):
    add_plan(empty_repo, {"tiers": TIERS, "autoTier": True,
                          "autoSequence": [{"target": "A.1", "tier": "hard", "model": "haiku"}]}, section=HARD)
    assert choice(phasekit).startswith("A.1 haiku"), choice(phasekit)
    assert choice(phasekit).endswith("set on the entry"), choice(phasekit)


def test_the_entry_effort_applies_on_top_of_its_tier(empty_repo, phasekit):
    add_plan(empty_repo, {"tiers": TIERS, "autoSequence": [{"target": "A.1", "tier": "hard", "effort": "low"}]})
    assert choice(phasekit).startswith("A.1 opus/low hard"), choice(phasekit)


# --- settings refused before anything runs ------------------------------------------------


def test_an_unknown_tier_in_the_table_is_refused(empty_repo, phasekit):
    add_plan(empty_repo, {"tiers": {"trivial": "haiku"}})
    r = phasekit("models")
    assert r.code != 0
    assert "mechanical, standard and hard" in r.output, r.output


def test_an_unknown_tier_on_an_entry_is_refused(empty_repo, phasekit):
    add_plan(empty_repo, {"autoSequence": [{"target": "A.1", "tier": "trivial"}]})
    r = phasekit("models")
    assert r.code != 0
    assert "tier 'trivial'" in r.output, r.output


def test_a_malformed_limit_fallback_is_refused(empty_repo, phasekit):
    add_plan(empty_repo, {"limitFallback": ["opus xhigh"]})
    r = phasekit("models")
    assert r.code != 0
    assert '"limitFallback" has \'opus xhigh\'' in r.output, r.output


# --- a sequence on the tier's model -------------------------------------------------------


@pytest.mark.area("streams", "runs", "sequence")
def test_a_sequence_runs_the_target_on_its_auto_tier(empty_repo, phasekit, state):
    add_plan(empty_repo, {"autoTier": True, "tiers": {"mechanical": "agy:gemini-flash-fake"}},
             section=MECHANICAL, good=True)
    r = auto(phasekit)
    assert r.code == 0, r.output
    assert merged(empty_repo)
    assert calls(phasekit) == ["agy-run gemini-flash-fake "]
    assert any(re.search(r"agy:gemini-flash-fake \(mechanical \(auto: mentions", line)
               for line in state.journal()), state.journal()
    # agy does not load CLAUDE.md by itself, so the prompt points it there.
    assert "PROJECT INSTRUCTIONS" in phasekit.fake_file("prompts.txt")


# --- the agy backend (invariants 6 and 7) -------------------------------------------------


@pytest.mark.area("streams", "runs", "sequence")
def test_a_target_on_agy_runs_with_write_access_and_no_paid_credits(empty_repo, phasekit, state):
    add_plan(empty_repo, {"model": "agy:gemini-fake"}, good=True)
    r = auto(phasekit)
    assert r.code == 0, r.output
    assert merged(empty_repo)
    # The model without its agy: prefix, and no --mode: a run may write.
    assert calls(phasekit) == ["agy-run gemini-fake "]
    # Invariant 6: no paid credits unless agyCredits says so; a run gets no allow rule.
    assert settings_sent(phasekit) == [{"useG1Credits": False}]
    # The conversation is pinned with the backend's prefix, so a resume goes back to agy.
    assert (state.session("A.1") or "").startswith("agy:"), state.session("A.1")


@pytest.mark.area("streams", "runs", "sequence")
def test_agy_credits_are_used_only_when_the_config_says_so(empty_repo, phasekit):
    add_plan(empty_repo, {"model": "agy:gemini-fake", "agyCredits": True}, good=True)
    assert auto(phasekit).code == 0
    assert settings_sent(phasekit) == [{"useG1Credits": True}]


@pytest.mark.area("streams", "review", "runs", "sequence")
def test_an_agy_reviewer_runs_in_plan_mode_with_the_read_only_rule(empty_repo, phasekit):
    add_plan(empty_repo, {"review": True, "reviewModel": "agy:gemini-fake", "fixRounds": ["same"]})
    r = auto(phasekit, PK_REVIEWS="FAIL,PASS")
    assert r.code == 0, r.output
    assert merged(empty_repo)
    # Invariant 7: the reviewer is read-only - --mode plan - and so is its second look.
    assert calls(phasekit) == ["run sonnet medium", "agy-review gemini-fake plan",
                               "resume sonnet medium", "agy-review gemini-fake plan"]
    sent = settings_sent(phasekit)
    assert len(sent) == 2, sent
    for s in sent:
        assert s["useG1Credits"] is False
        rules = s["permissions"]["allow"]
        assert len(rules) == 1 and rules[0].startswith("command(regex:^git (diff|log|show|status|blame|"), rules
    assert "--- diff ---" in phasekit.fake_file("prompts.txt")


@pytest.mark.area("streams", "review", "runs", "sequence")
def test_a_fix_round_on_agy_starts_a_fresh_conversation_told_why(empty_repo, phasekit):
    add_plan(empty_repo, {"fixRounds": ["agy:gemini-fake"]})
    r = auto(phasekit)
    assert r.code == 0, r.output
    assert merged(empty_repo)
    # Another CLI cannot resume claude's conversation: it is handed the branch, with write access.
    assert calls(phasekit) == ["run sonnet medium", "agy-fresh gemini-fake "]
    assert settings_sent(phasekit) == [{"useG1Credits": False}]
    assert "phasekit ran the gates on your branch" in phasekit.fake_file("prompts.txt")
