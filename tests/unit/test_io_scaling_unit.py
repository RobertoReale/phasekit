"""Unit tests for Task 4.4 O(1) directory scans, PROMPTS.md reads, and rev-list calls."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from phasekit import config as config_module, dashboard, forecast, git as git_module, plan, usage


def _init_git_repo(repo: Path) -> None:
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True, capture_output=True)
    for k, v in (("user.email", "test@example.invalid"), ("user.name", "test")):
        subprocess.run(["git", "-C", str(repo), "config", k, v], check=True, capture_output=True)


def test_sequence_spend_and_show_spend_scan_log_dir_in_constant_calls(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(usage, "_LOG_SPEND_CACHE", {})
    log_dir = tmp_path / "logs"
    log_dir.mkdir()
    (tmp_path / "PLAN.md").write_text("# Plan\n", encoding="utf-8")
    (tmp_path / "PROMPTS.md").write_text("# Prompts\n", encoding="utf-8")

    targets = [f"A.{i}" for i in range(1, 21)]
    rows = []
    for i, t in enumerate(targets):
        phase_log = log_dir / f"phase-{t}-20260610-1200{i:02d}.log"
        review_log = log_dir / f"review-{t}-20260610-1210{i:02d}.log"
        req = json.dumps(
            {
                "type": "assistant",
                "request_id": f"r-{t}",
                "message": {"usage": {"input_tokens": 100, "output_tokens": 10}},
            },
            separators=(",", ":"),
        )
        res = json.dumps({"type": "result", "total_cost_usd": 0.05}, separators=(",", ":"))
        rev = json.dumps({"type": "result", "total_cost_usd": 0.01}, separators=(",", ":"))
        phase_log.write_text(f"{req}\n{res}\n", encoding="utf-8")
        review_log.write_text(f"{rev}\n", encoding="utf-8")
        rows.append(
            forecast.Row(
                target=t,
                label=t,
                about="",
                model="opus",
                effort="medium",
                context=100,
                custom=False,
                note=None,
                state="done",
                commits=1,
                attempts=1,
                minutes=1.0,
                latest=None,
                first=None,
                last=None,
                reviews=1,
                asked=0,
            )
        )

    cfg_path = tmp_path / "phasekit.json"
    cfg_path.write_text(
        json.dumps({"plan": "PLAN.md", "prompts": "PROMPTS.md", "logDir": "logs", "autoSequence": targets}),
        encoding="utf-8",
    )
    cfg = config_module.load_config(str(cfg_path))

    real_scandir = os.scandir
    calls = 0

    def spy_scandir(path="."):
        nonlocal calls
        calls += 1
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", spy_scandir)

    calls = 0
    seq_two = forecast._sequence_spend(cfg, rows[:2])
    calls_two = calls
    calls = 0
    seq_all = forecast._sequence_spend(cfg, rows)
    calls_all = calls
    assert calls_two == 1
    assert calls_all == 1
    assert seq_all.requests == 20
    assert abs(seq_all.usd - 1.20) < 1e-6
    assert abs(seq_all.review_usd - 0.20) < 1e-6
    assert abs(seq_two.usd - 0.12) < 1e-6

    calls = 0
    out_two = dashboard.show_spend(cfg, "A.1,A.2")
    show_calls_two = calls
    calls = 0
    out_all = dashboard.show_spend(cfg, None)
    show_calls_all = calls
    assert show_calls_two == show_calls_all
    assert show_calls_all <= 2
    assert any("20 targets measured" in line for line in out_all)
    assert any("2 targets measured" in line for line in out_two)


def test_sequence_findings_reads_prompts_md_once(tmp_path: Path, monkeypatch) -> None:
    targets = [f"A.{i}" for i in range(1, 21)]
    plan_sections = ["# Plan", "", "## 1. Phase A", ""]
    ledger = ["## 2. Ledger", ""]
    for t in targets:
        plan_sections += [f"### {t} - Task {t}", "", "**Done when.** ok", ""]
        ledger.append(f"- [ ] {t} Task {t}")
    (tmp_path / "PLAN.md").write_text("\n".join(plan_sections + ledger) + "\n", encoding="utf-8")
    prompts_path = tmp_path / "PROMPTS.md"
    prompts_path.write_text("# Prompts\n\n## task\n\n```text\nDo {{TASK}}.\n```\n", encoding="utf-8")
    cfg_path = tmp_path / "phasekit.json"
    cfg_path.write_text(
        json.dumps({"plan": "PLAN.md", "prompts": "PROMPTS.md", "autoSequence": targets, "gates": []}),
        encoding="utf-8",
    )
    cfg = config_module.load_config(str(cfg_path))

    real_read_lines = plan.read_lines
    prompt_reads = 0

    def spy_read_lines(path):
        nonlocal prompt_reads
        if os.path.normcase(os.path.abspath(str(path))) == os.path.normcase(os.path.abspath(str(prompts_path))):
            prompt_reads += 1
        return real_read_lines(path)

    monkeypatch.setattr(plan, "read_lines", spy_read_lines)
    findings = plan.lint_plan(cfg)
    assert prompt_reads == 1
    assert not [f for f in findings if f.level == "error"]


def test_repo_snapshot_skips_rev_list_when_no_phase_branch_merged_and_uses_lowercase_set(
    tmp_path: Path, monkeypatch
) -> None:
    _init_git_repo(tmp_path)
    (tmp_path / "PLAN.md").write_text("# Plan\n\n- [x] A.1 First\n- [x] A.2 Second\n", encoding="utf-8")
    (tmp_path / "PROMPTS.md").write_text("# Prompts\n", encoding="utf-8")
    cfg_path = tmp_path / "phasekit.json"
    cfg_path.write_text(json.dumps({"plan": "PLAN.md", "prompts": "PROMPTS.md"}), encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", "c1"], check=True, capture_output=True)
    c1 = subprocess.run(
        ["git", "-C", str(tmp_path), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    (tmp_path / "extra.txt").write_text("x\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", "c2"], check=True, capture_output=True)

    cfg = config_module.load_config(str(cfg_path))
    real_git = git_module.git
    rev_list_first_parent: list[tuple[str, ...]] = []

    def spy_git(repo: str, *args: str, **kwargs):
        if "rev-list" in args and "--first-parent" in args:
            rev_list_first_parent.append(args)
        return real_git(repo, *args, **kwargs)

    monkeypatch.setattr(git_module, "git", spy_git)

    # 1. No phase branches at all -> rev-list --first-parent must not run.
    snap_empty = git_module.repo_snapshot(cfg)
    assert rev_list_first_parent == []
    assert snap_empty.main_line == set()

    # 2. Unmerged branch ahead of main -> rev-list --first-parent must still NOT run.
    subprocess.run(
        ["git", "-C", str(tmp_path), "checkout", "-q", "-b", "plan/phase-A.1"],
        check=True,
        capture_output=True,
    )
    (tmp_path / "branch.txt").write_text("b\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-q", "-m", "b1"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(tmp_path), "checkout", "-q", "main"], check=True, capture_output=True)

    snap_unmerged = git_module.repo_snapshot(cfg)
    assert rev_list_first_parent == []
    assert isinstance(snap_unmerged.main_line, set)
    assert snap_unmerged.main_line == set()
    assert git_module.target_done(cfg, "A.1", snap_unmerged) is False

    # 3. Merged phase branch pointing to an ancestor commit on main -> computes lowercase set.
    subprocess.run(["git", "-C", str(tmp_path), "branch", "plan/phase-A.2", c1], check=True, capture_output=True)
    snap_merged = git_module.repo_snapshot(cfg)
    assert len(rev_list_first_parent) == 1
    assert isinstance(snap_merged.main_line, set)
    assert c1.lower() in snap_merged.main_line
    assert git_module.target_done(cfg, "A.2", snap_merged) is False
    assert git_module.target_done(cfg, "A.2", snap_merged, allow_no_commits=True) is True
