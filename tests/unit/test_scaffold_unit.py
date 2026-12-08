"""Unit tests for phasekit.scaffold (draft prompt & long-prompt temp file spill)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from phasekit import limits, scaffold


def test_draft_prompt_uses_phasekit_cli_without_ps1_script(tmp_path: Path) -> None:
    prompt = scaffold.draft_prompt(str(tmp_path), "build a CLI")
    assert "bin/phasekit.ps1" not in prompt
    assert "Run `phasekit lint`" in prompt
    assert "Run `phasekit steps`" in prompt
    assert "Run `phasekit gates`" in prompt
    assert "{{" not in prompt.replace("{{TASK}}", "").replace("{{SECTION}}", "")
    assert len(prompt) > limits.MAX_COMMAND_LINE_PROMPT


def test_run_draft_spills_long_prompt_to_temp_file_and_cleans_up(tmp_path: Path, monkeypatch) -> None:
    captured: list[list[str]] = []
    seen_contents: list[str] = []
    seen_paths: list[Path] = []

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(scaffold.shutil, "which", lambda name: "C:/fake/claude.cmd" if name == "claude" else None)

    def fake_call(argv: list[str]) -> int:
        captured.append(argv)
        m = re.match(r"^Read (.+?) and follow every instruction in it verbatim\.$", argv[1])
        assert m, argv
        p = Path(m.group(1))
        seen_paths.append(p)
        assert p.is_file()
        seen_contents.append(p.read_text(encoding="utf-8"))
        return 0

    monkeypatch.setattr(scaffold.subprocess, "call", fake_call)

    out, code = scaffold.run_draft("my notes", dry_run=False)
    assert out == ""
    assert code == 0
    assert len(captured) == 1
    assert len(captured[0][1]) <= 512
    assert "Run `phasekit lint`" in seen_contents[0]
    assert "bin/phasekit.ps1" not in seen_contents[0]
    assert not seen_paths[0].exists()


def test_run_draft_cleans_up_temp_file_even_on_subprocess_error(tmp_path: Path, monkeypatch) -> None:
    seen_paths: list[Path] = []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(scaffold.shutil, "which", lambda _name: "/usr/bin/claude")

    def boom(argv: list[str]) -> int:
        m = re.match(r"^Read (.+?) and follow every instruction in it verbatim\.$", argv[1])
        assert m, argv
        seen_paths.append(Path(m.group(1)))
        raise RuntimeError("boom")

    monkeypatch.setattr(scaffold.subprocess, "call", boom)

    with pytest.raises(RuntimeError, match="boom"):
        scaffold.run_draft(None, dry_run=False)
    assert len(seen_paths) == 1
    assert not seen_paths[0].exists()


def test_run_draft_passes_short_prompt_directly(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "pkg"
    (root / "templates").mkdir(parents=True)
    (root / "templates" / "DRAFT.md").write_text("Short {{PROJECT}} {{PHASEKIT_CMD}}", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(scaffold, "install_root", lambda: root)
    monkeypatch.setattr(scaffold.shutil, "which", lambda _name: "/usr/bin/claude")
    captured: list[list[str]] = []
    monkeypatch.setattr(scaffold.subprocess, "call", lambda argv: captured.append(argv) or 0)

    out, code = scaffold.run_draft(None, dry_run=False)
    assert out == ""
    assert code == 0
    assert captured == [["/usr/bin/claude", f"Short {tmp_path} phasekit"]]
