"""
The single runs (PLAN.md 3.13): `run`, `reply`, `continue`, `finish` and `merge`, and the guard
that keeps the commands that write off the phasekit installation itself (PLAN.md 0.3).

The Python counterpart of `Initialize-Run`, `Get-GitTopLevel`, `Assert-NotInstallation`,
`Invoke-Run`, `Show-RunResult` and `Invoke-Merge` of legacy/pwsh/bin/phasekit.ps1. `Get-CommonArgs` was
ported with the prompt (`prompt.common_args`, PLAN.md 3.7), `Assert-CleanTreeAndBranch` and
`Restore-PhaseBranch` with git (`git.assert_clean_tree_and_branch`,
`git.restore_phase_branch`, PLAN.md 3.4), `New-LogPath` with the streams (PLAN.md 3.9).

`$script:SessionId`, the conversation a run resumes and the one its stream reports, is
`streams.STATE.session_id`, as the agent and the retry loop already read it.
"""

from __future__ import annotations

import contextlib
import os
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from phasekit import config as config_module
from phasekit import gates as gates_module
from phasekit import git as git_module
from phasekit import lessons as lessons_module
from phasekit import limits as limits_module
from phasekit import models as models_module
from phasekit import prompt as prompt_module
from phasekit import streams as streams_module
from phasekit.config import Config, ps_str
from phasekit.gates import write_host

# The phasekit checkout this package was loaded from (`$root` of legacy/pwsh/bin/phasekit.ps1): the folder
# that holds src/phasekit. Installed elsewhere (a wheel in site-packages), it is never the
# top-level of a repository, so the guard never refuses there (see Assert-NotInstallation).
ROOT = str(Path(__file__).resolve().parents[2])

MODES = ("run", "reply", "continue", "finish")


class RunError(Exception):
    """A pwsh `throw` of the run paths nobody catches: the command stops with the message."""


class MergeGitError(RunError):
    """
    `merge -Quiet` (the sequence's): every check passed, but git could not check out the main
    branch or merge into it. Not the gates' rejection, which no fix round on the branch mends.
    `output` is what git said; `main_restored` whether a failed merge was aborted.
    """

    def __init__(self, message: str, output: list[str], main_restored: bool) -> None:
        super().__init__(message)
        self.output = output
        self.main_restored = main_restored


@dataclass
class RunOptions:
    """The parameters of legacy/pwsh/bin/phasekit.ps1 the run paths read."""

    config: str | None = None
    model: str | None = None
    effort: str | None = None
    max_retries: int | None = None
    wait_minutes: int | None = None
    text: str | None = None
    file: str | None = None
    no_branch: bool = False
    dry_run: bool = False
    force: bool = False


# ---------------------------------------------------------------------------
# Initialize-Run
# ---------------------------------------------------------------------------

def initialize_run(opts: RunOptions) -> Config:
    """
    Initialize-Run: the config with this run's overrides, the log folder made, and the working
    folder entered (a relative -File or path resolves against it, as after pwsh's Set-Location).
    """
    try:
        cfg = config_module.load_config(opts.config)
    except config_module.ConfigError as exc:
        raise RunError(str(exc)) from exc
    if opts.model:
        cfg.model = opts.model
    if opts.effort:
        cfg.effort = opts.effort
    if opts.max_retries:
        cfg.max_retries = opts.max_retries
    if opts.wait_minutes:
        cfg.wait_minutes = opts.wait_minutes
    if not opts.dry_run:
        os.makedirs(cfg.log_dir, exist_ok=True)
    if not os.path.isdir(cfg.working_dir):
        raise RunError(f"Cannot find path '{cfg.working_dir}' because it does not exist.")
    os.chdir(cfg.working_dir)
    return cfg


# ---------------------------------------------------------------------------
# The guard of PLAN.md 0.3 (invariant 1)
# ---------------------------------------------------------------------------

def git_top_level(directory: str | None) -> str | None:
    """Get-GitTopLevel: the repository's top-level as git spells it, or None outside one."""
    if not directory or not os.path.exists(directory):
        return None
    r = git_module.git(directory, "rev-parse", "--show-toplevel", quiet=True)
    top = r.text.strip()
    if r.code != 0 or not top:
        return None
    return top


def guarded(command: str, dry_run: bool) -> bool:
    """The commands the dispatch of legacy/pwsh/bin/phasekit.ps1 checks: merge always, the runs unless -DryRun."""
    return command == "merge" or (command in (*MODES, "auto") and not dry_run)


def refuse_installation(command: str, config_path: str | None, root: str = ROOT) -> bool:
    """
    Assert-NotInstallation: True, once said, when the project is the phasekit checkout this
    package was loaded from. Every other project's runner loads that checkout on every call,
    and would pick up whatever half-written branch a sequence had left checked out there.

    Both sides are git top-levels, which git spells the same way where two hand-built paths
    need not agree. A checkout that is not a repository top-level of its own is never refused.
    A missing or broken phasekit.json is left to the command itself to report. The caller exits 1.
    """
    install = git_top_level(root)
    if not install:
        return False
    prefix = git_module.git(root, "rev-parse", "--show-prefix", quiet=True)
    if prefix.code != 0 or prefix.text.strip():
        return False
    try:
        cfg = config_module.load_config(config_path)
    except Exception:  # pwsh's bare catch: the command reports it
        return False
    windows = sys.platform == "win32"
    for directory in (cfg.code_dir, cfg.working_dir):
        top = git_top_level(directory)
        if not top or (top.lower() != install.lower() if windows else top != install):
            continue
        for line in (
            "",
            f"  phasekit {command} refused: {top} is the phasekit installation this command was loaded from.",
            "  Other projects load this checkout on every call, and a sequence here would leave them",
            "  running whatever branch it had checked out.",
            "",
            "  Work in a separate clone instead, and drive it from this installation:",
            f'    git clone "{top}" ../phasekit-dev',
            "    cd ../phasekit-dev",
            f"    phasekit {command}",
            "",
            "  -DryRun and the read-only commands (status, check, dashboard, lint, steps, models,",
            "  forecast, spend, logs, version) still work here.",
            "",
        ):
            write_host(line)
        return True
    return False


# ---------------------------------------------------------------------------
# run / reply / continue / finish
# ---------------------------------------------------------------------------

def _out_host(lines: Iterable[str]) -> None:
    """`... | Out-Host`: a native command's lines on the console."""
    for line in lines:
        write_host(line)


def _host_join(lines: list[str]) -> str:
    """`Write-Host $array`: the items on one line, joined by spaces."""
    return " ".join(lines)


def show_run_result(cfg: Config, phase: str, branch: git_module.PhaseBranch | None, exit_code: int,
                    log_path: str) -> None:
    """Show-RunResult: how the run ended, what it left on its branch, and where its log is."""
    write_host("")
    if exit_code == 0:
        write_host(f"Phase {phase} finished.")
    else:
        write_host(f"Phase {phase} stopped (exit {exit_code}).")

    if branch:
        repo = cfg.code_dir
        write_host("")
        write_host(f"What this run produced on {branch.name}:")
        _out_host(git_module.git(repo, "--no-pager", "log", "--oneline", f"{branch.base}..HEAD").lines)
        _out_host(git_module.git(repo, "--no-pager", "diff", "--stat", f"{branch.base}..HEAD").lines)

        leftovers = git_module.git(repo, "status", "--porcelain").lines
        if leftovers:
            write_host("")
            write_host("Uncommitted leftovers — a task ended without committing:")
            write_host(_host_join(leftovers))

        write_host("")
        main = git_module.main_branch(cfg)
        write_host(f'Review, then merge:  git -C "{repo}" checkout {main}; git -C "{repo}" merge --no-ff {branch.name}')
        write_host(f'Or throw it away:    git -C "{repo}" checkout {main}; git -C "{repo}" branch -D {branch.name}')

    write_host("")
    write_host(f"Log: {log_path}")


def _last_words(log_tail: str) -> str:
    """Get-AgentLastWords -MaxChars 20000 -KeepLessons, as Update-LessonsFromLog reads it."""
    return prompt_module.agent_last_words(log_tail, max_chars=20000, keep_lessons=True)


def invoke_run(mode: str, phase: str | None, opts: RunOptions, extra_prompt: str = "") -> int:
    """
    Invoke-Run: one agent run on a target. `run` starts it fresh on its own branch and a clean
    tree; `reply` and `continue` resume its conversation, `finish` starts a fresh one over the
    work already on the branch, each back on the branch first. Returns the agent's exit code.

    `extra_prompt` is `$script:ExtraPrompt`: why a `finish` is taking over, from the sequence.
    """
    if not phase:
        raise RunError(f"Which phase? e.g.  phasekit {mode} 0")

    cfg = initialize_run(opts)
    session_file = prompt_module.session_file(cfg, phase)
    common = prompt_module.common_args(cfg, phase)
    state = streams_module.STATE

    if mode == "run":
        prompt = prompt_module.build_phase_prompt(cfg, phase)
        first = ["-p", prompt, *common]
    elif mode == "reply":
        text = opts.text
        if opts.file:
            if not os.path.exists(opts.file):
                raise RunError(f"Answer file not found: {opts.file}. Write the answer into that file first, "
                               'or pass the answer inline with -Text "...".')
            text = lessons_module._read_text(Path(opts.file))
        if not text:
            raise RunError('Nothing to say. Pass -Text "..." or -File path.')
        if not state.session_id:
            state.session_id = prompt_module.pinned_session(cfg, phase)
        prompt = text
        first = prompt_module.resumed_command(prompt_module.resume_args(state.session_id), prompt, common)
    elif mode == "continue":
        if not state.session_id:
            state.session_id = prompt_module.pinned_session(cfg, phase)
        prompt = prompt_module.CONTINUE_PROMPT
        first = prompt_module.resumed_command(prompt_module.resume_args(state.session_id), prompt, common)
    else:
        # A fresh conversation over work already on the branch. No --resume: the point of this
        # mode is that there is nothing left to resume.
        prompt = prompt_module.orphaned_work_prompt(cfg, phase, extra_prompt)
        first = ["-p", prompt, *common]

    if opts.dry_run:
        write_host(prompt_module.clean(f"\n--- prompt ---\n{prompt}\n--- command ---\nclaude {' '.join(first)}"))
        return 0

    # A fresh run demands a clean tree and creates the branch. Reply, continue and finish join
    # work already in flight, where a dirty tree is the work, but they still have to be on the
    # right branch, which after a reboot they are not.
    if mode == "run":
        branch = git_module.assert_clean_tree_and_branch(cfg, phase, opts.no_branch)
    else:
        branch = git_module.restore_phase_branch(cfg, phase, opts.no_branch)

    log = streams_module.new_log_path(cfg, phase)

    write_host("")
    write_host(f"  {os.path.basename(ps_str(cfg.plan))} — phase {phase}  ({mode})")
    write_host(f"  Working dir : {cfg.working_dir}")
    write_host(f"  Code repo   : {cfg.code_dir}")
    if branch:
        write_host(f"  Branch      : {branch.name}")
    if state.session_id:
        write_host(f"  Session     : {state.session_id}")
    write_host(f"  Model       : {models_module.format_model_label(cfg.model, cfg.effort, ' / effort ')}")
    write_host(f"  Context     : compacts at {ps_str(cfg.auto_compact)}")
    write_host(f"  Log         : {log}")
    write_host(f"  Usage limit : wait {cfg.wait_minutes} min, resume, up to {cfg.max_retries} times.")
    write_host("")

    code = limits_module.invoke_agent_with_limit_retry(cfg, phase, first, log, session_file, common)

    # Whatever the outcome: a run that failed or stopped is the one most likely to have learned
    # something the next agent should not pay for again.
    lessons_module.update_lessons_from_log(cfg, phase, log, _last_words)

    show_run_result(cfg, phase, branch, code, log)
    return code


# ---------------------------------------------------------------------------
# merge
# ---------------------------------------------------------------------------

def _console_input() -> bool:
    """
    Whether stdin is a person at a console. Not isatty() on Windows: NUL, a test's stdin, is a
    character device too, and isatty() says yes to it; only a console has a console mode.
    """
    try:
        if not sys.stdin:
            return False
        fd = sys.stdin.fileno()
        if sys.platform != "win32":
            return os.isatty(fd)
        import ctypes
        import msvcrt

        mode = ctypes.c_ulong()
        handle = msvcrt.get_osfhandle(fd)
        return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)))
    except (OSError, ValueError, AttributeError):
        return False


def _read_host(prompt: str) -> str | None:
    """
    Read-Host: the line typed, or None on a closed stdin, where Read-Host returns nothing. pwsh
    shows the prompt only to a person: from a redirected stdin it reads the line and echoes it.
    """
    interactive = _console_input()
    if interactive:
        sys.stdout.flush()
        sys.stdout.buffer.write(f"{prompt}: ".encode())
        sys.stdout.buffer.flush()
    try:
        line = sys.stdin.readline() if sys.stdin else ""
    except (OSError, ValueError):
        line = ""
    if not line:
        if interactive:
            write_host("")
        return None
    answer = line.rstrip("\r\n")
    if not interactive:
        write_host(answer)  # pwsh echoes a line it read from a redirected stdin
    return answer


def invoke_merge(phase: str | None, opts: RunOptions, quiet: bool = False, allow_no_commits: bool = False) -> int:
    """
    Invoke-Merge: merges a finished phase into the main branch, but only once everything a
    careful human would check is true, the gates run on the branch as it stands among them.
    """
    if not phase:
        raise RunError("Which phase? e.g.  phasekit merge 0")

    try:
        cfg = config_module.load_config(opts.config)
    except config_module.ConfigError as exc:
        raise RunError(str(exc)) from exc
    main = git_module.main_branch(cfg)
    report = git_module.phase_ready(cfg, phase, allow_no_commits=allow_no_commits)

    write_host("")
    write_host(f"  Merging {report.branch} into {main}")
    write_host("")

    for p in report.problems:
        write_host(f"  BLOCKED  {p}")

    if report.commits:
        write_host(f"  {len(report.commits)} commit(s) on the branch:")
        for c in report.commits:
            write_host(f"    {c}")
        write_host("")
    elif report.notes_commits:
        # Say where the work went, so an empty branch reads as the answer it is.
        write_host("  Nothing in the code repository — this phase landed in the notes repository:")
        for c in report.notes_commits:
            write_host(f"    {c}")
        write_host("")

    # Gates run on the branch as it stands, not on whatever the agent last reported. In fast
    # verify mode, away from a checkpoint, the slow gates wait for the milestone's last target.
    plan = gates_module.gate_plan(cfg, phase)
    write_host("  Gates:")
    if plan.deferred:
        deferred = ", ".join(ps_str(gates_module._field(g, "name")) for g in plan.deferred)
        write_host(f"  DEFER  {deferred}  (fast verify mode: they run at {plan.next})")
        gates_module.write_auto_progress(f"  DEFER {deferred} to {plan.next} (fast verify mode)")
    # A gate with "paths" is skipped when the branch changed nothing under them, except at a
    # checkpoint of fast verify mode: there the gates catch up on every target since the last one.
    by_path = not (cfg.verify == "fast" and plan.checkpoint)
    failed = gates_module.run_gates(cfg, list(plan.run), by_path=by_path)
    write_host("")

    # Green on this exact tree: the next target starts from it, and its agent is told so.
    if report.ok and failed == 0:
        with contextlib.suppress(Exception):  # pwsh's bare catch
            gates_module.save_green_gates(cfg, list(plan.run))

    if not report.ok or failed > 0:
        write_host("Not merging.")
        if failed > 0:
            write_host(f"  {failed} gate(s) failing on this branch.")
        write_host("")
        write_host(f"Finish the phase first:  phasekit continue {phase}")
        return 1

    repo = cfg.code_dir
    if not opts.force and not quiet:
        write_host("Everything checks out. Review the diff before you say yes:")
        write_host(f'  git -C "{repo}" diff {report.base}..{report.branch}')
        write_host("")
        answer = _read_host(f"Merge {report.branch} into {main}? [y/N]")
        if answer is None or not re.match(r"^(y|yes)$", answer, re.IGNORECASE):
            write_host("Left alone.")
            return 1

    # Unattended, what git said goes into the stop note too, so its errors are kept with it.
    checkout = git_module.git(repo, "checkout", main, merge_stderr=quiet)
    _out_host(checkout.lines)
    if checkout.code != 0:
        write_host("")
        write_host(f"Failed to check out {main} (exit {checkout.code}) — resolve it by hand. Not merging.")
        if quiet:
            raise MergeGitError(f"git could not check out {main} (exit {checkout.code})", checkout.lines, True)
        return checkout.code

    merge = git_module.git(repo, "merge", "--no-ff", "--no-edit", report.branch, merge_stderr=quiet)
    _out_host(merge.lines)
    if merge.code != 0:
        write_host("")
        if quiet:
            # Unattended, nobody is there to resolve it: main goes back to how it was, rather than
            # being left half-merged under the next command that runs. A merge git refused before
            # it began (untracked files in the way) left main untouched: nothing to abort.
            in_progress = git_module.git(repo, "rev-parse", "-q", "--verify", "MERGE_HEAD", quiet=True).code == 0
            restored = not in_progress or git_module.git(repo, "merge", "--abort", quiet=True).code == 0
            write_host(f"Merge failed — {main} was put back as it was." if restored
                       else f"Merge failed, and {main} could not be put back — resolve it by hand.")
            raise MergeGitError(f"git could not merge {report.branch} into {main} (exit {merge.code})",
                                merge.lines, restored)
        write_host("Merge failed — resolve it by hand. Nothing else here will help.")
        return merge.code

    write_host("")
    write_host(f"Merged into {main}.")
    write_host(f'  Push when ready:   git -C "{repo}" push')
    write_host(f'  Tidy the branch:   git -C "{repo}" branch -d {report.branch}')
    return 0
