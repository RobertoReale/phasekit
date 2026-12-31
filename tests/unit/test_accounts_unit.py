"""Unit tests for account session copying freshness."""

from __future__ import annotations

import builtins
import json
import os
import shutil
import stat
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from phasekit import accounts as accounts_module


def test_copy_session_to_account_ping_pong_and_size_tiebreak(tmp_path: Path) -> None:
    main_dir = tmp_path / ".claude"
    b_dir = tmp_path / ".claude-b"
    sid = "11111111-2222-3333-4444-555555555555"

    main_proj = main_dir / "projects" / "proj"
    b_proj = b_dir / "projects" / "proj"
    main_proj.mkdir(parents=True)
    (b_proj / sid / "subagents").mkdir(parents=True)

    main_file = main_proj / f"{sid}.jsonl"
    b_file = b_proj / f"{sid}.jsonl"
    b_sub = b_proj / sid / "subagents" / "b-sub.jsonl"

    main_file.write_text('{"turns": 10}\n', encoding="utf-8")
    b_file.write_text('{"turns": 25, "extra": "on-b"}\n', encoding="utf-8")
    b_sub.write_text('{"sub": true}\n', encoding="utf-8")

    now = time.time()
    os.utime(main_file, (now - 600, now - 600))
    os.utime(b_file, (now - 60, now - 60))

    accts = [
        accounts_module.Account(name="main", dir=str(main_dir)),
        accounts_module.Account(name="b", dir=str(b_dir)),
    ]

    assert accounts_module.copy_session_to_account(sid, str(main_dir), accounts=accts) is True
    assert main_file.read_text(encoding="utf-8") == '{"turns": 25, "extra": "on-b"}\n'
    assert (main_proj / sid / "subagents" / "b-sub.jsonl").read_text(encoding="utf-8") == '{"sub": true}\n'

    # Stale b does not overwrite newer main.
    main_file.write_text('{"turns": 30, "newest": "main"}\n', encoding="utf-8")
    os.utime(main_file, (now, now))
    assert accounts_module.copy_session_to_account(sid, str(main_dir), accounts=accts) is True
    assert main_file.read_text(encoding="utf-8") == '{"turns": 30, "newest": "main"}\n'

    # Equal mtime breaks ties by larger st_size.
    b_file.write_text('{"turns": 35, "longer": "wins-on-size-tiebreak"}\n', encoding="utf-8")
    os.utime(main_file, (now, now))
    os.utime(b_file, (now, now))
    assert accounts_module.copy_session_to_account(sid, str(main_dir), accounts=accts) is True
    assert main_file.read_text(encoding="utf-8") == '{"turns": 35, "longer": "wins-on-size-tiebreak"}\n'

    # Unknown session returns False.
    assert accounts_module.copy_session_to_account("missing", str(main_dir), accounts=accts) is False


def test_claude_json_ignores_decoy_keys_and_falls_back_only_on_invalid_json(tmp_path: Path) -> None:
    acct_dir = tmp_path / ".claude-decoy"
    acct_dir.mkdir()
    claude_json = acct_dir / ".claude.json"

    # Valid JSON with decoy keys before oauthAccount.
    claude_json.write_text(
        json.dumps({
            "projects": {
                "/tmp/a": {
                    "accountUuid": "decoy-uuid",
                    "emailAddress": "decoy@evil.example",
                }
            },
            "oauthAccount": {
                "accountUuid": "real-uuid-123",
                "emailAddress": "real@example.com",
            },
        }),
        encoding="utf-8",
    )
    assert accounts_module.account_login(str(acct_dir)) == "real-uuid-123"
    assert accounts_module.account_email(str(acct_dir)) == "real@example.com"

    # Valid JSON with decoy keys and NO oauthAccount must NOT fall back to regex.
    no_oauth = tmp_path / ".claude-no-oauth"
    no_oauth.mkdir()
    (no_oauth / ".claude.json").write_text(
        json.dumps({"projects": {"/tmp/a": {"accountUuid": "decoy-uuid", "emailAddress": "decoy@evil.example"}}}),
        encoding="utf-8",
    )
    assert accounts_module.account_login(str(no_oauth)) == ""
    assert accounts_module.account_email(str(no_oauth)) == ""

    # Truncated / malformed JSON triggers regex fallback on JSONDecodeError.
    broken = tmp_path / ".claude-broken"
    broken.mkdir()
    (broken / ".claude.json").write_text(
        '{"oauthAccount": {"accountUuid": "fallback-uuid", "emailAddress": "fallback@example.com"',
        encoding="utf-8",
    )
    assert accounts_module.account_login(str(broken)) == "fallback-uuid"
    assert accounts_module.account_email(str(broken)) == "fallback@example.com"


def test_claude_json_read_at_most_once_when_unchanged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    accounts_module._CLAUDE_IDENTITY_CACHE.clear()
    acct_dir = tmp_path / ".claude-cached"
    (acct_dir / "projects").mkdir(parents=True)
    claude_json = acct_dir / ".claude.json"
    claude_json.write_text(
        json.dumps({"oauthAccount": {"accountUuid": "cached-uuid", "emailAddress": "cached@example.com"}}),
        encoding="utf-8",
    )

    real_open = builtins.open
    reads = {"count": 0}

    def counting_open(file: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(file, (str, os.PathLike)) and (
            os.path.normcase(os.path.abspath(os.fspath(file))) == os.path.normcase(os.path.abspath(str(claude_json)))
        ):
            reads["count"] += 1
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", counting_open)
    assert accounts_module.claude_accounts(str(tmp_path))[0].name == "cached"
    assert accounts_module.account_login(str(acct_dir)) == "cached-uuid"
    assert accounts_module.account_email(str(acct_dir)) == "cached@example.com"
    assert accounts_module.account_login(str(acct_dir)) == "cached-uuid"
    assert accounts_module.account_email(str(acct_dir)) == "cached@example.com"
    assert reads["count"] == 1

    # Changing the file invalidates the cache and triggers one fresh read.
    claude_json.write_text(
        json.dumps({"oauthAccount": {"accountUuid": "updated-uuid-2", "emailAddress": "updated2@example.com"}}),
        encoding="utf-8",
    )
    assert accounts_module.account_login(str(acct_dir)) == "updated-uuid-2"
    assert accounts_module.account_email(str(acct_dir)) == "updated2@example.com"
    assert reads["count"] == 2


def test_new_account_dir_uses_0o700_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if os.name != "nt":
        old_umask = os.umask(0o000)
        try:
            d = Path(accounts_module.new_account_dir("sec", home_dir=str(tmp_path)))
        finally:
            os.umask(old_umask)
        assert stat.S_IMODE(os.stat(d).st_mode) == 0o700
        return

    # On Windows, verify os.makedirs receives mode=0o700 explicitly.
    recorded: list[tuple[str, int]] = []
    real_makedirs = os.makedirs

    def spy_makedirs(name: str | os.PathLike[str], mode: int = 0o777, exist_ok: bool = False) -> None:
        recorded.append((os.fspath(name), mode))
        real_makedirs(name, mode=mode, exist_ok=exist_ok)

    monkeypatch.setattr(os, "makedirs", spy_makedirs)
    d = Path(accounts_module.new_account_dir("sec", home_dir=str(tmp_path)))
    assert d.is_dir()
    assert recorded == [(str(d), 0o700)]


def test_cancelled_login_cleans_up_fresh_account_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    d = Path(accounts_module.new_account_dir("b", home_dir=str(tmp_path)))
    assert d.is_dir()

    monkeypatch.setattr(shutil, "which", lambda _cmd: "/fake/claude")

    # Case 1: claude runs, writes non-credential scratch file, user exits without logging in -> None & removed.
    def fake_run_no_login(*_args: Any, **_kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        (d / "settings.json").write_text("{}", encoding="utf-8")
        return subprocess.CompletedProcess(args=[], returncode=0)

    monkeypatch.setattr(subprocess, "run", fake_run_no_login)
    assert accounts_module.login_new_account("b", str(d), home_dir=str(tmp_path)) is None
    assert not d.exists()
    assert accounts_module.next_account_name(str(tmp_path)) == "b"

    # Case 2: user aborts via KeyboardInterrupt (or missing CLI) -> directory still removed.
    d2 = Path(accounts_module.new_account_dir("b", home_dir=str(tmp_path)))
    assert d2.is_dir()

    def fake_run_interrupt(*_args: Any, **_kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        raise KeyboardInterrupt

    monkeypatch.setattr(subprocess, "run", fake_run_interrupt)
    with pytest.raises(KeyboardInterrupt):
        accounts_module.login_new_account("b", str(d2), home_dir=str(tmp_path))
    assert not d2.exists()
    assert accounts_module.next_account_name(str(tmp_path)) == "b"

    # Case 3: pre-existing non-empty directory is NOT deleted when login fails.
    preexisting = tmp_path / ".claude-keep"
    (preexisting / "projects").mkdir(parents=True)
    keep_file = preexisting / "projects" / "history.jsonl"
    keep_file.write_text("{}\n", encoding="utf-8")
    accounts_module.new_account_dir("keep", home_dir=str(tmp_path))
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_k: subprocess.CompletedProcess(args=[], returncode=1))
    assert accounts_module.login_new_account("keep", str(preexisting), home_dir=str(tmp_path)) is None
    assert keep_file.exists()


@pytest.fixture
def four_accounts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """main, b, c and d, each with its own login; the PHASEKIT_HOME that holds their readings."""
    home = tmp_path / "home"
    root = home / "accounts"
    for folder in (".claude", ".claude-b", ".claude-c", ".claude-d"):
        (root / folder).mkdir(parents=True)
        (root / folder / ".credentials.json").write_text("{}", encoding="utf-8")
        (root / folder / ".claude.json").write_text(
            json.dumps({"oauthAccount": {"accountUuid": f"login-of{folder}"}}), encoding="utf-8")
    monkeypatch.setenv("PHASEKIT_HOME", str(home))
    monkeypatch.setenv("PHASEKIT_CLAUDE_HOME", str(root))
    return home


def _read_as(home: Path, shares: dict[str, tuple[float, float]], resets_in: float = 3600) -> None:
    """account-readings.json: name -> its (5-hour, weekly) shares, read a minute ago."""
    now = time.time()
    (home / "account-readings.json").write_text(json.dumps({
        name: {"login": None, "windows": {
            "five_hour": {"used": five, "resetsAt": now + resets_in, "readAt": now - 60},
            "seven_day": {"used": week, "resetsAt": now + 3 * 86400, "readAt": now - 60}}}
        for name, (five, week) in shares.items()}), encoding="utf-8")


def _free(exclude: str) -> str | None:
    a = accounts_module.select_free_account(exclude)
    return a.name if a else None


def test_the_account_with_the_most_room_is_switched_to(four_accounts: Path) -> None:
    # Nothing read: the next one in the list, and around its end.
    assert _free("main") == "b"
    assert _free("d") == "main"
    # b is nearly spent: passed over, though it comes first.
    _read_as(four_accounts, {"b": (0.94, 0.27), "c": (0.10, 0.20), "d": (0.17, 0.02)})
    assert _free("main") == "d"
    # The fuller window decides: c's five hours are empty, its week is not.
    _read_as(four_accounts, {"b": (0.30, 0.10), "c": (0.0, 0.95), "d": (0.40, 0.10)})
    assert _free("main") == "b"
    # Equals keep the order of the list; an account never read counts as empty.
    _read_as(four_accounts, {"b": (0.50, 0.10), "c": (0.50, 0.10), "d": (0.50, 0.10)})
    assert _free("main") == "b"
    _read_as(four_accounts, {"b": (0.50, 0.10), "d": (0.50, 0.10)})
    assert _free("main") == "c"


def test_a_window_that_has_reset_counts_as_empty(four_accounts: Path) -> None:
    _read_as(four_accounts, {"b": (0.99, 0.10), "c": (0.20, 0.20), "d": (0.20, 0.20)}, resets_in=-60)
    assert _free("main") == "b"


def test_a_nearly_spent_account_is_better_than_none(four_accounts: Path) -> None:
    from datetime import datetime, timedelta

    _read_as(four_accounts, {"b": (0.94, 0.27), "c": (1.0, 0.20), "d": (0.0, 0.0)})
    accounts_module.set_account_limited("d", datetime.now() + timedelta(hours=2))
    assert _free("main") == "b"
    accounts_module.set_account_limited("b", datetime.now() + timedelta(hours=2))
    assert _free("main") is None


def test_of_one_logins_readings_the_latest_counts(four_accounts: Path) -> None:
    # b and c hold one login now; b's reading is its former login's, two days old.
    for folder in (".claude-b", ".claude-c"):
        (four_accounts / "accounts" / folder / ".claude.json").write_text(
            json.dumps({"oauthAccount": {"accountUuid": "shared"}}), encoding="utf-8")
    now = time.time()
    week = now + 3 * 86400
    (four_accounts / "account-readings.json").write_text(json.dumps({
        "b": {"login": "shared", "windows": {"seven_day": {"used": 0.9, "resetsAt": week, "readAt": now - 172800}}},
        "c": {"login": "shared", "windows": {"seven_day": {"used": 0.1, "resetsAt": week, "readAt": now - 60}}},
        "d": {"login": None, "windows": {"seven_day": {"used": 0.5, "resetsAt": week, "readAt": now - 60}}},
    }), encoding="utf-8")
    shares = accounts_module.used_shares(accounts_module.claude_accounts())
    assert shares == {"main": 0.0, "b": 0.1, "c": 0.1, "d": 0.5}
    assert _free("main") == "b"


def _probing(monkeypatch: pytest.MonkeyPatch, says: dict[str, tuple[float, float] | None]) -> list[str]:
    """probe_account replaced: name -> the (5-hour, weekly) shares Claude states, None for no answer."""
    asked: list[str] = []

    def fake_probe(a: accounts_module.Account, timeout: float = 120) -> accounts_module.ProbeResult:
        asked.append(a.name)
        found: accounts_module.CaseInsensitiveDict = accounts_module.CaseInsensitiveDict()
        shares = says.get(a.name)
        if shares is None:
            return accounts_module.ProbeResult(a.name, found, "no answer in 60s")
        now = time.time()
        found["five_hour"] = accounts_module.AccountReading(shares[0], now + 3600, now)
        found["seven_day"] = accounts_module.AccountReading(shares[1], now + 3 * 86400, now)
        return accounts_module.ProbeResult(a.name, found)

    monkeypatch.setattr(accounts_module, "probe_account", fake_probe)
    return asked


def _read_at(home: Path, shares: dict[str, tuple[float, float]], ago: float) -> None:
    now = time.time()
    (home / "account-readings.json").write_text(json.dumps({
        name: {"login": None, "windows": {
            "five_hour": {"used": five, "resetsAt": now + 3600, "readAt": now - ago},
            "seven_day": {"used": week, "resetsAt": now + 3 * 86400, "readAt": now - ago}}}
        for name, (five, week) in shares.items()}), encoding="utf-8")


def test_a_switch_reads_old_readings_again_before_it_chooses(four_accounts: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 2026-12-19: d was shown at 17%, read hours before; it was at 100%.
    _read_at(four_accounts, {"b": (0.50, 0.30), "c": (0.40, 0.30), "d": (0.17, 0.10)}, ago=3 * 3600)
    asked = _probing(monkeypatch, {"b": (0.20, 0.30), "c": (0.60, 0.30), "d": (1.0, 0.36)})
    assert _free("main") == "d", "without live, the old reading decides"
    assert asked == []
    a = accounts_module.select_free_account("main", live=True)
    assert a is not None and a.name == "b"
    assert sorted(asked) == ["b", "c", "d"]
    # What it read is kept for every project, and d's full window keeps it out.
    assert accounts_module.read_account_limits().get("d") is not None
    assert _free("main") == "b"


def test_a_fresh_reading_is_not_read_again(four_accounts: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _read_at(four_accounts, {"b": (0.50, 0.30), "c": (0.40, 0.30), "d": (0.17, 0.10)}, ago=5 * 60)
    asked = _probing(monkeypatch, {"b": (0.0, 0.0), "c": (0.0, 0.0), "d": (1.0, 1.0)})
    a = accounts_module.select_free_account("main", live=True)
    assert a is not None and a.name == "d"
    assert asked == []


def test_one_directory_per_login_is_read(four_accounts: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for folder in (".claude-b", ".claude-c"):
        (four_accounts / "accounts" / folder / ".claude.json").write_text(
            json.dumps({"oauthAccount": {"accountUuid": "shared"}}), encoding="utf-8")
    asked = _probing(monkeypatch, {"b": (0.3, 0.3), "c": (0.3, 0.3), "d": (0.1, 0.1)})
    a = accounts_module.select_free_account("main", live=True)
    assert sorted(asked) == ["b", "d"], asked
    assert a is not None and a.name == "d"


def test_a_reading_that_fails_leaves_the_choice_as_it_was(four_accounts: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _read_at(four_accounts, {"b": (0.50, 0.30), "c": (0.40, 0.30), "d": (0.17, 0.10)}, ago=3 * 3600)
    _probing(monkeypatch, {})
    a = accounts_module.select_free_account("main", live=True)
    assert a is not None and a.name == "d"

    def broken(*_a: Any, **_k: Any) -> accounts_module.ProbeResult:
        raise RuntimeError("no claude")

    monkeypatch.setattr(accounts_module, "probe_account", broken)
    a = accounts_module.select_free_account("main", live=True)
    assert a is not None and a.name == "d"


def test_the_account_back_first_is_named_only_when_every_one_is_spent(four_accounts: Path) -> None:
    from datetime import datetime, timedelta

    now = datetime.now()
    accounts_module.set_account_limited("main", now + timedelta(hours=3))
    accounts_module.set_account_limited("b", now + timedelta(minutes=50))
    accounts_module.set_account_limited("c", now + timedelta(minutes=25))
    assert accounts_module.soonest_back("main") is None, "d is usable: the run switches, it does not wait"
    accounts_module.set_account_limited("d", now + timedelta(minutes=40))
    back = accounts_module.soonest_back("main")
    assert back is not None and back[0].name == "c"
    # c holds main's login now: it comes back with main, so it is no way out.
    for folder in (".claude", ".claude-c"):
        (four_accounts / "accounts" / folder / ".claude.json").write_text(
            json.dumps({"oauthAccount": {"accountUuid": "shared"}}), encoding="utf-8")
    back = accounts_module.soonest_back("main")
    assert back is not None and back[0].name == "d"


def test_with_no_account_left_out_the_first_back_of_all_is_named(four_accounts: Path) -> None:
    # What a fallback model's wait asks: any Claude account that comes back ends it.
    from datetime import datetime, timedelta

    now = datetime.now()
    accounts_module.set_account_limited("main", now + timedelta(minutes=10))
    for name in ("b", "c"):
        accounts_module.set_account_limited(name, now + timedelta(hours=1))
    assert accounts_module.soonest_back("") is None, "d is usable: that wait ends at its first look"
    accounts_module.set_account_limited("d", now + timedelta(hours=1))
    back = accounts_module.soonest_back("")
    assert back is not None and back[0].name == "main"


def test_other_account_variables_are_other_accounts_only_when_they_name_other_places(four_accounts: Path) -> None:
    here = accounts_module.account_environment()
    assert accounts_module.same_accounts(here)
    assert accounts_module.same_accounts({**here, "CLAUDE_CONFIG_DIR": "/elsewhere/.claude-b"})
    assert not accounts_module.same_accounts({**here, "PHASEKIT_HOME": str(four_accounts / "studio")})
    assert not accounts_module.same_accounts({**here, "PHASEKIT_CLAUDE_HOME": str(four_accounts / "studio")})


def test_created_dir_key_preserves_case_on_posix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    accounts_module._CREATED_ACCOUNT_DIRS.clear()
    monkeypatch.setattr(os.path, "normcase", lambda p: p)
    lower = accounts_module.new_account_dir("work", home_dir=str(tmp_path))
    upper = str(tmp_path / ".claude-Work")
    assert accounts_module._created_dir_key(upper) != accounts_module._created_dir_key(lower)

    keep = Path(lower) / "keep.txt"
    keep.write_text("important", encoding="utf-8")

    # Mixed-case path does NOT match the lowercased entry under POSIX normcase, so cleanup keeps non-empty dir.
    accounts_module._cleanup_unauthenticated_account_dir(upper)
    assert keep.exists()
    assert accounts_module._created_dir_key(lower) in accounts_module._CREATED_ACCOUNT_DIRS

    # Exact-case path matches the created set and removes the directory cleanly.
    accounts_module._cleanup_unauthenticated_account_dir(lower)
    assert not Path(lower).exists()


def test_a_refused_account_is_not_chosen_again_in_this_run(four_accounts: Path) -> None:
    from datetime import datetime, timedelta

    now = datetime.now()
    try:
        accounts_module.set_account_refused("b")
        # No record holds it back: the refusal alone does, however long the run lasts.
        assert _free("main") == "c"
        accounts_module.set_account_limited("main", now + timedelta(hours=3))
        accounts_module.set_account_limited("b", now + timedelta(minutes=5))
        for name in ("c", "d"):
            accounts_module.set_account_limited(name, now + timedelta(hours=1))
        back = accounts_module.soonest_back("main")
        assert back is not None and back[0].name == "c", "b's payment comes back at no known time"
        # The active account, once refused, is not the usable one either.
        accounts_module.set_active_account("b")
        accounts_module.set_account_limited("b", now - timedelta(minutes=1))
        assert accounts_module.usable_claude_account() is None
        # Another subscription logged in to its directory is not the one refused.
        (four_accounts / "accounts" / ".claude-b" / ".claude.json").write_text(
            json.dumps({"oauthAccount": {"accountUuid": "another"}}), encoding="utf-8")
        assert _free("main") == "b"
    finally:
        accounts_module.REFUSED.clear()


def test_an_account_refused_when_read_is_left_out_of_the_switch(
        four_accounts: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_probe(a: accounts_module.Account, timeout: float = 120) -> accounts_module.ProbeResult:
        return accounts_module.ProbeResult(a.name, accounts_module.CaseInsensitiveDict(), refused=a.name == "b")

    monkeypatch.setattr(accounts_module, "probe_account", fake_probe)
    try:
        a = accounts_module.select_free_account("main", live=True)
        assert a is not None and a.name == "c"
        assert [x.name for x in accounts_module.refused_accounts()] == ["b"]
    finally:
        accounts_module.REFUSED.clear()
