"""
The git layer: the Python counterpart of the git functions of legacy/pwsh/lib/PhaseKit.ps1 (PLAN.md 3.4).

Every question goes to `git -C <dir>` in a child process, as pwsh asks it. Where pwsh compares
two names with `-eq`/`-ne` or keeps them in a hashtable, the comparison is case-insensitive
here too: a branch `Plan/Phase-A` is the same key as `plan/phase-A` to both implementations.
Nothing here merges; the functions that write (`assert_clean_tree_and_branch`,
`restore_phase_branch`, `push_with_retry`, `remove_stale_git_lock`) are called only by the
commands that write in pwsh too.
"""

from __future__ import annotations

import contextlib
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from phasekit import clock
from phasekit.config import Config, ps_str, ps_truthy
from phasekit.plan import CaseInsensitiveDict, read_lines

_I = re.IGNORECASE


class GitError(Exception):
    """A pwsh `throw` of the git layer: the command that meets it stops with the message."""


@dataclass
class GitResult:
    code: int
    lines: list[str]

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


def git(repo: str, *args: str, quiet: bool = False, merge_stderr: bool = False) -> GitResult:
    """
    `git -C <repo> <args>`: the exit code and the lines of stdout, as `@(git ...)` reads them.
    `quiet` is pwsh's `2>$null`; `merge_stderr` its `2>&1`; otherwise stderr passes through to
    ours, as a native command's stderr does in pwsh.
    """
    stderr: int | None = subprocess.DEVNULL if quiet else (subprocess.STDOUT if merge_stderr else None)
    if stderr is None:
        sys.stdout.flush()
    try:
        done = subprocess.run(["git", "-C", repo, *args], stdout=subprocess.PIPE, stderr=stderr,
                              stdin=subprocess.DEVNULL, check=False)
    except OSError as exc:
        return GitResult(1, [] if quiet else [str(exc)])
    return GitResult(done.returncode, done.stdout.decode("utf-8", errors="replace").splitlines())


def first_line(path: str) -> str | None:
    """`(Get-Content -TotalCount 1).Trim()` of a file that exists; None when it does not."""
    if not os.path.exists(path):
        return None
    lines = read_lines(path)
    return lines[0].strip() if lines else ""


def safe_name(phase: str) -> str:
    """`$Phase -replace '[^\\w.-]', '_'`: the phase as it appears in a file name."""
    return re.sub(r"[^\w.-]", "_", phase)


def base_file(config: Config, phase: str) -> str:
    """The `phase-<safe>.base` file: the code HEAD when the phase started, then the notes HEAD."""
    return os.path.join(config.log_dir, f"phase-{safe_name(phase)}.base")


def same(a: str, b: str) -> bool:
    """PowerShell's `-eq` on two strings: case-insensitive."""
    return a.casefold() == b.casefold()


# ---------------------------------------------------------------------------
# The main branch and the notes repository
# ---------------------------------------------------------------------------

def main_branch(config: Config) -> str:
    """Get-MainBranch: mainBranch, else origin's HEAD, else main or master."""
    if ps_truthy(config.main_branch):
        return ps_str(config.main_branch)
    head = git(config.code_dir, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD", quiet=True)
    if head.lines:
        return re.sub(r"^origin/", "", head.lines[0], flags=_I)
    for candidate in ("main", "master"):
        if git(config.code_dir, "rev-parse", "--verify", "--quiet", candidate).lines:
            return candidate
    raise GitError('Cannot work out the main branch. Set "mainBranch" in phasekit.json.')


def _repo_root(path: str) -> str | None:
    if not path or not os.path.exists(path):
        return None
    r = git(path, "rev-parse", "--show-toplevel", quiet=True)
    if r.code != 0 or not r.lines or not r.lines[0].strip():
        return None
    return os.path.normpath(os.path.abspath(r.lines[0].strip()))


def notes_repo(config: Config) -> str | None:
    """Get-NotesRepo: the plan's repository when it is not the code repository, else None."""
    notes = _repo_root(os.path.dirname(config.plan))
    code = _repo_root(config.code_dir)
    if not notes or (code is not None and same(notes, code)):
        return None
    return notes


def current_branch(config: Config) -> str:
    """`(git branch --show-current).Trim()`."""
    r = git(config.code_dir, "branch", "--show-current")
    return r.lines[0].strip() if r.lines else ""


def dirty_lines(config: Config, quiet: bool = False) -> GitResult:
    """`git status --porcelain`: the exit code and the non-empty lines."""
    r = git(config.code_dir, "status", "--porcelain", quiet=quiet)
    return GitResult(r.code, [line for line in r.lines if line])


def _verify(config: Config, ref: str) -> bool:
    return bool(git(config.code_dir, "rev-parse", "--verify", "--quiet", ref).lines)


def _phase_base(config: Config, phase: str, branch: str) -> str:
    """The base a phase is measured from: the `.base` file, or the fork point from main."""
    recorded = first_line(base_file(config, phase))
    if recorded is not None:
        return recorded
    r = git(config.code_dir, "merge-base", main_branch(config), branch)
    return r.lines[0].strip() if r.lines else ""


# ---------------------------------------------------------------------------
# Merge readiness
# ---------------------------------------------------------------------------

@dataclass
class PhaseReport:
    """What Test-PhaseReady returns."""

    ok: bool
    branch: str
    base: str = ""
    commits: list[str] = field(default_factory=list)
    notes_commits: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def phase_ready(config: Config, phase: str, allow_no_commits: bool = False) -> PhaseReport:
    """Test-PhaseReady: every merge precondition of a phase branch, checked. Changes nothing."""
    branch = f"{ps_str(config.branch_prefix)}{phase}"
    problems: list[str] = []
    if not _verify(config, branch):
        return PhaseReport(ok=False, branch=branch, problems=[f"branch {branch} does not exist"])

    current = current_branch(config)
    if not same(current, branch):
        problems.append(f"not on {branch} (currently on {current})")

    dirty = git(config.code_dir, "status", "--porcelain").lines
    if dirty:
        problems.append(f"{len(dirty)} uncommitted change(s) — a task ended without committing")

    base = _phase_base(config, phase, branch)
    commits = git(config.code_dir, "log", "--oneline", f"{base}..{branch}").lines

    notes_commits: list[str] = []
    if not commits:
        notes = notes_repo(config)
        notes_base = None
        path = base_file(config, phase)
        if os.path.exists(path):
            lines = read_lines(path)
            notes_base = lines[1] if len(lines) > 1 else None
        if notes and notes_base:
            notes_commits = git(notes, "log", "--oneline", f"{notes_base.strip()}..HEAD", quiet=True).lines
        if not notes_commits and not allow_no_commits:
            problems.append("the branch has no commits on it")

    unticked: list[str] = []
    if os.path.exists(config.plan):
        row = re.compile(rf"^\s*- \[( |x)\]\s+{re.escape(phase)}(?:\.|\s|$)", _I)
        for line in read_lines(config.plan):
            m = row.search(line)
            if m and m.group(1).lower() != "x":
                unticked.append(re.sub(r"^\s*- \[ \]\s*", "", line, flags=_I))
    if unticked:
        problems.append(f"{len(unticked)} task(s) in this phase not ticked: " + "; ".join(unticked))

    return PhaseReport(ok=not problems, branch=branch, base=base, commits=commits,
                       notes_commits=notes_commits, problems=problems)


# ---------------------------------------------------------------------------
# The snapshot, and whether a target has landed
# ---------------------------------------------------------------------------

@dataclass
class RepoSnapshot:
    """What New-RepoSnapshot returns. The tables are case-insensitive, as pwsh hashtables are."""

    main: str
    main_tip: str
    main_line: set[str]
    branches: CaseInsensitiveDict[bool]
    tips: CaseInsensitiveDict[str]
    merged: CaseInsensitiveDict[bool]
    ahead: CaseInsensitiveDict[int]
    has_plan: bool
    plan_lines: list[str]


def _count(text: str) -> int:
    """`[int] (git rev-list --count ...)`: 0 when git printed nothing."""
    try:
        return int(text.strip()) if text.strip() else 0
    except ValueError:
        return 0


def repo_snapshot(config: Config) -> RepoSnapshot:
    """New-RepoSnapshot: the ledger and the phase branches, read once."""
    main = main_branch(config)
    repo = config.code_dir

    branches: CaseInsensitiveDict[bool] = CaseInsensitiveDict()
    tips: CaseInsensitiveDict[str] = CaseInsensitiveDict()
    refs = git(repo, "for-each-ref", "--format=%(refname:short) %(objectname)",
               f"refs/heads/{ps_str(config.branch_prefix)}*")
    for b in refs.lines:
        if not b:
            continue
        parts = re.split(r"\s+", b.strip(), maxsplit=1)
        name = parts[0]
        if name:
            branches[name] = True
            if len(parts) > 1 and parts[1]:
                tips[name] = parts[1].strip()
    main_tip = git(repo, "rev-parse", "--verify", "--quiet", main).text.strip()

    merged: CaseInsensitiveDict[bool] = CaseInsensitiveDict()
    for b in git(repo, "branch", "--merged", main, "--format=%(refname:short)").lines:
        if b:
            merged[b.strip()] = True

    ahead: CaseInsensitiveDict[int] = CaseInsensitiveDict()
    for b in list(branches):
        if b in merged:
            continue
        ahead[b] = _count(git(repo, "rev-list", "--count", f"{main}..{b}", quiet=True).text)

    has_plan = os.path.exists(config.plan)
    plan_lines = read_lines(config.plan) if has_plan else []

    main_line: set[str] = set()
    if main_tip and any(b in merged for b in branches):
        for c in git(repo, "rev-list", "--first-parent", main, quiet=True).lines:
            sha = c.strip().lower()
            if sha:
                main_line.add(sha)

    return RepoSnapshot(main=main, main_tip=main_tip, main_line=main_line, branches=branches, tips=tips,
                        merged=merged, ahead=ahead, has_plan=has_plan, plan_lines=plan_lines)


def target_done(config: Config, target: str, snapshot: RepoSnapshot | None = None,
                allow_no_commits: bool = False) -> bool:
    """Test-TargetDone: every ledger box ticked, and the branch gone or contained in main."""
    if snapshot is None:
        snapshot = repo_snapshot(config)
    # The id may end the line (`- [x] 1.1`): lint and phase_ready accept that row, so must this.
    row = re.compile(rf"^\s*- \[( |x)\]\s+{re.escape(target)}(\.|\s|$)", _I)
    boxes = [m.group(1) for m in (row.search(line) for line in snapshot.plan_lines) if m]
    if snapshot.has_plan and (not boxes or " " in boxes):
        return False

    branch = f"{ps_str(config.branch_prefix)}{target}"
    if branch not in snapshot.branches:
        return snapshot.has_plan

    tip = snapshot.tips.get(branch)
    if not allow_no_commits and snapshot.main_tip and tip is not None and same(tip, snapshot.main_tip):
        return False
    if not allow_no_commits and snapshot.main_line and tip is not None and tip.lower() in snapshot.main_line:
        return False
    return branch in snapshot.merged


# ---------------------------------------------------------------------------
# Writing: the phase branch, the push, the stale lock
# ---------------------------------------------------------------------------

@dataclass
class PhaseBranch:
    name: str
    base: str


def _git_checked(repo: str, *args: str) -> GitResult:
    """Run git with merged output and raise GitError if it exits non-zero."""
    r = git(repo, *args, merge_stderr=True)
    if r.code != 0:
        detail = r.text.strip()
        msg = f"git {' '.join(args)} failed (exit {r.code})"
        if detail:
            msg = f"{msg}: {detail}"
        raise GitError(msg)
    return r


def assert_clean_tree_and_branch(config: Config, phase: str, no_branch: bool = False) -> PhaseBranch | None:
    """
    Assert-CleanTreeAndBranch of legacy/pwsh/bin/phasekit.ps1: refuse a dirty tree (requireCleanTree), put
    the phase on its branch (a new one made from main, a leftover empty one re-pointed at main), and
    record its base. pwsh made a new branch from whatever was checked out.
    """
    if no_branch:
        return None
    repo = config.code_dir
    dirty = git(repo, "status", "--porcelain").lines
    if dirty and config.require_clean_tree:
        print("", flush=True)
        print("The working tree is not clean. Commit or stash before starting a phase:")
        print(" ".join(dirty))
        print("")
        print(f"If this is leftover work from an interrupted run, use:  phasekit continue {phase}")
        print(f"If it is {phase}'s own work, left by a conversation that is gone:  phasekit finish {phase}", flush=True)
        raise GitError(f"the working tree is not clean, so {phase} cannot be started fresh")

    branch = f"{ps_str(config.branch_prefix)}{phase}"
    main = main_branch(config)
    if _verify(config, branch):
        own = _count(git(repo, "rev-list", "--count", f"{main}..{branch}").text)
        behind = _count(git(repo, "rev-list", "--count", f"{branch}..{main}").text)
        if own == 0 and behind > 0:
            print(f"  {branch} carried no commits and was {behind} behind {main}; re-pointing it at {main}.",
                  flush=True)
            _git_checked(repo, "checkout", main)
            _git_checked(repo, "branch", "-f", branch, main)
        _git_checked(repo, "checkout", branch)
    else:
        # From main, whatever is checked out: a branch made from another target's unmerged branch
        # would carry that work into main with this one, outside the diff its review is shown.
        _git_checked(repo, "checkout", "-b", branch, main)

    base = git(repo, "rev-parse", "HEAD").text.strip()
    lines = [base]
    notes = notes_repo(config)
    if notes:
        lines.append(git(notes, "rev-parse", "HEAD").text.strip())
    with open(base_file(config, phase), "w", encoding="utf-8", newline="") as f:
        f.write("".join(line + os.linesep for line in lines))
    return PhaseBranch(name=branch, base=base)


def restore_phase_branch(config: Config, phase: str, no_branch: bool = False) -> PhaseBranch | None:
    """Restore-PhaseBranch of legacy/pwsh/bin/phasekit.ps1: a resumed run goes back onto its phase branch."""
    if no_branch:
        return None
    branch = f"{ps_str(config.branch_prefix)}{phase}"
    if not _verify(config, branch):
        return None
    current = current_branch(config)
    if not same(current, branch):
        print(f"  Back onto {branch} (was on {current})", flush=True)
        r = git(config.code_dir, "checkout", branch)
        if r.lines:
            print("\n".join(r.lines), flush=True)
        if r.code != 0:
            raise GitError(f"Cannot get back onto {branch} from {current}. Sort the working tree out by hand.")
    return PhaseBranch(name=branch, base=_phase_base(config, phase, branch))


# Everything here is a decision, a misconfiguration or a missing credential: a retry fails the
# same way. "Could not resolve host" is deliberately not in it.
PUSH_REFUSED = re.compile(
    "rejected|non-fast-forward|fetch first|protected branch|pre-receive hook declined|"
    "Permission denied|Authentication failed|could not read Username|could not read Password|"
    "has no upstream branch|No configured push destination|src refspec|Repository not found|"
    "does not appear to be a git repository|did not finish in", _I)

# A push nobody watches must never wait for a person: with no terminal prompt and no credential
# manager window, a missing or expired login fails at once, and PUSH_REFUSED reads it.
NON_INTERACTIVE_GIT = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
# Past this much time awake a push is stopped with everything it started (an ssh asking for a
# passphrase in a console nobody sees, a stalled connection), and not tried again. A machine
# asleep in between does not use it up (phasekit.clock), as for a gate.
PUSH_TIMEOUT_SECONDS = 30 * 60

# Why the last push_with_retry failed, in the words of a stop note ("" after a push that worked).
_last_push_failure = ""


def last_push_failure() -> str:
    """Why the last push_with_retry failed: refused, stopped at its time limit, or failing on retry."""
    return _last_push_failure


def push_once(repo_dir: str, timeout: float = PUSH_TIMEOUT_SECONDS) -> GitResult:
    """`git push`, non-interactive and bounded in time; stdout and stderr together, through a file."""
    import tempfile

    env = dict(os.environ, **NON_INTERACTIVE_GIT)
    with tempfile.TemporaryFile() as out:
        try:
            proc = subprocess.Popen(["git", "-C", repo_dir, "push"], stdin=subprocess.DEVNULL, stdout=out,
                                    stderr=subprocess.STDOUT, env=env)
        except OSError as exc:
            return GitResult(1, [str(exc)])
        finished = True
        start = clock.awake()
        while True:
            try:
                proc.wait(timeout=1.0)
                break
            except subprocess.TimeoutExpired:
                if clock.awake() - start < timeout:
                    continue
            finished = False
            from phasekit import agent  # agent imports modules that import this one

            agent.stop_process_tree(proc.pid)
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=30)
            break
        out.seek(0)
        lines = out.read().decode("utf-8", errors="replace").splitlines()
    if not finished:
        return GitResult(124, [*lines, f"git push did not finish in {timeout / 60:g} min and was stopped"])
    return GitResult(proc.returncode, lines)


def push_with_retry(repo_dir: str, max_attempts: int = 4, sleep: Callable[[float], None] = time.sleep) -> int:
    """
    Invoke-GitPushWithRetry: a transient failure is retried, a refusal is not. The exit code;
    last_push_failure() says why it failed.
    """
    global _last_push_failure
    _last_push_failure = ""
    for attempt in range(1, max_attempts + 1):
        r = push_once(repo_dir)
        out = r.text
        if out.strip():
            print(out.rstrip(), flush=True)
        if r.code == 0:
            return 0
        if PUSH_REFUSED.search(out):
            print("  The remote refused the push. Not retrying: this needs a person.", flush=True)
            _last_push_failure = ("did not finish in time and was stopped" if "did not finish in" in out
                                  else "was refused, and a refusal is not retried")
            return r.code
        if attempt == max_attempts:
            print(f"  Push failed {max_attempts} times; giving up.", flush=True)
            _last_push_failure = f"failed {max_attempts} times, and retrying did not help"
            return r.code
        wait = 15 * attempt
        print(f"  Push failed (attempt {attempt} of {max_attempts}) and the reason looks transient; "
              f"retrying in {wait}s.", flush=True)
        sleep(wait)
    return 1


def git_running() -> bool:
    """`[bool] (Get-Process git)`: a git process is running on this machine."""
    return process_count("git") > 0


def _index_lock_path(repo_dir: str) -> str:
    """Resolve `index.lock` via `git rev-parse --git-path index.lock` (worktree/submodule-safe)."""
    r = git(repo_dir, "rev-parse", "--git-path", "index.lock", quiet=True)
    if r.code == 0 and r.lines:
        rel = r.lines[0].strip()
        if rel:
            return rel if os.path.isabs(rel) else os.path.normpath(os.path.join(repo_dir, rel))
    return os.path.join(repo_dir, ".git", "index.lock")


# Git holds index.lock for milliseconds to seconds: one older than this was left by a git that
# is gone, whatever other git runs on the machine.
STALE_GIT_LOCK_SECONDS = 60.0


def remove_stale_git_lock(repo_dir: str, is_git_running: bool | None = None) -> bool:
    """
    Remove-StaleGitLock: drop `index.lock` when it is stale, that is older than
    STALE_GIT_LOCK_SECONDS or left while no git runs on this machine. Whether one was removed.
    pwsh looks only at the second: one editor polling git there keeps every stale lock in place.
    """
    lock = _index_lock_path(repo_dir)
    try:
        age = time.time() - os.stat(lock).st_mtime
    except FileNotFoundError:
        return False
    if age <= STALE_GIT_LOCK_SECONDS:
        running = git_running() if is_git_running is None else is_git_running
        if running:
            return False
    try:
        os.remove(lock)
        return True
    except FileNotFoundError:
        return False


def process_count(name: str) -> int:
    """
    How many processes `Get-Process <name>` finds on this machine: Toolhelp snapshot via
    `agent._processes()` on Windows (the image `<name>.exe`), `ps` elsewhere (the command
    name). 0 when neither can be asked.
    """
    if os.name == "nt":
        from phasekit import agent

        target = name.lower()
        if not target.endswith(".exe"):
            target += ".exe"
        try:
            return sum(1 for row in agent._processes() if row.name.lower() == target)
        except OSError:
            return 0
    try:
        done = subprocess.run(["ps", "-A", "-o", "comm="], capture_output=True, stdin=subprocess.DEVNULL, check=False)
    except OSError:
        return 0
    text = done.stdout.decode("utf-8", errors="replace")
    return sum(1 for line in text.splitlines() if os.path.basename(line.strip()) == name)
