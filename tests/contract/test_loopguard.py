"""
An agent that loops on compaction is noticed and set back to work (PLAN.md 1.15). Mirrors
legacy/pwsh/tests/loopguard.tests.ps1.

The context notice (`phasekit context-notice`, what a run's SessionStart hook prints), the hook
on a run's command line, the watchdog's setting and what `status` shows are in areas Python has,
so `--impl python` holds them now. The guard itself acts inside `phasekit auto`, so those tests
are marked `runs` and `sequence` as well, and wait for PLAN.md 3.13 and 3.14 under Python. They
use the Python fake claude, which runs as a process of its own: an agent that loops hangs there
for 90 s, and only the guard stops it sooner.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from conftest import add_plan, git, write

NOTES = "# notes\nNOTES-MARKER: write limits.py first.\n"


def notes_path(repo: Path) -> Path:
    return repo / ".phasekit" / "notes" / "phase-A.1.md"


def hook_shell() -> list[str]:
    """
    The shell Claude Code hands a hook's command to: sh, and on Windows Git Bash, the one of the
    git on PATH (a plain `bash` there may be WSL's). cmd.exe does not know the command's single
    quotes, which a path with a space needs.
    """
    if os.name != "nt":
        return ["sh", "-c"]
    core = Path(subprocess.run(["git", "--exec-path"], capture_output=True, text=True, check=True).stdout.strip())
    bash = next(p / "bin" / "bash.exe" for p in core.parents if (p / "bin" / "bash.exe").exists())
    return [str(bash), "-c"]


def flags(phasekit) -> list[str]:
    """The fake's flags.txt lines of the calls that write code: '<kind> autocompact=<n> settings=<json>'."""
    return [line for line in phasekit.fake_file("flags.txt").splitlines() if re.match(r"(run|resume) ", line)]


def agent_calls(phasekit) -> list[str]:
    return [line for line in phasekit.fake_file("calls.txt").splitlines() if re.match(r"(run|resume) ", line)]


def merged(repo: Path) -> bool:
    return "Merge branch" in git(repo, "log", "main", "--oneline")


def phase_logs(state) -> str:
    return "\n".join((state.log_dir / name).read_text(encoding="utf-8-sig", errors="replace")
                     for name in state.logs("phase", "A.1"))


def journal(state) -> str:
    return "\n".join(state.journal() or [])


# ---------------------------------------------------------------------------
# The context notice and the hook
# ---------------------------------------------------------------------------

@pytest.mark.area("prompt", "git", "config")
def test_the_context_notice_has_the_rule_the_tree_the_changes_and_the_notes(empty_repo, phasekit):
    add_plan(empty_repo)
    write(notes_path(empty_repo), NOTES)
    write(empty_repo / "piece.txt", "x\n")
    r = phasekit("context-notice", "A.1", "compact")
    assert r.code == 0, r.output
    out = r.stdout
    assert out.startswith("PHASEKIT CONTEXT NOTICE (task A.1, after a compaction).\nRULES FROM NOW ON:\n"
                          "1. Do NOT re-read sources you already studied."), out
    assert "2. Your memory is the notes file .phasekit/notes/phase-A.1.md" in out
    assert "Working tree now (git status --short):\n  ?? piece.txt\n" in out
    assert "Changes on this branch (git diff --stat main):\n" in out
    assert "----- .phasekit/notes/phase-A.1.md -----\n# notes\nNOTES-MARKER: write limits.py first.\n" in out
    assert phasekit("context-notice", "A.1", "resume").stdout.startswith(
        "PHASEKIT CONTEXT NOTICE (task A.1, on a resume).")


@pytest.mark.area("prompt", "git", "config")
def test_the_hooks_notice_stays_under_its_cap_and_a_missing_notes_file_is_asked_for(empty_repo, phasekit):
    add_plan(empty_repo)
    r = phasekit("context-notice", "A.1")
    assert r.code == 0, r.output
    assert r.stdout.rstrip("\n").endswith("(.phasekit/notes/phase-A.1.md does not exist yet: create it now.)"), r.output
    # Claude Code keeps 10,000 characters of a hook's output: the notes give way first.
    write(notes_path(empty_repo), "N" * 40000)
    out = phasekit("context-notice", "A.1", "compact").stdout
    assert len(out.rstrip("\n")) <= 9500, len(out)
    assert re.search(r"\n\[\.\.\. the notes are cut here, at [\d,]+ characters: keep them shorter\]$", out.rstrip("\n")), out[-200:]
    # Not a hook failure, whatever is wrong: exit 0, and a word about it.
    r = phasekit("context-notice")
    assert r.code == 0 and "phasekit context-notice: Which target?" in r.stdout, r.output


@pytest.mark.area("prompt", "git", "config")
def test_a_run_gets_a_hook_that_prints_the_notice_after_a_compaction_and_a_resume(empty_repo, phasekit):
    add_plan(empty_repo)
    write(notes_path(empty_repo), NOTES)
    r = phasekit("run", "A.1", "-DryRun")
    assert r.code == 0, r.output
    command = r.stdout[r.stdout.index("--- command ---\n"):]
    assert " --autocompact 400000 --settings " in command, command
    settings = json.loads(re.search(r" --settings (\{.*\})\s*$", command).group(1))
    hooks = settings["hooks"]["SessionStart"]
    assert [h["matcher"] for h in hooks] == ["compact", "resume"]
    for h, source in zip(hooks, ("compact", "resume"), strict=True):
        cmd = h["hooks"][0]["command"]
        assert re.search(rf" context-notice ['\"]?A\.1['\"]? {source} -Config .*phasekit\.json['\"]?$", cmd), h
        # The command it names runs, from the shell, and prints the notice.
        done = subprocess.run([*hook_shell(), cmd], cwd=empty_repo, capture_output=True, timeout=120,
                              env=phasekit.environment())
        out = done.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n")
        assert done.returncode == 0 and "NOTES-MARKER: write limits.py first." in out, out
        assert out.startswith("PHASEKIT CONTEXT NOTICE (task A.1, " + ("after a compaction" if source == "compact" else "on a resume")), out


@pytest.mark.area("config")
def test_no_progress_minutes_must_be_a_number(empty_repo, phasekit):
    add_plan(empty_repo, {"noProgressMinutes": "soon"})
    r = phasekit("run", "A.1", "-DryRun")
    assert r.code != 0
    assert "phasekit.json: \"noProgressMinutes\" is 'soon'. It must be a number of minutes, 0 to turn the watchdog off." in r.output


@pytest.mark.area("plan", "git", "config")
def test_status_shows_each_targets_compactions_and_looping(empty_repo, phasekit):
    add_plan(empty_repo)
    logs = empty_repo / ".phasekit" / "logs"
    cb = '{"type":"system","subtype":"compact_boundary","compact_metadata":{"trigger":"auto"}}'
    write(logs / "phase-A.1-20261121-100000.log", "\n".join([cb, cb, cb]) + "\n")
    r = phasekit("status")
    assert "              [ ] A.1 the only task  (3 compactions)" in r.lines, r.output
    write(logs / "phase-A.1-20261121-110000.log",
          cb + '\n{"type":"phasekit","subtype":"loop_guard","state":"looping"}\n')
    r = phasekit("status")
    assert "              [ ] A.1 the only task  (4 compactions, looping)" in r.lines, r.output


@pytest.mark.area("streams")
def test_a_compaction_has_a_line_of_its_own_in_the_log(empty_repo, phasekit):
    add_plan(empty_repo)
    write(empty_repo / ".phasekit" / "logs" / "phase-A.1-20261121-100000.log",
          '{"type":"system","subtype":"init","session_id":"s1","cwd":"."}\n'
          '{"type":"system","subtype":"compact_boundary","timestamp":"2026-11-21T10:00:05Z",'
          '"compact_metadata":{"trigger":"auto","pre_tokens":400123,"post_tokens":21000}}\n')
    r = phasekit("logs")
    assert r.code == 0, r.output
    assert any(re.fullmatch(r"\d\d:\d\d:\d\d  context compacted \(400k -> 21k tokens\)", line) for line in r.lines), r.output


# ---------------------------------------------------------------------------
# The guard, end to end
# ---------------------------------------------------------------------------

@pytest.mark.area("streams", "limits", "runs", "sequence")
def test_two_compactions_with_no_change_resume_with_a_nudge_and_a_higher_ceiling(empty_repo, phasekit, state):
    add_plan(empty_repo, good=True)
    r = phasekit("auto", env={"PK_COMPACT": "2"})
    assert r.code == 0, r.output
    # The looping agent hangs for 90 s: the guard stopped it before it ran out.
    assert phasekit.fake_file("outlasted.txt") == "", r.output
    assert merged(empty_repo)
    assert agent_calls(phasekit) == ["run sonnet medium", "resume sonnet medium"]
    ceilings = [re.search(r"autocompact=(\S*)", f).group(1) for f in flags(phasekit)]
    assert ceilings == ["400000", "600000"]
    assert all("context-notice" in f for f in flags(phasekit))
    prompts = phasekit.fake_file("prompts.txt")
    assert re.search(r"=== resume\nPHASEKIT LOOP GUARD: your context was compacted twice in a row with no change to the files\.", prompts)
    assert "The context ceiling of this conversation is now 600000 tokens." in prompts
    assert re.search(r"A\.1 : Loop guard: A\.1 was compacted twice in a row with no change to the files \(pair 1 of 3\)\. "
                     r"Resuming the same conversation with a nudge to write code now, its context ceiling raised to 600000\.",
                     journal(state)), journal(state)
    log = phase_logs(state)
    assert '{"type":"phasekit","subtype":"loop_guard","state":"looping"}' in log
    assert "[phasekit] Loop guard: A.1 was compacted twice" in log


@pytest.mark.area("streams", "limits", "runs", "sequence")
def test_a_third_pair_starts_a_fresh_conversation_handed_the_notes(empty_repo, phasekit, state):
    add_plan(empty_repo, good=True)
    write(notes_path(empty_repo), NOTES)
    r = phasekit("auto", env={"PK_COMPACT": "2,2,2"})
    assert r.code == 0, r.output
    assert merged(empty_repo)
    assert agent_calls(phasekit) == ["run sonnet medium", "resume sonnet medium", "resume sonnet medium", "run sonnet medium"]
    ceilings = [re.search(r"autocompact=(\S*)", f).group(1) for f in flags(phasekit)]
    assert ceilings == ["400000", "600000", "900000", "400000"]
    fresh = phasekit.fake_file("prompts.txt").split("=== ")[-1]
    assert fresh.startswith("run\n"), fresh[:200]
    assert "PHASEKIT LOOP GUARD: the conversation before this one was compacted twice in a row" in fresh
    assert "NOTES-MARKER: write limits.py first." in fresh
    assert "Picking it up in a fresh conversation (restart 1 of 2), handed its notes file." in journal(state), journal(state)


@pytest.mark.area("streams", "limits", "runs", "sequence")
# A new file each time, and the three kinds of work the porcelain status does not show after
# the first write: one untracked file growing, new files in one untracked directory, one dirty
# tracked file growing (tests/README.md, PK_COMPACT_WRITE).
@pytest.mark.parametrize("mode", ["1", "same", "dir", "tracked"])
def test_compactions_with_work_between_them_change_nothing(empty_repo, phasekit, state, mode):
    add_plan(empty_repo, good=True)
    r = phasekit("auto", env={"PK_COMPACT": "3", "PK_COMPACT_WRITE": mode})
    assert r.code == 0, r.output
    assert agent_calls(phasekit) == ["run sonnet medium"]
    assert "Loop guard" not in phase_logs(state)


@pytest.mark.area("streams", "limits", "runs", "sequence")
def test_the_progress_watchdog_nudges_once_then_starts_a_fresh_conversation(empty_repo, phasekit, state):
    # 12 s: the fresh conversation's real work must fit in it even on a loaded machine (3 s did
    # not, under the full parallel suite), and both busy stretches of 90 s must not.
    add_plan(empty_repo, {"noProgressMinutes": 0.2}, good=True)
    r = phasekit("auto", env={"PK_BUSY": "90,90"})
    assert r.code == 0, r.output
    assert phasekit.fake_file("outlasted.txt") == "", r.output
    assert agent_calls(phasekit) == ["run sonnet medium", "resume sonnet medium", "run sonnet medium"]
    assert "PHASEKIT LOOP GUARD: you worked 0.2 min with no change to the files and no new commit." in phasekit.fake_file("prompts.txt")
    j = journal(state)
    assert "worked 0.2 min with no change to the files and no new commit (first stretch of 2)" in j, j
    assert "fresh conversation (restart 1 of 2)" in j, j


@pytest.mark.area("streams", "limits", "runs", "sequence")
def test_an_agent_that_keeps_editing_one_file_is_not_stopped_by_the_watchdog(empty_repo, phasekit, state):
    # 20 s of adding to draft.txt, its status `?? draft.txt` all the while, against a 12 s watchdog.
    add_plan(empty_repo, {"noProgressMinutes": 0.2}, good=True)
    r = phasekit("auto", env={"PK_BUSY": "20", "PK_BUSY_WRITE": "1"})
    assert r.code == 0, r.output
    assert merged(empty_repo)
    assert agent_calls(phasekit) == ["run sonnet medium"]
    assert "Loop guard" not in phase_logs(state)
