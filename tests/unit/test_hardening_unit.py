"""Unit tests for Task 2.8 log regexes, JSON key-order resilience, git lock cleanup, and subprocess timeouts."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from phasekit import accounts as accounts_module
from phasekit import config as config_module
from phasekit import doctor as doctor_module
from phasekit import forecast as forecast_module
from phasekit import git as git_module
from phasekit import loopguard as loopguard_module
from phasekit import models as models_module
from phasekit import resilience as resilience_module
from phasekit import streams as streams_module
from phasekit import usage as usage_module


def _minimal_cfg(tmp_path: Path) -> config_module.Config:
    (tmp_path / "PLAN.md").write_text("# Plan\n\n## Ledger\n\n- [ ] A.1 task\n", encoding="utf-8")
    cfg_path = tmp_path / "phasekit.json"
    cfg_path.write_text(json.dumps({"plan": "PLAN.md", "logDir": "logs"}), encoding="utf-8")
    return config_module.load_config(str(cfg_path))


def test_log_regexes_accept_disambiguated_suffix_and_new_log_path_disambiguates(tmp_path: Path, monkeypatch) -> None:
    cfg = _minimal_cfg(tmp_path)
    log_dir = Path(cfg.log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 8, 12, 0, 0)

    monkeypatch.setattr(streams_module, "datetime", FixedDatetime)

    first = Path(streams_module.new_log_path(cfg, "A.1"))
    assert first.name == "phase-A.1-20261208-120000.log"
    first.write_text("", encoding="utf-8")

    second = Path(streams_module.new_log_path(cfg, "A.1"))
    assert second.name == "phase-A.1-20261208-120000-2.log"
    second.write_text(
        "\n".join([
            '{"type":"system","subtype":"init"}',
            '{"type":"assistant","timestamp":"2026-12-08T12:00:01.000Z","request_id":"r1",'
            '"message":{"usage":{"input_tokens":10,"cache_read_input_tokens":0,"cache_creation_input_tokens":0}}}',
            '{"type":"system","subtype":"compact_boundary"}',
            '{"type":"result","subtype":"success","total_cost_usd":0.50}',
        ]) + "\n",
        encoding="utf-8",
    )

    third = Path(streams_module.new_log_path(cfg, "A.1"))
    assert third.name == "phase-A.1-20261208-120000-3.log"

    m_phase = streams_module._TARGET_LOG.match(second.name)
    m_review = streams_module._TARGET_LOG.match("review-A.1-20261208-120000-12.log")
    assert m_phase is not None and m_phase.group("target") == "A.1"
    assert m_review is not None and m_review.group("target") == "A.1"

    compactions = loopguard_module.compaction_summary(str(log_dir))
    assert compactions["A.1"].compactions == 1

    (log_dir / "review-A.1-20261208-120000-2.log").write_text("r\n", encoding="utf-8")
    (log_dir / "arbiter-A.1-20261208-120000-3.log").write_text("a\n", encoding="utf-8")
    sides = forecast_module._side_logs(str(log_dir))
    assert sides["a.1"] == (1, 1)

    stats = usage_module.target_log_stats(str(log_dir))
    assert stats["A.1"].attempts == 2
    assert stats["A.1"].latest_log.endswith("phase-A.1-20261208-120000-2.log")

    # Even with -10.log, numeric suffix ordering wins over lexicographic order in both summary and stats.
    tenth = log_dir / "phase-A.1-20261208-120000-10.log"
    tenth.write_text('{"type":"system","subtype":"compact_boundary"}\n', encoding="utf-8")
    first.write_text(
        '{"type":"system","subtype":"compact_boundary"}\n'
        '{"type":"phasekit","subtype":"loop_guard","state":"looping"}\n',
        encoding="utf-8",
    )
    second.write_text(
        second.read_text(encoding="utf-8") + '{"type":"phasekit","subtype":"loop_guard","state":"looping"}\n',
        encoding="utf-8",
    )
    tenth.write_text(
        '{"type":"system","subtype":"compact_boundary"}\n'
        '{"type":"phasekit","subtype":"loop_guard","state":"progressed"}\n',
        encoding="utf-8",
    )
    comp_ordered = loopguard_module.compaction_summary(str(log_dir))
    assert comp_ordered["A.1"].compactions == 3
    assert comp_ordered["A.1"].looping is False
    stats_ordered = usage_module.target_log_stats(str(log_dir))
    assert stats_ordered["A.1"].latest_log.endswith("phase-A.1-20261208-120000-10.log")


def test_json_key_order_resilience_in_loopguard_usage_and_probe(tmp_path: Path, monkeypatch) -> None:
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    future_reset = int(datetime(2030, 1, 1).timestamp())
    log_file = log_dir / "phase-A.1-20261208-130000-2.log"
    lines = [
        "[phasekit] account main (main)",
        '{"subtype" : "init", "type" : "system"}',
        (
            '{"message" : {"usage" : {"input_tokens" : 100, "cache_creation_input_tokens" : 0, '
            '"cache_read_input_tokens" : 0}}, "request_id" : "req-1", '
            '"timestamp" : "2026-12-08T13:00:05.000Z", "type" : "assistant"}'
        ),
        '{"subtype" : "compact_boundary", "type" : "system"}',
        '{"state" : "looping", "subtype" : "loop_guard", "type" : "phasekit"}',
        (
            f'{{"rate_limit_info" : {{"resetsAt" : {future_reset}, "status" : "allowed", '
            '"utilization" : 0.42, "rateLimitType" : "five_hour"}, '
            '"timestamp" : "2026-12-08T13:00:10.000Z", "type" : "rate_limit_event"}'
        ),
        '{"total_cost_usd" : 1.25, "subtype" : "success", "type" : "result"}',
    ]
    log_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    # Set file mtime far in the past (year 2000) so silent mtime fallback fails the assertion below.
    os.utime(log_file, (946684800, 946684800))

    comp = loopguard_module.compaction_summary(str(log_dir))
    assert comp["A.1"].compactions == 1
    assert comp["A.1"].looping is True

    readings = usage_module.read_log_readings(str(log_file))
    assert len(readings) == 1
    assert readings[0].account == "main"
    assert readings[0].pct == 0.42
    assert readings[0].t == pytest.approx(usage_module.unix_from_utc_ticks(usage_module.utc_ticks("2026-12-08T13:00:10.000Z")))

    parsed = usage_module.read_log_usage(str(log_file))
    assert parsed["usd"] == 1.25
    assert len(parsed["requests"]) == 1
    assert len(parsed["limits"]) == 1

    monkeypatch.setattr(shutil, "which", lambda exe: "/usr/bin/claude" if exe == "claude" else None)
    probe_stdout = (
        f'{{"rate_limit_info": {{"resetsAt": {future_reset}, "status": "allowed", '
        '"utilization": 0.30, "rateLimitType": "five_hour"}, "type": "rate_limit_event"}\n'
    ).encode()
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=0, stdout=probe_stdout, stderr=b""),
    )
    acct = accounts_module.Account(name="main", dir=str(tmp_path / ".claude"), chosen=True)
    result = accounts_module.probe_account(acct, timeout=15)
    assert len(result.readings) == 1
    assert next(iter(result.readings.values())).pct == 0.30


def test_remove_stale_git_lock_resolves_worktree_git_path_and_suppresses_fnf(tmp_path: Path, monkeypatch) -> None:
    repo = tmp_path / "repo"
    wt = tmp_path / "wt"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    (repo / "a.txt").write_text("hi\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "a.txt"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", "-b", "wt-branch", str(wt)], check=True)

    lock_path = Path(git_module._index_lock_path(str(wt)))
    assert lock_path.parent != wt / ".git"
    lock_path.write_text("locked", encoding="utf-8")

    assert resilience_module.remove_stale_git_lock(str(wt), git_is_running=False) is True
    assert not lock_path.exists()
    assert resilience_module.remove_stale_git_lock(str(wt), git_is_running=False) is False

    # Simulate race condition where lock disappears between os.path.exists and os.remove.
    lock_path.write_text("race", encoding="utf-8")

    def raise_fnf(_p: str) -> None:
        raise FileNotFoundError("vanished")

    monkeypatch.setattr(os, "remove", raise_fnf)
    assert git_module.remove_stale_git_lock(str(wt), is_git_running=False) is False


def test_remove_stale_git_lock_decides_by_age_while_some_git_runs(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    lock = tmp_path / ".git" / "index.lock"
    lock.write_text("", encoding="utf-8")
    # Fresh: a git that runs may own it.
    assert git_module.remove_stale_git_lock(str(tmp_path), is_git_running=True) is False
    assert lock.exists()
    # Older than a minute: no git holds index.lock that long, whatever else runs.
    old = time.time() - git_module.STALE_GIT_LOCK_SECONDS - 5
    os.utime(lock, (old, old))
    assert git_module.remove_stale_git_lock(str(tmp_path), is_git_running=True) is True
    assert not lock.exists()


def test_subprocess_timeout_handling_in_accounts_and_cli(tmp_path: Path, monkeypatch) -> None:
    cfg = _minimal_cfg(tmp_path)
    seen_timeouts: list[float] = []

    def fake_timeout(cmd, **kwargs):
        seen_timeouts.append(kwargs["timeout"])
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=kwargs["timeout"])

    monkeypatch.setattr(shutil, "which", lambda exe: "/usr/bin/claude" if exe == "claude" else None)
    monkeypatch.setattr(subprocess, "run", fake_timeout)

    assert accounts_module.claude_logged_in(str(tmp_path / ".claude")) is False
    lines, code = doctor_module._agy_models_run("agy", ["models"])
    assert code == 1
    assert lines == ["agy models timed out after 60s"]

    monkeypatch.setattr(
        models_module,
        "convert_to_agent_command",
        lambda *_a, **_kw: SimpleNamespace(exe="agy", args=["--version"]),
    )
    monkeypatch.setattr(models_module, "command_line", lambda exe, args: [exe, *args])
    finding = doctor_module._live_finding(cfg, [doctor_module.NamedModel("reviewModel", "agy:gemini-fake")], "agy")
    assert finding.level == "error"
    assert finding.where == "-Live agy:gemini-fake"
    assert "agy live check timed out after 120s" in finding.message

    assert seen_timeouts == [30, 60, 120]


def test_a_file_read_while_another_thread_replaces_it_is_never_refused(tmp_path: Path) -> None:
    # Real files, real replaces: on Windows a file being replaced refuses to open for a moment
    # (a plain read_bytes fails dozens of times in a few seconds of this). A runner's mark is
    # read that way by `pause`, `status` and a second `auto` while the runner rewrites it.
    import threading

    mark = tmp_path / "auto-running.json"
    config_module.atomic_write_bytes(mark, b"{}")
    stop = threading.Event()

    def rewrite() -> None:
        while not stop.is_set():
            with contextlib.suppress(PermissionError):  # the writer's own retries are not under test
                config_module.atomic_write_bytes(mark, b'{"pid": 1}')
            time.sleep(0.001)

    writer = threading.Thread(target=rewrite, daemon=True)
    writer.start()
    try:
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            assert config_module.read_replaced_bytes(mark) in (b"{}", b'{"pid": 1}')
            time.sleep(0.0005)
    finally:
        stop.set()
        writer.join(5)
