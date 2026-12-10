"""Unit tests for Task 5.2 CLI help/version flags, OS-native hints, status dateFormat, and clean strings."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from phasekit import accounts as accounts_module
from phasekit import cli as cli_module
from phasekit import config as config_module
from phasekit import doctor as doctor_module
from phasekit import git as git_module
from phasekit import helptext as helptext_module
from phasekit import limits as limits_module
from phasekit import resilience as resilience_module
from phasekit import run as run_module


@pytest.mark.parametrize("flag", ["-h", "--help"])
def test_main_help_flags_invoke_run_help_and_exit_zero(monkeypatch: Any, flag: str) -> None:
    captured: list[str] = []
    monkeypatch.setattr(cli_module, "write_stdout", captured.append)
    assert cli_module.main([flag]) == 0
    assert "".join(captured) == helptext_module.HELP_TEXT


def test_main_version_flag_invokes_run_version_and_exit_zero(monkeypatch: Any) -> None:
    captured: list[str] = []
    monkeypatch.setattr(cli_module, "write_stdout", captured.append)
    assert cli_module.main(["--version"]) == 0
    assert "".join(captured).strip() == cli_module.version_line()


def test_help_flag_as_option_value_is_not_intercepted() -> None:
    normalized = cli_module.normalize_argv(["reply", "1.1", "-Text", "--help"])
    assert normalized == ["reply", "1.1", "--text=--help"]
    head = normalized[: normalized.index("--")] if "--" in normalized else normalized
    assert "--help" not in head


def test_os_native_hint_formatters() -> None:
    path_with_space = "/tmp/my claude dir"
    assert config_module.claude_env_command(path_with_space, "claude auth login", platform="linux") == (
        "CLAUDE_CONFIG_DIR='/tmp/my claude dir' claude auth login"
    )
    assert config_module.claude_env_command("C:\\Users\\a'b\\.claude", "claude", platform="win32") == (
        "$env:CLAUDE_CONFIG_DIR = 'C:\\Users\\a''b\\.claude'; claude"
    )
    assert config_module.stop_pid_hint(4321, platform="linux") == "kill 4321"
    assert config_module.stop_pid_hint(4321, platform="darwin") == "kill 4321"
    assert config_module.stop_pid_hint(4321, platform="win32") == "Stop-Process -Id 4321"


def test_all_hint_sites_respect_os_platform(tmp_path: Path, monkeypatch: Any) -> None:
    # 1. accounts.new_account_dir error message
    acct_dir = tmp_path / ".claude-work"
    acct_dir.mkdir()
    (acct_dir / ".credentials.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(accounts_module.AccountError) as exc_info:
        accounts_module.new_account_dir("work", home_dir=str(tmp_path))
    assert "CLAUDE_CONFIG_DIR=" in str(exc_info.value)
    assert "$env:CLAUDE_CONFIG_DIR" not in str(exc_info.value)

    # 2. doctor._login_fix
    assert doctor_module._login_fix("/home/u/.claude-b") == "CLAUDE_CONFIG_DIR=/home/u/.claude-b claude auth login"
    monkeypatch.setattr(sys, "platform", "win32")
    assert doctor_module._login_fix("C:\\u\\.claude-b") == "$env:CLAUDE_CONFIG_DIR = 'C:\\u\\.claude-b'; claude auth login"

    # 3. limits auth stop hint
    monkeypatch.setattr(sys, "platform", "linux")
    printed: list[str] = []
    monkeypatch.setattr(limits_module, "write_host", printed.append)
    monkeypatch.setattr(
        limits_module.accounts,
        "active_account",
        lambda: accounts_module.Account("b", "/home/u/.claude-b", chosen=True),
    )
    cfg = config_module.Config(
        config_path=str(tmp_path / "phasekit.json"),
        config_dir=str(tmp_path),
        working_dir=str(tmp_path),
        code_dir=str(tmp_path),
        log_dir=str(tmp_path / "logs"),
    )
    retry = limits_module._Retries(cfg, "1.1", "log", "session", [], False, 45.0)
    assert retry._stops_here("auth", "", "", 1) is True
    assert any("CLAUDE_CONFIG_DIR=/home/u/.claude-b claude" in line for line in printed), printed
    assert not any("$env:CLAUDE_CONFIG_DIR" in line for line in printed), printed

    # 4. resilience.start_detached stop hint
    class FakeProc:
        pid = 8888

        def poll(self) -> None:
            return None

    res_printed: list[str] = []
    monkeypatch.setattr(resilience_module, "write_host", res_printed.append)
    monkeypatch.setattr(resilience_module, "interpreter", lambda: (sys.executable, {}))
    monkeypatch.setattr(resilience_module, "start_hidden", lambda *a, **kw: FakeProc())
    monkeypatch.setattr(resilience_module.time, "sleep", lambda _s: None)
    assert resilience_module.start_detached(["auto"]) == 0
    assert "Stop it:   kill 8888" in res_printed
    monkeypatch.setattr(sys, "platform", "win32")
    res_printed.clear()
    assert resilience_module.start_detached(["auto"]) == 0
    assert "Stop it:   Stop-Process -Id 8888" in res_printed


def test_python_strings_omit_legacy_ps1_references(tmp_path: Path, monkeypatch: Any) -> None:
    assert "python and OS" in helptext_module.HELP_TEXT
    assert "pwsh and OS" not in helptext_module.HELP_TEXT

    cfg_path = tmp_path / "phasekit.json"
    cfg_path.write_text('{"plan": "PLAN.md", "prompts": "PROMPTS.md"}', encoding="utf-8")
    monkeypatch.setattr(run_module, "ROOT", str(tmp_path))
    monkeypatch.setattr(run_module, "git_top_level", lambda _p: str(tmp_path))
    lines: list[str] = []
    monkeypatch.setattr(run_module, "write_host", lines.append)

    monkeypatch.setattr(run_module.git_module, "git", lambda *_a, **_kw: SimpleNamespace(code=0, text="", lines=[]))
    assert run_module.refuse_installation("auto", str(cfg_path)) is True
    joined = "\n".join(lines)
    assert "    phasekit auto" in joined
    assert "bin/phasekit.ps1" not in joined and "bin\\phasekit.ps1" not in joined


def test_run_status_formats_all_three_dates_with_date_format(tmp_path: Path, monkeypatch: Any) -> None:
    repo = tmp_path / "repo"
    logs = repo / ".phasekit" / "logs"
    logs.mkdir(parents=True)
    (repo / "PLAN.md").write_text("# Plan\n\n- [ ] A.1 task\n", encoding="utf-8")
    (repo / "PROMPTS.md").write_text("## Phase A\ngo\n", encoding="utf-8")
    cfg_path = repo / "phasekit.json"
    cfg_path.write_text(
        json.dumps(
            {
                "plan": "PLAN.md",
                "prompts": "PROMPTS.md",
                "logDir": ".phasekit/logs",
                "dateFormat": "iso",
            }
        ),
        encoding="utf-8",
    )
    log = logs / "phase-A.1-20260610-094500.log"
    log.write_text("{}\n", encoding="utf-8")
    ts = datetime(2026, 6, 10, 9, 45, 0).timestamp()
    os.utime(log, (ts, ts))
    (logs / "auto-paused.json").write_text(
        json.dumps({"since": "2026-06-10T10:26:00", "target": "A.1", "command": "auto"}),
        encoding="utf-8",
    )
    (logs / "auto-limit-wait.json").write_text(
        json.dumps({"target": "A.1", "reason": "limit", "until": "2026-06-10T11:15:00", "pid": os.getpid()}),
        encoding="utf-8",
    )

    monkeypatch.setattr(git_module, "current_branch", lambda _cfg: "main")

    monkeypatch.setattr(git_module, "dirty_lines", lambda _cfg: SimpleNamespace(lines=[]))
    monkeypatch.setattr(git_module, "process_count", lambda _name: 0)
    monkeypatch.setattr(
        accounts_module,
        "active_account",
        lambda: accounts_module.Account("main", str(tmp_path / ".claude"), chosen=False),
    )

    captured: list[str] = []
    monkeypatch.setattr(cli_module, "write_stdout", captured.append)
    rc = cli_module.main(["status", "-Config", str(cfg_path)])
    assert rc == 0
    out = "".join(captured)
    assert "PAUSED at A.1, since 2026-06-10 10:26" in out, out
    assert "Last log  : phase-A.1-20260610-094500.log  (2026-06-10 09:45)" in out, out
    assert "resuming ~2026-06-10 11:15" in out, out
