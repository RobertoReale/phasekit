"""
The test hooks of phasekit.testhooks: what each reads, what it gives when its variable is unset
or does not parse, and a guard that no other module reads a test-only variable.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from phasekit import testhooks

SRC = Path(__file__).resolve().parents[2] / "src" / "phasekit"


def test_a_wait_lasts_its_own_length_unless_a_test_caps_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PHASEKIT_TEST_WAIT_SECONDS", raising=False)
    assert testhooks.capped_wait(120) == 120
    monkeypatch.setenv("PHASEKIT_TEST_WAIT_SECONDS", "1")
    assert testhooks.capped_wait(120) == 1
    assert testhooks.capped_wait(0.5) == 0.5  # a cap, never a longer wait
    monkeypatch.setenv("PHASEKIT_TEST_WAIT_SECONDS", "soon")
    assert testhooks.capped_wait(120) == 120


def test_the_stream_fault_is_the_line_the_variable_names(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PHASEKIT_TEST_STREAM_FAULT", raising=False)
    assert testhooks.stream_fault() == ""
    monkeypatch.setenv("PHASEKIT_TEST_STREAM_FAULT", '{"type":"system","subtype":"stream_fault"}')
    assert testhooks.stream_fault() == '{"type":"system","subtype":"stream_fault"}'
    monkeypatch.setenv("PHASEKIT_TEST_STREAM_FAULT", "x")
    assert testhooks.stream_fault() == "x"  # any text is a line to fail on


def test_a_suspension_is_reported_only_when_the_variable_parses(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PHASEKIT_TEST_SUSPEND", raising=False)
    assert testhooks.suspended_seconds() == 0.0
    monkeypatch.setenv("PHASEKIT_TEST_SUSPEND", "600")
    assert testhooks.suspended_seconds() == 600.0
    monkeypatch.setenv("PHASEKIT_TEST_SUSPEND", "x")
    assert testhooks.suspended_seconds() == 0.0


def test_no_other_module_reads_a_test_hook() -> None:
    sources = sorted(SRC.glob("*.py"))
    assert any(path.name == "testhooks.py" for path in sources)
    readers = [
        f"{path.name}:{node.lineno}: {node.value}"
        for path in sources
        if path.name != "testhooks.py"
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path)))
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.startswith("PHASEKIT_TEST_")
    ]
    assert readers == []
