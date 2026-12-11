"""
The contract of `phasekit init`: the four starter files from templates/, what it skips, what
-Force overwrites, and the .phasekit/ line it adds to .gitignore once.

No pwsh test runs Invoke-Init (legacy/pwsh/bin/phasekit.ps1); test_smoke.py has the first run, these the rest.
"""

from __future__ import annotations

import json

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


def prompt_block(text: str, heading: str) -> str:
    """The fenced block under `## <heading>` in a PROMPTS.md: what the agent is sent."""
    section = text.split(f"\n## {heading}", 1)[1].split("\n## ", 1)[0]
    return section.split("```", 2)[1]


@pytest.mark.area("draft", "config")
def test_init_prompts_ask_for_the_full_gates_once_and_not_at_the_start(empty_repo, phasekit):
    # PLAN.md 1.17: phasekit ran every gate before it merged the previous target, so the task
    # block and the phase block check with the plan lint only, and run the full gates once,
    # just before the commit.
    assert phasekit("init").code == 0
    text = (empty_repo / "PROMPTS.md").read_text(encoding="utf-8").replace("\r\n", "\n")
    for heading in ("task", "Phase 1"):
        block = prompt_block(text, heading)
        check = block.split("CHECK FIRST", 1)[1].split("THEN:", 1)[0]
        assert "the gates are green" not in check, heading
        assert "are all green" not in check, heading
        assert "Do NOT run the full gates" in check, heading
        assert "only the plan lint" in check, heading
        assert "Run the full gates exactly ONCE" in block, heading
        assert "rerun only the failing" in block, heading


@pytest.mark.area("draft", "config")
def test_init_config_shows_a_gate_with_paths(empty_repo, phasekit):
    assert phasekit("init").code == 0
    cfg = json.loads((empty_repo / "phasekit.json").read_text(encoding="utf-8"))
    assert [g["paths"] for g in cfg["gates"] if "paths" in g] == [["**", "!docs/", "!*.md"]]
