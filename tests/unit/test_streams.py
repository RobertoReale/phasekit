"""Unit tests for phasekit.streams bug fixes (Task 1.4)."""

from __future__ import annotations

import errno
import os
import time
from datetime import datetime
from pathlib import Path

import pytest

from phasekit import config as config_module
from phasekit import streams


def _cfg(tmp_path: Path) -> config_module.Config:
    log_dir = tmp_path / ".phasekit" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    plan = tmp_path / "PLAN.md"
    prompts = tmp_path / "PROMPTS.md"
    plan.write_text("# Plan\n", encoding="utf-8")
    prompts.write_text("# Prompts\n", encoding="utf-8")
    cfg_path = tmp_path / "phasekit.json"
    cfg_path.write_text('{"plan": "PLAN.md", "prompts": "PROMPTS.md"}\n', encoding="utf-8")
    return config_module.load_config(str(cfg_path))


def test_newest_log_ignores_auto_progress_and_watchdog_and_vanishing_files(tmp_path: Path, monkeypatch) -> None:
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    phase_log = log_dir / "phase-A.1-20260610-090000.log"
    phase_log.write_text("{}\n", encoding="utf-8")
    time.sleep(0.02)
    (log_dir / "auto-progress.log").write_text("progress\n", encoding="utf-8")
    (log_dir / "watchdog.log").write_text("watchdog\n", encoding="utf-8")
    (log_dir / "AUTO-PROGRESS.LOG").write_text("upper\n", encoding="utf-8")

    # Vanishing entry whose stat() raises FileNotFoundError should be skipped cleanly.
    vanished = log_dir / "phase-vanished.log"
    vanished.write_text("{}\n", encoding="utf-8")

    real_scandir = os.scandir

    class _WrappedEntry:
        def __init__(self, inner: os.DirEntry[str]) -> None:
            self._inner = inner
            self.name = inner.name
            self.path = inner.path

        def stat(self) -> os.stat_result:
            if self.name == "phase-vanished.log":
                raise FileNotFoundError(self.path)
            return self._inner.stat()

    monkeypatch.setattr(streams.os, "scandir", lambda p: [_WrappedEntry(e) for e in real_scandir(p)])

    assert streams.newest_log(str(log_dir)) == str(phase_log)
    assert streams.newest_log(str(log_dir), by_mtime=True) == str(phase_log)


def test_newest_log_returns_none_when_only_ignored_logs_exist(tmp_path: Path) -> None:
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    (log_dir / "auto-progress.log").write_text("progress\n", encoding="utf-8")
    (log_dir / "watchdog.log").write_text("watchdog\n", encoding="utf-8")
    assert streams.newest_log(str(log_dir)) is None


def test_follow_journal_handles_invalid_utf8_bytes_without_replaying(tmp_path: Path, monkeypatch) -> None:
    journal = tmp_path / "auto-progress.log"
    raw = b"10:00:00  step 1 \xff\xfe ok\n"
    journal.write_bytes(raw)

    said: list[str] = []
    monkeypatch.setattr(streams, "_say", said.append)

    offset, advanced = streams._follow_journal(str(journal), 0)
    assert advanced is True
    assert offset == len(raw)
    assert len(said) == 1
    assert "step 1" in said[0]

    # Second poll must NOT rewind to 0 or reprint!
    said.clear()
    offset2, advanced2 = streams._follow_journal(str(journal), offset)
    assert advanced2 is False
    assert offset2 == len(raw)
    assert said == []

    # Partial line without trailing newline must wait without advancing offset.
    journal.write_bytes(raw + b"10:00:01  partial")
    offset3, advanced3 = streams._follow_journal(str(journal), offset2)
    assert advanced3 is False
    assert offset3 == len(raw)


@pytest.mark.parametrize("birth", ["system", "moves-with-writes"])
def test_watch_logs_holds_partial_line_until_newline(tmp_path: Path, monkeypatch, birth: str) -> None:
    # "moves-with-writes" is a system with no birth time (Linux), where creation_time follows
    # the last write: the log being followed must not count as a newer log and be read again.
    if birth == "moves-with-writes":
        monkeypatch.setattr(streams, "creation_time", lambda st: st.st_mtime)
    cfg = _cfg(tmp_path)
    log_dir = Path(cfg.log_dir)
    log_file = log_dir / "phase-A.1-20260610-090000.log"
    log_file.write_bytes(b'{"type":"assistant","timestamp":"2026-06-10T10:00:00Z","message":{"content":[{"type":"text","text":"hel')

    said: list[str] = []
    monkeypatch.setattr(streams, "_say", said.append)

    polls = 0

    def fake_sleep(_sec: float) -> None:
        nonlocal polls
        polls += 1
        if polls == 1:
            # First poll saw only partial line; nothing should have rendered yet!
            assert not any("hello world" in s or "hel" in s for s in said), said
            with open(log_file, "ab") as f:
                f.write(b'lo world"}]}}\n')
            later = time.time() + 5.0
            os.utime(log_file, (later, later))
        elif polls == 2:
            done = log_dir / "auto-finished.txt"
            done.write_text("Done.\n", encoding="utf-8")
            future = time.time() + 10.0
            os.utime(done, (future, future))

    monkeypatch.setattr(streams.time, "sleep", fake_sleep)

    code = streams.watch_logs(cfg)
    assert code == 0
    hits = [s for s in said if "hello world" in s]
    assert len(hits) == 1, said


def test_watch_logs_exits_zero_on_keyboard_interrupt(tmp_path: Path, monkeypatch) -> None:
    cfg = _cfg(tmp_path)
    monkeypatch.setattr(streams.time, "sleep", lambda _s: (_ for _ in ()).throw(KeyboardInterrupt()))
    assert streams.watch_logs(cfg) == 0


def test_is_sharing_violation_and_add_log_line_fail_fast(tmp_path: Path, monkeypatch) -> None:
    assert streams._is_sharing_violation(FileNotFoundError(errno.ENOENT, "no file")) is False
    assert streams._is_sharing_violation(OSError(errno.ENOSPC, "disk full")) is False
    assert streams._is_sharing_violation(OSError(errno.EROFS, "read only")) is False
    assert streams._is_sharing_violation(PermissionError(errno.EACCES, "denied")) is False
    assert streams._is_sharing_violation(OSError(errno.EAGAIN, "busy")) is True
    assert streams._is_sharing_violation(OSError(errno.EWOULDBLOCK, "busy")) is True

    win_share = PermissionError(13, "sharing violation")
    win_share.winerror = 32
    assert streams._is_sharing_violation(win_share) is True

    sleeps: list[float] = []
    monkeypatch.setattr(streams.time, "sleep", sleeps.append)
    missing = tmp_path / "no-such-dir" / "run.log"
    with pytest.raises(FileNotFoundError):
        streams.add_log_line(str(missing), "hello")
    assert sleeps == []


def test_invoke_logs_resets_stream_clock(tmp_path: Path, monkeypatch) -> None:
    cfg = _cfg(tmp_path)
    log_file = Path(cfg.log_dir) / "phase-A.1-20260610-090000.log"
    log_file.write_text('{"type":"result","subtype":"success","num_turns":2}\n', encoding="utf-8")

    # Seed stale last_time from an earlier run; invoke_logs must clear it.
    streams.STATE.last_time = datetime(2026, 6, 10, 23, 59, 59)
    monkeypatch.setenv("PHASEKIT_NOW", datetime(2026, 6, 10, 8, 15, 0).astimezone().isoformat())

    said: list[str] = []
    monkeypatch.setattr(streams, "_say", said.append)

    assert streams.invoke_logs(cfg) == 0
    assert any("08:15:00  DONE  turns=2" in s for s in said), said
    assert not any("23:59:59" in s for s in said), said


def test_watch_logs_reports_early_stop_without_phase_log(tmp_path: Path, monkeypatch) -> None:
    cfg = _cfg(tmp_path)
    log_dir = Path(cfg.log_dir)
    said: list[str] = []
    monkeypatch.setattr(streams, "_say", said.append)

    polls = 0

    def fake_sleep(_sec: float) -> None:
        nonlocal polls
        polls += 1
        if polls == 1:
            (log_dir / "auto-progress.log").write_text("10:00:00  A.1 : could not start: dirty tree\n", encoding="utf-8")
            stop = log_dir / "auto-stopped.txt"
            stop.write_text("A.1 could not start: working tree is dirty\n", encoding="utf-8")
            future = time.time() + 10.0
            os.utime(stop, (future, future))

    monkeypatch.setattr(streams.time, "sleep", fake_sleep)

    assert streams.watch_logs(cfg) == 1
    assert any("could not start: dirty tree" in s for s in said), said
    assert any("working tree is dirty" in s for s in said), said
    assert not any("No log appeared in 60s" in s for s in said), said


def test_watch_logs_waits_past_60s_while_runner_is_alive(tmp_path: Path, monkeypatch) -> None:
    cfg = _cfg(tmp_path)
    log_dir = Path(cfg.log_dir)
    said: list[str] = []
    monkeypatch.setattr(streams, "_say", said.append)

    clock = [1000.0]
    monkeypatch.setattr(streams.time, "time", lambda: clock[0])
    monkeypatch.setattr(streams, "_runner_alive_here", lambda _c: True)

    polls = 0

    def fake_sleep(_sec: float) -> None:
        nonlocal polls
        polls += 1
        clock[0] += 40.0
        if polls == 2:
            # 80s elapsed, still alive: phase log now appears and finishes cleanly.
            (log_dir / "phase-A.1-20260610-090000.log").write_text(
                '{"type":"result","subtype":"success","num_turns":1}\n', encoding="utf-8",
            )
        elif polls == 3:
            done = log_dir / "auto-finished.txt"
            done.write_text("Done.\n", encoding="utf-8")
            os.utime(done, (clock[0] + 5.0, clock[0] + 5.0))

    monkeypatch.setattr(streams.time, "sleep", fake_sleep)

    assert streams.watch_logs(cfg) == 0
    assert not any("No log appeared in 60s" in s for s in said), said
    assert any("Done." in s for s in said), said


def test_watch_logs_times_out_after_60s_when_no_runner_or_log(tmp_path: Path, monkeypatch) -> None:
    cfg = _cfg(tmp_path)
    said: list[str] = []
    monkeypatch.setattr(streams, "_say", said.append)

    clock = [1000.0]
    monkeypatch.setattr(streams.time, "time", lambda: clock[0])
    monkeypatch.setattr(streams, "_runner_alive_here", lambda _c: False)
    monkeypatch.setattr(streams.time, "sleep", lambda _s: clock.__setitem__(0, clock[0] + 35.0))

    assert streams.watch_logs(cfg) == 1
    assert any("No log appeared in 60s" in s for s in said), said
