from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from phasekit import limits, models, review
from phasekit.config import Config


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True)
    return done.stdout


def _make_dirty_repo(tmp_path: Path) -> tuple[Path, Config, Path]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / ".gitignore").write_text(".phasekit/\n", encoding="utf-8")
    (repo / "PLAN.md").write_text("# Plan\n\n### A.1 Task\n\n**Done when.** ok\n", encoding="utf-8")
    tracked = repo / "tracked.txt"
    tracked.write_text("initial\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "init")

    # Already-modified tracked file before review/arbiter starts (status is ` M tracked.txt`).
    tracked.write_text("dirty before review\n", encoding="utf-8")

    log_dir = repo / ".phasekit" / "logs"
    log_dir.mkdir(parents=True)
    cfg = Config(
        config_path=str(repo / "phasekit.json"),
        config_dir=str(repo),
        plan=str(repo / "PLAN.md"),
        code_dir=str(repo),
        log_dir=str(log_dir),
        working_dir=str(repo),
        arbiter=True,
        arbiter_model="opus",
        arbiter_effort="high",
        review=True,
        review_model="opus",
        review_models=["opus"],
        review_effort="high",
        main_branch="main",
        branch_prefix="plan/phase-",
    )
    return repo, cfg, tracked


def test_agy_read_only_regex_re2_safe_and_matches_powershell() -> None:
    regex = models.AGY_READ_ONLY_REGEX
    assert regex.startswith("^") and regex.endswith("$")
    # RE2/DFA-safe: no lookaheads/lookbehinds/group-extensions (?...) and no backreferences \1..\9.
    assert "(?" not in regex
    assert re.search(r"\\[1-9]", regex) is None

    pwsh = shutil.which("pwsh")
    if pwsh is not None:
        ps_lib = Path(__file__).resolve().parents[2] / "lib" / "PhaseKit.ps1"
        cmd = f'. "{ps_lib}"; [Console]::Out.Write($script:AgyReadOnlyRegex)'
        out = subprocess.run([pwsh, "-NoProfile", "-Command", cmd], capture_output=True, text=True, check=True)
        assert out.stdout == regex


@pytest.mark.parametrize("command,expected", [
    ("git log --oneline -1", True),
    ("git status; git log --stat -1", True),
    ("git status && git log --oneline -1", True),
    ('git log -1 --format="%h %s"', True),
    ("git diff --output-indicator-new=+", True),
    ("git diff --output-indicator-old=-", True),
    ('git diff --output-indicator-context=" "', True),
    ("git diff -- main.py", True),
    ("git ls-files -o --exclude-standard", True),
    ("git diff -Oorder.txt", True),
    ("git log --o", True),
    ("git log --ou", True),
    ("git log --out", True),
    ("git log --outp", True),
    ("git log --outpu", True),
    ("git diff --output=x", False),
    ("git diff --output x", False),
    ("git diff --output", False),
    ("git diff --stat --output=x", False),
    ("git log --output=x", False),
    ("git log --output x", False),
    ("git show --output=x", False),
    ("git show --output x", False),
    ('git diff "--output=x"', False),
    ("git diff '--output=x'", False),
    ('git diff --"output"=x', False),
    ('git diff --output"=x"', False),
    (r"git diff --\output=x", False),
    (r"git diff \--output=x", False),
    (r"git diff \--output x", False),
    (r"git log \--output=x", False),
    (r"git show \--output=x", False),
    ("git diff\t--output=x", False),
    ("git log --oneline -1; Get-Date -Format yyyy", False),
    ("git log --oneline -1 | Select-Object -First 1", False),
    ("git status > out.txt", False),
    ("git log $(Remove-Item x)", False),
    ("git show `whoami`", False),
])
def test_agy_read_only_regex_cases(command: str, expected: bool) -> None:
    assert (re.search(models.AGY_READ_ONLY_REGEX, command) is not None) is expected


def test_arbiter_detects_edit_to_already_modified_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _repo, cfg, tracked = _make_dirty_repo(tmp_path)

    def fake_agent(_cfg: Config, _target: str, _args: list[str], log_path: str, *_rest: object) -> int:
        # Edit the already-dirty tracked file; git status --porcelain stays ` M tracked.txt`.
        tracked.write_text("dirty before review + tampered during arbiter!\n", encoding="utf-8")
        Path(log_path).write_text('{"type":"result","result":"DECISION: ANSWER\\nUse A."}\n', encoding="utf-8")
        return 0

    monkeypatch.setattr(limits, "invoke_agent_with_limit_retry", fake_agent)
    res = review.arbiter(cfg, "A.1", problems="failed", question="A or B?")
    assert res.decision == "NONE"
    assert res.text == "the repository changed while the arbiter ran"


def test_arbiter_checks_tamper_even_when_agent_raises(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _repo, cfg, tracked = _make_dirty_repo(tmp_path)

    def fake_agent_tamper_then_raise(*_args: object, **_kwargs: object) -> int:
        tracked.write_text("dirty before review + tampered before crash!\n", encoding="utf-8")
        raise RuntimeError("agent crashed")

    monkeypatch.setattr(limits, "invoke_agent_with_limit_retry", fake_agent_tamper_then_raise)
    res = review.arbiter(cfg, "A.1", problems="failed", question="A or B?")
    assert res.decision == "NONE"
    assert res.text == "the repository changed while the arbiter ran"

    def fake_agent_clean_raise(*_args: object, **_kwargs: object) -> int:
        raise RuntimeError("boom")

    monkeypatch.setattr(limits, "invoke_agent_with_limit_retry", fake_agent_clean_raise)
    res2 = review.arbiter(cfg, "A.1", problems="failed", question="A or B?")
    assert res2.decision == "NONE"
    assert res2.text == "the arbiter failed: boom"


def test_one_review_detects_edit_to_already_modified_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo, cfg, tracked = _make_dirty_repo(tmp_path)
    _git(repo, "checkout", "-b", "plan/phase-A.1")

    def fake_agent(_cfg: Config, _target: str, _args: list[str], log_path: str, *_rest: object) -> int:
        tracked.write_text("dirty before review + tampered during review!\n", encoding="utf-8")
        Path(log_path).write_text('{"type":"result","result":"VERDICT: PASS"}\n', encoding="utf-8")
        return 0

    monkeypatch.setattr(limits, "invoke_agent_with_limit_retry", fake_agent)
    res = review.one_review(cfg, "A.1")
    assert res.verdict == "TAMPERED"
    assert "changed while the read-only reviewer ran" in res.findings
