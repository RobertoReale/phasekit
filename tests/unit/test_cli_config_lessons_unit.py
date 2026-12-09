"""Unit tests for Task 2.6 targeted cli, auto, config, and lessons fixes."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from phasekit import accounts as accounts_module
from phasekit import auto as auto_module
from phasekit import cli
from phasekit import config as config_module
from phasekit import forecast as forecast_module
from phasekit import gates as gates_module
from phasekit import lessons as lessons_module
from phasekit import review as review_module


def test_run_account_honors_explicit_config_when_cwd_has_none(tmp_path: Path, monkeypatch) -> None:
    empty_cwd = tmp_path / "no_cfg"
    empty_cwd.mkdir()
    monkeypatch.chdir(empty_cwd)

    cfg_dir = tmp_path / "proj"
    cfg_dir.mkdir()
    (cfg_dir / "PLAN.md").write_text("# Plan\n", encoding="utf-8")
    (cfg_dir / "PROMPTS.md").write_text("# Prompts\n", encoding="utf-8")
    cfg_path = cfg_dir / "phasekit.json"
    cfg_path.write_text(
        json.dumps({"plan": "PLAN.md", "prompts": "PROMPTS.md", "dateFormat": "iso"}),
        encoding="utf-8",
    )

    home = tmp_path / "home"
    claude_home = home / "accounts"
    (claude_home / ".claude").mkdir(parents=True)
    (claude_home / ".claude" / ".credentials.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("PHASEKIT_HOME", str(home))
    monkeypatch.setenv("PHASEKIT_CLAUDE_HOME", str(claude_home))
    reset_at = datetime(2026, 12, 25, 14, 30, 0)
    if reset_at <= datetime.now():
        reset_at = datetime.now() + timedelta(days=2)
    accounts_module.set_account_limited("main", reset_at)

    lines: list[str] = []
    monkeypatch.setattr(gates_module, "write_host", lambda msg: lines.append(msg))
    monkeypatch.setattr(forecast_module,"format_account_lines", lambda *a, **k: [])

    args = argparse.Namespace(
        phase=None, item=None, config=str(cfg_path), date_format=None, live=False,
    )
    assert cli.run_account(args) == 0
    expected_iso = f"{reset_at:%Y-%m-%d %H:%M}"
    assert any(expected_iso in line for line in lines), lines


def test_run_review_catches_exceptions_and_returns_one(tmp_path: Path, monkeypatch) -> None:
    cfg = config_module.Config(
        config_path=str(tmp_path / "phasekit.json"),
        config_dir=str(tmp_path),
        working_dir=str(tmp_path),
        code_dir=str(tmp_path),
    )
    monkeypatch.setattr(cli, "initialize_run", lambda _args: cfg)
    monkeypatch.setattr(review_module, "review", lambda _c, _p: (_ for _ in ()).throw(RuntimeError("boom")))
    errors: list[str] = []
    monkeypatch.setattr(cli, "throw", lambda msg: errors.append(msg))

    args = argparse.Namespace(phase="A.1", config=None, dry_run=False)
    assert cli.run_review(args) == 1
    assert errors == ["boom"]


def test_normalize_argv_joins_gnu_flags_with_dash_values() -> None:
    assert cli.normalize_argv(["reply", "A.1", "--text", "-leading-dash"]) == [
        "reply", "A.1", "--text=-leading-dash",
    ]
    assert cli.normalize_argv(["auto", "--dry-run", "--targets", "-A.1", "--text=keep"]) == [
        "auto", "--dry-run", "--targets=-A.1", "--text=keep",
    ]
    ns = cli.parse_args(["reply", "A.1", "--text", "-dash-value"])
    assert ns.text == "-dash-value"


def test_invoke_auto_applies_opts_effort_to_cfg(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "PLAN.md").write_text("# Plan\n", encoding="utf-8")
    (tmp_path / "PROMPTS.md").write_text("# Prompts\n", encoding="utf-8")
    cfg_path = tmp_path / "phasekit.json"
    cfg_path.write_text(
        json.dumps({"plan": "PLAN.md", "prompts": "PROMPTS.md", "effort": "low", "gates": []}),
        encoding="utf-8",
    )

    seen_effort: list[object] = []

    def fake_walk(self) -> int:
        seen_effort.append(self.cfg.effort)
        return 0

    monkeypatch.setattr(auto_module._Sequence, "walk", fake_walk)
    opts = auto_module.AutoOptions(config=str(cfg_path), effort="max", dry_run=True)
    assert auto_module.invoke_auto(opts) == 0
    assert seen_effort == ["max"]


def test_a_lock_file_that_cannot_be_opened_raises_at_once(tmp_path: Path) -> None:
    # Its folder is a file: no other process holds this lock, and none ever will.
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("", encoding="utf-8")
    started = time.monotonic()
    with pytest.raises(OSError):
        config_module._try_lock(blocker / "state.lock")
    with pytest.raises(OSError), config_module.file_lock(blocker / "state.lock"):
        pass
    assert time.monotonic() - started < config_module.LOCK_TIMEOUT / 2


def test_a_lock_file_open_elsewhere_reads_as_held_only_on_windows(tmp_path: Path,
                                                                  monkeypatch: pytest.MonkeyPatch) -> None:
    # pwsh opens a lock file with FileShare.None: Windows then refuses the open with a sharing
    # violation (PermissionError), which means "held". Elsewhere it is a real error.
    def refused(*_args: object, **_kwargs: object) -> int:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(config_module.os, "open", refused)
    if sys.platform == "win32":
        assert config_module._try_lock(tmp_path / "state.lock") is None
    else:
        with pytest.raises(PermissionError):
            config_module._try_lock(tmp_path / "state.lock")


def test_config_rejects_non_finite_negative_and_zero_wait_usage_limits(tmp_path: Path) -> None:
    (tmp_path / "PLAN.md").write_text("# Plan\n", encoding="utf-8")
    (tmp_path / "PROMPTS.md").write_text("# Prompts\n", encoding="utf-8")
    cfg_path = tmp_path / "phasekit.json"

    for key in ("stallMinutes", "noProgressMinutes", "escalationTimeoutHours"):
        cfg_path.write_text(
            json.dumps({"plan": "PLAN.md", "prompts": "PROMPTS.md", key: "1e500"}),
            encoding="utf-8",
        )
        with pytest.raises(config_module.ConfigError):
            config_module.load_config(str(cfg_path))

    cfg_path.write_text(
        json.dumps({"plan": "PLAN.md", "prompts": "PROMPTS.md", "gates": [{"name": "g", "run": "ok", "retries": 1e500}]}),
        encoding="utf-8",
    )
    with pytest.raises(config_module.ConfigError):
        config_module.load_config(str(cfg_path))

    cfg_path.write_text(
        json.dumps({
            "plan": "PLAN.md",
            "prompts": "PROMPTS.md",
            "usageLimit": {"maxRetries": 0, "waitMinutes": 1, "maxContextRestarts": 0},
        }),
        encoding="utf-8",
    )
    cfg = config_module.load_config(str(cfg_path))
    assert cfg.max_retries == 0
    assert cfg.wait_minutes == 1
    assert cfg.max_context_restarts == 0

    # A wait of 0 minutes would spend every retry in seconds.
    cfg_path.write_text(
        json.dumps({"plan": "PLAN.md", "prompts": "PROMPTS.md", "usageLimit": {"waitMinutes": 0}}),
        encoding="utf-8",
    )
    with pytest.raises(config_module.ConfigError, match=r"\"usageLimit.waitMinutes\" is '0'. It must be 1 or above."):
        config_module.load_config(str(cfg_path))

    for bad_key in ("maxRetries", "waitMinutes", "maxContextRestarts"):
        cfg_path.write_text(
            json.dumps({"plan": "PLAN.md", "prompts": "PROMPTS.md", "usageLimit": {bad_key: -1}}),
            encoding="utf-8",
        )
        with pytest.raises(config_module.ConfigError):
            config_module.load_config(str(cfg_path))


def test_lessons_list_omits_blank_confirmed_by_when_absent(tmp_path: Path, monkeypatch) -> None:
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    (log_dir / "lessons.json").write_text(
        json.dumps({
            "lessons": [{
                "id": "L1",
                "score": 1,
                "from": "owner",
                "added": "2026-12-08",
                "when": "x",
                "lesson": "y",
                "evidence": "z",
                "confirmedBy": None,
            }],
            "retired": [],
        }),
        encoding="utf-8",
    )
    cfg = config_module.Config(
        config_path=str(tmp_path / "phasekit.json"),
        config_dir=str(tmp_path),
        working_dir=str(tmp_path),
        code_dir=str(tmp_path),
        log_dir=str(log_dir),
    )
    output: list[str] = []
    monkeypatch.setattr(lessons_module, "write_host", lambda msg: output.append(msg))
    assert lessons_module._list(cfg) == 0
    assert not any("confirmed by:" in line for line in output), output


def test_net_ws_matches_unicode_z_and_whitespace() -> None:
    expected = {
        chr(c)
        for c in range(0x10000)
        if 0x09 <= c <= 0x0D or c == 0x85 or unicodedata.category(chr(c)).startswith("Z")
    }
    expected_isspace = {
        chr(c)
        for c in range(0x10000)
        if chr(c).isspace() and not (0x1C <= c <= 0x1F)
    }
    assert len(lessons_module._NET_WS) == 25
    assert set(lessons_module._NET_WS) == expected
    assert set(lessons_module._NET_WS) == expected_isspace


def test_cli_version_skips_heavy_submodule_imports() -> None:
    script = (
        "import sys; "
        "from phasekit import cli; "
        "rc = cli.main(['version']); "
        "assert rc == 0; "
        "print('|'.join(sorted(m for m in sys.modules if m.startswith('phasekit.'))))"
    )
    proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True)
    loaded = proc.stdout.strip().splitlines()[-1].split("|")
    assert loaded == ["phasekit.cli", "phasekit.config"]

