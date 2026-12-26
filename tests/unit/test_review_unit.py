from __future__ import annotations

import re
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


def test_agy_read_only_regex_is_re2_safe() -> None:
    # Until the PowerShell version was archived, this also checked that the regex was
    # $script:AgyReadOnlyRegex of legacy/pwsh/lib/PhaseKit.ps1, character for character.
    regex = models.AGY_READ_ONLY_REGEX
    assert regex.startswith("^") and regex.endswith("$")
    # RE2/DFA-safe: no lookaheads/lookbehinds/group-extensions (?...) and no backreferences \1..\9.
    assert "(?" not in regex
    assert re.search(r"\\[1-9]", regex) is None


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


def test_the_claude_reviewer_may_not_write_a_file_through_git_output(monkeypatch) -> None:
    import fnmatch

    args = review._read_only_common("opus", "high")
    denied = args[args.index("--disallowedTools") + 1:]
    rules = [r[len("Bash("):-1] for r in denied if r.startswith("Bash(")]
    assert rules, "no Bash deny rule: git diff --output=<file> would write a file"

    def refused(command: str) -> bool:
        return any(fnmatch.fnmatchcase(command, rule) for rule in rules)

    # `git diff:*` allows these; each writes a file, anywhere on disk.
    for command in ("git diff --output=../../x.txt", "git diff main..HEAD --output x.txt",
                    'git log -p "--output=C:/x.txt"', "git show HEAD --output=/tmp/x"):
        assert refused(command), command
    # What a review needs is still allowed.
    for command in ("git diff main...HEAD", "git log --oneline -5", "git show HEAD --stat",
                    "git diff --stat main", "git blame -L 1,9 src/a.py"):
        assert not refused(command), command

    # Antigravity is given none of it: its own regex refuses --output, and the rule is no flag.
    monkeypatch.setattr(models, "agy_executable", lambda: "agy")
    cmd = models.convert_to_agent_command(["-p", "x", *review._read_only_common("agy:gemini-3-pro", "high")])
    assert not any(a.startswith("Bash(") for a in cmd.args)


def test_no_hook_of_the_project_runs_in_a_read_only_session(monkeypatch) -> None:
    import json

    args = review._read_only_common("opus", "high")
    settings = json.loads(args[args.index("--settings") + 1])
    assert settings == {"disableAllHooks": True}
    # Antigravity has no such setting: its own --settings carries only what it reads.
    monkeypatch.setattr(models, "agy_executable", lambda: "agy")
    cmd = models.convert_to_agent_command(["-p", "x", *review._read_only_common("agy:gemini-3-pro", "high")])
    assert cmd.args.count("--settings") == 1
    assert "disableAllHooks" not in cmd.args[cmd.args.index("--settings") + 1]


def test_a_pass_over_a_clause_that_is_not_met_is_a_fail() -> None:
    v = review.review_verdict("DONE WHEN: MET - stored - a.py:1\n"
                              "- **DONE WHEN: NOT MET** - the last review is PASS - report.md:9 says FAIL\n\n"
                              "VERDICT: PASS")
    assert v.verdict == "FAIL"
    assert "report.md:9 says FAIL" in v.findings and "a.py:1" not in v.findings


@pytest.mark.parametrize("text", [
    "DONE WHEN: MET - stored - a.py:1\nVERDICT: PASS",
    "DONE WHEN: NOT CHECKED - pytest passes - needs a command\nVERDICT: PASS",
    "The clause that was not met is met now.\nVERDICT: PASS",
    "VERDICT: PASS",
])
def test_a_pass_stays_a_pass_with_no_unmet_clause(text: str) -> None:
    assert review.review_verdict(text).verdict == "PASS"


def test_a_fail_keeps_its_findings_and_the_unmet_clauses() -> None:
    v = review.review_verdict("DONE WHEN: NOT MET - stored - a.py:1\nVERDICT: FAIL\n1. a.py:2 - wrong - shown")
    assert v.verdict == "FAIL"
    assert "1. a.py:2 - wrong - shown" in v.findings and "DONE WHEN: NOT MET - stored" in v.findings
