"""
The contract of `phasekit doctor` (PLAN.md 1.9): what a sequence needs, checked before it starts
and without spending quota. One line per finding and its fix under it, then the verdict; exit 1
on an error, 0 otherwise.

Mirrors tests/doctor.tests.ps1: model names at every setting that names one, the Claude login of
the account (or of every account, with switchAccounts), agy's model list, the gates' cwd, the
plan's lint, the git tree. Logins and agy's models come from the fakes (PK_CLAUDE_LOGGED_OUT,
the fake `agy models`); `doctor -Live` spends quota and is never run here.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import GOOD_GATE, git, write


def finding(level: str, where: str, message: str) -> str:
    return "  {0:<7}  {1:<24} {2}".format(level.upper(), where, message)


def fix(text: str) -> str:
    return "  {0:<7}  {1:<24} fix: {2}".format("", "", text)


def set_config(repo: Path, **settings) -> None:
    cfg = json.loads((repo / "phasekit.json").read_text(encoding="utf-8"))
    cfg.update(settings)
    write(repo / "phasekit.json", json.dumps(cfg, indent=2) + "\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "settings")


# The minimal plan's PROMPTS.md has no fenced block: one lint warning, always.
PLAN_WARNING = finding("warning", "the plan", "1 lint warning(s)")


@pytest.mark.area("models", "plan", "config")
def test_doctor_on_a_ready_project(repo, phasekit):
    r = phasekit("doctor")
    assert r.code == 0, r.output
    assert [l for l in r.lines if l.strip()] == [
        PLAN_WARNING,
        fix("phasekit lint   shows them"),
        "  Ready: 1 warning(s).",
    ], r.output


@pytest.mark.area("models", "config")
def test_doctor_spends_nothing(repo, phasekit):
    assert phasekit("doctor").code == 0
    assert phasekit.fake_file("calls.txt") == ""


@pytest.mark.area("models", "config")
def test_doctor_names_a_bad_model_where_it_is_set(repo, phasekit):
    set_config(repo, model="not a model", autoSequence=[{"target": "A.1", "model": "no good"}])
    r = phasekit("doctor")
    assert r.code == 1, r.output
    tail = 'write a model ("sonnet"), a model and effort ("opus/xhigh") or "agy:<id>" (agy models lists the ids)'
    assert finding("error", "model", "'not a model' is not a model name") in r.lines, r.output
    assert finding("error", "autoSequence A.1", "'no good' is not a model name") in r.lines, r.output
    assert fix(tail) in r.lines, r.output
    assert "  2 error(s), 1 warning(s). phasekit auto would refuse to start." in r.lines, r.output


@pytest.mark.area("models", "config")
def test_doctor_reports_a_logged_out_account(repo, phasekit):
    r = phasekit("doctor", env={"PK_CLAUDE_LOGGED_OUT": ".claude"})
    assert r.code == 1, r.output
    assert finding("error", "account (environment)", "is not logged in, and sonnet run under it") in r.lines, r.output
    assert fix("claude auth login") in r.lines, r.output
    assert "  1 error(s), 1 warning(s). phasekit auto would refuse to start." in r.lines, r.output


@pytest.mark.area("models", "limits", "config")
def test_doctor_checks_every_account_with_switch_accounts(repo, phasekit):
    accounts = phasekit.home / "accounts"
    for name in (".claude", ".claude-b"):
        (accounts / name / "projects").mkdir(parents=True, exist_ok=True)
    set_config(repo, switchAccounts=True)

    r = phasekit("doctor")
    assert r.code == 0, r.output
    assert not any("account" in l for l in r.lines), r.output

    r = phasekit("doctor", env={"PK_CLAUDE_LOGGED_OUT": ".claude-b"})
    assert r.code == 0, r.output
    rows = [l for l in r.lines if l.startswith("  WARNING  account b ")]
    assert len(rows) == 1, r.output
    assert rows[0].endswith(", so the sequence will not switch to it"), r.output
    assert not any(l.startswith("  WARNING  account main ") for l in r.lines), r.output

    r = phasekit("doctor", env={"PK_CLAUDE_LOGGED_OUT": ".claude,.claude-b"})
    assert r.code == 1, r.output
    rows = [l for l in r.lines if l.startswith("  ERROR    account ")]
    assert len(rows) == 2, r.output
    assert all(l.endswith(", and no other account is") for l in rows), r.output
    assert "  2 error(s), 1 warning(s). phasekit auto would refuse to start." in r.lines, r.output


@pytest.mark.area("models", "config")
def test_doctor_checks_agy_models_against_agy_models(repo, phasekit):
    set_config(repo, autoSequence=[{"target": "A.1", "model": "agy:gemini-fake"}])
    r = phasekit("doctor")
    assert r.code == 0, r.output
    assert not any(l.startswith("  ERROR") for l in r.lines), r.output

    set_config(repo, autoSequence=[{"target": "A.1", "model": "agy:nope"}])
    r = phasekit("doctor")
    assert r.code == 1, r.output
    assert finding("error", "autoSequence A.1", "'agy:nope': agy has no model 'nope'") in r.lines, r.output
    assert fix("agy models   lists the ids this account has; name one of those") in r.lines, r.output


@pytest.mark.area("gates", "config")
def test_doctor_warns_about_a_gate_cwd_that_does_not_exist(repo, phasekit):
    set_config(repo, gates=[dict(GOOD_GATE, cwd="build")])
    r = phasekit("doctor")
    assert r.code == 0, r.output
    assert finding("warning", "gate 'good'", "runs in build, which does not exist") in r.lines, r.output
    assert fix("create it, or correct the gate's cwd in phasekit.json") in r.lines, r.output


@pytest.mark.area("plan", "config")
def test_doctor_copies_the_lint_errors(repo, phasekit):
    set_config(repo, plan="MISSING.md")
    r = phasekit("doctor")
    assert r.code == 1, r.output
    errors = [l for l in r.lines if l.startswith("  ERROR")]
    assert errors, r.output
    assert any("MISSING.md" in l for l in errors), r.output
    assert fix("phasekit lint   shows every finding; fix the plan") in r.lines, r.output


@pytest.mark.area("git", "config")
def test_doctor_on_a_code_dir_that_is_not_a_repository(repo, sandbox, phasekit):
    plain = sandbox / "plain"
    plain.mkdir()
    set_config(repo, codeDir="../plain")
    r = phasekit("doctor")
    assert r.code == 1, r.output
    assert finding("error", "git", f"{plain} is not a git repository") in r.lines, r.output
    assert fix("git init, or point codeDir in phasekit.json at the repository") in r.lines, r.output


@pytest.mark.area("git")
def test_doctor_warns_about_uncommitted_changes(repo, phasekit):
    write(repo / "scratch.txt", "left behind\n")
    r = phasekit("doctor")
    assert r.code == 0, r.output
    assert finding("warning", "git", "the tree has 1 uncommitted change(s)") in r.lines, r.output
    assert "  Ready: 2 warning(s)." in r.lines, r.output


@pytest.mark.area("config")
def test_doctor_on_a_broken_config(repo, phasekit):
    set_config(repo, verify="sometimes")
    r = phasekit("doctor")
    assert r.code == 1, r.output
    assert [l for l in r.lines if l.strip()] == [
        finding("error", "phasekit.json", "phasekit.json: \"verify\" is 'sometimes'. It must be \"full\" or \"fast\"."),
    ], r.output
