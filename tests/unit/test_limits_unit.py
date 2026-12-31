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


def test_the_countdown_says_whose_limit_it_is_and_which_account_ends_the_wait(tmp_path: Path, monkeypatch) -> None:
    # 2026-12-31: agy's quota was back in 64 hours, account b in under four. Every line of the
    # countdown gave the 64 hours, and none said whose they were.
    home = tmp_path / "home"
    for d in (".claude", ".claude-b"):
        (home / "accounts" / d).mkdir(parents=True)
        (home / "accounts" / d / ".credentials.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("PHASEKIT_HOME", str(home))
    monkeypatch.setenv("PHASEKIT_CLAUDE_HOME", str(home / "accounts"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)

    start = datetime.now().replace(microsecond=0)
    clock = [start]

    class FakeDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0] if tz is None else clock[0].astimezone(tz)

    def fake_sleep(_seconds: float) -> None:
        clock[0] += timedelta(minutes=16)

    def countdown(until: datetime, **kwargs) -> str:
        clock[0] = start
        said: list[str] = []
        monkeypatch.setattr(limits, "write_host", said.append)
        limits.wait_until_deadline(until, **kwargs)
        return next(line for line in said if "still waiting" in line)

    accounts_module.set_account_limited("main", start + timedelta(hours=9))
    accounts_module.set_account_limited("b", start + timedelta(hours=3))
    monkeypatch.setattr(limits, "datetime", FakeDateTime)
    monkeypatch.setattr(limits.time, "sleep", fake_sleep)
    monkeypatch.setattr(limits, "write_auto_progress", lambda *a, **k: None)
    # The wait's length is what the countdown is about, not what ends it.
    monkeypatch.setattr(limits, "_check_watch_claude", lambda _log: False)
    monkeypatch.setattr(limits, "_check_wait_break", lambda *a: False)
    b_back = f"(resuming ~{start + timedelta(hours=3):%d/%m/%Y %H:%M} under account b, back first)"

    line = countdown(start + timedelta(hours=8), quota="Antigravity (agy)", watch_claude=True)
    assert line == f"[phasekit] ... still waiting out the usage limit on Antigravity (agy), 164 min to go {b_back}"
    line = countdown(start + timedelta(hours=8), account="main", switch_accounts=True)
    assert line == f"[phasekit] ... still waiting out the usage limit on account main, 164 min to go {b_back}"
    # Without switchAccounts no other account ends the wait; nor does one that is back later.
    own = f"(resuming ~{start + timedelta(hours=2):%d/%m/%Y %H:%M})"
    for switch in (False, True):
        line = countdown(start + timedelta(hours=2), account="main", switch_accounts=switch)
        assert line == f"[phasekit] ... still waiting out the usage limit on account main, 104 min to go {own}"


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


def _rate_event(status: str, resets_at: int, windows: dict | None = None) -> str:
    import json

    info: dict = {"status": status, "resetsAt": resets_at, "rateLimitType": "seven_day"}
    if windows is not None:
        info["unifiedWindows"] = windows
    return json.dumps({"type": "rate_limit_event", "rate_limit_info": info})


def test_the_reset_of_a_spent_week_is_read_from_the_rate_limit_event() -> None:
    now = 1_800_000_000.0
    week = int(now) + 3 * 86400
    tail = "\n".join([
        '{"type":"system","subtype":"init","session_id":"s"}',
        _rate_event("rejected", week, {"five_hour": {"status": "allowed", "resetsAt": int(now) + 3600},
                                       "seven_day": {"status": "rejected", "resetsAt": week}}),
        "You've hit your weekly limit · resets Mon 12:00am",
    ])
    # The words alone name a day, which they do not read.
    assert limits.reset_wait_minutes("You've hit your weekly limit · resets Mon 12:00am") is None
    assert limits.rejected_reset_at(tail) == week
    assert limits.announced_wait_minutes(tail, limits.limit_signal(tail), now=now) == 3 * 1440 + 2


def test_an_event_with_no_window_status_speaks_for_its_windows() -> None:
    now = 1_800_000_000.0
    tail = _rate_event("rejected", int(now) + 600, {"five_hour": {"resetsAt": int(now) + 600}})
    assert limits.announced_wait_minutes(tail, "", now=now) == 12


def test_the_words_decide_when_the_last_event_allows_or_is_past_or_absent() -> None:
    now = 1_800_000_000.0
    spent = _rate_event("rejected", int(now) + 7200)
    allowed = _rate_event("allowed", int(now) + 7200)
    # A later event that allows: the stop was not this limit.
    assert limits.rejected_reset_at(spent + "\n" + allowed) is None
    # A reset already past, or none at all: the message's own time, or nothing.
    past = _rate_event("rejected", int(now) - 60)
    assert limits.announced_wait_minutes(past, "resets in 1h", now=now) == 62
    assert limits.announced_wait_minutes("", "no time here", now=now) is None
    # A reading too far out to be one is not trusted.
    assert limits.announced_wait_minutes(_rate_event("rejected", int(now) + 30 * 86400), "", now=now) is None
