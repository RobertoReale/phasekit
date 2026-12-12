"""Orphaned work belongs to this project only when a command line names the project's folder."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from phasekit import orphans as orphans_module


@pytest.mark.parametrize(("command_line", "named"), [
    (r"cmd /c cd C:\work\app && npm test", True),
    (r'"C:\work\app\node_modules\.bin\vitest.cmd" run', True),
    ("node C:/work/app/scripts/dev.js", True),
    (r"cmd /c cd /d c:\WORK\APP", True),
    (r"pwsh -File C:\work\app", True),
    (r"cmd /c cd C:\work\app-old && npm test", False),
    (r"node C:\work\application\server.js", False),
    (r"cmd /c cd C:\work\apps\x", False),
])
def test_a_command_line_names_the_folder_only_on_a_path_boundary(command_line: str, named: bool) -> None:
    assert orphans_module.names_dir(command_line, "C:\\work\\app") is named
    assert orphans_module.names_dir(command_line, "C:/work/app/") is named


def test_another_projects_orphan_with_a_longer_name_is_left_alone() -> None:
    since = datetime(2026, 1, 1, 12, 0)
    later = since + timedelta(minutes=5)
    table = [
        orphans_module.ProcessInfo(100, 9999, "cmd.exe", later, r"cmd /c cd C:\work\app-old && npm run dev"),
        orphans_module.ProcessInfo(200, 9998, "cmd.exe", later, r"cmd /c cd C:\work\app && npm run dev"),
    ]
    found = orphans_module.orphaned_work(since, [r"C:\work\app"], table)
    assert [p.pid for p in found] == [200]
