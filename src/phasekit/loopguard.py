"""
Compaction: the context notice and the loop guard (PLAN.md 1.15). The Python counterpart of the
section of the same name in legacy/pwsh/lib/PhaseKit.ps1: Get-NotesFile, Get-TreeFingerprint,
Get-ContextNotice, Get-ContextHookSettings, New-LoopGuard and its steps, Get-RaisedCeilingArgs,
Get-LoopNudge, Get-LoopHandoverPrompt, Get-CompactionSummary and Format-CompactionNote.

Measured 2026-11-21/22: one target ran 13 hours, made 515 tool calls, was compacted 30 times and
wrote nothing. After a compaction Claude Code brings back at most five recent files, and one over
5,000 tokens only as a path (https://code.claude.com/docs/en/context-window#what-survives-compaction),
so the agent read the same sources again and was compacted again. The stall guard watches silence,
and that agent was never silent. Standard library only.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import shlex
import sys
import time
from dataclasses import dataclass, field
from stat import S_ISREG

from phasekit import clock, streams
from phasekit import git as git_module
from phasekit import prompt as prompt_module
from phasekit.config import Config
from phasekit.gates import write_host
from phasekit.usage import NOTE_MARKER, net_double

# Claude Code caps a hook's plain output at 10,000 characters, and over that the context gets a
# file path and a 2,000-character preview instead (https://code.claude.com/docs/en/hooks). The
# notice the hook prints stays under it; a hand-over prompt has no such cap, its notes are cut at
# NOTES_MAX.
HOOK_OUTPUT_MAX = 9500
NOTES_MAX = 30000
# The highest ceiling a loop guard resume raises to: below the ~967K at which a 1M-window model
# compacts by itself (https://code.claude.com/docs/en/model-config#default-auto-compact-thresholds).
LOOP_CEILING_MAX = 900000

_NL = os.linesep  # StringBuilder.AppendLine's Environment.NewLine


def notes_file_name(target: str) -> str:
    """Get-NotesFileName: the notes file as the agent is told it, relative to where it runs."""
    return f".phasekit/notes/phase-{git_module.safe_name(target)}.md"


def notes_file(config: Config, target: str) -> str:
    """Get-NotesFile: the target's notes file, the agent's working memory, git-ignored."""
    return os.path.join(config.working_dir, notes_file_name(target))


def tree_fingerprint(directory: str) -> str:
    """
    Get-TreeFingerprint: HEAD, the porcelain status with every untracked file listed, and the
    size and last write time of each file it lists. The status alone names a file's state, not
    its content: ` M lib.py` and `?? src/` stay the same while the agent keeps writing them.
    """
    head = "".join(git_module.git(directory, "rev-parse", "HEAD", quiet=True).lines)
    # Porcelain paths are relative to the top of the repository, whatever -C names.
    top = "".join(git_module.git(directory, "rev-parse", "--show-toplevel", quiet=True).lines) or directory
    status = git_module.git(directory, "--no-optional-locks", "status", "--porcelain", "-z", "-uall", quiet=True)
    entries = "\n".join(status.lines).split("\0")
    parts: list[str] = []
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        stamp = "-"
        with contextlib.suppress(OSError):
            st = os.stat(os.path.join(top, entry[3:]))
            if S_ISREG(st.st_mode):
                stamp = f"{st.st_size}@{st.st_mtime_ns}"
        parts.append(f"{entry}|{stamp}")
        # A rename or a copy names its source next: part of this entry, not one of its own.
        if re.search("[RC]", entry[:2]):
            i += 1
    return f"{head}|" + "\n".join(parts)


def _read_notes(path: str) -> str:
    """[IO.File]::ReadAllText(UTF-8): a byte-order mark dropped, line endings kept."""
    with open(path, encoding="utf-8-sig", errors="replace", newline="") as f:
        return f.read()


def context_notice(config: Config, target: str, source: str = "compact", max_chars: int = 0,
                   max_notes: int = NOTES_MAX) -> str:
    """
    Get-ContextNotice: what an agent is told right after a compaction or a resume, and what a
    fresh conversation the loop guard starts is handed: a short rule, the tree, what the branch
    changed since its base, and the target's notes file, cut at `max_notes` characters; with
    `max_chars` the whole text stays under that, the notes giving way first.
    """
    rel = notes_file_name(target)
    directory = config.code_dir
    when = {"compact": "after a compaction", "resume": "on a resume"}.get(source.lower(), "on a hand-over")
    out: list[str] = [
        f"PHASEKIT CONTEXT NOTICE (task {target}, {when}).",
        "RULES FROM NOW ON:",
        "1. Do NOT re-read sources you already studied. A large file survives a compaction only as a",
        "   path: reading it again fills the context again, and you are compacted again before you write code.",
        f"2. Your memory is the notes file {rel} (git-ignored, it survives everything). If it exists",
        "   it is printed below: trust it. If not, create it NOW: the goal of the task, the files and",
        "   functions to change (path:line and signature), what is done, what is next. Keep it current.",
        "3. Write code now, in small pieces: one function or file, then only its tests, then the notes.",
        "4. Read a big source you still need through a subagent that returns only the facts you need.",
        "Working tree now (git status --short):",
    ]
    status = git_module.git(directory, "--no-optional-locks", "status", "--short", quiet=True).lines
    out += [f"  {line}" for line in status[:40]]
    if len(status) > 40:
        out.append(f"  ... and {len(status) - 40} more")
    if not status:
        out.append("  (clean)")

    base = git_module.first_line(git_module.base_file(config, target)) or ""
    if not base:
        try:
            base = git_module.main_branch(config)
        except git_module.GitError:
            base = ""
    if base:
        stat = git_module.git(directory, "--no-optional-locks", "diff", "--stat", base, quiet=True).lines
        shown = base[:7] if re.fullmatch(r"[0-9a-f]{40}", base, re.IGNORECASE) else base
        out.append(f"Changes on this branch (git diff --stat {shown}):")
        if len(stat) > 30:
            stat = [*stat[:29], f"... and more; the last line: {stat[-1].strip()}"]
        out += [f"  {line.strip()}" for line in stat]
        if not stat:
            out.append("  (none yet)")

    head = "".join(line + _NL for line in out)
    path = notes_file(config, target)
    if not os.path.exists(path):
        return head + f"({rel} does not exist yet: create it now.)"
    text = _read_notes(path)
    rule = f"----- {rel} -----\n"
    limit = max_notes
    if max_chars > 0:
        limit = min(limit, max(0, max_chars - len(head) - len(rule) - 120))
    if len(text) > limit:
        text = text[:limit] + f"\n[... the notes are cut here, at {limit:,} characters: keep them shorter]"
    return head + rule + text


def context_hook_settings(config: Config, target: str) -> str:
    """
    Get-ContextHookSettings: the --settings JSON a run gets, a SessionStart hook that prints the
    context notice after every compaction ("compact") and every resume ("resume")
    (https://code.claude.com/docs/en/hooks-guide#re-inject-context-after-compaction). Hooks from
    --settings are added to the project's own, which stay as they are.

    Claude Code hands a hook's command to a shell: `sh -c` on macOS and Linux, Git Bash on
    Windows (https://code.claude.com/docs/en/hooks). So the command is quoted for a POSIX shell
    everywhere, and on Windows its paths have forward slashes, which Git Bash keeps (it strips
    backslashes). A Windows host with no Git Bash, where Claude Code falls back to PowerShell,
    is not supported, as with the PowerShell implementation.
    """
    config_path = os.path.join(config.config_dir, os.path.basename(config.config_path))
    entries = []
    for source in ("compact", "resume"):
        argv = [sys.executable, "-m", "phasekit", "context-notice", target, source, "-Config", config_path]
        if os.name == "nt":
            argv = [a.replace("\\", "/") for a in argv]
        command = shlex.join(argv)
        entries.append({"matcher": source, "hooks": [{"type": "command", "command": command, "timeout": 30}]})
    return json.dumps({"hooks": {"SessionStart": entries}}, ensure_ascii=False, separators=(",", ":"))


# ---------------------------------------------------------------------------
# The guard
# ---------------------------------------------------------------------------

@dataclass
class LoopGuard:
    """New-LoopGuard: the loop guard of one run. Progress is any change to HEAD or the status."""
    dir: str
    no_progress_minutes: float = 0.0
    log_path: str = ""
    print: str = ""
    last_compact_print: str | None = None  # the tree at the previous compaction; None after an action
    compactions: int = 0
    pairs: int = 0
    stretches: int = 0
    idle_seconds: float = 0.0
    segment_start: float | None = None  # wall time, for what shows it
    segment_awake: float | None = None  # clock.awake() at segment_start: a segment's time leaves out sleep
    last_check: float | None = None
    action: str = ""  # what the guard asked for in this attempt: "loop" or "idle"
    looping: bool = False  # acting, until the tree changes
    prompt_files: list[str] = field(default_factory=list)


GUARD: LoopGuard | None = None  # $script:LoopGuard: the run in progress


def new_loop_guard(directory: str, no_progress_minutes: float = 0.0, log_path: str = "") -> LoopGuard | None:
    """New-LoopGuard: None without a tree to watch."""
    if not directory:
        return None
    return LoopGuard(dir=directory, no_progress_minutes=no_progress_minutes, log_path=log_path,
                     print=tree_fingerprint(directory))


def begin_segment(guard: LoopGuard | None, started_at: float) -> None:
    """Start timing one active agent attempt while excluding subsequent system sleep."""
    if guard is None:
        return
    guard.action = ""
    guard.segment_start = started_at
    guard.segment_awake = clock.awake()
    guard.last_check = None


def _segment_seconds(guard: LoopGuard) -> float:
    """How long the current segment has run with the machine awake."""
    if guard.segment_awake is None:
        return 0.0
    return max(0.0, clock.awake() - guard.segment_awake)


def end_segment(guard: LoopGuard | None) -> None:
    """Add active (non-sleep) elapsed time from the current segment to idle_seconds."""
    if guard is None or not guard.segment_start:
        return
    if not guard.action:
        guard.idle_seconds += _segment_seconds(guard)
    guard.segment_start = None
    guard.segment_awake = None


def reset_loop_guard(guard: LoopGuard | None) -> None:
    """Reset-LoopGuard: a fresh conversation counts its compactions and stretches from nothing."""
    if guard is None:
        return
    guard.last_compact_print = None
    guard.compactions = guard.pairs = guard.stretches = 0
    guard.idle_seconds = 0.0


def write_loop_guard_mark(guard: LoopGuard | None, state: str) -> None:
    """Write-LoopGuardMark: the guard's state in the log, for `phasekit status` and the dashboard."""
    if guard is None or not guard.log_path:
        return
    with contextlib.suppress(Exception):  # pwsh's bare catch
        streams.add_log_line(guard.log_path, '{"type":"phasekit","subtype":"loop_guard","state":"' + state + '"}')


def set_loop_guard_progress(guard: LoopGuard, fingerprint: str) -> None:
    """Set-LoopGuardProgress: the tree changed; whatever the guard was counting starts again."""
    guard.print = fingerprint
    guard.pairs = guard.stretches = 0
    guard.idle_seconds = 0.0
    if guard.segment_start:
        guard.segment_start = time.time()
        guard.segment_awake = clock.awake()
    if guard.looping:
        guard.looping = False
        write_loop_guard_mark(guard, "working")
        note = f"{NOTE_MARKER} Loop guard: the tree changed, the agent is writing again."
        write_host(note)
        with contextlib.suppress(Exception):
            streams.add_log_line(guard.log_path, note)


def step_compaction(guard: LoopGuard) -> str:
    """Step-LoopGuardCompaction: "loop" when this is the second in a row with no change."""
    guard.compactions += 1
    fingerprint = tree_fingerprint(guard.dir)
    if fingerprint != guard.print:
        set_loop_guard_progress(guard, fingerprint)
    if guard.last_compact_print is not None and fingerprint == guard.last_compact_print:
        guard.last_compact_print = None  # the next pair is two new compactions
        guard.pairs += 1
        return "loop"
    guard.last_compact_print = fingerprint
    return ""


def step_watch(guard: LoopGuard, now: float | None = None) -> str:
    """
    Step-LoopGuardWatch: "idle" once the agent has worked no_progress_minutes - attempts only, no
    usage-limit wait - with no change to the tree. Looks at most every tenth of that, and never
    more often than every second nor less often than every 30 s.
    """
    if not guard.no_progress_minutes > 0 or not guard.segment_start:
        return ""
    at = time.time() if now is None else now
    every = max(1.0, min(30.0, guard.no_progress_minutes * 6))
    if guard.last_check and at - guard.last_check < every:
        return ""
    guard.last_check = at
    fingerprint = tree_fingerprint(guard.dir)
    if fingerprint != guard.print:
        set_loop_guard_progress(guard, fingerprint)
        return ""
    worked = guard.idle_seconds + _segment_seconds(guard)
    if worked / 60 < guard.no_progress_minutes:
        return ""
    guard.idle_seconds = 0.0
    guard.segment_start = at
    guard.segment_awake = clock.awake()
    guard.stretches += 1
    return "idle"


def is_compaction_line(line: str) -> bool:
    """Test-CompactionLine: whether a line of the stream is Claude Code's compact_boundary event."""
    if not line.lstrip().startswith("{") or "compact_boundary" not in line:
        return False
    try:
        ev = json.loads(line)
    except ValueError:
        return False
    return (isinstance(ev, dict) and str(ev.get("type", "")).lower() == "system"
            and str(ev.get("subtype", "")).lower() == "compact_boundary")


def raised_ceiling_args(claude_args: list[str]) -> tuple[list[str], int | None]:
    """
    Get-RaisedCeilingArgs: the arguments with --autocompact at 1.5 times its value, at most
    LOOP_CEILING_MAX and never lower; unchanged, with no ceiling, when there is no number to raise.
    """
    a = list(claude_args)
    i = a.index("--autocompact") if "--autocompact" in a else -1
    if i < 0 or i + 1 >= len(a) or not re.fullmatch(r"\s*[+-]?\d+\s*", a[i + 1]):
        return a, None
    n = int(a[i + 1])
    raised = int(max(n, min(float(LOOP_CEILING_MAX), float(int(n * 1.5)))))
    a[i + 1] = str(raised)
    return a, raised


def loop_guard_why(guard: LoopGuard, action: str) -> str:
    """Get-LoopGuardWhy: what the guard saw, in words."""
    if action == "loop":
        return "was compacted twice in a row with no change to the files"
    return f"worked {net_double(float(guard.no_progress_minutes))} min with no change to the files and no new commit"


def loop_nudge(target: str, why: str, ceiling: int | None) -> str:
    """Get-LoopNudge: the prompt of the resume the loop guard starts."""
    c = f" The context ceiling of this conversation is now {ceiling} tokens." if ceiling else ""
    who = "your context" if why.startswith("was ") else "you"
    return (f"PHASEKIT LOOP GUARD: {who} {why}. You are looping: you read, the context fills, it is "
            "compacted, and you read the same sources again without writing anything. Stop reading. "
            f"Your memory is the notes file {notes_file_name(target)}: trust it, and do not "
            "read again what it already says. In your very next step write the first piece of code of "
            "the task, one function or one file, then run only its tests and update the notes. A small "
            f"working piece on disk is worth more than a complete plan in memory.{c} Then carry on with "
            "the task under the same rules as before.")


def loop_handover_prompt(config: Config, target: str, why: str) -> str:
    """Get-LoopHandoverPrompt: the continue prompt, why, and the notes, for a fresh conversation."""
    return (prompt_module.CONTINUE_PROMPT + "\n\n"
            f"PHASEKIT LOOP GUARD: the conversation before this one {why}, even after being told it was "
            "looping, so it was stopped and you take the task over. What it learned is in its notes "
            "file, printed below with the state of the tree: trust them, do not read again the sources "
            "they describe, and write the first piece of code early.\n\n"
            + context_notice(config, target, "handover"))


def close_loop_guard() -> None:
    """Close-LoopGuard: a guard still acting says so in the log, and its prompt files go."""
    global GUARD
    g, GUARD = GUARD, None
    if g is None:
        return
    if g.looping:
        write_loop_guard_mark(g, "ended")
    for f in g.prompt_files:
        with contextlib.suppress(OSError):
            os.remove(f)


# ---------------------------------------------------------------------------
# What status and the dashboard show
# ---------------------------------------------------------------------------

@dataclass
class CompactionRow:
    target: str
    compactions: int = 0
    looping: bool = False


_LOG_NAME = re.compile(r"^phase-(?P<t>.+)-(?P<stamp>\d{8}-\d{6})(?:-(?P<seq>\d+))?\.log$", re.IGNORECASE)


def _compaction_mark(line: str) -> tuple[bool, str | None]:
    """Return `(is_compaction, loop_guard_state)` for a log line regardless of JSON key order."""
    if not line.lstrip().startswith("{") or ("compact_boundary" not in line and "loop_guard" not in line):
        return False, None
    try:
        ev = json.loads(line)
    except ValueError:
        return False, None
    if not isinstance(ev, dict):
        return False, None
    ev_type = str(ev.get("type", "")).lower()
    subtype = str(ev.get("subtype", "")).lower()
    if ev_type == "system" and subtype == "compact_boundary":
        return True, None
    if ev_type == "phasekit" and subtype == "loop_guard":
        state = ev.get("state")
        return False, str(state) if state is not None else ""
    return False, None


def compaction_summary(log_dir: str, target: str = "") -> dict[str, CompactionRow]:
    """
    Get-CompactionSummary: per target, over all its logs, how many times its conversations were
    compacted, and whether the loop guard is acting on it now (the last mark of its newest log).
    Only targets compacted at least once, or looping, are listed. `target`: its logs only.
    """
    rows: dict[str, CompactionRow] = {}
    if not log_dir or not os.path.isdir(log_dir):
        return rows
    prefix = f"phase-{git_module.safe_name(target)}-" if target else "phase-"
    matched: list[tuple[str, re.Match[str]]] = []
    try:
        for e in os.scandir(log_dir):
            if e.is_file() and e.name.lower().startswith(prefix.lower()) and e.name.lower().endswith(".log"):
                m = _LOG_NAME.match(e.name)
                if m is not None:
                    matched.append((e.name, m))
    except OSError:
        return rows
    matched.sort(
        key=lambda item: (
            item[1].group("stamp"),
            int(item[1].group("seq")) if item[1].group("seq") else 1,
            item[0].lower(),
        )
    )
    for name, m in matched:
        t = m.group("t")
        n, state = 0, ""
        try:
            with open(os.path.join(log_dir, name), encoding="utf-8", errors="replace") as f:
                for line in f:
                    compacted, guard_state = _compaction_mark(line)
                    if compacted:
                        n += 1
                    elif guard_state is not None:
                        state = guard_state
        except OSError:
            continue
        key = next((k for k in rows if k.lower() == t.lower()), t)  # an ordered hashtable's keys ignore case
        row = rows.setdefault(key, CompactionRow(target=t))
        row.compactions += n
        row.looping = state.lower() == "looping"  # the newest log decides
    return {k: r for k, r in rows.items() if r.compactions > 0 or r.looping}


def format_compaction_note(row: CompactionRow | None) -> str:
    """Format-CompactionNote: "  (3 compactions)", "  (1 compaction, looping)", or ''."""
    if row is None:
        return ""
    parts: list[str] = []
    if row.compactions > 0:
        parts.append(f"{row.compactions} compaction{'s' if row.compactions != 1 else ''}")
    if row.looping:
        parts.append("looping")
    return f"  ({', '.join(parts)})" if parts else ""


def lookup(rows: dict[str, CompactionRow], target: str) -> CompactionRow | None:
    """`$rows[$target]`: an ordered hashtable looks its keys up ignoring case."""
    return next((r for k, r in rows.items() if k.lower() == target.lower()), None)

