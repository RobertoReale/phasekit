"""
The contract of `phasekit init`: the four starter files from templates/, what it skips, what
-Force overwrites, and the .phasekit/ line it adds to .gitignore once.

No pwsh test runs Invoke-Init (bin/phasekit.ps1); test_smoke.py has the first run, these the rest.
"""

from __future__ import annotations

import pytest

from conftest import TEMPLATES, git, write

STARTER = ("phasekit.json", "PLAN.md", "PROMPTS.md", "AGENT-RULES.md")


@pytest.mark.area("draft", "config")
def test_init_prints_the_next_steps(empty_repo, phasekit):
    r = phasekit("init")
    assert r.code == 0, r.output
    assert r.lines[:4] == [f"  write   {name}" for name in STARTER], r.output
    assert "  append  .gitignore  (.phasekit/)" in r.lines
    assert "Next:" in r.lines
    assert any(l.startswith("  1. Edit phasekit.json") for l in r.lines), r.output
    assert "  5. phasekit run 0" in r.lines


@pytest.mark.area("draft", "config")
def test_init_skips_what_exists_and_keeps_it(empty_repo, phasekit):
    write(empty_repo / "PLAN.md", "# My plan\n")
    write(empty_repo / ".gitignore", "node_modules/\n.phasekit/\n")
    r = phasekit("init")
    assert r.code == 0, r.output
    assert "  skip    PLAN.md (already exists; -Force to overwrite)" in r.lines, r.output
    assert (empty_repo / "PLAN.md").read_text(encoding="utf-8") == "# My plan\n"
    for name in ("phasekit.json", "PROMPTS.md", "AGENT-RULES.md"):
        assert f"  write   {name}" in r.lines
        assert (empty_repo / name).read_bytes() == (TEMPLATES / name).read_bytes()
    # .phasekit/ is already ignored: nothing appended.
    assert not any("append" in l for l in r.lines), r.output
    assert (empty_repo / ".gitignore").read_text(encoding="utf-8") == "node_modules/\n.phasekit/\n"


@pytest.mark.area("draft", "config")
def test_init_twice_skips_everything_and_appends_once(empty_repo, phasekit):
    assert phasekit("init").code == 0
    r = phasekit("init")
    assert r.code == 0, r.output
    assert r.lines[:4] == [f"  skip    {name} (already exists; -Force to overwrite)" for name in STARTER], r.output
    assert not any("append" in l for l in r.lines), r.output
    ignored = (empty_repo / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert ignored.count(".phasekit/") == 1, ignored


@pytest.mark.area("draft", "config")
def test_init_force_overwrites(empty_repo, phasekit):
    assert phasekit("init").code == 0
    for name in STARTER:
        write(empty_repo / name, "edited\n")
    r = phasekit("init", "-Force")
    assert r.code == 0, r.output
    for name in STARTER:
        assert f"  write   {name}" in r.lines, r.output
        assert (empty_repo / name).read_bytes() == (TEMPLATES / name).read_bytes(), name


@pytest.mark.area("draft", "config")
def test_init_commits_nothing(empty_repo, phasekit):
    head = git(empty_repo, "rev-parse", "HEAD")
    assert phasekit("init").code == 0
    assert git(empty_repo, "rev-parse", "HEAD") == head


@pytest.mark.area("draft", "config")
def test_init_reads_a_gitignore_that_is_not_utf8(empty_repo, phasekit):
    # A cp1252 file (a name with an accent) is read, not refused: the entry is appended.
    old = "caf\xe9/\n".encode("cp1252")
    (empty_repo / ".gitignore").write_bytes(old)
    r = phasekit("init")
    assert r.code == 0, r.output
    assert "  append  .gitignore  (.phasekit/)" in r.lines, r.output
    kept = (empty_repo / ".gitignore").read_bytes()
    assert kept.startswith(old) and b".phasekit/" in kept[len(old):], kept
    again = phasekit("init")
    assert not any("append" in line for line in again.lines), again.output
