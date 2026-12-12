"""A merge git itself refuses, as the sequence meets it: main put back, and a stop that says so."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from phasekit import auto as auto_module
from phasekit import config as config_module
from phasekit import models as models_module
from phasekit import run as run_module


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=False)


def _conflicting_repo(tmp_path: Path) -> Path:
    """A ready phase/A.1 branch and a main that changed the same line since it left."""
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@example.invalid"),
                 ("config", "user.name", "t"), ("config", "commit.gpgsign", "false")):
        _git(repo, *args)
    (repo / ".gitignore").write_text(".phasekit/\n", encoding="utf-8")
    (repo / "phasekit.json").write_text(json.dumps({"mainBranch": "main", "branchPrefix": "phase/", "gates": []}),
                                        encoding="utf-8")
    (repo / "PLAN.md").write_text("# Plan\n\n- [ ] A.1 Change the line\n", encoding="utf-8")
    (repo / "f.txt").write_text("base\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "checkout", "-qb", "phase/A.1")
    (repo / "f.txt").write_text("the branch's line\n", encoding="utf-8")
    (repo / "PLAN.md").write_text("# Plan\n\n- [x] A.1 Change the line\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "A.1")
    _git(repo, "checkout", "-q", "main")
    (repo / "f.txt").write_text("main's line\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "main moved")
    _git(repo, "checkout", "-q", "phase/A.1")
    return repo


def test_a_merge_conflict_in_the_sequence_puts_main_back_and_raises(tmp_path: Path) -> None:
    repo = _conflicting_repo(tmp_path)
    main_before = _git(repo, "rev-parse", "main").stdout.strip()

    with pytest.raises(run_module.MergeGitError) as caught:
        run_module.invoke_merge("A.1", run_module.RunOptions(config=str(repo / "phasekit.json")), quiet=True)

    assert caught.value.main_restored
    assert "could not merge phase/A.1 into main" in str(caught.value)
    assert any("CONFLICT" in line for line in caught.value.output)
    # main is as it was: no merge in progress, no conflict markers, the same commit.
    assert not (repo / ".git" / "MERGE_HEAD").exists()
    assert _git(repo, "status", "--porcelain").stdout == ""
    assert _git(repo, "rev-parse", "main").stdout.strip() == main_before
    assert (repo / "f.txt").read_text(encoding="utf-8") == "main's line\n"


def test_a_merge_git_refuses_before_it_begins_reports_main_untouched(tmp_path: Path, monkeypatch) -> None:
    repo = _conflicting_repo(tmp_path)
    main_before = _git(repo, "rev-parse", "main").stdout.strip()
    real_git = run_module.git_module.git

    def lock_held(repo_dir: str, *args: str, **kwargs):
        # As with an index.lock a crashed git left behind: the merge is refused before it starts.
        if args[:1] == ("merge",) and "--abort" not in args:
            return run_module.git_module.GitResult(128, ["fatal: Unable to create '.git/index.lock': File exists."])
        return real_git(repo_dir, *args, **kwargs)

    monkeypatch.setattr(run_module.git_module, "git", lock_held)
    with pytest.raises(run_module.MergeGitError) as caught:
        run_module.invoke_merge("A.1", run_module.RunOptions(config=str(repo / "phasekit.json")), quiet=True)

    # Nothing was begun, so main is as it was: the stop must not send anyone to resolve a merge.
    assert caught.value.main_restored
    assert not (repo / ".git" / "MERGE_HEAD").exists()
    assert _git(repo, "rev-parse", "main").stdout.strip() == main_before


def test_by_hand_a_merge_conflict_is_left_to_resolve(tmp_path: Path) -> None:
    repo = _conflicting_repo(tmp_path)
    code = run_module.invoke_merge("A.1", run_module.RunOptions(config=str(repo / "phasekit.json"), force=True))
    assert code != 0
    assert (repo / ".git" / "MERGE_HEAD").exists()


def test_the_sequence_stops_on_a_git_merge_failure_instead_of_a_fix_round(tmp_path: Path, monkeypatch) -> None:
    repo = _conflicting_repo(tmp_path)
    cfg = config_module.load_config(str(repo / "phasekit.json"))

    def refuse(*_args, **_kwargs):
        raise run_module.MergeGitError("git could not merge phase/A.1 into main (exit 1)",
                                       ["CONFLICT (content): Merge conflict in f.txt"], True)

    monkeypatch.setattr(run_module, "invoke_merge", refuse)
    monkeypatch.setattr(auto_module, "write_auto_progress", lambda *_a, **_k: None)
    stops: list[tuple[str, str, str, list[auto_module.Detail]]] = []
    fake = SimpleNamespace(cfg=cfg, _options=lambda: run_module.RunOptions(),
                           stop=lambda target, why, next_, detail=None: stops.append((target, why, next_, detail)))

    outcome = auto_module._Sequence._merge_rejection(fake, models_module.SequenceEntry(target="A.1"))

    assert outcome == 1
    [(target, why, next_, detail)] = stops
    assert target == "A.1"
    assert "could not merge phase/A.1 into main" in why and "main was put back as it was." in why
    assert "merge --no-ff phase/A.1" in next_
    assert "CONFLICT" in detail[0].tail
