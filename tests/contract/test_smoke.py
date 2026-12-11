"""
The smoke contract: `init` then `lint` on a fresh repository.

Init writes the four starter files from templates/ and ignores .phasekit/, and lint on the
untouched starter refuses to run it until its placeholder gate is replaced (legacy/pwsh/tests/lint.tests.ps1,
"the template's placeholder gate"). No pwsh test runs `init` itself (Invoke-Init in
legacy/pwsh/bin/phasekit.ps1); this is its first.
"""

import pytest

from conftest import TEMPLATES

STARTER = ("phasekit.json", "PLAN.md", "PROMPTS.md", "AGENT-RULES.md")


@pytest.mark.area("config", "plan", "draft")
def test_init_then_lint_on_a_fresh_repository(empty_repo, phasekit):
    init = phasekit("init")
    assert init.code == 0, init.output
    for name in STARTER:
        assert (empty_repo / name).read_bytes() == (TEMPLATES / name).read_bytes(), name
        assert f"write   {name}" in init.stdout, init.output
    assert ".phasekit/" in (empty_repo / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "append  .gitignore" in init.stdout, init.output

    lint = phasekit("lint")
    assert lint.code == 1, lint.output
    assert "gate 'tests' is still the template's placeholder" in lint.output
    assert "3 error(s), 1 warning(s)" in lint.output
