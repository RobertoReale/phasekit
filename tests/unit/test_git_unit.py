"""Branches and the ledger, against a real git repository in a temporary folder."""
from __future__ import annotations

import subprocess
from pathlib import Path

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

