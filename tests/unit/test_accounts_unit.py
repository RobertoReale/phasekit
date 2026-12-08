"""Unit tests for account session copying freshness."""

from __future__ import annotations

import os
import time
from pathlib import Path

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
