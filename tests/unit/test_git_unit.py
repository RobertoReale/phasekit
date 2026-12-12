"""Branches and the ledger, against a real git repository in a temporary folder."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from phasekit import config as config_module
from phasekit import git as git_module


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()


def _repo(tmp_path: Path) -> tuple[Path, config_module.Config]:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "commit.gpgsign", "false")
    (repo / "f.txt").write_text("base\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".logs/\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "base")
    logs = repo / ".logs"
    logs.mkdir()
    cfg = config_module.Config(config_path=str(repo / "phasekit.json"), config_dir=str(repo), working_dir=str(repo),
                               code_dir=str(repo), log_dir=str(logs), plan=str(repo / "PLAN.md"),
                               main_branch="main", branch_prefix="phase/")
    return repo, cfg


def test_a_new_target_branch_starts_from_main_not_from_the_branch_checked_out(tmp_path: Path) -> None:
    repo, cfg = _repo(tmp_path)
    # A stopped and was never merged; the repository is still on its branch.
    _git(repo, "checkout", "-qb", "phase/A")
    (repo / "a.txt").write_text("A's unfinished work\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "A wip")

    branch = git_module.assert_clean_tree_and_branch(cfg, "B")

    assert branch is not None
    main_tip = _git(repo, "rev-parse", "main")
    assert branch.base == main_tip
    assert _git(repo, "rev-parse", "phase/B") == main_tip
    assert _git(repo, "rev-parse", "--abbrev-ref", "HEAD") == "phase/B"
    assert "A wip" not in _git(repo, "log", "--oneline", "phase/B")


def test_a_ticked_ledger_row_without_a_title_counts_as_done(tmp_path: Path) -> None:
    repo, cfg = _repo(tmp_path)
    _git(repo, "checkout", "-qb", "phase/1.1")
    Path(cfg.plan).write_text("# Plan\n\n- [x] 1.1\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "1.1 done")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--no-ff", "--no-edit", "phase/1.1")

    assert git_module.target_done(cfg, "1.1")
    # And an unticked one with no title still holds the target back.
    Path(cfg.plan).write_text("# Plan\n\n- [ ] 1.1\n", encoding="utf-8")
    assert not git_module.target_done(cfg, "1.1")


def test_a_push_reaches_the_remote_and_never_asks_anyone(tmp_path: Path, monkeypatch) -> None:
    repo, _ = _repo(tmp_path)
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    _git(repo, "remote", "add", "origin", str(remote))
    _git(repo, "push", "-q", "-u", "origin", "main")
    (repo / "f.txt").write_text("moved\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "moved")

    assert git_module.push_with_retry(str(repo), sleep=lambda _s: None) == 0
    assert subprocess.run(["git", "-C", str(remote), "rev-parse", "main"], capture_output=True, text=True,
                          check=True).stdout.strip() == _git(repo, "rev-parse", "main")

    # What the push ran with: no terminal prompt, no credential manager window.
    envs: list[dict[str, str]] = []
    real_popen = subprocess.Popen

    def spy(*args, **kwargs):
        envs.append(kwargs["env"])
        return real_popen(*args, **kwargs)

    monkeypatch.setattr(git_module.subprocess, "Popen", spy)
    assert git_module.push_once(str(repo)).code == 0
    assert envs[0]["GIT_TERMINAL_PROMPT"] == "0" and envs[0]["GCM_INTERACTIVE"] == "never"


def test_a_push_that_hangs_is_stopped_and_not_tried_again(tmp_path: Path, monkeypatch, capsys) -> None:
    from phasekit import agent as agent_module

    stopped: list[int] = []
    started: list[int] = []

    class Hanging:
        pid = 4242
        returncode = None

        def __init__(self, *_args, **_kwargs) -> None:
            started.append(1)

        def wait(self, timeout=None):
            raise subprocess.TimeoutExpired("git push", timeout)

    # Time awake, as phasekit.clock gives it: 20 s more at every look.
    ticks = iter(range(0, 10_000, 20))
    monkeypatch.setattr(git_module.subprocess, "Popen", Hanging)
    monkeypatch.setattr(agent_module, "stop_process_tree", lambda pid: stopped.append(pid))
    monkeypatch.setattr(git_module.clock, "awake", lambda: float(next(ticks)))
    monkeypatch.setattr(git_module.push_once, "__defaults__", (60,))

    code = git_module.push_with_retry(str(tmp_path), sleep=lambda _s: None)

    assert code == 124
    assert started == [1] and stopped == [4242]
    out = capsys.readouterr().out
    assert "git push did not finish in 1 min and was stopped" in out
    assert "Not retrying" in out
    assert git_module.last_push_failure() == "did not finish in time and was stopped"


def test_a_push_that_waits_while_the_machine_sleeps_is_not_stopped(monkeypatch) -> None:
    from phasekit import agent as agent_module

    class SlowThenDone:
        pid = 4343
        returncode = None

        def __init__(self, *_args, **_kwargs) -> None:
            self.waits = 0

        def wait(self, timeout=None):
            self.waits += 1
            if self.waits < 5:
                raise subprocess.TimeoutExpired("git push", timeout)
            self.returncode = 0
            return 0

    # The machine slept for hours between looks, but was awake for only a few seconds.
    monkeypatch.setattr(git_module.subprocess, "Popen", SlowThenDone)
    monkeypatch.setattr(agent_module, "stop_process_tree", lambda pid: pytest.fail("a sleeping push was stopped"))
    monkeypatch.setattr(git_module.clock, "awake", iter([0.0, 1.0, 2.0, 3.0, 4.0, 5.0]).__next__)
    assert git_module.push_once("unused", timeout=60).code == 0


def test_why_a_push_failed_is_kept_for_the_stop_note(tmp_path: Path, monkeypatch) -> None:
    repo, _ = _repo(tmp_path)
    # No remote at all: git refuses, and nothing is retried.
    assert git_module.push_with_retry(str(repo), sleep=lambda _s: None) != 0
    assert git_module.last_push_failure() == "was refused, and a refusal is not retried"

    # A failure that looks transient is retried, and the note says retrying did not help.
    monkeypatch.setattr(git_module, "push_once", lambda _r: git_module.GitResult(128, ["fatal: Could not resolve host"]))
    assert git_module.push_with_retry(str(repo), sleep=lambda _s: None) == 128
    assert git_module.last_push_failure() == "failed 4 times, and retrying did not help"

    monkeypatch.setattr(git_module, "push_once", lambda _r: git_module.GitResult(0, []))
    assert git_module.push_with_retry(str(repo), sleep=lambda _s: None) == 0
    assert git_module.last_push_failure() == ""
