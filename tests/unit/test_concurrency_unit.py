from __future__ import annotations

import json
import multiprocessing
import os
import socket
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from phasekit import accounts, auto, config, limits, review, usage
from phasekit.config import Config
from phasekit.plan import CaseInsensitiveDict
from phasekit.usage import AccountReading


def _worker_update_limits(home_dir: str, claude_home: str, idx: int, iterations: int) -> None:
    os.environ["PHASEKIT_HOME"] = home_dir
    os.environ["PHASEKIT_CLAUDE_HOME"] = claude_home
    accts = accounts.claude_accounts(claude_home)
    name = f"acct-{idx}"
    for step in range(iterations):
        until = datetime.now() + timedelta(minutes=10 + idx * 10 + step)
        accounts.set_account_limited(name, until, accts)


def _worker_update_usage(log_dir: str, idx: int) -> None:
    log_file = Path(log_dir) / f"phase-T.{idx}-20261208-12000{idx}.log"
    ev = json.dumps({
        "type": "result",
        "total_cost_usd": 0.25 * (idx + 1),
        "usage": {"input_tokens": 100, "output_tokens": 20},
    })
    log_file.write_text(ev + "\n", encoding="utf-8")
    usage.usage_history(log_dir)


def _worker_update_readings(home_dir: str, claude_home: str, idx: int, now_unix: float) -> None:
    os.environ["PHASEKIT_HOME"] = home_dir
    os.environ["PHASEKIT_CLAUDE_HOME"] = claude_home
    readings: CaseInsensitiveDict[CaseInsensitiveDict[AccountReading]] = CaseInsensitiveDict()
    win: CaseInsensitiveDict[AccountReading] = CaseInsensitiveDict()
    win["five_hour"] = AccountReading(pct=10.0 + idx, resets_at=now_unix + 3600, t=now_unix + idx)
    readings[f"acct-{idx}"] = win
    accounts.share_readings(readings, now_unix)


def test_atomic_write_bytes_retries_permission_error_and_cleans_up_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "sub" / "state.json"
    real_replace = os.replace
    attempts = {"count": 0}

    def flaky_replace(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise PermissionError(5, "Access denied")
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", flaky_replace)
    monkeypatch.setattr(config.time, "sleep", lambda _s: None)
    config.atomic_write_bytes(target, b'{"ok":true}\n')
    assert attempts["count"] == 3
    assert target.read_bytes() == b'{"ok":true}\n'
    assert [p.name for p in target.parent.iterdir()] == ["state.json"]

    def always_deny(_src: str | os.PathLike[str], _dst: str | os.PathLike[str]) -> None:
        raise PermissionError(5, "Always denied")

    monkeypatch.setattr(os, "replace", always_deny)
    with pytest.raises(PermissionError):
        config.atomic_write_bytes(target, b'{"ok":false}\n')
    # Original file remains intact and no orphan temp files remain.
    assert target.read_bytes() == b'{"ok":true}\n'
    assert [p.name for p in target.parent.iterdir()] == ["state.json"]


def test_multiprocess_concurrent_state_updates_preserve_all_entries(tmp_path: Path) -> None:
    home_dir = tmp_path / "phasekit-home"
    claude_home = tmp_path / "claude-home"
    log_dir = tmp_path / "logs"
    home_dir.mkdir()
    claude_home.mkdir()
    log_dir.mkdir()

    workers = 6
    for i in range(workers):
        acct_dir = claude_home / f".claude-acct-{i}"
        acct_dir.mkdir()
        (acct_dir / ".credentials.json").write_text("{}", encoding="utf-8")
        (acct_dir / ".claude.json").write_text(
            json.dumps({"oauthAccount": {"accountUuid": f"uuid-{i}", "emailAddress": f"u{i}@example.com"}}),
            encoding="utf-8",
        )

    ctx = multiprocessing.get_context("spawn")
    now_unix = datetime.now().timestamp()

    procs: list[multiprocessing.process.BaseProcess] = []
    for i in range(workers):
        procs.append(ctx.Process(target=_worker_update_limits, args=(str(home_dir), str(claude_home), i, 3)))
        procs.append(ctx.Process(target=_worker_update_usage, args=(str(log_dir), i)))
        procs.append(ctx.Process(target=_worker_update_readings, args=(str(home_dir), str(claude_home), i, now_unix)))

    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=60)
        assert p.exitcode == 0, f"worker failed with exitcode {p.exitcode}"

    limits_data = json.loads((home_dir / "account-limits.json").read_text(encoding="utf-8-sig"))
    assert {f"acct-{i}" for i in range(workers)}.issubset(limits_data.keys()), limits_data

    cache_data = json.loads((log_dir / usage.CACHE_NAME).read_text(encoding="utf-8-sig"))
    assert len(cache_data) == workers, cache_data
    for i in range(workers):
        assert f"phase-T.{i}-20261208-12000{i}.log" in cache_data

    readings_data = json.loads((home_dir / "account-readings.json").read_text(encoding="utf-8-sig"))
    assert {f"acct-{i}" for i in range(workers)}.issubset(readings_data.keys()), readings_data


def test_wait_for_owner_writes_machine_and_checks_answer_after_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    log_dir = repo / ".phasekit" / "logs"
    log_dir.mkdir(parents=True)
    plan = repo / "PLAN.md"
    plan.write_text("# Plan\n\n### A.1 Task\n\n**Done when.** ok\n", encoding="utf-8")
    cfg = Config(
        config_path=str(repo / "phasekit.json"),
        config_dir=str(repo),
        working_dir=str(repo),
        code_dir=str(repo),
        plan=str(plan),
        log_dir=str(log_dir),
        escalation_timeout_hours=0.0001,
    )
    seq = auto._Sequence(cfg, auto.AutoOptions())
    answer_file = Path(auto.owner_answer_file(cfg))
    seen_waiting: dict[str, Any] = {}

    def fake_notify(*_args: Any, **_kwargs: Any) -> None:
        # Simulate auto-waiting.json inspection and an answer arriving just as the deadline expires.
        seen_waiting.update(json.loads(Path(auto.owner_wait_file(cfg)).read_text(encoding="utf-8")))
        answer_file.write_text("Owner late-boundary answer", encoding="utf-8")

    monkeypatch.setattr(limits, "notify_owner", fake_notify)
    monkeypatch.setattr(auto, "write_auto_progress", lambda *_a, **_k: None)
    monkeypatch.setattr(auto, "write_host", lambda *_a, **_k: None)
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(seq, "_send_answer", lambda target, msg, _what: sent.append((target, msg)))
    monkeypatch.setattr(review, "add_arbiter_decision", lambda *_a, **_k: "decisions.md")

    # Force the while loop condition (datetime.now() < until) to exit immediately after notify_owner,
    # exercising the post-deadline final check of auto-answer.txt.
    real_dt = auto.datetime

    class _ImmediateExpiry:
        calls = 0

        @classmethod
        def now(cls) -> datetime:
            cls.calls += 1
            if cls.calls == 1:
                return real_dt(2026, 12, 8, 12, 0, 0)
            return real_dt(2026, 12, 8, 12, 5, 0)

    monkeypatch.setattr(auto, "datetime", _ImmediateExpiry)

    res = seq._wait_for_owner("A.1", "Which?", review.ArbiterResult("ESCALATE", "Recommend B.", ""))
    assert res is not None
    assert res.decision == "ANSWER"
    assert res.text == "Owner late-boundary answer"
    assert seen_waiting["machine"] == socket.gethostname()
    assert seen_waiting["target"] == "A.1"
    assert sent and "Owner late-boundary answer" in sent[0][1]
    assert not answer_file.exists()
    assert not Path(auto.owner_wait_file(cfg)).exists()
