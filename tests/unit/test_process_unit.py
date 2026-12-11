"""Unit tests for Task 4.5 O(1) process_start, single-snapshot tree kills, and process_count."""

from __future__ import annotations

import io
import os
import subprocess
import sys
import time
from pathlib import Path

from phasekit import agent, git as git_module, loopguard, models, sequence_state, streams


def test_process_start_live_and_dead_pid_without_enumerating(monkeypatch) -> None:
    def forbid_scan():
        raise AssertionError("agent._processes() must not be called by process_start")

    monkeypatch.setattr(agent, "_processes", forbid_scan)

    own_start = agent.process_start(os.getpid())
    assert isinstance(own_start, float)
    assert 1_600_000_000.0 < own_start <= time.time() + 5.0
    ok, got_start = sequence_state._process_start(os.getpid())
    assert ok is True and got_start is not None
    assert abs(got_start - own_start) < 0.1

    # Spawn a child and reap it; even while its Popen object still holds a handle on Windows,
    # GetExitCodeProcess detects exit and returns None.
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    dead_pid = child.pid
    child.wait(timeout=120)  # a cap on a hang only: a loaded machine can take seconds to start one
    assert agent.process_start(dead_pid) is None
    assert sequence_state._process_start(dead_pid) == (False, None)

    del child
    assert agent.process_start(-1) is None
    assert agent.process_start(0) is None
    assert agent.process_start(999_999_999) is None


def test_stop_process_tree_uses_single_snapshot_post_order(monkeypatch) -> None:
    monkeypatch.setattr(agent, "_kill_tree_natively", lambda _pid: False)
    scan_calls = 0
    rows = [
        agent.ProcessRow(pid=1000, ppid=1, name="root", start=100.0),
        agent.ProcessRow(pid=1001, ppid=1000, name="child1", start=101.0),
        agent.ProcessRow(pid=1002, ppid=1000, name="child2", start=102.0),
        agent.ProcessRow(pid=1003, ppid=1001, name="grandchild", start=103.0),
        agent.ProcessRow(pid=1004, ppid=1000, name="reused-old", start=50.0),
        agent.ProcessRow(pid=2000, ppid=1, name="unrelated", start=105.0),
    ]

    def one_snapshot():
        nonlocal scan_calls
        scan_calls += 1
        return rows

    terminated: list[int] = []
    monkeypatch.setattr(agent, "_processes", one_snapshot)
    monkeypatch.setattr(agent, "_start_of", lambda row: row.start)
    monkeypatch.setattr(agent, "_terminate", terminated.append)

    agent.stop_process_tree(1000)

    assert scan_calls == 1
    assert set(terminated) == {1003, 1001, 1002, 1000}
    assert terminated.index(1003) < terminated.index(1001)
    assert terminated[-1] == 1000


def test_stream_guard_line_kills_proc_pid_directly_without_select_agent_process(
    tmp_path: Path, monkeypatch
) -> None:
    log_path = str(tmp_path / "run.log")
    session_file = str(tmp_path / "run.session")

    class _FakeProc:
        pid = 77777
        returncode = 0

        def __init__(self) -> None:
            self.stdout = io.BytesIO(b'{"type":"system","subtype":"compact_boundary"}\n')

        def wait(self, timeout: float | None = None) -> int:
            return 0

        def poll(self) -> int:
            return 0

    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: _FakeProc())
    monkeypatch.setattr(streams, "add_log_line", lambda *_a, **_k: None)
    monkeypatch.setattr(streams, "write_stream_line", lambda *_a, **_k: None)
    monkeypatch.setattr(
        agent,
        "select_agent_process",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("select_agent_process should not run")),
    )
    stopped: list[int] = []
    monkeypatch.setattr(agent, "stop_process_tree", stopped.append)

    guard = loopguard.LoopGuard(
        dir=str(tmp_path),
        no_progress_minutes=0.0,
        log_path=log_path,
    )
    monkeypatch.setattr(loopguard, "GUARD", guard)
    monkeypatch.setattr(loopguard, "step_compaction", lambda _g: "compacted too often")

    cmd = models.AgentCommand(backend="claude", exe="claude", args=["-p", "hi"])
    code = agent._stream(cmd, log_path, session_file, launched_at=time.time())
    assert code == 0
    assert stopped == [77777]
    assert guard.action == "compacted too often"


def test_git_process_count_uses_toolhelp_snapshot_on_windows(monkeypatch) -> None:
    # Live host check (no tasklist/mocks): current python process must be countable.
    if os.name == "nt":
        own_exe = Path(sys.executable).stem
    else:
        res = subprocess.run(
            ["ps", "-o", "comm=", "-p", str(os.getpid())],
            capture_output=True,
            text=True,
            check=True,
        )
        own_exe = os.path.basename(res.stdout.strip())
    assert git_module.process_count(own_exe) >= 1

    # Mock Windows branch explicitly and verify subprocess.run (tasklist.exe) is never invoked.
    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setattr(
        git_module.subprocess,
        "run",
        lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("tasklist.exe must not be spawned")),
    )
    monkeypatch.setattr(
        agent,
        "_processes",
        lambda: [
            agent.ProcessRow(1, 0, "git.exe"),
            agent.ProcessRow(2, 0, "GIT.EXE"),
            agent.ProcessRow(3, 0, "claude.exe"),
            agent.ProcessRow(4, 0, "python.exe"),
        ],
    )
    assert git_module.process_count("git") == 2
    assert git_module.process_count("git.exe") == 2
    assert git_module.process_count("claude") == 1
    assert git_module.process_count("missing") == 0
