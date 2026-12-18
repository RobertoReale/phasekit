"""Unit tests for Task 2.3 forecast and dateFormat lint fixes."""

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

from phasekit import accounts as accounts_module
from phasekit import config as config_module
from phasekit import forecast as forecast_module
from phasekit import git as git_module
from phasekit import models as models_module
from phasekit import plan as plan_module
from phasekit import usage as usage_module


def test_frame_forecast_excludes_active_account(tmp_path: Path, monkeypatch) -> None:
    home = tmp_path / "home"
    accounts_root = home / "accounts"
    for folder in (".claude", ".claude-b"):
        (accounts_root / folder).mkdir(parents=True)
        (accounts_root / folder / ".credentials.json").write_text("{}", encoding="utf-8")

    monkeypatch.setenv("PHASEKIT_HOME", str(home))
    monkeypatch.setenv("PHASEKIT_CLAUDE_HOME", str(accounts_root))
    accounts_module.set_active_account("main")
    accounts_module.set_account_limited("b", datetime.now() + timedelta(hours=2))

    cfg = config_module.Config(
        config_path=str(tmp_path / "phasekit.json"),
        config_dir=str(tmp_path),
        working_dir=str(tmp_path),
        code_dir=str(tmp_path),
        log_dir=str(tmp_path / "logs"),
        switch_accounts=True,
    )
    seen: list[str] = []
    real_select = accounts_module.select_free_account

    def spy_select(exclude: str, home_dir: str | None = None):
        seen.append(exclude)
        return real_select(exclude, home_dir)

    monkeypatch.setattr(accounts_module, "select_free_account", spy_select)
    monkeypatch.setattr(forecast_module, "usage_history", lambda _d: usage_module.new_spend_index([], []))

    captured: list[str] = []
    monkeypatch.setattr(
        forecast_module,
        "completion_forecast",
        lambda rows, history, elsewhere="none": captured.append(elsewhere) or None,
    )
    assert forecast_module._frame_forecast(cfg, []) is None
    assert seen == ["main"]
    assert captured == ["none"]


def test_a_reading_is_marked_old_after_a_quarter_of_an_hour() -> None:
    # 2026-12-18: the dashboard showed 22% for an account at 93%, read 35 minutes before, unmarked.
    now = datetime(2026, 6, 10, 10, 30)
    account = accounts_module.Account(name="b", dir="nowhere")

    def shown(minutes: int) -> list[str]:
        read_at = (now - timedelta(minutes=minutes)).timestamp()
        readings = usage_module.CaseInsensitiveDict()
        readings["b"] = usage_module.CaseInsensitiveDict()
        readings["b"]["five_hour"] = usage_module.AccountReading(0.22, (now + timedelta(hours=4)).timestamp(), read_at)
        lines = forecast_module.format_account_lines(
            readings, accounts=[account], limits=usage_module.CaseInsensitiveDict(), now=now)
        return [line.text for line in lines]

    fresh = shown(14)
    assert len(fresh) == 1 and "old" not in fresh[0], fresh
    late = shown(35)
    assert late[0].endswith(", old: may be higher now"), late
    assert "phasekit account -Live" in late[1], late


def test_frame_row_passes_allow_no_commits(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "-q", "-b", "main", str(tmp_path)], check=True, capture_output=True)
    for k, v in (("user.email", "test@example.invalid"), ("user.name", "test")):
        subprocess.run(["git", "-C", str(tmp_path), "config", k, v], check=True, capture_output=True)
    (tmp_path / "PLAN.md").write_text(
        "# Plan\n\n## 1. PHASE A - Only\n\n### A.1 - Notes only\n\n**Done when.** ok\n\n"
        "## 2. Ledger\n\n- [x] A.1 Notes only\n",
        encoding="utf-8",
    )
    (tmp_path / "PROMPTS.md").write_text("# Prompts\n\n## task\n\nDo {{TASK}}.\n", encoding="utf-8")
    cfg_path = tmp_path / "phasekit.json"
    cfg_path.write_text(json.dumps({"plan": "PLAN.md", "prompts": "PROMPTS.md", "gates": []}), encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", "init"], check=True, capture_output=True)

    cfg = config_module.load_config(str(cfg_path))
    snap = git_module.repo_snapshot(cfg)
    item = models_module.SequenceEntry(target="A.1", allow_no_commits=True)
    outline = plan_module.Outline(phases=plan_module.CaseInsensitiveDict(), targets=plan_module.CaseInsensitiveDict())
    labels: plan_module.CaseInsensitiveDict[str] = plan_module.CaseInsensitiveDict()

    row = forecast_module._frame_row(cfg, item, snap, None, labels, outline, 0, 10)
    assert row.state == "done"


def test_forecast_walk_handles_null_resets_at_on_exhausted_seven_day() -> None:
    now = 1_700_000_000.0
    allowance = {
        "five_hour": forecast_module.WalkAllowance(size=50.0, used=0.0, resets_at=None),
        "seven_day": forecast_module.WalkAllowance(size=100.0, used=1.0, resets_at=None),
    }
    walk = forecast_module.forecast_walk([(10.0, 5.0)], allowance, now, overhead_minutes=0)
    assert walk.waits == 1
    assert walk.finish == now + 168 * 3600.0 + 600.0


def test_allowance_model_normalizes_resets_at_types() -> None:
    now = 1_700_000_000.0
    resets = now + 7200.0
    history = usage_module.new_spend_index(
        [{"t": now - 600.0, "usd": 10.0}],
        [{"t": now - 100.0, "type": "five_hour", "status": "allowed", "util": 0.4, "resetsAt": str(int(resets))}],
    )
    model = forecast_module.allowance_model(history, now)
    assert model["five_hour"].reading == 0.4
    assert model["five_hour"].used == 0.4


def test_lint_warns_on_lowercase_mm_date_format_without_hh_or_mm(tmp_path: Path) -> None:
    (tmp_path / "PLAN.md").write_text(
        "# Plan\n\n## 1. PHASE A - Only\n\n### A.1 - Only\n\n**Done when.** ok\n\n## 2. Ledger\n\n- [ ] A.1 ok\n",
        encoding="utf-8",
    )
    (tmp_path / "PROMPTS.md").write_text("# Prompts\n\n## task\n\n```\nDo {{TASK}}.\n```\n", encoding="utf-8")
    cfg_path = tmp_path / "phasekit.json"

    cfg_path.write_text(
        json.dumps({"plan": "PLAN.md", "prompts": "PROMPTS.md", "dateFormat": "dd/mm/yyyy", "gates": []}),
        encoding="utf-8",
    )
    findings = plan_module.lint_plan(config_module.load_config(str(cfg_path)))
    assert any(
        f.level == "warning" and "did you mean 'MM' for month? 'mm' means minutes" in f.message
        for f in findings
    )

    for ok_fmt in ("dd/MM/yyyy HH:mm", "iso"):
        cfg_path.write_text(
            json.dumps({"plan": "PLAN.md", "prompts": "PROMPTS.md", "dateFormat": ok_fmt, "gates": []}),
            encoding="utf-8",
        )
        ok_findings = plan_module.lint_plan(config_module.load_config(str(cfg_path)))
        assert not any("did you mean 'MM' for month?" in f.message for f in ok_findings)
