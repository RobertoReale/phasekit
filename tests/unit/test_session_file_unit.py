"""The pinned session file: written whole, and an emptied one read as no session."""
from __future__ import annotations

from pathlib import Path

import pytest

from phasekit import config as config_module
from phasekit import prompt as prompt_module
from phasekit import streams as streams_module


def _cfg(tmp_path: Path) -> config_module.Config:
    return config_module.Config(config_path=str(tmp_path / "phasekit.json"), config_dir=str(tmp_path),
                                working_dir=str(tmp_path), code_dir=str(tmp_path), log_dir=str(tmp_path))


@pytest.mark.parametrize("content", ["", "\n", "   \r\n"])
def test_an_empty_session_file_is_no_session(tmp_path: Path, content: str) -> None:
    cfg = _cfg(tmp_path)
    Path(prompt_module.session_file(cfg, "A.1")).write_text(content, encoding="utf-8")
    assert prompt_module.pinned_session(cfg, "A.1") is None


def test_the_session_file_is_written_whole_and_read_back(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path)
    path = prompt_module.session_file(cfg, "A.1")
    streams_module._set_content(path, "old-session")
    streams_module._set_content(path, "c0ffee-1234")
    assert prompt_module.pinned_session(cfg, "A.1") == "c0ffee-1234"
    # Nothing left behind next to it.
    assert sorted(p.name for p in tmp_path.iterdir()) == [Path(path).name]


def test_a_failed_write_leaves_the_pinned_session_as_it_was(tmp_path: Path, monkeypatch) -> None:
    cfg = _cfg(tmp_path)
    path = prompt_module.session_file(cfg, "A.1")
    streams_module._set_content(path, "kept-session")

    def crash(*_args, **_kwargs):
        raise OSError("stopped mid-write")

    monkeypatch.setattr(config_module.os, "replace", crash)
    with pytest.raises(OSError):
        streams_module._set_content(path, "new-session")
    assert prompt_module.pinned_session(cfg, "A.1") == "kept-session"
