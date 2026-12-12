"""A damaged runner mark (auto-running.json): no crash, and a live runner is still refused."""
from __future__ import annotations

import json
import os
import socket
from pathlib import Path
from types import SimpleNamespace

import pytest

from phasekit import auto as auto_module
from phasekit import config as config_module
from phasekit import sequence_state


def _cfg(tmp_path: Path) -> config_module.Config:
    return config_module.Config(config_path=str(tmp_path / "phasekit.json"), config_dir=str(tmp_path),
                                working_dir=str(tmp_path), code_dir=str(tmp_path), log_dir=str(tmp_path))


def _mark(cfg: config_module.Config, **fields: object) -> None:
    Path(sequence_state.runner_file(cfg)).write_text(json.dumps(fields), encoding="utf-8")


@pytest.mark.parametrize("pid", ["abc", "12x", [1, 2], {"a": 1}, -5, 1.5, "99999999999"])
def test_a_mark_whose_pid_is_not_a_process_number_names_no_runner(tmp_path: Path, pid: object) -> None:
    cfg = _cfg(tmp_path)
    _mark(cfg, pid=pid, machine=socket.gethostname(), target="A.1", started="2026-01-01T10:00:00")
    assert sequence_state.runner_state(cfg) is None


def test_a_numeric_pid_in_text_is_read(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path)
    _mark(cfg, pid=str(os.getpid()), machine="elsewhere", target="A.1", started="2026-01-01T10:00:00")
    runner = sequence_state.runner_state(cfg)
    assert runner is not None and runner.pid == os.getpid() and not runner.here


def test_a_live_runner_without_a_start_time_is_still_refused(tmp_path: Path, monkeypatch, capsys) -> None:
    cfg = _cfg(tmp_path)
    live = sequence_state.RunnerState(pid=os.getpid() + 1, target="A.1", started=None, machine="here",
                                      here=True, alive=True, argv=None)
    monkeypatch.setattr(auto_module, "runner_state", lambda _c: live)
    fake = SimpleNamespace(cfg=cfg, opts=SimpleNamespace(force=False))

    assert auto_module._Sequence._another_runner(fake) is True
    out = capsys.readouterr().out
    assert f"A sequence is already running here - process {os.getpid() + 1}, on A.1." in out
