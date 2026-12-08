from __future__ import annotations

import io
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from phasekit import accounts, agent, loopguard
from phasekit.config import Config


def test_context_hook_settings_safely_quotes_posix_metacharacters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "name", "posix")
    evil_dir = tmp_path / "proj with spaces $HOME `whoami` 'q'"
    cfg = Config(
        config_path=str(evil_dir / "phasekit.json"),
        config_dir=str(evil_dir),
        working_dir=str(evil_dir),
        code_dir=str(evil_dir),
    )
    target = "A.1$VAR`id`"
    raw = loopguard.context_hook_settings(cfg, target)
    hooks = json.loads(raw)["hooks"]["SessionStart"]
    assert [h["matcher"] for h in hooks] == ["compact", "resume"]
    expected_cfg = os.path.join(cfg.config_dir, os.path.basename(cfg.config_path))
    for hook, source in zip(hooks, ("compact", "resume"), strict=True):
        cmd = hook["hooks"][0]["command"]
        assert shlex.split(cmd) == [
            sys.executable, "-m", "phasekit", "context-notice", target, source, "-Config", expected_cfg,
        ]


def test_context_hook_settings_uses_list2cmdline_on_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "name", "nt")
    space_dir = tmp_path / "my $VAR `bt` project"
    cfg = Config(
        config_path=str(space_dir / "phasekit.json"),
        config_dir=str(space_dir),
        working_dir=str(space_dir),
        code_dir=str(space_dir),
    )
    raw = loopguard.context_hook_settings(cfg, 'A.1 "quoted"')
    hooks = json.loads(raw)["hooks"]["SessionStart"]
    expected_cfg = os.path.join(cfg.config_dir, os.path.basename(cfg.config_path))
    for hook, source in zip(hooks, ("compact", "resume"), strict=True):
        cmd = hook["hooks"][0]["command"]
        assert cmd == subprocess.list2cmdline([
            sys.executable, "-m", "phasekit", "context-notice", 'A.1 "quoted"', source, "-Config", expected_cfg,
        ])


def test_invoke_agent_passes_claude_config_dir_per_subprocess_without_mutating_os_environ(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    chosen_dir = str(tmp_path / ".claude-work")
    log_path = str(tmp_path / "run.log")
    session_file = str(tmp_path / "run.session")

    monkeypatch.setattr(
        accounts,
        "active_account",
        lambda: accounts.Account(name="work", dir=chosen_dir, chosen=True),
    )
    monkeypatch.setattr(agent, "write_host", lambda *_a, **_k: None)
    monkeypatch.setattr(loopguard, "GUARD", None)

    seen_envs: list[tuple[dict[str, str] | None, str | None]] = []

    class _FakeProc:
        pid = 99999
        returncode = 0

        def __init__(self) -> None:
            self.stdout = io.BytesIO(b'{"type":"result","result":"ok"}\n')

        def wait(self, timeout: float | None = None) -> int:
            return 0

        def poll(self) -> int:
            return 0

    def fake_popen(cmd: list[str], **kwargs: Any) -> _FakeProc:
        # Capture both the subprocess env and the global os.environ during Popen itself.
        seen_envs.append((kwargs.get("env"), os.environ.get("CLAUDE_CONFIG_DIR")))
        return _FakeProc()

    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    # Case 1: CLAUDE_CONFIG_DIR initially absent from os.environ.
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    code1 = agent.invoke_agent(["-p", "hi", "--model", "sonnet"], log_path, session_file, stall_minutes=0)
    assert code1 == 0
    assert os.environ.get("CLAUDE_CONFIG_DIR") is None

    # Case 2: CLAUDE_CONFIG_DIR initially set to another path in os.environ.
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/original/env/dir")
    code2 = agent.invoke_agent(["-p", "hi", "--model", "sonnet"], log_path, session_file, stall_minutes=0)
    assert code2 == 0
    assert os.environ.get("CLAUDE_CONFIG_DIR") == "/original/env/dir"

    assert len(seen_envs) == 2
    assert seen_envs[0][0] is not None and seen_envs[0][0]["CLAUDE_CONFIG_DIR"] == chosen_dir
    assert seen_envs[0][1] is None
    assert seen_envs[1][0] is not None and seen_envs[1][0]["CLAUDE_CONFIG_DIR"] == chosen_dir
    assert seen_envs[1][1] == "/original/env/dir"
