"""
The version is written in two places that must agree, and the changelog has an entry for it
(docs/releasing.md). The PowerShell version checked this in tests/version.tests.ps1 until it
was archived in legacy/pwsh.
"""

from __future__ import annotations

import re
from pathlib import Path

from phasekit import config

ROOT = Path(__file__).resolve().parents[2]


def test_pyproject_and_the_package_name_the_same_version() -> None:
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'(?m)^version = "([^"]+)"', pyproject)
    assert m, "pyproject.toml has no version"
    assert m.group(1) == config.VERSION


def test_the_changelog_has_an_entry_for_the_version() -> None:
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"## [{config.VERSION}]" in changelog
