"""Unit tests for dry-run side-effect isolation in auto."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from phasekit import auto as auto_module
from phasekit import failures, sequence_state
from phasekit import gates as gates_module
from phasekit import limits as limits_module
from phasekit.config import Config


def _owner_wait_sequence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[auto_module._Sequence,
                                                                                   list[bool]]:
    """A sequence about to wait for its owner, and the wake-lock calls it makes (True: on)."""
    log_dir = tmp_path / ".phasekit" / "logs"
    log_dir.mkdir(parents=True)
    cfg = Config(config_path=str(tmp_path / "phasekit.json"), config_dir=str(tmp_path),
                 working_dir=str(tmp_path), code_dir=str(tmp_path), log_dir=str(log_dir))
    calls: list[bool] = []
    monkeypatch.setattr(limits_module, "set_machine_awake",
                        lambda off=False, **_kw: calls.append(not off))
    return auto_module._Sequence(cfg, auto_module.AutoOptions()), calls


def test_owner_wait_holds_the_machine_awake_then_lets_it_go(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seq, calls = _owner_wait_sequence(tmp_path, monkeypatch)
    Path(sequence_state.owner_answer_file(seq.cfg)).write_text("go on", encoding="utf-8")
    assert seq._poll_owner_answer(datetime.now() - timedelta(seconds=1), 1.0) == "go on"
    assert calls == [True, False]


def test_owner_wait_lets_the_machine_sleep_again_when_reading_the_answer_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seq, calls = _owner_wait_sequence(tmp_path, monkeypatch)
    # A folder where the answer should be: reading it (_take) raises.
    Path(sequence_state.owner_answer_file(seq.cfg)).mkdir()
    with pytest.raises(OSError):
        seq._poll_owner_answer(datetime.now() - timedelta(seconds=1), 1.0)
    assert calls == [True, False]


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


def test_invoke_auto_closes_journal_and_handles_sigterm_cleanup(tmp_path: Path, monkeypatch) -> None:
    import signal
    import pytest
    from phasekit import agent as agent_module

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
                "notify": False,
                "lintBeforeAuto": False,
                "preflight": False,
                "gates": [],
                "autoSequence": ["A.1"],
            }
        ),
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", "init"], check=True, capture_output=True)

    stopped_pids: list[int] = []
    monkeypatch.setattr(agent_module, "stop_process_tree", lambda pid: stopped_pids.append(pid))
    monkeypatch.setattr(auto_module, "write_host", lambda *a, **k: None)

    def fake_walk(self) -> int:
        sequence_state.open_auto_journal(self.cfg)
        assert gates_module.AUTO_JOURNAL is not None
        agent_module.AGENT.active_pid = 424242
        if hasattr(signal, "SIGTERM"):
            signal.raise_signal(signal.SIGTERM)
        raise RuntimeError("unreachable")

    monkeypatch.setattr(auto_module._Sequence, "walk", fake_walk)

    before_handler = signal.getsignal(signal.SIGTERM) if hasattr(signal, "SIGTERM") else None
    opts = auto_module.AutoOptions(config=str(cfg_path))
    try:
        if hasattr(signal, "SIGTERM"):
            with pytest.raises(SystemExit) as excinfo:
                auto_module.invoke_auto(opts)
            assert excinfo.value.code == 143
            assert stopped_pids == [424242]
            assert signal.getsignal(signal.SIGTERM) == before_handler
        else:
            with pytest.raises(RuntimeError):
                auto_module.invoke_auto(opts)
        assert gates_module.AUTO_JOURNAL is None
    finally:
        agent_module.AGENT.active_pid = None
        gates_module.AUTO_JOURNAL = None
        if hasattr(signal, "SIGTERM") and before_handler is not None:
            signal.signal(signal.SIGTERM, before_handler)


def test_unfinished_work_stop_allows_unticked_only_when_no_commits() -> None:
    from phasekit import git as git_module

    def report(ok: bool, problems: list[str]) -> git_module.PhaseReport:
        return git_module.PhaseReport(ok=ok, branch="plan/phase-A.1", commits=[], notes_commits=[], problems=problems)

    assert not failures.test_unfinished_work_stop(report(True, []))
    assert failures.test_unfinished_work_stop(
        report(False, ["3 uncommitted change(s) - a task ended without committing"])
    )
    assert failures.test_unfinished_work_stop(
        report(
            False,
            [
                "1 uncommitted change(s) - a task ended without committing",
                "the branch has no commits on it",
                "1 task(s) in this phase not ticked: A.1 the only task",
            ],
        )
    )
    assert not failures.test_unfinished_work_stop(
        report(
            False,
            [
                "20 uncommitted change(s) - a task ended without committing",
                "1 task(s) in this phase not ticked: G.10 confirm the search",
            ],
        )
    )
    assert not failures.test_unfinished_work_stop(
        report(
            False,
            [
                "the branch has no commits on it",
                "1 task(s) in this phase not ticked: G.10 confirm the search",
            ],
        )
    )


def test_import_forecast_does_not_load_the_sequence() -> None:
    # `status`, `forecast` and `dashboard` read the runner mark through forecast: that must not
    # pull in the sequence, the run paths or the review.
    script = (
        "import sys; "
        "import phasekit.forecast; "
        "print('|'.join(m for m in ('phasekit.auto', 'phasekit.run', 'phasekit.review') if m in sys.modules))"
    )
    proc = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True)
    assert proc.stdout.strip() == ""
