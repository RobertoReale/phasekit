"""
The contract of phasekit.json as Get-PhaseKitConfig reads it: the defaults of every key, the
overrides that show in a command's output, and every validation error, word for word.

Every key Get-PhaseKitConfig reads is named in this file as a quoted string, which is what
tools/contract-coverage.py checks (it runs in the contract gate). Keys whose effect shows only
mid-run (usageLimit, notify, requireCleanTree, preflight, agyCredits, lintBeforeAuto, workingDir)
are pinned here as accepted; their behaviour belongs to the run contracts of 2.4 and later.

Mirrors the config cases of tests/models.tests.ps1, tests/verify.tests.ps1 and
tests/lessons.tests.ps1, and the error messages Get-PhaseKitConfig throws.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import GOOD_GATE, git, without_hook, write


def configure(repo: Path, **changes) -> None:
    """Change phasekit.json and commit it. A None value removes the key."""
    cfg = json.loads((repo / "phasekit.json").read_text(encoding="utf-8"))
    for k, v in changes.items():
        if v is None:
            cfg.pop(k, None)
        else:
            cfg[k] = v
    write(repo / "phasekit.json", json.dumps(cfg, indent=2) + "\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "settings")


def command_of(stdout: str) -> str:
    """The dry run's command, without the context hook (conftest.without_hook)."""
    return without_hook(stdout[stdout.index("--- command ---\n") + len("--- command ---\n"):].rstrip("\n"))


def flags_of(stdout: str) -> str:
    """The claude flags after the prompt (the prompt ends with a full stop)."""
    cmd = command_of(stdout)
    return cmd[cmd.index(" --permission-mode "):]


def model_row(target: str, label: str, source: str) -> str:
    return "  {0:<8} {1:<34} {2}".format(target, label, source)


def config_error(message: str) -> str:
    return "  {0:<7}  {1:<24} {2}".format("ERROR", "phasekit.json", "phasekit.json: " + message)


# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------

@pytest.mark.area("config", "models", "prompt")
def test_defaults_when_the_keys_are_absent(repo, phasekit, state):
    configure(repo, **{"model": None, "effort": None})
    r = phasekit("run", "A.1", "-DryRun")
    assert r.code == 0, r.output
    # "model" opus, "effort" high, "autoCompact" 400000, "strictMcp" off.
    assert flags_of(r.stdout) == (" --permission-mode bypassPermissions --model opus --effort high"
                                  " --output-format stream-json --verbose --autocompact 400000"), r.output

    r = phasekit("models")
    assert model_row("A.1", "opus/high", "default") in r.lines, r.output
    # "review", "fixRounds", "switchAccounts", "limitFallback", "arbiter": all off.
    assert "  review: off   fixRounds: none   switchAccounts: off   limitFallback: none (wait for the reset)" in r.lines
    assert "  arbiter: off (questions wait for a person)" in r.lines

    # "branchPrefix" plan/phase-.
    r = phasekit("check", "A")
    assert "  BLOCKED  branch plan/phase-A does not exist" in r.lines, r.output

    # "logDir" .phasekit/logs, next to phasekit.json.
    assert phasekit("lessons", "add", "-Text", "when a | b | evidence: c").code == 0
    assert (repo / ".phasekit" / "logs" / "lessons.json").is_file()
    assert state.log_dir == repo / ".phasekit" / "logs"


@pytest.mark.area("config")
def test_no_config_here_or_above(sandbox, phasekit):
    lost = sandbox / "nowhere"
    lost.mkdir()
    r = phasekit("lint", cwd=lost)
    assert r.code == 1, r.output
    assert "No phasekit.json found here or in any parent directory. Run: phasekit init" in r.output


# ---------------------------------------------------------------------------
# Overrides that show in the output
# ---------------------------------------------------------------------------

@pytest.mark.area("config", "prompt")
@pytest.mark.parametrize("settings, tail", [
    ({"autoCompact": 90000}, " --autocompact 90000"),
    ({"autoCompact": "off"}, " --verbose"),
    ({"autoCompact": "none"}, " --verbose"),
    # false is read as "not set": the default stays (docs/port-notes.md).
    ({"autoCompact": False}, " --autocompact 400000"),
    ({"strictMcp": True}, " --autocompact 400000 --strict-mcp-config"),
    ({"autoCompact": "off", "strictMcp": True}, " --verbose --strict-mcp-config"),
])
def test_auto_compact_and_strict_mcp_on_the_command(repo, phasekit, settings, tail):
    configure(repo, **settings)
    r = phasekit("run", "A.1", "-DryRun")
    assert r.code == 0, r.output
    assert flags_of(r.stdout).endswith(tail), r.output
    if "--autocompact" not in tail:
        assert "--autocompact" not in flags_of(r.stdout), r.output
    if "--strict-mcp-config" not in tail:
        assert "--strict-mcp-config" not in flags_of(r.stdout), r.output


@pytest.mark.area("config", "git")
def test_branch_prefix(repo, phasekit):
    configure(repo, **{"branchPrefix": "work/"})
    r = phasekit("check", "A")
    assert "  BLOCKED  branch work/A does not exist" in r.lines, r.output


@pytest.mark.area("config", "lessons")
def test_log_dir_is_relative_to_the_config(repo, phasekit):
    configure(repo, **{"logDir": "logs"})
    assert phasekit("lessons", "add", "-Text", "when a | b | evidence: c").code == 0
    assert (repo / "logs" / "lessons.json").is_file()
    assert not (repo / ".phasekit" / "logs" / "lessons.json").exists()


@pytest.mark.area("config", "models", "review", "limits")
def test_the_models_summary_reads_every_switch(repo, phasekit):
    configure(repo, **{
        "review": True, "reviewModel": ["opus", "agy:gemini-fake"], "reviewEffort": "max",
        "fixRounds": ["same", "opus/xhigh"],
        "switchAccounts": True,
        "limitFallback": ["sonnet/low", "agy:gemini-fake"],
        "arbiter": True, "arbiterModel": "sonnet", "arbiterEffort": "low",
    })
    r = phasekit("models")
    assert r.code == 0, r.output
    assert ("  review: opus/max, agy:gemini-fake   fixRounds: same, opus/xhigh   switchAccounts: on"
            "   limitFallback: sonnet/low, agy:gemini-fake") in r.lines, r.output
    assert "  arbiter: sonnet/low" in r.lines, r.output


@pytest.mark.area("config", "models", "review")
def test_a_single_review_model_and_the_review_defaults(repo, phasekit):
    configure(repo, **{"review": True, "reviewModel": "haiku"})
    r = phasekit("models")
    assert any(l.startswith("  review: haiku/high   ") for l in r.lines), r.output

    configure(repo, **{"reviewModel": None, "arbiter": True})
    r = phasekit("models")
    # "reviewModel" opus, "reviewEffort" high, "arbiterModel" opus, "arbiterEffort" high.
    assert any(l.startswith("  review: opus/high   ") for l in r.lines), r.output
    assert "  arbiter: opus/high" in r.lines, r.output


@pytest.mark.area("config", "models", "review")
@pytest.mark.parametrize("empty", [[""], [0], [False], []])
def test_a_one_element_array_takes_its_elements_truthiness(repo, phasekit, empty):
    # `if ($raw.reviewModel)` is false for @(""), @(0), @($false): the default reviewer stays.
    configure(repo, **{"review": True, "reviewModel": empty})
    r = phasekit("models")
    assert any(l.startswith("  review: opus/high   ") for l in r.lines), r.output


@pytest.mark.area("config", "models")
def test_tiers_and_auto_tier(repo, phasekit):
    configure(repo, **{"tiers": {"mechanical": "haiku/low", "standard": "sonnet/high", "hard": "opus/max"},
                       "autoTier": True})
    r = phasekit("models")
    row = [l for l in r.lines if l.startswith("  A.1 ")]
    assert len(row) == 1 and row[0].startswith("  A.1      sonnet/high "), r.output
    assert "standard (auto: " in row[0], r.output

    configure(repo, **{"autoTier": False})
    assert model_row("A.1", "sonnet/medium", "default") in phasekit("models").lines


@pytest.mark.area("config", "plan", "prompt")
def test_a_config_with_every_key_is_accepted(repo, sandbox, phasekit):
    configure(repo, **{
        "workingDir": ".", "codeDir": ".", "plan": "PLAN.md", "prompts": "PROMPTS.md", "logDir": ".phasekit/logs",
        "model": "sonnet", "effort": "medium", "branchPrefix": "plan/phase-", "mainBranch": "main",
        "requireCleanTree": True,
        "usageLimit": {"maxRetries": 3, "waitMinutes": 10, "maxContextRestarts": 1},
        "stallMinutes": 30, "autoCompact": 120000, "strictMcp": False,
        "skipVerifiedGates": True, "handoff": True, "notify": False, "verify": "full",
        "lessons": True, "lessonsMax": 10, "lessonsMaxChars": 2000,
        "review": False, "reviewModel": "opus", "reviewEffort": "high", "fixRounds": ["same"],
        "planSections": ["Done when"], "planReferenceLabel": "Reference",
        "lintBeforeAuto": True, "preflight": True, "agyCredits": False,
        "tiers": {"mechanical": "haiku", "standard": "sonnet", "hard": "opus/xhigh"}, "autoTier": False,
        "limitFallback": [], "switchAccounts": False,
        "arbiter": False, "arbiterModel": "opus", "arbiterEffort": "high",
        "gates": [GOOD_GATE], "autoSequence": ["A.1"],
    })
    r = phasekit("lint")
    assert r.code == 0, r.output
    assert not any(l.startswith("  ERROR") for l in r.lines), r.output
    r = phasekit("run", "A.1", "-DryRun")
    assert r.code == 0, r.output
    assert flags_of(r.stdout).endswith("--model sonnet --effort medium --output-format stream-json --verbose"
                                       " --autocompact 120000"), r.output


# ---------------------------------------------------------------------------
# Validation errors, word for word (lint shows them; so does every command that reads the config)
# ---------------------------------------------------------------------------

FIX_ROUNDS_TAIL = ('Each entry is "same", a model ("opus"), a model and effort ("opus/xhigh") or an Antigravity '
                   'model ("agy:gemini-4-hydrogen-high").')


@pytest.mark.area("config")
@pytest.mark.parametrize("settings, message", [
    ({"verify": "sometimes"}, "\"verify\" is 'sometimes'. It must be \"full\" or \"fast\"."),
    ({"stallMinutes": -5}, "\"stallMinutes\" is '-5'. It must be a number of minutes, 0 to turn the guard off."),
    ({"stallMinutes": "soon"}, "\"stallMinutes\" is 'soon'. It must be a number of minutes, 0 to turn the guard off."),
    ({"lessonsMax": 0}, "\"lessonsMax\" is '0'. It must be a whole number above 0."),
    ({"lessonsMaxChars": "lots"}, "\"lessonsMaxChars\" is 'lots'. It must be a whole number above 0."),
    ({"reviewModel": ["opus", "two words"]}, "\"reviewModel\" has 'two words', which is not a model name."),
    ({"arbiterModel": "no/good/model"}, "\"arbiterModel\" is 'no/good/model', which is not a model name."),
    ({"tiers": {"easy": "haiku"}}, "\"tiers\" has 'easy'. The tiers are mechanical, standard and hard."),
    ({"tiers": {"hard": "opus max"}},
     "tier 'hard' is 'opus max'. Write a model (\"sonnet\"), a model and effort (\"opus/xhigh\") or \"agy:<id>\"."),
    ({"limitFallback": ["sonnet", "bad model"]}, "\"limitFallback\" has 'bad model', which is not a model name."),
    ({"fixRounds": ["same", "opus please"]}, "\"fixRounds\" has 'opus please'. " + FIX_ROUNDS_TAIL),
])
def test_every_validation_error(repo, phasekit, settings, message):
    configure(repo, **settings)
    r = phasekit("lint")
    assert r.code == 1, r.output
    assert [l for l in r.lines if l.strip()] == [config_error(message)], r.output


@pytest.mark.area("config", "plan")
@pytest.mark.parametrize("settings", [
    {"stallMinutes": 0},
    {"stallMinutes": 2.5},
    {"verify": " FAST "},
    {"lessonsMax": "12"},
    {"reviewModel": "agy:gemini-fake/high"},
    {"fixRounds": ["same", "agy:gemini-4-hydrogen-high"]},
    {"planReferenceLabel": "Reference:"},
])
def test_values_that_are_accepted(repo, phasekit, settings):
    configure(repo, **settings)
    r = phasekit("lint")
    assert r.code == 0, r.output


@pytest.mark.area("config")
@pytest.mark.parametrize("key", ["maxRetries", "waitMinutes", "maxContextRestarts"])
def test_usage_limit_that_is_not_a_number(repo, phasekit, key):
    configure(repo, usageLimit={key: "lots"})
    r = phasekit("lint")
    assert r.code == 1, r.output
    assert [l for l in r.lines if l.strip()] == [
        "  {0:<7}  {1:<24} {2}".format(
            "ERROR", "phasekit.json",
            'Cannot convert value "lots" to type "System.Int32". '
            "Error: \"The input string 'lots' was not in a correct format.\""),
    ], r.output


@pytest.mark.area("config")
def test_a_usage_limit_wait_of_zero_minutes_is_refused(repo, phasekit):
    # With no reset time in the message every retry would wait 0 min, and maxRetries would be
    # spent in seconds. pwsh ignores a 0 and keeps its default; Python refuses it.
    if phasekit.impl != "python":
        pytest.skip("pwsh ignores a zero waitMinutes; Python refuses it")
    configure(repo, usageLimit={"waitMinutes": 0})
    r = phasekit("lint")
    assert r.code == 1, r.output
    assert "\"usageLimit.waitMinutes\" is '0'. It must be 1 or above." in r.output, r.output
    configure(repo, usageLimit={"waitMinutes": 1, "maxRetries": 0, "maxContextRestarts": 0})
    r = phasekit("lint")
    assert r.code == 0, r.output


@pytest.mark.area("plan", "config")
def test_lint_warns_when_date_format_uses_lowercase_mm_without_hh_or_mm(repo, phasekit):
    if phasekit.impl != "python":
        pytest.skip("dateFormat lint warning is Python-only")
    configure(repo, dateFormat="dd/mm/yyyy")
    r = phasekit("lint")
    assert r.code == 0, r.output
    assert "did you mean 'MM' for month? 'mm' means minutes" in r.output, r.output

    configure(repo, dateFormat="dd/MM/yyyy HH:mm")
    r_ok = phasekit("lint")
    assert r_ok.code == 0, r_ok.output
    assert "did you mean 'MM' for month?" not in r_ok.output, r_ok.output


@pytest.mark.area("config", "gates")
def test_shell_setting_validates_top_level_and_per_gate(repo, phasekit):
    if phasekit.impl != "python":
        pytest.skip("gate shell configuration is Python-only")
    configure(repo, shell="bogus")
    r = phasekit("lint")
    assert r.code == 1, r.output
    assert '"shell"' in r.output, r.output

    configure(repo, shell="native", gates=[dict(GOOD_GATE, shell="badsh")])
    r2 = phasekit("lint")
    assert r2.code == 1, r2.output
    assert 'gate \'good\' "shell"' in r2.output, r2.output


@pytest.mark.area("config", "resilience", "gates")
def test_python_only_config_keys_are_accepted_and_validated(repo, phasekit):
    if phasekit.impl != "python":
        pytest.skip("Python-only config keys")
    configure(
        repo,
        dateFormat="iso",
        shell="native",
        resumeAtLogon=True,
        keepAwake=True,
        escalationTimeoutHours=2,
        notifyUrl="https://ntfy.sh/phasekit-test",
    )
    r = phasekit("lint")
    assert r.code == 0, r.output

    configure(repo, notifyUrl="not-a-url")
    r_bad_url = phasekit("lint")
    assert r_bad_url.code == 1, r_bad_url.output
    assert '"notifyUrl"' in r_bad_url.output, r_bad_url.output

    configure(repo, notifyUrl=None, escalationTimeoutHours=-1)
    r_bad_esc = phasekit("lint")
    assert r_bad_esc.code == 1, r_bad_esc.output
    assert '"escalationTimeoutHours"' in r_bad_esc.output, r_bad_esc.output
