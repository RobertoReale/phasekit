"""
The contract of `phasekit lint`: every error and warning class of Test-PlanLint, the line each
one prints, the summary and the exit code.

Mirrors legacy/pwsh/tests/lint.tests.ps1 (the plan, the sequence, the gates, the same heading twice, the
references of 1.10, a plan in another language) through the command instead of the function.
One class is left out: "<models> need the Antigravity CLI (agy), which is not installed" cannot
be reached, because the harness puts the fake agy first on PATH for every call and refuses a call
where agy would not resolve to it (invariant 5); docs/port-notes.md records the gap.

A finding prints as "  LEVEL    where                    message" (Write-LintFindings).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

import pytest

from conftest import GOOD_GATE, PLAIN_SECTION, git, write

GENERIC_PROMPTS = "# Prompts\n\n## task\n\n```\nDo {{TASK}}.\n```\n"


def finding(level: str, where: str, message: str) -> str:
    return "  {0:<7}  {1:<24} {2}".format(level.upper(), where, message)


def make(repo: Path, section: str = PLAIN_SECTION, ledger: str = "- [ ] A.1 the only task",
         settings: Mapping[str, Any] | None = None, prompts: str | None = GENERIC_PROMPTS) -> Path:
    """Rewrite the `repo` fixture's plan: its section(s), its ledger, its settings (None drops a key)."""
    write(repo / "PLAN.md", f"# Plan\n\n## 1. PHASE A - Only\n\n{section}\n\n## 2. Ledger\n\n{ledger}\n")
    if prompts is not None:
        write(repo / "PROMPTS.md", prompts)
    cfg = json.loads((repo / "phasekit.json").read_text(encoding="utf-8"))
    for k, v in (settings or {}).items():
        if v is None:
            cfg.pop(k, None)
        else:
            cfg[k] = v
    write(repo / "phasekit.json", json.dumps(cfg, indent=2) + "\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "plan")
    return repo


def lint_findings(result) -> list[str]:
    return [l for l in result.lines if l.startswith(("  ERROR  ", "  WARNING  "))]


# ---------------------------------------------------------------------------
# A clean plan, and the summaries
# ---------------------------------------------------------------------------

@pytest.mark.area("plan")
def test_a_clean_plan_checks_out(repo, phasekit):
    make(repo)
    r = phasekit("lint")
    assert r.code == 0, r.output
    assert lint_findings(r) == [], r.output
    assert "  The plan checks out: 1 task(s), 0 warning(s)." in r.lines


@pytest.mark.area("plan", "prompt")
def test_a_task_without_a_prompt_block_is_a_warning(repo, phasekit):
    r = phasekit("lint")
    assert r.code == 0, r.output
    assert lint_findings(r) == [finding(
        "warning", "PROMPTS.md",
        "no prompt block for A.1 (neither '## Phase A.1' nor a generic '## task'): it would get a bare pointer prompt")]
    assert "  The plan checks out: 1 task(s), 1 warning(s)." in r.lines


@pytest.mark.area("plan")
def test_errors_fail_the_lint_with_a_count(repo, phasekit):
    make(repo, settings={"gates": [{"name": "tests", "run": "echo replace me"}], "autoSequence": None})
    r = phasekit("lint")
    assert r.code == 1, r.output
    assert "  1 error(s), 1 warning(s). Fix the errors before running the plan." in r.lines


# ---------------------------------------------------------------------------
# The files
# ---------------------------------------------------------------------------

@pytest.mark.area("plan", "config")
def test_a_missing_plan_file_is_the_only_finding(repo, phasekit):
    make(repo, settings={"plan": "docs/PLAN.md"})
    r = phasekit("lint")
    assert r.code == 1, r.output
    found = lint_findings(r)
    assert len(found) == 1, r.output
    assert found[0].startswith(finding("error", "PLAN.md", "the plan file does not exist: ")), r.output
    assert found[0].endswith("PLAN.md")


@pytest.mark.area("plan", "config")
def test_a_missing_prompts_file_is_an_error(repo, phasekit):
    make(repo, settings={"prompts": "NOPE.md"})
    r = phasekit("lint")
    assert r.code == 1, r.output
    assert any(l.startswith(finding("error", "NOPE.md", "the prompts file does not exist: ")) and l.endswith("NOPE.md")
               for l in r.lines), r.output


# ---------------------------------------------------------------------------
# Sections and the ledger
# ---------------------------------------------------------------------------

@pytest.mark.area("plan")
def test_the_same_heading_twice_names_both_lines(repo, phasekit):
    make(repo, section=PLAIN_SECTION + "\n\n### A.1 - Again\n\n**Done when.** twice.")
    r = phasekit("lint")
    assert r.code == 1, r.output
    assert finding("error", "PLAN.md line 11",
                   "### A.1 is the heading of 2 sections (lines 5, 11): only the first is read, so task A.1 "
                   "would get the text of line 5. Renumber the others") in r.lines, r.output


@pytest.mark.area("plan")
def test_a_ledger_row_twice_is_an_error(repo, phasekit):
    make(repo, ledger="- [ ] A.1 the only task\n- [ ] A.1 the only task")
    r = phasekit("lint")
    assert r.code == 1, r.output
    assert finding("error", "PLAN.md line 14", "ledger row A.1 appears twice") in r.lines, r.output


@pytest.mark.area("plan")
def test_a_plan_without_ledger_rows_is_an_error(repo, phasekit):
    make(repo, ledger="Nothing yet.", settings={"autoSequence": None})
    r = phasekit("lint")
    assert r.code == 1, r.output
    assert finding("error", "PLAN.md",
                   'no ledger rows ("- [ ] <id> <title>"): nothing records what is done') in r.lines, r.output


@pytest.mark.area("plan")
def test_a_ledger_row_without_a_section_is_an_error(repo, phasekit):
    make(repo, ledger="- [ ] A.1 the only task\n- [ ] A.2 the lost task", settings={"autoSequence": ["A"]})
    r = phasekit("lint")
    assert r.code == 1, r.output
    assert finding("error", "PLAN.md",
                   "ledger row A.2 has no task section (### A.2 - <title>): the agent would get no instructions") in r.lines


@pytest.mark.area("plan")
def test_a_task_section_without_a_ledger_row_is_an_error_a_chapter_is_not(repo, phasekit):
    section = (PLAIN_SECTION + "\n\n### A.2 - Forgotten\n\n**Done when.** it is listed."
               "\n\n### A.3 - A chapter\n\nJust prose, no labels.")
    make(repo, section=section)
    r = phasekit("lint")
    assert r.code == 1, r.output
    assert finding("error", "PLAN.md line 11",
                   "task A.2 has no ledger row (- [ ] A.2 <title>): nothing would record it as done") in r.lines
    assert "A.3" not in r.output


@pytest.mark.area("plan")
def test_a_task_without_done_when_is_an_error(repo, phasekit):
    make(repo, section="### A.1 - Add a setting\n\n**Problem.** Users want to choose the interval.")
    r = phasekit("lint")
    assert r.code == 1, r.output
    assert finding("error", "PLAN.md line 5", "task A.1 has no 'Done when' section") in r.lines, r.output


@pytest.mark.area("plan", "config")
def test_plan_sections_names_the_plans_own_labels(repo, phasekit):
    italian = PLAIN_SECTION.replace("**Done when.**", "**Fatto quando.**")
    make(repo, section=italian)
    r = phasekit("lint")
    assert finding("error", "PLAN.md line 5", "task A.1 has no 'Done when' section") in r.lines, r.output

    make(repo, section=italian, settings={"planSections": ["Fatto quando"]})
    r = phasekit("lint")
    assert r.code == 0, r.output
    assert lint_findings(r) == [], r.output

    make(repo, section=italian, settings={"planSections": ["Fatto quando", "Problem", "Risk"]})
    r = phasekit("lint")
    assert finding("error", "PLAN.md line 5", "task A.1 has no 'Risk' section") in r.lines, r.output


# ---------------------------------------------------------------------------
# The sequence
# ---------------------------------------------------------------------------

@pytest.mark.area("plan", "sequence")
def test_no_auto_sequence_is_a_warning(repo, phasekit):
    make(repo, settings={"autoSequence": None})
    r = phasekit("lint")
    assert r.code == 0, r.output
    assert finding("warning", "phasekit.json",
                   "no autoSequence: `phasekit auto` has nothing to walk unless given -Targets") in r.lines, r.output


@pytest.mark.area("plan", "sequence")
def test_a_broken_sequence_entry_is_an_error(repo, phasekit):
    make(repo, settings={"autoSequence": [{"model": "opus"}]})
    r = phasekit("lint")
    assert r.code == 1, r.output
    assert any(l.startswith(finding("error", "phasekit.json", "")) for l in r.lines), r.output


@pytest.mark.area("plan", "sequence")
def test_a_target_listed_twice_is_an_error(repo, phasekit):
    make(repo, settings={"autoSequence": ["A.1", "A.1"]})
    r = phasekit("lint")
    assert r.code == 1, r.output
    assert finding("error", "phasekit.json", "autoSequence lists A.1 twice") in r.lines, r.output


@pytest.mark.area("plan", "sequence")
def test_a_target_without_a_ledger_row_is_an_error(repo, phasekit):
    make(repo, settings={"autoSequence": ["A.1", "B.7"]})
    r = phasekit("lint")
    assert r.code == 1, r.output
    assert finding("error", "phasekit.json", "autoSequence names B.7, which has no ledger row in PLAN.md") in r.lines


@pytest.mark.area("plan", "sequence")
def test_a_task_the_sequence_never_reaches_is_an_error_unless_ticked_or_in_a_phase(repo, phasekit):
    section = PLAIN_SECTION + "\n\n### A.2 - More\n\n**Done when.** more."
    make(repo, section=section, ledger="- [ ] A.1 the first\n- [ ] A.2 the second")
    r = phasekit("lint")
    assert r.code == 1, r.output
    assert finding("error", "phasekit.json", "task A.2 is not done and autoSequence never reaches it") in r.lines

    make(repo, section=section, ledger="- [ ] A.1 the first\n- [x] A.2 the second")
    assert phasekit("lint").code == 0

    make(repo, section=section, ledger="- [ ] A.1 the first\n- [ ] A.2 the second", settings={"autoSequence": ["A"]})
    r = phasekit("lint")
    assert r.code == 0, r.output


# ---------------------------------------------------------------------------
# The gates
# ---------------------------------------------------------------------------

@pytest.mark.area("plan", "gates")
def test_no_gates_is_a_warning(repo, phasekit):
    make(repo, settings={"gates": []})
    r = phasekit("lint")
    assert r.code == 0, r.output
    assert finding("warning", "phasekit.json", "no gates: nothing checks the work before a merge") in r.lines


@pytest.mark.area("plan", "gates")
def test_a_gate_without_a_name_or_a_command_is_an_error(repo, phasekit):
    make(repo, settings={"gates": [{"name": "half"}]})
    r = phasekit("lint")
    assert r.code == 1, r.output
    assert finding("error", "phasekit.json", 'a gate has no name or no run command: {"name":"half"}') in r.lines


@pytest.mark.area("plan", "gates")
def test_the_templates_placeholder_gate_is_an_error(repo, phasekit):
    make(repo, settings={"gates": [{"name": "tests", "run": "echo replace me"}]})
    r = phasekit("lint")
    assert r.code == 1, r.output
    assert finding("error", "phasekit.json", "gate 'tests' is still the template's placeholder") in r.lines


@pytest.mark.area("plan", "gates")
def test_a_gate_in_a_missing_directory_is_a_warning(repo, phasekit):
    make(repo, settings={"gates": [dict(GOOD_GATE, cwd="build")]})
    r = phasekit("lint")
    assert r.code == 0, r.output
    assert finding("warning", "phasekit.json", "gate 'good' runs in build, which does not exist yet") in r.lines


@pytest.mark.area("plan", "config")
def test_keys_phasekit_does_not_read_as_written_are_warnings(repo, phasekit):
    make(repo, settings={
        "reveiw": True, "Notify": False, "requireCleanTree": "false", "$schema": "./phasekit.schema.json",
        "usageLimit": {"waitMinutes": 20, "waitMinute": 5},
        "gates": [dict(GOOD_GATE, timeoutMinute=10)],
    })
    r = phasekit("lint")
    assert r.code == 0, r.output
    for message in (
        '"reveiw" is not a setting phasekit reads, so it changes nothing - did you mean "review"?',
        '"Notify" is not a setting phasekit reads, so it changes nothing - did you mean "notify"?',
        '"requireCleanTree" is the text "false", which counts as true: write true or false, without quotes',
        'usageLimit "waitMinute" is not a setting phasekit reads, so it changes nothing'
        ' - did you mean "waitMinutes"?',
        "gate 'good' \"timeoutMinute\" is not a setting phasekit reads, so it changes nothing"
        ' - did you mean "timeoutMinutes"?',
    ):
        assert finding("warning", "phasekit.json", message) in r.lines, r.output
    assert not any("$schema" in line for line in r.lines), r.output
    assert "  The plan checks out: 1 task(s), 5 warning(s)." in r.lines, r.output


# ---------------------------------------------------------------------------
# References (1.10)
# ---------------------------------------------------------------------------

REF_SECTION = (
    "### A.1 - Add a setting\n\n"
    "**Problem.** Users want it, and `Get-Prose` before the label is not a reference.\n\n"
    "**Change.** Reuse what is there. Reference: `Get-Thing`, `Get-Missing`,\n"
    "`src/lib.ps1`, `src/gone.ps1`, `src/*.ps1`.\n\n"
    "Not in that paragraph: `Get-Later`.\n\n"
    "We talk about the label `Reference:` here: `Get-Quoted`.\n\n"
    "Reference, in the\nCLI: `Get-Cli`.\n\n"
    "**Done when.** the setting is stored and read."
)


def with_code(repo: Path) -> Path:
    write(repo / "src" / "lib.ps1", "function Get-Thing { 'Get-ThingElse' }\n")
    return repo


def cited(result) -> list[str]:
    return [l for l in lint_findings(result) if " cites " in l]


@pytest.mark.area("plan", "config")
def test_references_the_code_lacks_are_warnings_on_their_line(repo, phasekit):
    make(with_code(repo), section=REF_SECTION)
    r = phasekit("lint")
    assert r.code == 0, r.output
    tail = "(fine only if an earlier task creates it)"
    assert cited(r) == [
        finding("warning", "PLAN.md line 9", f"task A.1 cites `Get-Missing`, which git grep -F -w finds nowhere in {repo} {tail}"),
        finding("warning", "PLAN.md line 10", f"task A.1 cites src/gone.ps1, which does not exist in {repo} {tail}"),
        finding("warning", "PLAN.md line 17", f"task A.1 cites `Get-Cli`, which git grep -F -w finds nowhere in {repo} {tail}"),
    ], r.output
    assert "  The plan checks out: 1 task(s), 3 warning(s)." in r.lines


@pytest.mark.area("plan", "config")
def test_a_missing_name_marks_every_spelling_the_plan_cites_it_under(repo, phasekit):
    # git grep is case-sensitive, so `get-thing` is missing while `Get-Thing` is found; the
    # table of missing names is case-insensitive, so both citations are warned about.
    section = REF_SECTION.replace("`Get-Missing`,", "`get-thing`,").replace("Reference, in the\nCLI: `Get-Cli`.\n\n", "")
    make(with_code(repo), section=section)
    r = phasekit("lint")
    assert r.code == 0, r.output
    names = [l.split(" cites ", 1)[1].split(",", 1)[0] for l in cited(r)]
    assert names == ["`Get-Thing`", "`get-thing`", "src/gone.ps1"], r.output


@pytest.mark.area("plan", "config")
def test_plan_reference_label_names_the_plans_own_label_and_empty_turns_it_off(repo, phasekit):
    make(with_code(repo), section=REF_SECTION.replace("Reference: ", "Riferimento: "),
         settings={"planReferenceLabel": "Riferimento:"})
    found = cited(phasekit("lint"))
    assert [("Get-Missing" in l, "Get-Cli" in l) for l in found].count((True, False)) == 1, found
    assert not any("Get-Cli" in l for l in found), found

    make(repo, section=REF_SECTION, settings={"planReferenceLabel": ""})
    r = phasekit("lint")
    assert cited(r) == [], r.output


@pytest.mark.area("plan", "config")
def test_references_outside_a_git_repository_are_one_warning(repo, sandbox, phasekit):
    plain = sandbox / "plain"
    plain.mkdir()
    make(repo, section=REF_SECTION, settings={"codeDir": "../plain"})
    r = phasekit("lint")
    assert r.code == 0, r.output
    found = lint_findings(r)
    # Paths are still checked against codeDir; only the names, which need git grep, are not.
    assert not any("`Get-" in l for l in found), r.output
    assert any(" cites src/gone.ps1, which does not exist in " + str(plain) in l for l in found), r.output
    assert len([l for l in found if l.startswith(finding(
        "warning", "PLAN.md", f"the names the tasks cite as references were not checked: git grep failed in {plain}: "))]) == 1, r.output


@pytest.mark.area("plan", "config")
def test_a_broken_config_is_one_error(repo, phasekit):
    write(repo / "phasekit.json", json.dumps({"verify": "sometimes"}))
    r = phasekit("lint")
    assert r.code == 1, r.output
    assert finding("error", "phasekit.json",
                   "phasekit.json: \"verify\" is 'sometimes'. It must be \"full\" or \"fast\".") in r.lines, r.output


@pytest.mark.area("plan")
def test_lint_changes_nothing(repo, phasekit):
    before = git(repo, "status", "--porcelain")
    head = git(repo, "rev-parse", "HEAD")
    phasekit("lint")
    assert git(repo, "status", "--porcelain") == before
    assert git(repo, "rev-parse", "HEAD") == head


@pytest.mark.area("plan")
def test_fenced_code_blocks_do_not_truncate_task_sections_or_trigger_headings(repo, phasekit):
    section = (
        "### A.1 - Add a setting\n\n"
        "**Problem.** Users want to choose the interval.\n\n"
        "```bash\n"
        "# A bash comment that must not end the section\n"
        "### A.1 - Not a duplicate heading\n"
        "- [ ] A.1 Not a duplicate ledger row\n"
        "```\n\n"
        "~~~~markdown\n"
        "```\n"
        "## Inside a 4-tilde fence\n"
        "```\n"
        "~~~~\n\n"
        "**Done when.** the setting is stored and read."
    )
    make(repo, section=section)
    r = phasekit("lint")
    assert r.code == 0, r.output
    assert lint_findings(r) == [], r.output

    steps = phasekit("steps", "A.1")
    assert steps.code == 0, steps.output
    assert "  **Done when.** the setting is stored and read." in steps.lines, steps.output




# ---------------------------------------------------------------------------
# A Change that may give up, and a Done when that does not say so
# ---------------------------------------------------------------------------

def reviewed(change: str, done: str) -> str:
    return f"### A.1 - Review\n\n**Problem.** It gives up after 3 tries.\n\n**Change.** {change}\n\n**Done when.** {done}"


# The task of 2026-12-24: it stopped after its rounds, was merged, and its Done when was false.
ROUNDS = ("Run up to three review rounds, fixing between them. Stop at the first PASS, or after 3 rounds,\n"
          "reporting what is left.")
GIVES_UP = ("task A.1 may give up (\"{0}\") but its 'Done when' does not say what happens then: "
            "add an \"or\" branch to it, or have the task stop and ask")


@pytest.mark.area("plan")
@pytest.mark.parametrize("change,done,clause", [
    (ROUNDS, "the last review of each course is PASS with no blocker or major open.", "after 3 rounds"),
    ("Fix it; after at most five more attempts, give up.", "it passes.", "after at most five more attempts"),
    ("Try the new API. If it is not there, stop and report.", "the API answers.", "stop and report"),
])
def test_a_task_that_may_give_up_without_saying_so_is_a_warning(repo, phasekit, change, done, clause):
    make(repo, section=reviewed(change, done))
    r = phasekit("lint")
    assert r.code == 0, r.output
    assert lint_findings(r) == [finding("warning", "PLAN.md line 5", GIVES_UP.format(clause))], r.output


@pytest.mark.area("plan")
@pytest.mark.parametrize("change,done", [
    (ROUNDS, "the last review is PASS, or three rounds were held and report.md lists what is left."),
    (ROUNDS, "every round is in report.md."),
    ("Retry a request after 3 attempts with a longer wait.", "the request is retried."),
    ("Rename the setting.", "the setting is renamed."),
])
def test_a_give_up_that_the_done_when_covers_is_fine(repo, phasekit, change, done):
    make(repo, section=reviewed(change, done))
    r = phasekit("lint")
    assert r.code == 0, r.output
    assert lint_findings(r) == [], r.output


@pytest.mark.area("plan")
def test_a_task_already_done_is_not_asked_how_it_gives_up(repo, phasekit):
    make(repo, section=reviewed(ROUNDS, "the last review is PASS."), ledger="- [x] A.1 the only task")
    r = phasekit("lint")
    assert lint_findings(r) == [], r.output
