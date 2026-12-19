"""
Unit tests for what a program that drives phasekit needs (TODO 2026-12-19): `resume -NoStart`,
the accounts a resumed or restarted runner gets, the "pauseGroup" of several projects, and the
plan written from a report (`draft -File`).
"""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path

import pytest

from phasekit import accounts, cli, report_draft, resilience, sequence_state
from phasekit import config as config_module

ACCOUNTS = {"PHASEKIT_HOME": "/studio", "PHASEKIT_CLAUDE_HOME": "/studio/claude-home"}


def project(folder: Path, settings: dict | None = None) -> config_module.Config:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "PLAN.md").write_text("# Plan\n", encoding="utf-8")
    (folder / "PROMPTS.md").write_text("# Prompts\n", encoding="utf-8")
    (folder / "phasekit.json").write_text(json.dumps(settings or {}), encoding="utf-8")
    return config_module.load_config(str(folder / "phasekit.json"))


@pytest.fixture
def quiet(monkeypatch) -> list[str]:
    said: list[str] = []
    monkeypatch.setattr(resilience, "write_host", lambda text="", *a, **k: said.append(str(text)))
    monkeypatch.setattr(resilience, "remove_stale_git_lock", lambda _d: False)
    monkeypatch.setattr(resilience, "_scheduled_resume_task", lambda _c, _t: False)
    monkeypatch.setattr(resilience.time, "sleep", lambda _s: None)
    return said


# ---------------------------------------------------------------------------
# The accounts
# ---------------------------------------------------------------------------

def test_account_environment_keeps_only_the_account_variables_that_are_set() -> None:
    env = {**ACCOUNTS, "CLAUDE_CONFIG_DIR": "", "PATH": "x"}
    assert accounts.account_environment(env) == ACCOUNTS
    assert accounts.recorded_environment(None) is None
    assert accounts.recorded_environment({"PATH": "x", "PHASEKIT_HOME": "/h", "CLAUDE_CONFIG_DIR": 3}) == \
        {"PHASEKIT_HOME": "/h"}
    window = {"PATH": "x", "PHASEKIT_HOME": "/mine", "CLAUDE_CONFIG_DIR": "/mine/.claude"}
    assert accounts.with_account_environment(window, ACCOUNTS) == {"PATH": "x", **ACCOUNTS}
    assert accounts.with_account_environment(window, None) is window


def test_the_runner_mark_and_the_pause_record_the_accounts(tmp_path: Path, monkeypatch, quiet) -> None:
    cfg = project(tmp_path / "p")
    for name in accounts.ACCOUNT_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    for name, value in ACCOUNTS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(sequence_state, "_process_start", lambda _pid: (True, 1_700_000_000.0))
    sequence_state.set_runner_mark(cfg, "A.1")
    mark = json.loads(Path(sequence_state.runner_file(cfg)).read_text(encoding="utf-8"))
    assert mark["env"] == ACCOUNTS

    runner = sequence_state.runner_state(cfg)
    assert runner is not None and runner.env == ACCOUNTS
    runner.alive = True
    monkeypatch.setattr(resilience, "runner_state", lambda _c: runner)
    monkeypatch.setattr(resilience, "stop_process_tree", lambda _pid: None)
    monkeypatch.setattr(resilience.orphans_module, "orphaned_work", lambda *_a: [])
    assert resilience.invoke_pause(cfg) == 0
    paused = resilience.pause_state(cfg)
    assert paused is not None and paused.env == ACCOUNTS and paused.was_running


def paused_project(tmp_path: Path, env: dict[str, str] | None) -> config_module.Config:
    cfg = project(tmp_path / "p")
    resilience.set_pause_state(cfg, "A.1", "python -m phasekit auto -Push",
                               argv=["phasekit", "auto", "-Push"], env=env)
    return cfg


def test_resume_no_start_only_lifts_the_pause(tmp_path: Path, monkeypatch, quiet) -> None:
    for name in accounts.ACCOUNT_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    cfg = paused_project(tmp_path, ACCOUNTS)
    monkeypatch.setattr(resilience, "start_hidden", lambda *a: pytest.fail("-NoStart started a runner"))
    assert resilience.invoke_resume(cfg, start=False) == 0
    assert resilience.pause_state(cfg) is None
    # `phasekit auto`, started by the caller, carries the stopped target on in its conversation.
    assert resilience.take_resumed_target(cfg) == "A.1"
    text = "\n".join(quiet)
    assert "The pause is lifted; nothing was started. A.1 carries on in its own conversation." in text
    assert "Start it with:  phasekit auto -Push" in text
    assert "PHASEKIT_HOME=/studio" in text and "CLAUDE_CONFIG_DIR not set" in text

    quiet.clear()
    assert resilience.invoke_resume(cfg, start=False) == 0
    assert "The sequence was not paused: there was no pause to lift." in "\n".join(quiet)


def test_resume_starts_the_runner_with_the_paused_runners_accounts(tmp_path: Path, monkeypatch, quiet) -> None:
    monkeypatch.setenv("PHASEKIT_HOME", "/everything")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/everything/.claude")
    monkeypatch.delenv("PHASEKIT_CLAUDE_HOME", raising=False)
    cfg = paused_project(tmp_path, ACCOUNTS)
    started: list[dict[str, str]] = []
    monkeypatch.setattr(resilience, "_scheduled_resume_task", lambda _c, _t: pytest.fail("the task cannot carry them"))
    monkeypatch.setattr(resilience, "start_hidden", lambda exe, arguments, env: started.append(env))
    monkeypatch.setattr(resilience.time, "monotonic", iter([0.0, 100.0]).__next__)
    resilience.invoke_resume(cfg)
    assert len(started) == 1
    env = started[0]
    assert env["PHASEKIT_HOME"] == "/studio" and env["PHASEKIT_CLAUDE_HOME"] == "/studio/claude-home"
    assert "CLAUDE_CONFIG_DIR" not in env  # the paused runner had none: not this window's either
    assert any("The paused runner's accounts carry on" in line for line in quiet)


def test_a_pause_without_recorded_accounts_resumes_as_before(tmp_path: Path, monkeypatch, quiet) -> None:
    monkeypatch.setenv("PHASEKIT_HOME", "/mine")
    cfg = paused_project(tmp_path, None)
    started: list[dict[str, str]] = []
    monkeypatch.setattr(resilience, "start_hidden", lambda exe, arguments, env: started.append(env))
    monkeypatch.setattr(resilience.time, "monotonic", iter([0.0, 100.0]).__next__)
    resilience.invoke_resume(cfg)
    assert started[0]["PHASEKIT_HOME"] == "/mine"
    assert not any("accounts" in line for line in quiet)


def test_the_watchdog_restarts_a_killed_runner_with_its_accounts(tmp_path: Path, monkeypatch) -> None:
    cfg = project(tmp_path / "p")
    monkeypatch.setenv("PHASEKIT_HOME", "/task")
    dead = sequence_state.RunnerState(pid=4242, target="A.1", started=None, machine=socket.gethostname(),
                                      here=True, alive=False, env=ACCOUNTS)
    monkeypatch.setattr(resilience, "watchdog_check", lambda *a: resilience.WatchdogVerdict("restart", "killed", 1))
    monkeypatch.setattr(resilience, "runner_state", lambda _c: dead)
    monkeypatch.setattr(resilience, "write_host", lambda *a, **k: None)
    seen: list[dict[str, str]] = []
    monkeypatch.setattr(cli, "main", lambda argv: seen.append(dict(os.environ)) or 0)
    os.makedirs(cfg.log_dir, exist_ok=True)
    assert resilience.watchdog_once(cfg, push=False, max_restarts=3, window_minutes=180) == 0
    assert seen[0]["PHASEKIT_HOME"] == "/studio"
    assert os.environ["PHASEKIT_HOME"] == "/task"  # put back afterwards


# ---------------------------------------------------------------------------
# "pauseGroup"
# ---------------------------------------------------------------------------

def test_pause_group_is_read_relative_to_the_config_and_followed_once(tmp_path: Path) -> None:
    b = project(tmp_path / "b", {"pauseGroup": ["../a", "../c/phasekit.json"]})
    project(tmp_path / "c", {"pauseGroup": ".."})  # names a folder with no phasekit.json
    a = project(tmp_path / "a", {"pauseGroup": ["../b"]})
    assert a.pause_group == [str(tmp_path / "b" / "phasekit.json")]
    members, problems = resilience.pause_group(a)
    assert [m.config_dir for m in members] == [str(tmp_path / p) for p in ("a", "b", "c")]
    assert len(problems) == 1 and str(tmp_path / "phasekit.json") in problems[0]
    assert b.pause_group[1] == str(tmp_path / "c" / "phasekit.json")
    with pytest.raises(config_module.ConfigError, match="pauseGroup"):
        project(tmp_path / "d", {"pauseGroup": [1]})


def test_a_group_pause_holds_the_idle_projects_before_it_stops_the_running_one(tmp_path: Path, monkeypatch,
                                                                                quiet) -> None:
    a = project(tmp_path / "a", {"pauseGroup": ["../b", "../c"]})
    project(tmp_path / "b")
    project(tmp_path / "c")
    order: list[str] = []
    running = {str(tmp_path / "a")}

    def state(cfg: config_module.Config) -> sequence_state.RunnerState | None:
        if cfg.config_dir not in running:
            return None
        return sequence_state.RunnerState(pid=1, target="A.1", started=None, machine="", here=True, alive=True)

    monkeypatch.setattr(resilience, "runner_state", state)
    monkeypatch.setattr(resilience, "invoke_pause", lambda cfg: order.append(os.path.basename(cfg.config_dir)) or 0)
    assert resilience.invoke_group_pause(a) == 0
    assert order == ["b", "c", "a"]


def test_a_group_resume_carries_on_what_was_running_and_lifts_the_rest(tmp_path: Path, monkeypatch, quiet) -> None:
    a = project(tmp_path / "a", {"pauseGroup": ["../b", "../c"]})
    b = project(tmp_path / "b")
    project(tmp_path / "c")
    resilience.set_pause_state(a, "", "")  # not running when it paused: a program starts it later
    resilience.set_pause_state(b, "B.2", "python -m phasekit auto", argv=["phasekit", "auto"])
    resumed: list[tuple[str, bool]] = []
    monkeypatch.setattr(resilience, "invoke_resume",
                        lambda cfg, start=True: resumed.append((os.path.basename(cfg.config_dir), start)) or 0)
    assert resilience.invoke_group_resume(a) == 0
    assert resumed == [("b", True)]
    assert resilience.pause_state(a) is None
    text = "\n".join(quiet)
    assert "nothing was started: it was not running when it paused" in text
    assert "Not paused." in text  # c

    resilience.set_pause_state(a, "A.1", "python -m phasekit auto", argv=["phasekit", "auto"])
    resumed.clear()
    # -NoStart: every paused project is only lifted, the way a project alone is (b's pause is
    # still there: the resume above was a stand-in).
    assert resilience.invoke_group_resume(a, start=False) == 0
    assert resumed == [("a", False), ("b", False)]


# ---------------------------------------------------------------------------
# draft -File <report>
# ---------------------------------------------------------------------------

REPORT = """# Verdict

## Issue index

ISSUE | SE-01 | P0 | strategia-esame
| ISSUE | `ES-02` | P2 | `efficient_study` |
- ISSUE | GEN-1 | P3 | both
ISSUE | SE-01 | P1 | duplicate
"""


def test_the_issue_index_of_a_report_and_of_blindjurys_issues_json(tmp_path: Path) -> None:
    final = tmp_path / "FINAL.md"
    final.write_text(REPORT, encoding="utf-8")
    report, issues = report_draft.read_report(str(final))
    assert report == str(final.resolve())
    assert issues == [report_draft.Issue("SE-01", "P0", "strategia-esame"),
                      report_draft.Issue("ES-02", "P2", "efficient_study"),
                      report_draft.Issue("GEN-1", "P3", "both")]
    index = tmp_path / "issues.json"
    index.write_text(json.dumps({"verdict": "FINAL.md", "issues": [{"id": "X-1", "severity": "P1", "place": "a"}]}),
                     encoding="utf-8")
    assert report_draft.read_report(str(index)) == (str(final.resolve()), [report_draft.Issue("X-1", "P1", "a")])

    chosen = report_draft.select_issues(issues, "strategia-esame, both")
    assert [i.id for i in chosen] == ["SE-01", "GEN-1"]
    assert report_draft.select_issues([], "A-1,B-2") == [report_draft.Issue("A-1"), report_draft.Issue("B-2")]
    with pytest.raises(report_draft.DraftError, match="neither an issue ID nor a place"):
        report_draft.select_issues(issues, "nope")
    with pytest.raises(report_draft.DraftError, match="no issue index"):
        report_draft.select_issues([], None)


def test_coverage_tells_a_task_from_a_not_planned_list() -> None:
    lines = [
        "# Plan", "", "## 9. PHASE 9 - From the audit", "", "The audit SE-04 is mentioned outside any task.", "",
        "### 9.1 - Fix the overwrite", "", "Fixes SE-01 and ES-02.", "", "**Done when.** it is fixed.", "",
        "Not planned:", "- GEN-1: cosmetic, the owner said so.", "", "## 10. Ledger", "", "- [ ] 9.1 fix",
    ]
    issues = [report_draft.Issue(i) for i in ("SE-01", "ES-02", "GEN-1", "SE-04", "SE-0")]
    assert report_draft.coverage(lines, issues) == {
        "SE-01": "task 9.1", "ES-02": "task 9.1", "GEN-1": "not planned", "SE-04": "", "SE-0": "",
    }


def test_the_prompt_lists_the_issues_and_names_the_files(tmp_path: Path) -> None:
    cfg = project(tmp_path / "p")
    root = Path(report_draft.__file__).resolve().parents[2]
    issues = [report_draft.Issue("SE-01", "P0", "here"), report_draft.Issue("X")]
    text = report_draft.report_prompt(cfg, "/r/FINAL.md", issues, "Plan only the tests.", root)
    assert text.startswith(report_draft.MARKER)
    assert "- `SE-01` (P0, here)\n- `X`" in text
    assert "These 2 issues" in text and "/r/FINAL.md" in text and cfg.plan in text
    assert "Plan only the tests." in text
    assert "{{" not in text


def test_draft_with_issues_and_no_report_is_refused(capsys) -> None:
    assert cli.main(["draft", "-Issues", "A-1"]) == 1
    assert "give the report with -File" in capsys.readouterr().err


def test_the_new_options_are_read() -> None:
    assert cli.parse_args(["resume", "-NoStart"]).no_start is True
    assert cli.parse_args(["draft", "-File", "r.md", "-Issues", "A-1,B"]).issues == "A-1,B"
