"""Unit tests for Task 5.1 deduplication, CaseInsensitiveDict consistency, and the runtime state reset."""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from phasekit import agent as agent_module
from phasekit import auto as auto_module
from phasekit import cli as cli_module
from phasekit import gates as gates_module
from phasekit import limits as limits_module
from phasekit import loopguard as loopguard_module
from phasekit import plan as plan_module
from phasekit import runtime as runtime_module
from phasekit import streams as streams_module


def test_limit_text_single_canonical_implementation() -> None:
    assert "limit_text" not in vars(cli_module)  # the CLI calls plan's, it has no copy of its own
    assert plan_module.limit_text(None, 10) == ""
    assert plan_module.limit_text("short", 10) == "short"
    assert plan_module.limit_text("abcdefghij", 5) == "abcd…"


def test_round_trip_now_single_canonical_implementation() -> None:
    assert not hasattr(auto_module, "_round_trip")
    stamp_now = gates_module.round_trip_now()
    stamp_fixed = gates_module.round_trip_now(datetime(2026, 6, 15, 12, 34, 56, 789012))
    pattern = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}0[+-]\d{2}:\d{2}$")
    assert pattern.match(stamp_now)
    assert stamp_fixed.startswith("2026-06-15T12:34:56.7890120")
    assert pattern.match(stamp_fixed)


def test_case_insensitive_dict_consistent_folding() -> None:
    d: plan_module.CaseInsensitiveDict[int] = plan_module.CaseInsensitiveDict([("Alpha", 1), ("beta", 2)])
    assert d["ALPHA"] == 1
    assert "BeTa" in d
    d["alpha"] = 10
    assert list(d.keys()) == ["Alpha", "beta"]
    assert d["alpha"] == 10

    # Unicode casefolding consistency (ß <-> ss)
    d["straße"] = 3
    assert "STRASSE" in d
    assert d["STRASSE"] == 3

    copied = d.copy()
    assert copied == d
    del copied["ALPHA"]
    assert "alpha" not in copied
    assert "alpha" in d


def test_runtime_state_reset_clears_all_seven_globals(tmp_path: Path) -> None:
    # Reset in place: whoever holds a module's singleton sees it cleared.
    held = (streams_module.STATE, agent_module.AGENT, limits_module.LIMITS, limits_module.LOGIN_GONE,
            gates_module.LAST_GATE_FAILURES)

    streams_module.STATE.last_time = datetime(2026, 1, 1, 12, 0, 0)
    streams_module.STATE.full = True
    streams_module.STATE.log_path = str(tmp_path / "run.log")
    streams_module.STATE.session_id = "sess-1"
    streams_module.STATE.log_lines_lost = 7

    agent_module.AGENT.backend = "agy"
    agent_module.AGENT.stalled = True
    agent_module.AGENT.launched = True
    agent_module.AGENT.error_logged = RuntimeError("boom")
    agent_module.AGENT.active_pid = 99999

    limits_module.LIMITS.allow_limit_fallback = True
    limits_module.LIMITS.limit_fallback_pending = True
    limits_module.LIMITS.limit_fallback_list = ["sonnet"]
    limits_module.LIMITS.last_stop_reason = "limit"

    limits_module.LOGIN_GONE["agy"] = datetime(2026, 1, 1, 12, 0, 0)
    gates_module.LAST_GATE_FAILURES.append(gates_module.GateFailure("unit", 1, "boom"))
    gates_module.AUTO_JOURNAL = str(tmp_path / "auto-progress.log")
    loopguard_module.GUARD = loopguard_module.new_loop_guard(str(tmp_path), 10.0)

    runtime_module.reset_runtime_state()

    assert all(a is b for a, b in zip(held, (streams_module.STATE, agent_module.AGENT, limits_module.LIMITS,
                                             limits_module.LOGIN_GONE, gates_module.LAST_GATE_FAILURES),
                                      strict=True))

    assert streams_module.STATE.last_time is None
    assert streams_module.STATE.full is False
    assert streams_module.STATE.log_path is None
    assert streams_module.STATE.session_id is None
    assert streams_module.STATE.log_lines_lost == 0

    assert agent_module.AGENT.backend == ""
    assert agent_module.AGENT.stalled is False
    assert agent_module.AGENT.launched is False
    assert agent_module.AGENT.error_logged is None
    assert agent_module.AGENT.active_pid is None

    assert limits_module.LIMITS.allow_limit_fallback is False
    assert limits_module.LIMITS.limit_fallback_pending is False
    assert limits_module.LIMITS.limit_fallback_list is None
    assert limits_module.LIMITS.last_stop_reason == ""

    assert limits_module.LOGIN_GONE == {}
    assert gates_module.LAST_GATE_FAILURES == []
    assert gates_module.AUTO_JOURNAL is None
    assert loopguard_module.GUARD is None


def test_consecutive_in_process_cli_runs_start_isolated(tmp_path: Path, monkeypatch: Any) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "PLAN.md").write_text("# Plan\n\n- [ ] 1.1 first\n\n### 1.1 first\n**Done when.** ok\n", encoding="utf-8")
    (repo / "PROMPTS.md").write_text("## Phase 1\nGo\n", encoding="utf-8")
    cfg_path = repo / "phasekit.json"
    shell_kind = "cmd" if sys.platform == "win32" else "sh"
    monkeypatch.setattr(gates_module, "write_host", lambda _msg: None)
    cfg_path.write_text(
        json.dumps(
            {
                "plan": "PLAN.md",
                "prompts": "PROMPTS.md",
                "logDir": ".phasekit/logs",
                "gates": [
                    {
                        "name": "fail",
                        "run": f'"{sys.executable}" -c "import sys; sys.exit(2)"',
                        "shell": shell_kind,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    rc1 = cli_module.main(["gates", "-Config", str(cfg_path)])
    assert rc1 == 1
    assert len(gates_module.LAST_GATE_FAILURES) == 1

    # Pollute every runtime singleton after Run 1 as an in-process run might leave behind.
    streams_module.STATE.session_id = "leftover-session"
    streams_module.STATE.full = True
    agent_module.AGENT.backend = "claude"
    agent_module.AGENT.stalled = True
    limits_module.LIMITS.last_stop_reason = "auth"
    limits_module.LOGIN_GONE["agy"] = datetime(2026, 1, 1, 0, 0, 0)
    gates_module.AUTO_JOURNAL = str(tmp_path / "stale-journal.log")
    loopguard_module.GUARD = loopguard_module.new_loop_guard(str(repo), 5.0)

    cfg_path.write_text(
        json.dumps(
            {
                "plan": "PLAN.md",
                "prompts": "PROMPTS.md",
                "logDir": ".phasekit/logs",
                "gates": [
                    {
                        "name": "ok",
                        "run": f'"{sys.executable}" -c "import sys; sys.exit(0)"',
                        "shell": shell_kind,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    rc2 = cli_module.main(["gates", "-Config", str(cfg_path)])
    assert rc2 == 0, gates_module.LAST_GATE_FAILURES
    assert gates_module.LAST_GATE_FAILURES == []
    assert streams_module.STATE.session_id is None
    assert streams_module.STATE.full is False
    assert agent_module.AGENT.backend == ""
    assert agent_module.AGENT.stalled is False
    assert limits_module.LIMITS.last_stop_reason == ""
    assert limits_module.LOGIN_GONE == {}
    assert gates_module.AUTO_JOURNAL is None
    assert loopguard_module.GUARD is None
