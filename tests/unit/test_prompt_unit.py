"""Unit tests for phasekit.prompt resume command construction (Task 1.5)."""

from __future__ import annotations

from phasekit import prompt as prompt_module


def test_resumed_command_keeps_c_fallback_as_separate_argument() -> None:
    cmd = prompt_module.resumed_command(["-c"], "continue work", ["--model", "sonnet"])
    assert cmd == ["-c", "-p", "continue work", "--model", "sonnet"]


def test_resumed_command_keeps_session_id_args_separate() -> None:
    cmd = prompt_module.resumed_command(["--resume", "abc-123"], "hi", ["--effort", "medium"])
    assert cmd == ["--resume", "abc-123", "-p", "hi", "--effort", "medium"]
