"""Unit tests for Task 2.5 gate cwd, bracket paths, and configurable shell."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from phasekit import config as config_module
from phasekit import gates as gates_module


def test_resolve_gate_cwd_handles_relative_and_rooted_paths(tmp_path: Path, monkeypatch) -> None:
    cfg = config_module.Config(
        config_path=str(tmp_path / "phasekit.json"),
        config_dir=str(tmp_path),
        working_dir=str(tmp_path / "work"),
        code_dir=str(tmp_path),
    )
    assert gates_module.resolve_gate_cwd(cfg, None) == cfg.working_dir
    rel = gates_module.resolve_gate_cwd(cfg, "sub/dir")
    assert rel == gates_module.join_path(str(tmp_path), "sub/dir")

    abs_dir = str((tmp_path / "external").resolve())
    assert gates_module.resolve_gate_cwd(cfg, abs_dir) == str(Path(abs_dir))

    monkeypatch.setattr(config_module.os, "name", "nt")
    assert gates_module.resolve_gate_cwd(cfg, r"C:\other\place") == gates_module.os.path.normpath(r"C:\other\place")


def test_test_path_checks_literal_existence_before_globbing(tmp_path: Path) -> None:
    bracket_dir = tmp_path / "app" / "[id]"
    bracket_dir.mkdir(parents=True)
    # Also create sibling directory 'i' which glob("[id]") would otherwise match!
    (tmp_path / "app" / "i").mkdir()
    assert gates_module._test_path(str(bracket_dir)) == str(bracket_dir)

    glob_hit = gates_module._test_path(str(tmp_path / "app" / "i*"))
    assert glob_hit == str(tmp_path / "app" / "i")
    assert gates_module._test_path(str(tmp_path / "app" / "missing")) is None


def test_config_validates_top_level_and_per_gate_shell(tmp_path: Path) -> None:
    (tmp_path / "PLAN.md").write_text("# Plan\n", encoding="utf-8")
    (tmp_path / "PROMPTS.md").write_text("# Prompts\n", encoding="utf-8")
    cfg_path = tmp_path / "phasekit.json"

    for valid in ("auto", "native", "pwsh", "sh", "cmd", " SH "):
        cfg_path.write_text(
            json.dumps({
                "plan": "PLAN.md",
                "prompts": "PROMPTS.md",
                "shell": valid,
                "gates": [{"name": "g", "run": "echo ok", "shell": "native"}],
            }),
            encoding="utf-8",
        )
        cfg = config_module.load_config(str(cfg_path))
        assert cfg.shell == valid.strip().lower()

    cfg_path.write_text(
        json.dumps({"plan": "PLAN.md", "prompts": "PROMPTS.md", "shell": "fish", "gates": []}),
        encoding="utf-8",
    )
    with pytest.raises(config_module.ConfigError, match='"shell"'):
        config_module.load_config(str(cfg_path))

    cfg_path.write_text(
        json.dumps({
            "plan": "PLAN.md",
            "prompts": "PROMPTS.md",
            "gates": [{"name": "web", "run": "npm test", "shell": "zsh"}],
        }),
        encoding="utf-8",
    )
    with pytest.raises(config_module.ConfigError, match="gate 'web' \"shell\""):
        config_module.load_config(str(cfg_path))


def test_run_command_dispatches_shell_modes_and_per_gate_override(tmp_path: Path, monkeypatch) -> None:
    seen: list[tuple[object, bool]] = []

    def fake_run(cmd, **kwargs):
        seen.append((cmd, bool(kwargs.get("shell", False))))
        return SimpleNamespace(returncode=0, stdout=b"ok\n")

    monkeypatch.setattr(subprocess, "run", fake_run)

    # POSIX native uses /bin/sh (or sh) instead of pwsh even if pwsh is on PATH.
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(gates_module, "pwsh_executable", lambda: "/usr/bin/pwsh")
    monkeypatch.setattr(gates_module.os.path, "exists", lambda p: p == "/bin/sh")
    code, _ = gates_module.run_command("FOO=bar pytest", str(tmp_path), shell="native")
    assert code == 0
    assert seen[-1] == (["/bin/sh", "-c", "FOO=bar pytest"], False)

    # Explicit sh works identically.
    code, _ = gates_module.run_command("echo hi", str(tmp_path), shell="sh")
    assert code == 0
    assert seen[-1] == (["/bin/sh", "-c", "echo hi"], False)

    # Explicit pwsh fails clearly if pwsh is missing.
    monkeypatch.setattr(gates_module, "pwsh_executable", lambda: None)
    code, out = gates_module.run_command("exit 0", str(tmp_path), shell="pwsh")
    assert code == 1 and "pwsh is not installed" in out[0]

    # Explicit cmd on POSIX uses cmd if found, else fails clearly.
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    code, out = gates_module.run_command("echo hi", str(tmp_path), shell="cmd")
    assert code == 1 and "cmd is not installed" in out[0]

    # Windows cmd mode uses shell=True.
    monkeypatch.setattr(sys, "platform", "win32")
    code, _ = gates_module.run_command("echo hi", str(tmp_path), shell="cmd")
    assert code == 0
    assert seen[-1] == ("echo hi", True)

    # run_gates passes per-gate shell override over config.shell.
    dispatched: list[str] = []
    monkeypatch.setattr(gates_module, "run_command", lambda run, cwd, shell="auto": dispatched.append(shell) or (0, []))
    monkeypatch.setattr(gates_module, "_test_path", lambda p: p)
    monkeypatch.setattr(gates_module, "write_host", lambda *a, **k: None)
    cfg = config_module.Config(
        config_path=str(tmp_path / "phasekit.json"),
        config_dir=str(tmp_path),
        working_dir=str(tmp_path),
        code_dir=str(tmp_path),
        shell="sh",
        gates=[{"name": "g1", "run": "a"}, {"name": "g2", "run": "b", "shell": "cmd"}],
    )
    assert gates_module.run_gates(cfg) == 0
    assert dispatched == ["sh", "cmd"]
