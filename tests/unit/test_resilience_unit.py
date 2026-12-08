"""Unit tests for Phase 0 fixes."""

from __future__ import annotations

import json
import socket
from datetime import datetime, timedelta
from pathlib import Path

from phasekit import config as config_module
from phasekit import limits, resilience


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
