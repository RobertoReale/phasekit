"""Unit tests for Task 2.7 limits timezone parsing, cleared-limit wakeups, headers, and notices."""

from __future__ import annotations

import shutil
import subprocess
import sys
import urllib.request
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from types import SimpleNamespace

from phasekit import accounts as accounts_module
from phasekit import limits


def test_reset_wait_minutes_respects_timezone_and_handles_missing_tz(monkeypatch) -> None:
    # Fix local wall clock at 12:00 UTC converted to local timezone.
    base_utc = datetime(2026, 6, 10, 12, 0, 0, tzinfo=timezone.utc)
    fake_now_local = base_utc.astimezone().replace(tzinfo=None)

    class FakeDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return fake_now_local
            return base_utc.astimezone(tz)

    monkeypatch.setattr(limits, "datetime", FakeDateTime)

    # 5pm UTC from 12:00 UTC = 5h = 300 min + 2 min margin = 302 min regardless of local TZ.
    assert limits.reset_wait_minutes("Usage limit reached. resets 5pm (UTC)") == 302
    assert limits.reset_wait_minutes("Usage limit reached. resets 17:00 (GMT)") == 302

    # Unknown timezone or missing tzdata falls back deterministically to local time without raising.
    local_3h = fake_now_local + timedelta(hours=3)
    assert limits.reset_wait_minutes(f"resets {local_3h:%I:%M%p} (NoSuch/Zone)") == 182


def test_reset_wait_minutes_handles_dst_transition_via_utc(monkeypatch) -> None:
    # Spring-forward transition: UTC-5 before 2026-03-08 02:00 local (07:00 UTC), UTC-4 at/after.
    class SpringTZ(tzinfo):
        def utcoffset(self, dt: datetime | None) -> timedelta:
            if dt is not None and dt.replace(tzinfo=None) >= datetime(2026, 3, 8, 2, 0):
                return timedelta(hours=-4)
            return timedelta(hours=-5)

        def dst(self, dt: datetime | None) -> timedelta:
            if dt is not None and dt.replace(tzinfo=None) >= datetime(2026, 3, 8, 2, 0):
                return timedelta(hours=1)
            return timedelta(0)

        def tzname(self, dt: datetime | None) -> str:
            return "SpringTZ"

    spring_tz = SpringTZ()
    base_utc = datetime(2026, 3, 8, 6, 0, 0, tzinfo=timezone.utc)  # 01:00 UTC-5
    fake_now_local = base_utc.astimezone().replace(tzinfo=None)

    class FakeDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            if tz is None:
                return fake_now_local
            return base_utc.astimezone(tz)

    monkeypatch.setattr(limits, "datetime", FakeDateTime)
    monkeypatch.setattr(limits, "_resolve_tz", lambda name: spring_tz if name == "Test/Spring" else None)

    # 01:00 EST -> 04:00 EDT crosses the spring-forward hour: 2h real time + 2 min margin = 122 min (not 182).
    assert limits.reset_wait_minutes("resets 4am (Test/Spring)") == 122


def test_wait_until_deadline_wakes_early_when_account_limit_is_cleared(tmp_path: Path, monkeypatch) -> None:
    home = tmp_path / "home"
    claude_home = home / "accounts"
    (claude_home / ".claude").mkdir(parents=True)
    (claude_home / ".claude" / ".credentials.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("PHASEKIT_HOME", str(home))
    monkeypatch.setenv("PHASEKIT_CLAUDE_HOME", str(claude_home))

    accounts_module.set_account_limited("main", datetime.now() + timedelta(hours=3))
    deadline = datetime.now() + timedelta(hours=3)

    sleeps: list[float] = []

    def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        # Simulate user running `phasekit account main` which clears the limit record.
        accounts_module.clear_account_limits("main")

    monkeypatch.setattr(limits.time, "sleep", fake_sleep)
    monkeypatch.setattr(limits, "write_host", lambda *a, **k: None)
    monkeypatch.setattr(limits, "write_auto_progress", lambda *a, **k: None)

    limits.wait_until_deadline(deadline, account="main", poll_seconds=5, switch_accounts=False)
    assert len(sleeps) == 1


def test_push_notice_sanitizes_newlines_in_headers(monkeypatch) -> None:
    captured: list[urllib.request.Request] = []

    class FakeResp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout=0):
        captured.append(req)
        return FakeResp()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    ok = limits.push_notice("https://ntfy.example/topic", "line1\r\nline2\nline3", "body text")
    assert ok is True
    assert len(captured) == 1
    title_hdr = captured[0].get_header("Title")
    assert title_hdr == "line1 line2 line3"
    assert "\r" not in title_hdr and "\n" not in title_hdr


def test_send_notice_nonblocking_on_windows_and_timeout_on_posix(monkeypatch) -> None:
    popen_calls: list[tuple[list[str], dict[str, object]]] = []
    run_calls: list[tuple[list[str], object]] = []

    monkeypatch.setattr(limits, "_bell", lambda: None)
    monkeypatch.setattr(limits.time, "sleep", lambda _s: None)
    monkeypatch.setattr(shutil, "which", lambda name: f"/bin/{name}")
    monkeypatch.setattr(subprocess, "Popen", lambda cmd, **kw: popen_calls.append((list(cmd), kw)) or SimpleNamespace())
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **kw: run_calls.append((list(cmd), kw.get("timeout"))) or SimpleNamespace(returncode=0),
    )

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setitem(
        sys.modules,
        "winsound",
        SimpleNamespace(MB_ICONEXCLAMATION=0, MB_ICONASTERISK=0, MessageBeep=lambda _b: None),
    )
    limits.send_notice("t", "m")
    assert len(popen_calls) == 1
    assert popen_calls[0][1]["stdin"] == subprocess.DEVNULL
    assert popen_calls[0][1]["stdout"] == subprocess.DEVNULL
    assert popen_calls[0][1]["stderr"] == subprocess.DEVNULL
    assert popen_calls[0][1]["creationflags"] == 0x08000000

    run_calls.clear()
    monkeypatch.setattr(sys, "platform", "darwin")
    limits.send_notice("t", "m")
    assert any(cmd[0] == "afplay" and timeout == 15 for cmd, timeout in run_calls)
    assert any(cmd[0] == "osascript" and timeout == 15 for cmd, timeout in run_calls)

    run_calls.clear()
    monkeypatch.setattr(sys, "platform", "linux")
    limits.send_notice("t", "m")
    assert any(cmd[0] == "notify-send" and timeout == 15 for cmd, timeout in run_calls)
