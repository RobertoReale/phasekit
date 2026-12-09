from __future__ import annotations

import io
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from phasekit import accounts, agent, loopguard
from phasekit import config as config_module
from phasekit.config import Config


@pytest.mark.parametrize("os_name", ["posix", "nt"])
def test_context_hook_settings_round_trips_through_a_posix_shell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, os_name: str
) -> None:
    # Claude Code runs a hook's command in sh (macOS, Linux) or Git Bash (Windows): the command
    # is quoted for a POSIX shell everywhere, and on Windows its paths have forward slashes.
    monkeypatch.setattr(os, "name", os_name)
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
        argv = [sys.executable, "-m", "phasekit", "context-notice", target, source, "-Config", expected_cfg]
        if os_name == "nt":
            argv = [a.replace("\\", "/") for a in argv]
        cmd = hook["hooks"][0]["command"]
        assert shlex.split(cmd) == argv


def _hook_shell() -> list[str] | None:
    """
    The shell Claude Code runs a hook in: Git Bash on Windows (never the WSL launcher in
    System32 or WindowsApps, which runs Linux), /bin/sh elsewhere. None when there is none.
    """
    if sys.platform != "win32":
        return ["/bin/sh", "-c"] if os.path.exists("/bin/sh") else None
    candidates = [shutil.which("bash"), r"C:\Program Files\Git\bin\bash.exe"]
    for found in candidates:
        if not found or not os.path.isfile(found):
            continue
        low = os.path.normcase(os.path.abspath(found))
        windows = os.path.normcase(os.environ.get("SYSTEMROOT", r"C:\Windows"))
        if low.startswith(windows + os.sep) or "windowsapps" in low:
            continue
        return [found, "-c"]
    return None


@pytest.mark.skipif(_hook_shell() is None, reason="no Git Bash (Windows) or /bin/sh to run the hook in")
def test_the_hook_command_runs_in_the_real_shell_and_prints_the_notice(tmp_path: Path) -> None:
    shell = _hook_shell()
    assert shell is not None
    repo = tmp_path / "proj with space $x `y` 'q'"
    repo.mkdir()
    (repo / "PLAN.md").write_text("# Plan\n\n## 1. PHASE A - Only\n\n### A.1 the only task\n\n"
                                  "## 2. Ledger\n\n- [ ] A.1 the only task\n", encoding="utf-8")
    (repo / "PROMPTS.md").write_text("# Prompts\n\n## task\n\nDo {{TASK}}.\n", encoding="utf-8")
    (repo / "phasekit.json").write_text(json.dumps({
        "plan": "PLAN.md", "prompts": "PROMPTS.md", "notify": False, "lessons": False, "handoff": False,
        "gates": [{"name": "good", "run": "exit 0"}],
    }), encoding="utf-8")
    for args in (["init", "-q"], ["add", "-A"],
                 ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "init"]):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
    cfg = config_module.load_config(str(repo / "phasekit.json"))
    hooks = json.loads(loopguard.context_hook_settings(cfg, "A.1"))["hooks"]["SessionStart"]
    command = next(h for h in hooks if h["matcher"] == "compact")["hooks"][0]["command"]
    done = subprocess.run([*shell, command], cwd=repo, capture_output=True, timeout=120, check=False)
    out = done.stdout.decode("utf-8", errors="replace")
    assert done.returncode == 0, (command, out, done.stderr.decode("utf-8", errors="replace"))
    assert "PHASEKIT CONTEXT NOTICE (task A.1, after a compaction)." in out, (command, out)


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
