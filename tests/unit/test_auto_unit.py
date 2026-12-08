"""Unit tests for dry-run side-effect isolation in auto."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from phasekit import auto as auto_module
from phasekit import gates as gates_module
from phasekit import limits as limits_module


def test_invoke_auto_dry_run_skips_notifications_and_markers(tmp_path: Path, monkeypatch) -> None:
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True, capture_output=True)
    for k, v in (("user.email", "test@example.invalid"), ("user.name", "test")):
        subprocess.run(["git", "-C", str(tmp_path), "config", k, v], check=True, capture_output=True)
    (tmp_path / "PLAN.md").write_text(
        "# Plan\n\n## 1. Phase A\n\n### A.1 - Only\n\n**Done when.** ok\n\n## 2. Ledger\n\n- [ ] A.1 ok\n",
        encoding="utf-8",
    )
    (tmp_path / "PROMPTS.md").write_text("# Prompts\n\n## task\n\nDo {{TASK}}.\n", encoding="utf-8")
    cfg_path = tmp_path / "phasekit.json"
    cfg_path.write_text(
        json.dumps(
            {
                "plan": "PLAN.md",
                "prompts": "PROMPTS.md",
                "notify": True,
                "notifyUrl": "http://127.0.0.1:9/unused",
                "gates": [],
                "autoSequence": ["A.1"],
            }
        ),
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", "init"], check=True, capture_output=True)

    log_dir = tmp_path / ".phasekit" / "logs"
    log_dir.mkdir(parents=True)
    pause_file = log_dir / "auto-paused.json"
    stop_file = log_dir / "auto-stopped.txt"
    journal_file = log_dir / "auto-progress.log"
    pause_file.write_text('{"target": "A.1"}\n', encoding="utf-8")
    stop_file.write_text("prior stop\n", encoding="utf-8")
    journal_file.write_text("prior log\n", encoding="utf-8")

    notices: list[tuple[str, str]] = []
    monkeypatch.setattr(limits_module, "send_notice", lambda title, msg, kind="done": notices.append(("desk", title)))
    monkeypatch.setattr(limits_module, "push_notice", lambda url, title, msg, kind="done": notices.append(("push", title)) or True)
    monkeypatch.setattr(auto_module, "write_host", lambda *a, **k: None)

    gates_module.AUTO_JOURNAL = None
    opts = auto_module.AutoOptions(config=str(cfg_path), dry_run=True, force=True)
    cwd_before = Path.cwd()
    try:
        assert auto_module.invoke_auto(opts) == 0
    finally:
        import os

        os.chdir(cwd_before)
        gates_module.AUTO_JOURNAL = None

    assert notices == []
    assert pause_file.read_text(encoding="utf-8") == '{"target": "A.1"}\n'
    assert stop_file.read_text(encoding="utf-8") == "prior stop\n"
    assert journal_file.read_text(encoding="utf-8") == "prior log\n"
    assert not (log_dir / "auto-finished.txt").exists()
    assert not (log_dir / "auto-running.json").exists()
