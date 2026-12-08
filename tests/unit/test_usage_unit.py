"""Unit tests for phasekit.usage caches (Task 4.1)."""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

from phasekit import usage


def test_usage_caches_bounded_across_500_appends_and_prune_deleted_files(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(usage, "_LOG_SPEND_CACHE", {})
    monkeypatch.setattr(usage, "_READINGS_CACHE", {})

    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    log_file = log_dir / "phase-1.1-20260610-120000.log"
    other_file = log_dir / "phase-1.2-20260610-120000.log"
    other_file.write_text("[phasekit] account main\n", encoding="utf-8")

    with open(log_file, "w", encoding="utf-8") as fh:
        fh.write("[phasekit] account main\n")

    now = datetime(2026, 6, 10, 12, 30, 0)
    last_spend = usage.TargetSpend()
    last_readings: usage.Readings = usage.CaseInsensitiveDict()

    for i in range(500):
        assistant_line = json.dumps({
            "type": "assistant",
            "request_id": f"req-{i}",
            "timestamp": "2026-06-10T12:00:00Z",
            "message": {
                "usage": {
                    "input_tokens": 10,
                    "cache_creation_input_tokens": 0,
                    "cache_read_input_tokens": 0,
                    "output_tokens": 5,
                }
            },
        })
        rate_line = json.dumps({
            "type": "rate_limit_event",
            "rate_limit_info": {
                "rateLimitType": "five_hour",
                "status": "allowed",
                "resetsAt": 1781100000,
                "utilization": round((i + 1) / 500.0, 4),
            },
        })
        with open(log_file, "a", encoding="utf-8") as fh:
            fh.write(assistant_line + "\n" + rate_line + "\n")

        last_spend = usage.target_spend(str(log_dir), "1.1")
        last_readings = usage.account_readings(str(log_dir), now)

    assert last_spend.requests == 500
    assert abs(last_readings["main"]["five_hour"].pct - 1.0) < 1e-6

    # Only log_file was queried for target 1.1; other_file wasn't queried for target_spend,
    # while account_readings scanned both *.log files.
    assert len(usage._LOG_SPEND_CACHE) == 1

    # Remove other_file so only log_file remains in log_dir and verify both caches have len == 1.
    other_file.unlink()
    usage.target_spend(str(log_dir) + os.sep, "1.1")
    usage.account_readings(str(log_dir) + os.sep, now)
    assert len(usage._LOG_SPEND_CACHE) == 1
    assert len(usage._READINGS_CACHE) == 1

    # Delete log_file and verify scanning log_dir prunes the vanished file from both caches.
    log_file.unlink()
    usage.target_spend(str(log_dir), "1.1")
    usage.account_readings(str(log_dir), now)
    assert len(usage._LOG_SPEND_CACHE) == 0
    assert len(usage._READINGS_CACHE) == 0


def test_target_spend_prune_preserves_other_targets_in_same_dir(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(usage, "_LOG_SPEND_CACHE", {})
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    f1 = log_dir / "phase-1.1-20260610-120000.log"
    f2 = log_dir / "phase-1.2-20260610-120000.log"
    f1.write_text("[phasekit] account main\n", encoding="utf-8")
    f2.write_text("[phasekit] account main\n", encoding="utf-8")

    usage.target_spend(str(log_dir), "1.1")
    usage.target_spend(str(log_dir), "1.2")
    assert len(usage._LOG_SPEND_CACHE) == 2

    # Scanning for 1.1 while f2 still exists must keep f2 cached.
    usage.target_spend(str(log_dir), "1.1")
    assert len(usage._LOG_SPEND_CACHE) == 2

    # Deleting f2 and scanning for 1.1 prunes f2 as well.
    f2.unlink()
    usage.target_spend(str(log_dir), "1.1")
    assert len(usage._LOG_SPEND_CACHE) == 1
