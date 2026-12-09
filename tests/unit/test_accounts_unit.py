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
