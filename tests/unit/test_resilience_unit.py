"""Unit tests for Phase 0 fixes."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

from phasekit import cli, config as config_module
from phasekit import limits, resilience, review, run as run_module


def test_wake_lock_spawns_single_inhibitor_and_uses_idle_pipe_on_linux(monkeypatch) -> None:
    resilience.release_wake_lock(force=True)
    closed_fds: list[int] = []
    spawned: list[tuple[list[str], object]] = []
    waits: list[float | None] = []

    class FakeProc:
        def wait(self, timeout: float | None = None) -> int:
            waits.append(timeout)
            if 102 not in closed_fds:
                raise subprocess.TimeoutExpired(cmd="systemd-inhibit", timeout=timeout or 0.5)
            return 0

        def kill(self) -> None:
            raise AssertionError("pipe EOF should end cat without kill()")

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/systemd-inhibit" if name == "systemd-inhibit" else None)
    monkeypatch.setattr(os, "pipe", lambda: (101, 102))
    monkeypatch.setattr(os, "close", lambda fd: closed_fds.append(fd))

    def fake_popen(cmd, **kwargs):
        spawned.append((list(cmd), kwargs.get("stdin")))
        return FakeProc()

    monkeypatch.setattr(subprocess, "Popen", fake_popen)

    try:
        limits.set_machine_awake(quiet=True)
        resilience.keep_awake(dry_run=False)
        limits.set_machine_awake()

        assert len(spawned) == 1
        cmd, stdin_fd = spawned[0]
        assert cmd == [
            "systemd-inhibit",
            "--what=idle",
            "--who=phasekit",
            "--why=a phasekit sequence is running",
            "--mode=block",
            "--",
            "cat",
        ]
        assert "--what=idle:sleep" not in cmd
        assert stdin_fd == 101
        assert closed_fds == [101]

        limits.set_machine_awake(off=True)
        assert 102 not in closed_fds
        resilience.release_wake_lock()
        assert 102 not in closed_fds
        limits.set_machine_awake(off=True)
        assert closed_fds == [101, 102]
        assert len(waits) == 2
    finally:
        resilience.release_wake_lock(force=True)


def test_wake_lock_macos_uses_idle_caffeinate(monkeypatch) -> None:
    resilience.release_wake_lock(force=True)
    spawned: list[list[str]] = []
    killed: list[bool] = []

    class FakeProc:
        def wait(self, timeout: float | None = None) -> int:
            if not killed:
                raise subprocess.TimeoutExpired(cmd="caffeinate", timeout=timeout or 0.5)
            return 0

        def kill(self) -> None:
            killed.append(True)

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/caffeinate" if name == "caffeinate" else None)
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kwargs: spawned.append(list(cmd)) or FakeProc())

    try:
        limits.set_machine_awake()
        assert spawned == [["caffeinate", "-i", "-w", str(os.getpid())]]
        limits.set_machine_awake(off=True)
        assert killed == [True]
    finally:
        resilience.release_wake_lock(force=True)


def test_cli_skips_wake_lock_when_keep_awake_is_false_or_dry_run(tmp_path: Path, monkeypatch) -> None:
    resilience.release_wake_lock(force=True)
    cfg_path = tmp_path / "phasekit.json"
    (tmp_path / "PLAN.md").write_text("# Plan\n", encoding="utf-8")
    (tmp_path / "PROMPTS.md").write_text("# Prompts\n", encoding="utf-8")

    calls: list[bool] = []
    monkeypatch.setattr(resilience, "acquire_wake_lock", lambda **kwargs: calls.append(True) or True)
    monkeypatch.setattr(run_module, "invoke_run", lambda mode, phase, opts: 0)
    monkeypatch.setattr(cli.auto_module, "invoke_auto", lambda opts: 0)
    monkeypatch.setattr(review, "review", lambda cfg, phase: review.ReviewResult("PASS", "", ""))

    def make_args(**overrides: object) -> argparse.Namespace:
        base: dict[str, object] = {
            "command": "run",
            "phase": "A.1",
            "config": str(cfg_path),
            "model": None,
            "effort": None,
            "max_retries": None,
            "wait_minutes": None,
            "text": None,
            "file": None,
            "no_branch": False,
            "dry_run": False,
            "force": False,
            "session": None,
            "targets": None,
            "push": False,
        }
        base.update(overrides)
        return argparse.Namespace(**base)

    cfg_path.write_text(json.dumps({"plan": "PLAN.md", "prompts": "PROMPTS.md", "keepAwake": False}), encoding="utf-8")
    assert cli.run_agent(make_args()) == 0
    assert cli.run_auto(make_args(command="auto", phase=None)) == 0
    assert cli.run_review(make_args(command="review")) == 0
    assert calls == []

    cfg_path.write_text(json.dumps({"plan": "PLAN.md", "prompts": "PROMPTS.md", "keepAwake": True}), encoding="utf-8")
    assert cli.run_agent(make_args(dry_run=True)) == 0
    assert cli.run_auto(make_args(command="auto", phase=None, dry_run=True)) == 0
    assert calls == []

    assert cli.run_agent(make_args(dry_run=False)) == 0
    assert len(calls) == 1
    resilience.release_wake_lock(force=True)


def test_watchdog_once_respects_notify_false_and_true(tmp_path: Path, monkeypatch) -> None:
    log_dir = tmp_path / ".phasekit" / "logs"
    log_dir.mkdir(parents=True)
    plan = tmp_path / "PLAN.md"
    prompts = tmp_path / "PROMPTS.md"
    plan.write_text("# Plan\n", encoding="utf-8")
    prompts.write_text("# Prompts\n", encoding="utf-8")

    now = datetime.now().astimezone()
    recent = [(now - timedelta(minutes=m)).isoformat() for m in (10, 30, 60)]
    (log_dir / "auto-watchdog.json").write_text(json.dumps({"restarts": recent}), encoding="utf-8")
    (log_dir / "auto-running.json").write_text(
        json.dumps(
            {
                "pid": 999999,
                "pidStart": "2020-01-01T00:00:00+00:00",
                "target": "A.1",
                "machine": socket.gethostname(),
            }
        ),
        encoding="utf-8",
    )

    sent: list[tuple[str, str, str]] = []
    monkeypatch.setattr(
        limits,
        "send_notice",
        lambda title, message, kind="done": sent.append((title, message, kind)),
    )

    cfg_path = tmp_path / "phasekit.json"
    cfg_path.write_text(
        json.dumps({"plan": "PLAN.md", "prompts": "PROMPTS.md", "notify": False, "gates": []}),
        encoding="utf-8",
    )
    cfg_quiet = config_module.load_config(str(cfg_path))
    assert resilience.watchdog_once(cfg_quiet, push=False, max_restarts=3, window_minutes=180) == 0
    assert sent == []

    (log_dir / "watchdog-gave-up.txt").unlink()
    cfg_path.write_text(
        json.dumps({"plan": "PLAN.md", "prompts": "PROMPTS.md", "notify": True, "gates": []}),
        encoding="utf-8",
    )
    cfg_loud = config_module.load_config(str(cfg_path))
    assert resilience.watchdog_once(cfg_loud, push=False, max_restarts=3, window_minutes=180) == 0
    assert len(sent) == 1
    assert sent[0][0] == "phasekit: the watchdog gave up"
    assert sent[0][2] == "attention"
