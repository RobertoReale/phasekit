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

from phasekit import auto as auto_module
from phasekit import cli, config as config_module
from phasekit import limits, resilience, review, run as run_module, wakelock


def test_wake_lock_spawns_single_inhibitor_and_uses_idle_pipe_on_linux(monkeypatch) -> None:
    wakelock.release_wake_lock(force=True)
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
        wakelock.keep_awake(dry_run=False)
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
        wakelock.release_wake_lock()
        assert 102 not in closed_fds
        limits.set_machine_awake(off=True)
        assert closed_fds == [101, 102]
        assert len(waits) == 2
    finally:
        wakelock.release_wake_lock(force=True)


def test_wake_lock_macos_uses_idle_caffeinate(monkeypatch) -> None:
    wakelock.release_wake_lock(force=True)
    spawned: list[list[str]] = []
    events: list[str] = []
    releasing = False

    class FakeProc:
        def wait(self, timeout: float | None = None) -> int:
            events.append("wait")
            if "kill" not in events:
                if releasing:
                    raise AssertionError("caffeinate must be killed immediately before wait() on macOS")
                raise subprocess.TimeoutExpired(cmd="caffeinate", timeout=timeout or 0.5)
            return 0

        def kill(self) -> None:
            events.append("kill")

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/caffeinate" if name == "caffeinate" else None)
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kwargs: spawned.append(list(cmd)) or FakeProc())

    try:
        limits.set_machine_awake()
        assert spawned == [["caffeinate", "-i", "-w", str(os.getpid())]]
        events.clear()
        releasing = True
        limits.set_machine_awake(off=True)
        assert events == ["kill", "wait"]
    finally:
        wakelock.release_wake_lock(force=True)


def test_cli_skips_wake_lock_when_keep_awake_is_false_or_dry_run(tmp_path: Path, monkeypatch) -> None:
    wakelock.release_wake_lock(force=True)
    cfg_path = tmp_path / "phasekit.json"
    (tmp_path / "PLAN.md").write_text("# Plan\n", encoding="utf-8")
    (tmp_path / "PROMPTS.md").write_text("# Prompts\n", encoding="utf-8")

    calls: list[bool] = []
    monkeypatch.setattr(wakelock, "acquire_wake_lock", lambda **kwargs: calls.append(True) or True)
    monkeypatch.setattr(run_module, "invoke_run", lambda mode, phase, opts: 0)
    monkeypatch.setattr(auto_module, "invoke_auto", lambda opts: 0)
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
    wakelock.release_wake_lock(force=True)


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


def test_process_command_line_quotes_proc_cmdline_tokens(tmp_path: Path, monkeypatch) -> None:
    import builtins

    proc_bytes = b'/usr/bin/python3\x00-m\x00phasekit\x00auto\x00-Config\x00/tmp/Roberto Reale/a"b/phasekit.json\x00'
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os.path, "exists", lambda p: p == "/proc/4242/cmdline")
    real_open = builtins.open

    class FakeBytesReader:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self) -> bytes:
            return proc_bytes

    def fake_open(file, mode="r", *args, **kwargs):
        if file == "/proc/4242/cmdline":
            return FakeBytesReader()
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", fake_open)
    cmd = resilience.process_command_line(4242)
    assert resilience.parse_arguments(resilience.split_command_line_args(cmd)) == [
        "-m",
        "phasekit",
        "auto",
        "-Config",
        '/tmp/Roberto Reale/a"b/phasekit.json',
    ]


def test_start_detached_uses_list2cmdline_and_forward_args_includes_force(monkeypatch) -> None:
    args = argparse.Namespace(
        phase="A.1",
        text='say "hi"',
        file="",
        config=r"C:\my dir\trailing\\",
        model="",
        effort="",
        session="",
        max_retries=None,
        wait_minutes=None,
        targets="",
        push=True,
        no_branch=False,
        force=True,
    )
    fwd = resilience.forward_args("auto", args)
    assert "-Force" in fwd
    assert "-Push" in fwd

    launched: list[str] = []

    class AliveProc:
        pid = 12345

        def poll(self):
            return None

    monkeypatch.setattr(resilience, "interpreter", lambda: ("python.exe", {}))
    monkeypatch.setattr(resilience.time, "sleep", lambda _s: None)
    monkeypatch.setattr(
        resilience,
        "start_hidden",
        lambda exe, arguments, env: launched.append(arguments) or AliveProc(),
    )
    monkeypatch.setattr(resilience, "write_host", lambda *a, **k: None)

    assert resilience.start_detached(fwd) == 0
    assert len(launched) == 1
    assert resilience.parse_arguments(launched[0]) == ["-m", "phasekit", *fwd]


def test_set_runner_mark_records_argv_and_pause_resume_prefers_saved_argv(tmp_path: Path, monkeypatch) -> None:
    from phasekit import orphans, sequence_state

    (tmp_path / "PLAN.md").write_text("# Plan\n", encoding="utf-8")
    (tmp_path / "PROMPTS.md").write_text("# Prompts\n", encoding="utf-8")
    cfg_dir = tmp_path / "dir with spaces"
    cfg_dir.mkdir()
    cfg_path = cfg_dir / "phasekit.json"
    cfg_path.write_text(json.dumps({"plan": "../PLAN.md", "prompts": "../PROMPTS.md"}), encoding="utf-8")
    cfg = config_module.load_config(str(cfg_path))

    saved_argv = ["/venv/phasekit/__main__.py", "auto", "-Force", "-Config", str(cfg_path)]
    monkeypatch.setattr(sys, "argv", saved_argv)
    monkeypatch.setattr(sequence_state, "_process_start", lambda _pid: (True, 1_700_000_000.0))
    sequence_state.set_runner_mark(cfg, "A.1")

    mark = json.loads(Path(sequence_state.runner_file(cfg)).read_text(encoding="utf-8"))
    assert mark["argv"] == saved_argv

    monkeypatch.setattr(resilience, "runner_state", lambda _c: sequence_state.RunnerState(
        pid=os.getpid(), target="A.1", started=None, machine=socket.gethostname(),
        here=True, alive=True, argv=saved_argv,
    ))
    monkeypatch.setattr(resilience, "process_command_line", lambda _pid: "broken fallback cmd")
    monkeypatch.setattr(resilience, "stop_process_tree", lambda _pid: None)
    monkeypatch.setattr(orphans, "orphaned_work", lambda *_a: [])
    monkeypatch.setattr(resilience, "write_host", lambda *a, **k: None)
    assert resilience.invoke_pause(cfg) == 0

    paused = resilience.pause_state(cfg)
    assert paused is not None
    assert paused.argv == saved_argv
    assert "broken fallback" not in paused.command

    # Resume prefers saved argv even if pause.command had no arguments or differed.
    paused_data = json.loads(Path(resilience.pause_file(cfg)).read_text(encoding="utf-8"))
    paused_data["command"] = ""
    Path(resilience.pause_file(cfg)).write_text(json.dumps(paused_data), encoding="utf-8")

    started_args: list[str] = []
    monkeypatch.setattr(resilience, "runner_state", lambda _c: None)
    monkeypatch.setattr(resilience, "remove_stale_git_lock", lambda _d: False)
    monkeypatch.setattr(resilience, "_scheduled_resume_task", lambda _c, _t: False)
    monkeypatch.setattr(
        resilience,
        "start_hidden",
        lambda exe, arguments, env: started_args.append(arguments) or None,
    )
    monkeypatch.setattr(resilience.time, "sleep", lambda _s: None)
    monkeypatch.setattr(resilience.time, "monotonic", iter([0.0, 100.0]).__next__)
    resilience.invoke_resume(cfg)
    assert len(started_args) == 1
    assert resilience.parse_arguments(started_args[0]) == ["-m", "phasekit", *saved_argv[1:]]


def test_windows_resume_task_matching_is_case_insensitive(tmp_path: Path, monkeypatch) -> None:
    cfg_dir = tmp_path / "MyProject"
    cfg_dir.mkdir()
    (cfg_dir / "PLAN.md").write_text("# Plan\n", encoding="utf-8")
    (cfg_dir / "PROMPTS.md").write_text("# Prompts\n", encoding="utf-8")
    cfg_path = cfg_dir / "phasekit.json"
    cfg_path.write_text(json.dumps({"plan": "PLAN.md", "prompts": "PROMPTS.md"}), encoding="utf-8")
    cfg = config_module.load_config(str(cfg_path))

    alt_case_path = str(cfg_path).swapcase()
    xml = f"<Task><Actions><Exec><Arguments>-m phasekit resume-at-logon -Run -Config &quot;{alt_case_path}&quot;</Arguments></Exec></Actions></Task>"

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(os.path, "normcase", lambda p: p.lower().replace("/", "\\"))
    monkeypatch.setattr(resilience, "_schtasks_xml", lambda _task: xml)

    assert resilience._scheduled_resume_task(cfg, "phasekit-resume-test") is True
    assert resilience._resume_task_for(cfg, "windows", "phasekit-resume-test") is True
