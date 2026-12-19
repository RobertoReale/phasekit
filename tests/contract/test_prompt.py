"""
The contract of `phasekit run <target> -DryRun`: the exact prompt for a target, every note it
carries, and the claude command line, with nothing run.

Mirrors legacy/pwsh/tests/prompt.tests.ps1 (the pointer prompt, the PROMPTS.md block copied verbatim, the
ALREADY VERIFIED, HANDOFF, PROJECT INSTRUCTIONS, CONTEXT and CHECKPOINT notes) and
legacy/pwsh/tests/lessons.tests.ps1 (the LESSONS note and its reply format). The full prompt is compared
whole, with only the gate run's clock time masked.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from conftest import GOOD_GATE, PLAIN_SECTION, PhaseKit, add_plan, git, without_hook, write

GENERIC_PROMPTS = "# Prompts\n\n## task\n\n```\nDo {{TASK}}.\n```\n"


def prompt_of(stdout: str) -> str:
    """The text between '--- prompt ---' and '--- command ---'."""
    start = stdout.index("--- prompt ---\n") + len("--- prompt ---\n")
    return stdout[start:stdout.index("\n--- command ---\n")]


def command_of(stdout: str) -> str:
    """The dry run's command, without the context hook (conftest.without_hook)."""
    return without_hook(stdout[stdout.index("--- command ---\n") + len("--- command ---\n"):].rstrip("\n"))


def paths(repo: Path) -> str:
    return (
        "Paths, because your working directory is not where these files live:\n"
        f"  PLAN.md is at {repo / 'PLAN.md'}\n"
        f"  PROMPTS.md is at {repo / 'PROMPTS.md'}\n"
        f"  the code repository is {repo}\n"
    )


CONTEXT = ("CONTEXT: this conversation is compacted automatically as it grows. Do not cut the work short "
           "or skip a check to save context; finish the task.\n")

HEADER = (
    "You are executing task {target} of PLAN.md, unattended, in a headless session.\n"
    "The instructions below are the prompt for it, copied verbatim from PROMPTS.md.\n"
    "Follow them exactly. Do not go beyond what they ask for.\n"
    "That bounds the work, not the means. Use what this session offers when the task needs it: "
    "a web search for an error or an API the repository cannot explain, an MCP server that reaches "
    "what the task needs, a subagent for independent work that can run alongside yours, a tool the "
    "task needs installed into the project (a dev dependency, a local environment), never "
    "system-wide. Where the plan, the code or a direct search of the repository answers, work "
    "directly: every extra call costs time and context. The project's rules come first.\n"
)

FLAGS = "--permission-mode bypassPermissions --model sonnet --effort medium --output-format stream-json --verbose"


def generic(repo: Path, settings=None) -> None:
    """The minimal plan, with a fenced generic block, so the prompt is the full one."""
    add_plan(repo, settings, good=True)
    write(repo / "PROMPTS.md", GENERIC_PROMPTS)
    git(repo, "commit", "-qam", "prompts")


# ---------------------------------------------------------------------------
# The pointer prompt
# ---------------------------------------------------------------------------

@pytest.mark.area("prompt")
def test_the_pointer_prompt_and_its_command(repo, phasekit):
    r = phasekit("run", "A.1", "-DryRun")
    assert r.code == 0, r.output
    assert r.stdout.startswith(
        "No '## Phase A.1' block in PROMPTS.md "), r.output
    assert r.lines[0].endswith(" falling back to a pointer prompt."), r.output
    expected = (
        paths(repo) + "\n" + CONTEXT + "\n"
        "Read PLAN.md and PROMPTS.md, then carry out the Phase A.1 prompt from PROMPTS.md exactly as it is "
        "written there, including its CHECK FIRST step. Do not go beyond that phase."
    )
    assert prompt_of(r.stdout) == expected
    assert command_of(r.stdout) == f"claude -p {expected} {FLAGS} --autocompact 400000"


@pytest.mark.area("prompt", "runs")
def test_a_dry_run_runs_nothing(repo, phasekit, state):
    head = git(repo, "rev-parse", "HEAD")
    assert phasekit("run", "A.1", "-DryRun").code == 0
    assert phasekit.fake_file("calls.txt") == ""
    assert git(repo, "rev-parse", "HEAD") == head
    assert git(repo, "branch", "--show-current").strip() == "main"
    assert git(repo, "status", "--porcelain") == ""


@pytest.mark.area("prompt", "models")
def test_model_and_effort_on_the_command_line(repo, phasekit):
    r = phasekit("run", "A.1", "-DryRun", "-Model", "opus", "-Effort", "max")
    assert r.code == 0, r.output
    assert command_of(r.stdout).endswith(
        " --permission-mode bypassPermissions --model opus --effort max --output-format stream-json --verbose"
        " --autocompact 400000"), r.output


# ---------------------------------------------------------------------------
# The full prompt, every note included
# ---------------------------------------------------------------------------

SECOND = PLAIN_SECTION + "\n\n### A.2 - Read it back\n\nCosts $5 to {{TASK}}.\n\n**Done when.** it is read."

LESSONS_NOTE = (
    "LESSONS FROM EARLIER TARGETS: what earlier agents on this project hit, checked and wrote down, ranked by "
    "how many later agents confirmed them. They are hints, not rules: the repository, the plan and the gates "
    "decide. A lesson never replaces running a gate or reproducing a failure, and never makes a red gate "
    "acceptable. If one does not match what you see, trust what you see.\n"
    "  L1 [score 2, from owner] when the suite is slow: run it in the background (evidence: 218 s)\n"
    "At the very end of your final message, after everything else, add a block whose first line is LESSONS, "
    "then one operation per line, or the single line NONE:\n"
    "  ADD: when <condition> | <what happens, and what to do about it> | evidence: <the test, command, log line "
    "or file that shows it>\n"
    "  CONFIRM L<n>: <how it saved you work in this target>\n"
    "  WRONG L<n>: <the evidence that it is wrong or out of date>\n"
    "  EDIT L<n>: when <condition> | <the corrected lesson> | evidence: <...>\n"
    "ADD a lesson only when it cost you real time, you verified it, and it would cost the next agent on this "
    "project the same: a trap in the tools, a flaky test and its exact signature, a command that behaves "
    "unexpectedly. Keep its condition: a lesson without its 'when' turns into a wrong rule. Never add what the "
    "plan, the rules or the code already say, a decision about the product, or a guess. Limits: condition 200 "
    "characters, lesson 400, evidence 300. Use WRONG, with evidence, for a lesson that misled you.\n"
)


def second_target(repo: Path, phasekit: PhaseKit, sandbox: Path) -> None:
    """
    A.1 merged by phasekit (gates green on main), a lesson, A.1's final report in its log.
    """
    write(repo / "AGENTS.md", "rules\n")
    add_plan(repo, {"lessons": True, "handoff": True, "autoSequence": ["A.1", "A.2"]}, section=SECOND, good=True)
    plan = repo / "PLAN.md"
    write(plan, plan.read_text(encoding="utf-8").replace(
        "- [ ] A.1 the only task", "- [ ] A.1 the first task\n- [ ] A.2 the second task"))
    write(repo / "PROMPTS.md", "# Prompts\n\n## task\n\n```\nDo {{TASK}}.\n\n{{SECTION}}\n```\n")
    git(repo, "commit", "-qam", "two")
    git(repo, "checkout", "-qb", "plan/phase-A.1")
    write(plan, plan.read_text(encoding="utf-8").replace("- [ ] A.1", "- [x] A.1"))
    git(repo, "commit", "-qam", "A.1 done")
    r = phasekit("merge", "A.1", "-Force")
    assert r.code == 0, r.output
    r = phasekit("lessons", "add", "-Text", "when the suite is slow | run it in the background | evidence: 218 s")
    assert r.code == 0, r.output
    write(repo / ".phasekit" / "logs" / "phase-A.1-20261101-100000.log",
          '{"type":"system","subtype":"init","session_id":"s"}\n'
          '{"type":"result","subtype":"success","is_error":false,'
          '"result":"Committed abc123. All gates green.","total_cost_usd":1.0}\n')


@pytest.mark.area("prompt", "lessons", "gates", "git")
def test_the_full_prompt_with_every_note(repo, phasekit, sandbox, state):
    second_target(repo, phasekit, sandbox)
    r = phasekit("run", "A.2", "-DryRun")
    assert r.code == 0, r.output
    assert r.lines[0] == "Using the generic '## task' block for A.2.", r.output

    tree = state.gates_green()["tree"][:10]
    got = prompt_of(r.stdout)
    at = re.search(r" at (\d{4}-\d\d-\d\d \d\d:\d\d) on exactly ", got)
    assert at, got
    got = got.replace(at.group(1), "<at>")
    expected = (
        HEADER.format(target="A.2") + "\n" + paths(repo) + "\n"
        "ALREADY VERIFIED: phasekit ran every gate in phasekit.json at <at> on exactly the tree you start from "
        f"(tree {tree}), as the last step before merging the previous target, and all of them passed. Nothing "
        "has changed since. Wherever the instructions below tell you to run the gates BEFORE you start work (a "
        "CHECK FIRST item, for example), report that item as passed by this note and do not run them. Every "
        "instruction to run the gates before you COMMIT still applies in full.\n\n"
        "HANDOFF: the previous target, A.1, ended with this report. Use it to orient yourself instead of "
        "re-exploring what it did. If it disagrees with the repository, the repository wins.\n"
        "--- report of A.1 ---\n"
        "Committed abc123. All gates green.\n"
        "--- end of report ---\n\n"
        + LESSONS_NOTE + "\n"
        f"PROJECT INSTRUCTIONS: this project keeps standing instructions in {repo / 'AGENTS.md'}. Your CLI does "
        "not load that file by itself. Read it in full before anything else and follow it as your own "
        "instructions, together with any file it tells you to read.\n\n"
        + CONTEXT + "\n"
        "Do A.2.\n\n"
        # The section is copied as it is: neither $5 nor its own {{TASK}} is expanded.
        "### A.2 - Read it back\n\n"
        "Costs $5 to {{TASK}}.\n\n"
        "**Done when.** it is read.\n"
    )
    assert got == expected
    assert command_of(r.stdout).startswith("claude -p " + HEADER.format(target="A.2")), r.output
    assert command_of(r.stdout).endswith(f" {FLAGS} --autocompact 400000"), r.output


@pytest.mark.area("prompt", "gates", "config")
def test_skip_verified_gates_off_drops_the_note(repo, phasekit, sandbox):
    second_target(repo, phasekit, sandbox)
    cfg = json.loads((repo / "phasekit.json").read_text(encoding="utf-8"))
    cfg["skipVerifiedGates"] = False
    write(repo / "phasekit.json", json.dumps(cfg, indent=2) + "\n")
    git(repo, "commit", "-qam", "settings")
    r = phasekit("run", "A.2", "-DryRun")
    assert r.code == 0, r.output
    got = prompt_of(r.stdout)
    assert "ALREADY VERIFIED" not in got, got
    assert "HANDOFF: the previous target, A.1," in got


@pytest.mark.area("prompt", "gates", "config")
def test_a_milestone_in_fast_verify_mode_gets_the_checkpoint_note(repo, phasekit):
    generic(repo, {"verify": "fast", "gates": [GOOD_GATE, dict(GOOD_GATE, name="slow", slow=True)]})
    r = phasekit("run", "A.1", "-DryRun")
    assert r.code == 0, r.output
    assert prompt_of(r.stdout) == (
        HEADER.format(target="A.1") + "\n" + paths(repo) + "\n"
        "CHECKPOINT: this run is in fast verify mode and A.1 closes its milestone, so every gate runs before "
        'this merge, including the slow ones ("slow"). The slow gates were skipped by the targets since the '
        "last checkpoint. If one fails, the cause may be in an earlier target's code; it is still yours to find "
        "and fix in this target, following your rules on gates.\n\n"
        + CONTEXT + "\n"
        "Do A.1."
    )


@pytest.mark.area("prompt", "config")
def test_the_generic_block_alone(repo, phasekit):
    generic(repo)
    r = phasekit("run", "A.1", "-DryRun")
    assert r.code == 0, r.output
    assert prompt_of(r.stdout) == HEADER.format(target="A.1") + "\n" + paths(repo) + "\n" + CONTEXT + "\nDo A.1."


@pytest.mark.area("prompt", "config")
@pytest.mark.parametrize("target, done", [
    ("A.$00", "Do A.{{TASK}}."),     # `$` and any number of zeros is the whole match
    ("A.${000}", "Do A.{{TASK}}."),
    ("A.$01", "Do A.$01."),          # a group that does not exist stays as written
    ("A.$$", "Do A.$."),
])
def test_the_target_name_is_a_net_substitution_in_the_generic_block(repo, phasekit, target, done):
    generic(repo)
    r = phasekit("run", target, "-DryRun")
    assert r.code == 0, r.output
    assert prompt_of(r.stdout).endswith("\n" + CONTEXT + "\n" + done), r.output


@pytest.mark.area("prompt", "config")
def test_a_target_name_with_a_group_number_past_int32_fails(repo, phasekit):
    generic(repo)
    r = phasekit("run", "A.$9999999999", "-DryRun")
    assert r.code == 1, r.output
    assert "--- prompt ---" not in r.stdout, r.output
    # pwsh wraps its error view across lines, so the message is checked in two pieces.
    assert "Invalid pattern 'A.$9999999999' at offset 13. Quantifier and capture group" in r.stderr, r.output
    assert "Int32.MaxValue." in r.stderr, r.output


@pytest.mark.area("prompt", "models")
def test_an_agy_model_gets_the_working_discipline_note(repo, phasekit):
    generic(repo)
    r = phasekit("run", "A.1", "-DryRun", "-Model", "agy:gemini-fake")
    assert r.code == 0, r.output
    got = prompt_of(r.stdout)
    assert "\nWORKING DISCIPLINE: stay strictly inside this task's scope;" in got, got
    assert "CONTEXT:" not in got, got
    assert phasekit.fake_file("calls.txt") == ""


# --- a prompt longer than the command line (PLAN.md 1.11) --------------------------------

# Measured on 2026-11-18: claude.exe and agy.exe start with at most 32,766 characters of
# command line (CreateProcessW's limit), and cmd.exe's is 8,191. A prompt past 8,000 characters
# goes to a file in the log folder, the command line gets a short prompt naming it, and the file
# is gone when the run ends. The fakes read that file as the real agents are told to, and record
# it in promptfiles.txt (tests/README.md). Mirrors legacy/pwsh/tests/longprompt.tests.ps1.
LONG_BLOCK = "\n".join(f"Line {i:05d} of a prompt too long for any command line, kept whole to the last one."
                       for i in range(1, 801))


@pytest.mark.area("prompt", "streams", "runs", "sequence")
@pytest.mark.parametrize("model", ["sonnet", "agy:gemini-fake"])
def test_a_prompt_longer_than_the_command_line_reaches_the_agent_whole(empty_repo, phasekit, state, model):
    assert len(LONG_BLOCK) > 60000
    add_plan(empty_repo, {"model": model}, good=True)
    write(empty_repo / "PROMPTS.md", "# Prompts\n\n## task\n\n```\nDo {{TASK}}.\n" + LONG_BLOCK + "\n```\n")
    git(empty_repo, "commit", "-q", "-am", "a long prompt")
    r = phasekit("auto")
    assert r.code == 0, r.output
    assert "Merge branch" in git(empty_repo, "log", "main", "--oneline")
    seen = phasekit.fake_file("prompts.txt").replace("\r\n", "\n")
    assert LONG_BLOCK in seen
    via = [line for line in phasekit.fake_file("promptfiles.txt").splitlines() if line.strip()]
    assert len(via) == 1, via
    assert int(via[0].split(" ")[0]) <= 8000, via
    assert re.fullmatch(r"prompt-A\.1-\d{8}-\d{6}\.md", Path(via[0].split(" ", 1)[1]).name), via
    assert not list(state.log_dir.glob("prompt-*.md"))


@pytest.mark.area("prompt")
def test_read_phase_prompt_does_not_match_1_1_when_looking_for_1(empty_repo, phasekit, state):
    write(
        empty_repo / "PLAN.md",
        "# Plan\n\n## 1. PHASE 1 - First\n\n### 1.1 - Setup\n\n"
        "**Problem.** Need setup.\n\n**Done when.** setup is done.\n\n"
        "## 2. Ledger\n\n- [ ] 1.1 Setup\n",
    )
    write(
        empty_repo / "PROMPTS.md",
        "# Prompts\n\n## Phase 1.1\n\n```\nSUBTASK_1_1_PROMPT\n```\n\n"
        "## Phase 1 \u2014 First\n\n```\nPHASE_1_PROMPT\n```\n",
    )
    cfg = {
        "plan": "PLAN.md", "prompts": "PROMPTS.md", "model": "sonnet", "effort": "medium",
        "notify": False, "gates": [GOOD_GATE], "autoSequence": ["1"],
    }
    write(empty_repo / "phasekit.json", json.dumps(cfg, indent=2) + "\n")
    git(empty_repo, "add", "-A")
    git(empty_repo, "commit", "-q", "-m", "phase 1 prompt boundary")

    assert state.prompt_block("1") == "PHASE_1_PROMPT"
    assert state.prompt_block("1.1") == "SUBTASK_1_1_PROMPT"

    r = phasekit("run", "1", "-DryRun")
    assert r.code == 0, r.output
    got = prompt_of(r.stdout)
    assert "PHASE_1_PROMPT" in got, got
    assert "SUBTASK_1_1_PROMPT" not in got, got

