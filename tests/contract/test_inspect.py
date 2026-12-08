"""
The contract of the commands that read the plan and change nothing: `steps`, `status`, `check`,
`models`, `version` and `help`.

Mirrors tests/version.tests.ps1 (the version line), tests/models.tests.ps1 (the models table and
its sources: the entry's model, its tier, autoTier, the defaults) and the merge preconditions of
Test-PhaseReady that `check` reports. Lines with an em dash are matched around it: captured on
Windows, pwsh writes it as "-" (docs/port-notes.md).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from conftest import PLAIN_SECTION, git, init_repo, write


def set_config(repo: Path, **settings) -> None:
    cfg = json.loads((repo / "phasekit.json").read_text(encoding="utf-8"))
    cfg.update(settings)
    write(repo / "phasekit.json", json.dumps(cfg, indent=2) + "\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "settings")


def tick(repo: Path, task: str = "A.1") -> None:
    plan = repo / "PLAN.md"
    write(plan, plan.read_text(encoding="utf-8").replace(f"- [ ] {task} ", f"- [x] {task} "))


# ---------------------------------------------------------------------------
# steps
# ---------------------------------------------------------------------------

@pytest.mark.area("plan", "sequence")
def test_steps_lists_the_sequence_with_its_ledger_boxes(repo, phasekit):
    r = phasekit("steps")
    assert r.code == 0, r.output
    assert any(l.startswith("  phasekit  repo") and l.endswith("the plan, step by step") for l in r.lines), r.output
    assert any(re.fullmatch(r"  PHASE A  Only\s+0/1", l) for l in r.lines), r.output
    assert "    [ ] A.1   the only task" in r.lines
    assert "           Problem. Users want to choose the interval." in r.lines
    assert "  [x] landed   [>] running   [!] quiet   [ ] not started" in r.lines
    assert "  One target in full:  phasekit steps G.2" in r.lines

    tick(repo)
    r = phasekit("steps")
    assert "    [x] A.1   the only task" in r.lines, r.output
    assert any(re.fullmatch(r"  PHASE A  Only\s+1/1", l) for l in r.lines), r.output


@pytest.mark.area("plan", "sequence")
def test_steps_with_a_target_prints_its_section(repo, phasekit):
    r = phasekit("steps", "A.1")
    assert r.code == 0, r.output
    lines = r.lines
    assert "  A.1  Add a setting" in lines, r.output
    assert "  queued" in lines
    at = lines.index("  **Problem.** Users want to choose the interval.")
    assert [l.strip() for l in lines[at + 1:at + 2]] == [""], r.output
    assert lines[at + 2:at + 3] == ["  **Done when.** the setting is stored and read."], r.output


@pytest.mark.area("plan", "sequence")
def test_steps_with_a_target_outside_the_sequence(repo, phasekit):
    r = phasekit("steps", "Z.9")
    assert r.code == 0, r.output
    assert "  Nothing in the sequence matches 'Z.9'." in r.lines, r.output


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------

@pytest.mark.area("plan", "git", "config")
def test_status_reports_the_repository_and_the_ledger(repo, phasekit):
    r = phasekit("status")
    assert r.code == 0, r.output
    lines = r.lines
    assert any(l.strip().endswith("phasekit.json") for l in lines), r.output
    assert f"  Code repo : {repo}" in lines, r.output
    assert "  Branch    : main" in lines
    assert "  Account   : (environment)  (from CLAUDE_CONFIG_DIR)" in lines
    assert "  Tree      : clean" in lines
    assert "  Ledger    : 0 of 1 tasks ticked" in lines
    assert "              [ ] A.1 the only task" in lines
    assert "  How far along, and how much longer:  phasekit dashboard" in lines


@pytest.mark.area("plan", "git", "config")
def test_status_follows_the_tree_and_the_branch(repo, phasekit):
    git(repo, "checkout", "-qb", "plan/phase-A")
    tick(repo)
    r = phasekit("status")
    assert "  Branch    : plan/phase-A" in r.lines, r.output
    assert "  Ledger    : 1 of 1 tasks ticked" in r.lines, r.output
    assert not any(l.startswith("  Tree      : clean") for l in r.lines), r.output


@pytest.mark.area("plan", "git", "config")
def test_status_names_the_code_dir(repo, sandbox, phasekit):
    code = init_repo(sandbox / "code")
    set_config(repo, codeDir="../code")
    r = phasekit("status")
    assert r.code == 0, r.output
    assert f"  Code repo : {code}" in r.lines, r.output


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------

@pytest.mark.area("git", "plan")
def test_check_needs_a_phase(repo, phasekit):
    r = phasekit("check")
    assert r.code == 1, r.output
    assert "Which phase? e.g.  phasekit check 0" in r.output


@pytest.mark.area("git", "plan")
def test_check_reports_every_merge_precondition(repo, phasekit):
    r = phasekit("check", "A")
    assert r.code == 1, r.output
    assert [l for l in r.lines if l.strip()] == ["  BLOCKED  branch plan/phase-A does not exist"], r.output

    git(repo, "branch", "plan/phase-A")
    write(repo / "scratch.txt", "left behind\n")
    r = phasekit("check", "A")
    assert r.code == 1, r.output
    blocked = [l for l in r.lines if l.strip()]
    assert len(blocked) == 4, r.output
    assert blocked[0] == "  BLOCKED  not on plan/phase-A (currently on main)"
    assert blocked[1].startswith("  BLOCKED  1 uncommitted change(s) ") and blocked[1].endswith(
        "a task ended without committing"), r.output
    assert blocked[2] == "  BLOCKED  the branch has no commits on it"
    assert blocked[3] == "  BLOCKED  1 task(s) in this phase not ticked: A.1 the only task"


@pytest.mark.area("git", "plan")
def test_check_passes_on_a_finished_phase_branch_and_changes_nothing(repo, phasekit):
    git(repo, "checkout", "-qb", "plan/phase-A")
    tick(repo)
    git(repo, "commit", "-qam", "A.1 done")
    head = git(repo, "rev-parse", "HEAD")
    r = phasekit("check", "A")
    assert r.code == 0, r.output
    assert any(l.startswith("  Phase A is ready to merge (gates not run") for l in r.lines), r.output
    assert git(repo, "rev-parse", "HEAD") == head
    assert git(repo, "status", "--porcelain") == ""
    assert git(repo, "branch", "--show-current").strip() == "plan/phase-A"


# ---------------------------------------------------------------------------
# models
# ---------------------------------------------------------------------------

def model_row(target: str, label: str, source: str) -> str:
    return "  {0:<8} {1:<34} {2}".format(target, label, source)


@pytest.mark.area("models", "sequence")
def test_models_shows_the_default_and_the_switches_off(repo, phasekit):
    r = phasekit("models")
    assert r.code == 0, r.output
    assert model_row("A.1", "sonnet/medium", "default") in r.lines, r.output
    assert "  review: off   fixRounds: none   switchAccounts: off   limitFallback: none (wait for the reset)" in r.lines
    assert "  arbiter: off (questions wait for a person)" in r.lines


SEVEN = "\n\n".join(f"### A.{n} - Task {n}\n\n**Done when.** it is done." for n in range(2, 8))
SEVEN_LEDGER = "\n".join(f"- [ ] A.{n} task {n}" for n in range(1, 8))


@pytest.mark.area("models", "sequence")
def test_models_shows_where_each_choice_comes_from(repo, phasekit):
    write(repo / "PLAN.md", f"# Plan\n\n## 1. PHASE A - Only\n\n{PLAIN_SECTION}\n\n{SEVEN}\n\n## 2. Ledger\n\n{SEVEN_LEDGER}\n")
    set_config(repo, autoSequence=[
        {"target": "A.1", "model": "haiku"},
        {"target": "A.2", "model": "opus", "effort": "low"},
        {"target": "A.3", "tier": "mechanical"},
        {"target": "A.4", "tier": "hard"},
        {"target": "A.5", "tier": "standard", "effort": "max"},
        {"target": "A.6", "effort": "low"},
        "A.7",
    ])
    r = phasekit("models")
    assert r.code == 0, r.output
    # A model on the entry without an effort runs without one, as a tier naming only a model does.
    assert model_row("A.1", "haiku", "set on the entry") in r.lines, r.output
    assert model_row("A.2", "opus/low", "set on the entry") in r.lines, r.output
    assert model_row("A.3", "sonnet/medium", "mechanical (tier set on the entry)") in r.lines, r.output
    assert model_row("A.4", "sonnet/xhigh", "hard (tier set on the entry)") in r.lines, r.output
    assert model_row("A.5", "sonnet/max", "standard (tier set on the entry)") in r.lines, r.output
    assert model_row("A.6", "sonnet/low", "default model, effort set on the entry") in r.lines, r.output
    assert model_row("A.7", "sonnet/medium", "default") in r.lines, r.output


@pytest.mark.area("models", "sequence", "config")
def test_models_with_tiers_and_auto_tier(repo, phasekit):
    set_config(repo, tiers={"mechanical": "haiku/low", "standard": "opus", "hard": "opus/max"}, autoTier=True)
    r = phasekit("models")
    assert r.code == 0, r.output
    row = [l for l in r.lines if l.startswith("  A.1 ")]
    assert len(row) == 1, r.output
    # A tier that names only a model runs it without an effort (docs/port-notes.md).
    assert re.fullmatch(r"  A\.1\s+opus\s+standard \(auto: \d+ words, no strong sign either way\)", row[0]), r.output

    set_config(repo, autoSequence=[{"target": "A.1", "tier": "mechanical"}])
    r = phasekit("models")
    assert model_row("A.1", "haiku/low", "mechanical (tier set on the entry)") in r.lines, r.output


# ---------------------------------------------------------------------------
# version, help
# ---------------------------------------------------------------------------

@pytest.mark.area("config")
def test_version_is_one_line_on_stdout(repo, phasekit):
    r = phasekit("version")
    assert r.code == 0, r.output
    assert r.stdout.count("\n") == 1, r.output
    assert re.match(r"^phasekit \d+\.\d+\.\d+ \((pwsh|python) ", r.stdout), r.output


@pytest.mark.area("config")
def test_version_is_the_packages_and_the_note_stays_off_stdout(repo, phasekit):
    """
    Both implementations report the version pyproject.toml builds (2.0.0 since PLAN.md 4.4).
    With the legacy note on (the default outside the tests), pwsh adds that one line on stderr
    and stdout is unchanged; the Python implementation has no note.
    """
    pyproject = (Path(__file__).resolve().parents[2] / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'(?m)^version = "([^"]+)"', pyproject)
    assert m, "pyproject.toml has no version"
    version = m.group(1)
    r = phasekit("version", env={"PHASEKIT_NO_LEGACY_NOTE": None})
    assert r.code == 0, r.output
    assert r.stdout.startswith(f"phasekit {version} ("), r.output
    assert r.stdout.count("\n") == 1, r.output
    if phasekit.impl == "pwsh":
        note = r.stderr.strip()
        assert "\n" not in note and "legacy PowerShell version" in note and "pipx install phasekit" in note, r.output
    else:
        assert r.stderr == "", r.output


@pytest.mark.area("config")
def test_version_needs_no_project(sandbox, phasekit):
    r = phasekit("version", cwd=sandbox)
    assert r.code == 0, r.output
    assert r.stdout.startswith("phasekit ")


@pytest.mark.area("config")
@pytest.mark.parametrize("args", [("help",), ("bogus",)])
def test_help_lists_the_commands_and_the_options(sandbox, phasekit, args):
    r = phasekit(*args, cwd=sandbox)
    assert r.code == 0, r.output
    lines = r.lines
    assert lines[0].startswith("phasekit ") and lines[0].endswith("plan-driven, unattended agent runs"), r.output
    version_help = (
        "  phasekit version                 which phasekit, python and OS this is; quote it in a bug report"
        if phasekit.impl == "python"
        else "  phasekit version                 which phasekit, pwsh and OS this is; quote it in a bug report"
    )
    for line in (
        "  phasekit init [-Force]           scaffold PLAN.md, PROMPTS.md, phasekit.json here",
        version_help,
        "Options",
        "  -DryRun          print the prompt and the claude command, run nothing",
        "  phasekit gates [-All]            run the project's gates locally, no agent",
        '  -All             gates: every gate, even one whose "paths" the branch did not touch',
        "Read docs/method.md before writing your first PLAN.md. The plan is the product;",
    ):
        assert line in lines, line
    for command in ("lint", "steps", "status", "check", "models", "doctor", "run", "auto", "merge", "gates", "lessons"):
        assert any(l.startswith(f"  phasekit {command}") for l in lines), command


@pytest.mark.area("config")
@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_help_flags_exit_zero_and_match_help(sandbox, phasekit, flag):
    if phasekit.impl != "python":
        pytest.skip("-h/--help flags are Python-only")
    expected = phasekit("help", cwd=sandbox)
    r = phasekit(flag, cwd=sandbox)
    assert r.code == 0, r.output
    assert r.stdout == expected.stdout


@pytest.mark.area("config")
def test_version_flag_exits_zero_and_matches_version(sandbox, phasekit):
    if phasekit.impl != "python":
        pytest.skip("--version flag is Python-only")
    expected = phasekit("version", cwd=sandbox)
    r = phasekit("--version", cwd=sandbox)
    assert r.code == 0, r.output
    assert r.stdout == expected.stdout


@pytest.mark.area("config", "plan")
def test_status_honors_date_format(repo, phasekit):
    if phasekit.impl != "python":
        pytest.skip("status dateFormat formatting is Python-only")
    set_config(repo, dateFormat="iso")
    logs = repo / ".phasekit" / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    log = logs / "phase-A.1-20260610-094500.log"
    log.write_text('{"type":"system","subtype":"init"}\n', encoding="utf-8")
    import os
    from datetime import datetime
    ts = datetime(2026, 6, 10, 9, 45, 0).timestamp()
    os.utime(log, (ts, ts))
    pause_file = logs / "auto-paused.json"
    pause_file.write_text(json.dumps({"since": "2026-06-10T10:26:00", "target": "A.1", "command": "auto"}),
                          encoding="utf-8")

    r = phasekit("status")
    assert r.code == 0, r.output
    assert "  Sequence  : PAUSED at A.1, since 2026-06-10 10:26 - phasekit resume carries on" in r.lines, r.output
    assert "  Last log  : phase-A.1-20260610-094500.log  (2026-06-10 09:45)" in r.lines, r.output

    r_mdy = phasekit("status", "-DateFormat", "mdy")
    assert r_mdy.code == 0, r_mdy.output
    assert "  Sequence  : PAUSED at A.1, since 06/10/2026 10:26 - phasekit resume carries on" in r_mdy.lines, r_mdy.output
    assert "  Last log  : phase-A.1-20260610-094500.log  (06/10/2026 09:45)" in r_mdy.lines, r_mdy.output
