"""The doctor's Claude findings, with the CLI and the login stood in for."""
from __future__ import annotations

from types import SimpleNamespace

from phasekit import accounts as accounts_module
from phasekit import config as config_module
from phasekit import doctor


def _findings(monkeypatch, euid: int | None, mode: str = "bypassPermissions") -> list[doctor.DoctorFinding]:
    import shutil

    monkeypatch.setattr(shutil, "which", lambda _name: "/usr/bin/claude")
    monkeypatch.setattr(accounts_module, "active_account", lambda: SimpleNamespace(name="main", dir="", chosen=False))
    monkeypatch.setattr(accounts_module, "claude_logged_in", lambda _dir: True)
    if euid is None:
        monkeypatch.delattr(doctor.os, "geteuid", raising=False)
    else:
        monkeypatch.setattr(doctor.os, "geteuid", lambda: euid, raising=False)
    cfg = config_module.Config(config_path="phasekit.json", config_dir=".", working_dir=".", code_dir=".",
                               switch_accounts=False, permission_mode=mode)
    return doctor._claude_findings(cfg, [doctor.NamedModel("model", "sonnet")])


def test_running_as_root_is_said_before_claude_refuses_it(monkeypatch) -> None:
    root = _findings(monkeypatch, 0)
    assert [(f.level, f.where) for f in root] == [("warning", "claude")]
    assert "bypassPermissions" in root[0].message and "not root" in root[0].fix


def test_a_user_and_windows_are_not_warned(monkeypatch) -> None:
    assert _findings(monkeypatch, 1000) == []
    assert _findings(monkeypatch, None) == []


def test_root_in_auto_mode_is_not_warned_of_bypass(monkeypatch) -> None:
    assert _findings(monkeypatch, 0, mode="auto") == []
