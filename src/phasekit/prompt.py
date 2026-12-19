"""
The prompt a target receives: the Python counterpart of `Build-PhasePrompt` and the notes it
carries (`Get-FastModeNote`, `Get-GreenGatesNote`, `Get-HandoffNote`, `Get-LessonsNote`,
`Get-BackendNote`), of the prompts that pick up work already in flight
(`Get-OrphanedWorkPrompt`, `Get-UnfinishedWorkAnswer`, `$script:ContinuePrompt`), and of the
pieces of a claude command line that `-DryRun` prints (`Get-CommonArgs`, `Get-SessionFile`,
`Get-PinnedSession`, `Get-ResumeArgs`).

`agent_last_words` (`Get-AgentLastWords`) belongs to the streams area (PLAN.md 3.9); it is here
because the handoff note reads the previous target's report with it.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from phasekit.config import Config, ps_str, ps_truthy, read_replaced_bytes
from phasekit.gates import _field, gate_plan, green_gates_note, is_slow_gate, join_path, write_host
from phasekit.git import main_branch, safe_name
from phasekit.lessons import _log_tail, ieq, lessons_note, net_len, net_trim, remove_lessons_block
from phasekit.models import agent_backend, auto_sequence
from phasekit.plan import plan_section_text, read_phase_prompt

_I = re.IGNORECASE


class PromptError(Exception):
    """A pwsh `throw` on the way to a prompt, with its message."""


# ---------------------------------------------------------------------------
# .NET string helpers
# ---------------------------------------------------------------------------

def clean(text: str) -> str:
    """A lone UTF-16 surrogate as U+FFFD, which is what pwsh's UTF-8 output makes of one."""
    return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def utf16_tail(text: str, count: int) -> str:
    """`$text.Substring($text.Length - $count)`: the last `count` UTF-16 code units."""
    data = text.encode("utf-16-le", "surrogatepass")
    return data[-2 * count:].decode("utf-16-le", "replace") if count > 0 else ""


def _cap(text: str, max_chars: int) -> str:
    """Longer than `max_chars`: '[...] ' and its last `max_chars` characters."""
    return "[...] " + utf16_tail(text, max_chars) if net_len(text) > max_chars else text


_INT32_MAX = 2**31 - 1


def _group_number(replacement: str, start: int) -> tuple[int, int]:
    """
    .NET's ScanDecimal: the ASCII digits from `start`, read greedily, and where they end. A
    number past Int32.MaxValue is a parse error at the offset just after the digit that
    overflowed, which is what pwsh reports.
    """
    value, j = 0, start
    while j < len(replacement) and "0" <= replacement[j] <= "9":
        j += 1
        value = value * 10 + ord(replacement[j - 1]) - ord("0")
        if value > _INT32_MAX:
            raise PromptError(
                f"Invalid pattern '{replacement}' at offset {j}. Quantifier and capture group numbers "
                "must be less than or equal to Int32.MaxValue.")
    return value, j


def _parse_substitution(replacement: str) -> list[str | tuple[str]]:
    """
    .NET's RegexParser.ScanReplacement for a pattern without groups: literal text, and
    one-element tuples for the tokens that stand for something. `$` and then digits read every
    digit, so `$0`, `$00` and `${000}` are group 0, the match, while `$1` or `$01` name a group
    that does not exist and stay as written. Parsed before any match, as .NET does, so a group
    number past Int32.MaxValue fails even when the pattern matches nothing.
    """
    parts: list[str | tuple[str]] = []
    literal: list[str] = []
    i, n = 0, len(replacement)

    def token(code: str) -> None:
        if literal:
            parts.append("".join(literal))
            literal.clear()
        parts.append((code,))

    while i < n:
        ch = replacement[i]
        if ch != "$" or i + 1 >= n:
            literal.append(ch)
            i += 1
            continue
        nxt = replacement[i + 1]
        if "0" <= nxt <= "9":
            number, end = _group_number(replacement, i + 1)
            if number == 0:
                token("0")
                i = end
                continue
        elif nxt == "{" and i + 2 < n and "0" <= replacement[i + 2] <= "9":
            number, end = _group_number(replacement, i + 2)
            if number == 0 and end < n and replacement[end] == "}":
                token("0")
                i = end + 1
                continue
        elif nxt in "$&`'+_":
            token(nxt)
            i += 2
            continue
        literal.append("$")  # anything else: the `$` is literal, and so is what follows it
        i += 1
    if literal:
        parts.append("".join(literal))
    return parts


def net_replace(text: str, pattern: str, replacement: str) -> str:
    """
    `$text -replace $pattern, $replacement` for a pattern without groups: case-insensitive, and
    the replacement read as a .NET substitution (`$$` is `$`, `$&`, `$+` and `$0` - with any
    number of zeros, braced or not - the match, `` $` `` and `$'` what precedes and follows it,
    `$_` the whole input). Any other `$` stays as written.
    """
    parts = _parse_substitution(replacement)

    def one(m: re.Match[str]) -> str:
        out = []
        for part in parts:
            if isinstance(part, str):
                out.append(part)
                continue
            code = part[0]
            if code == "$":
                out.append("$")
            elif code in ("&", "0", "+"):
                out.append(m.group(0))
            elif code == "`":
                out.append(text[:m.start()])
            elif code == "'":
                out.append(text[m.end():])
            else:  # $_
                out.append(text)
        return "".join(out)
    return re.sub(pattern, one, text, flags=_I)


# ---------------------------------------------------------------------------
# The agent's last words (Get-AgentLastWords, streams area)
# ---------------------------------------------------------------------------

def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """ConvertFrom-Json refuses an object with an empty key, or two that differ at most in case."""
    seen: set[str] = set()
    for key, _ in pairs:
        if key == "":
            raise ValueError("empty property name")
        folded = key.casefold()
        if folded in seen:
            raise ValueError(f"duplicated key {key}")
        seen.add(folded)
    return dict(pairs)


def _prop(obj: Any, name: str) -> Any:
    """`$obj.name` on what ConvertFrom-Json returns: case-insensitive, $null when absent."""
    if not isinstance(obj, dict):
        return None
    if name in obj:
        return obj[name]
    return next((v for k, v in obj.items() if k.casefold() == name.casefold()), None)


def _has(obj: dict[str, Any], name: str) -> bool:
    return any(k.casefold() == name.casefold() for k in obj)


def agent_last_words(log_tail: str, max_chars: int = 4000, keep_lessons: bool = False) -> str:
    """
    Get-AgentLastWords: what the agent said when it ended its turn, read from its log: the
    `result` of the last result record, or failing that the prose of its last assistant
    message. The trailing LESSONS block is dropped unless `keep_lessons`; a long text keeps its end.
    """
    result = ""
    prose = ""
    for line in log_tail.split("\n"):
        trimmed = net_trim(line)
        if not trimmed.startswith("{"):
            continue
        try:
            d = json.loads(trimmed, object_pairs_hook=_no_duplicates)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        # Antigravity: the result's response, or failing that the last prose step.
        if _has(d, "event") and not _has(d, "type"):
            event = _prop(d, "event")
            res = _prop(d, "result")
            step = _prop(d, "step_update")
            if ieq(event, "result") and ps_truthy(res):
                if ps_truthy(_prop(res, "response")):
                    result = ps_str(_prop(res, "response"))
                elif ps_truthy(_prop(res, "error")):
                    result = ps_str(_prop(res, "error"))
                else:
                    result = ""
            elif (ieq(event, "step_update") and ieq(_prop(step, "step_type"), "agent_response")
                  and ps_truthy(_prop(step, "text_delta"))):
                prose = ps_str(_prop(step, "text_delta"))
            continue
        kind = _prop(d, "type")
        if ieq(kind, "result") and ps_truthy(_prop(d, "result")):
            result = ps_str(_prop(d, "result"))
        elif ieq(kind, "assistant"):
            content = _prop(_prop(d, "message"), "content")
            items = content if isinstance(content, list) else [content]
            texts = [ps_str(_prop(c, "text")) for c in items
                     if ieq(_prop(c, "type"), "text") and ps_truthy(_prop(c, "text"))]
            if texts:
                prose = "\n".join(texts)

    words = result if result else prose
    if not keep_lessons:
        words = remove_lessons_block(words)
    return _cap(clean(net_trim(words)), max_chars)


# ---------------------------------------------------------------------------
# The notes
# ---------------------------------------------------------------------------

def fast_mode_note(config: Config, phase: str) -> str:
    """Get-FastModeNote: the slow gates this target leaves to its checkpoint, or that it runs."""
    if config.verify != "fast":
        return ""
    slow = [g for g in config.gates if is_slow_gate(g)]
    if not slow:
        return ""
    plan = gate_plan(config, phase)
    names = ", ".join(f'"{ps_str(_field(g, "name"))}"' for g in slow)
    if plan.checkpoint:
        return (f"CHECKPOINT: this run is in fast verify mode and {phase} closes its milestone, so "
                f"every gate runs before this merge, including the slow ones ({names}). The slow gates "
                "were skipped by the targets since the last checkpoint. If one fails, the cause may "
                "be in an earlier target's code; it is still yours to find and fix in this target, "
                "following your rules on gates.\n\n")
    return (f"FAST VERIFY MODE: phasekit will not run these slow gates before merging {phase}: "
            f"{names}. They run at {plan.next}, the last target of this milestone. Wherever the "
            "instructions below tell you to run the gates (before you start or before you commit), "
            "run every other gate and leave these out; name the rest explicitly if your gate runner "
            f"takes names. In your report, list them as deferred to {plan.next}, not as passed. You "
            "may still run a single slow test file you wrote or changed, when that is the quickest "
            "way to know it works. Every other instruction about gates applies in full.\n\n")


def _logs_newest_first(log_dir: str, pattern: str) -> list[str]:
    """`Get-ChildItem -Filter <pattern> -File | Sort-Object LastWriteTime -Descending`."""
    regex = re.compile("^" + re.escape(pattern).replace(r"\*", ".*") + "$", _I | re.DOTALL)
    try:
        entries = [e for e in os.scandir(log_dir) if e.is_file() and regex.match(e.name)]
    except OSError:
        return []
    entries.sort(key=lambda e: e.name.casefold())
    entries.sort(key=lambda e: e.stat().st_mtime, reverse=True)
    return [e.path for e in entries]


def handoff_note(config: Config, phase: str, max_chars: int = 3000) -> str:
    """Get-HandoffNote: the previous target's final report, bounded, for orientation only."""
    if not ps_truthy(config.handoff):
        return ""
    sequence = auto_sequence(config)
    index = next((i for i, e in enumerate(sequence) if ieq(e.target, phase)), -1)
    if index <= 0:
        return ""
    previous = sequence[index - 1].target
    logs = _logs_newest_first(config.log_dir, f"phase-{safe_name(previous)}-*.log")
    words = ""
    for log in logs:
        said = agent_last_words(_log_tail(Path(log), 400), max_chars=max_chars * 4)
        said = _cap(net_trim(remove_lessons_block(said)), max_chars)
        if not said or not net_trim(said):
            continue
        if not words:
            words = said
        if net_len(net_trim(said)) >= 800:
            words = said
            break
    if not words or not net_trim(words):
        return ""
    return (f"HANDOFF: the previous target, {previous}, ended with this report. Use it to orient "
            "yourself instead of re-exploring what it did. If it disagrees with the repository, "
            f"the repository wins.\n--- report of {previous} ---\n" + net_trim(words)
            + "\n--- end of report ---\n\n")


def backend_note(config: Config, model: str | None = None) -> str:
    """
    Get-BackendNote: the project instructions this CLI does not load by itself, then the working
    discipline (agy) or the note that the context is compacted (claude).
    """
    if not model:
        model = ps_str(config.model)
    backend = agent_backend(model)
    dirs = list(dict.fromkeys(d for d in (config.working_dir, config.code_dir) if d))
    not_loaded = ("CLAUDE.md", "CLAUDE.local.md") if backend == "agy" else ("AGENTS.md", "GEMINI.md")
    found = list(dict.fromkeys(p for d in dirs for n in not_loaded
                               if os.path.exists(p := join_path(d, n))))
    out = ""
    if found:
        out += ("PROJECT INSTRUCTIONS: this project keeps standing instructions in " + ", ".join(found)
                + ". Your CLI does not load that file by itself. Read it in full before anything else and follow it "
                "as your own instructions, together with any file it tells you to read.\n\n")
    if backend == "agy":
        out += ("WORKING DISCIPLINE: stay strictly inside this task's scope; add no dependency, framework, file or "
                "feature it does not ask for. Before you call a function or an API, find its definition in the code "
                "or the installed package and match its real signature; never guess one. Fix the cause, not the "
                "symptom. Report a check as passed only if you ran it in this session and read its output.\n\n")
    else:
        out += ("CONTEXT: this conversation is compacted automatically as it grows. Do not cut the work short or skip "
                "a check to save context; finish the task.\n\n")
    return out


def _quietly(note: Callable[[], str]) -> str:
    """`try { $known += <note> } catch { }`: a note that fails costs nothing but itself."""
    try:
        return note()
    except Exception:  # pwsh's bare catch
        return ""


# ---------------------------------------------------------------------------
# The prompts
# ---------------------------------------------------------------------------

def _read_block(config: Config, phase: str) -> str | None:
    try:
        return read_phase_prompt(config.prompts, phase)
    except FileNotFoundError as exc:
        raise PromptError(str(exc)) from exc


# "Do not go beyond" bounds the work; read literally, it also kept agents from the tools the
# session gives them. Plain wording, with when not to: a model that follows instructions to the
# letter over-uses a tool it is pressed to use, subagents most of all (Anthropic's prompting
# guide, 2026). The project's rules still come first.
MEANS = ("That bounds the work, not the means. Use what this session offers when the task needs it: "
         "a web search for an error or an API the repository cannot explain, an MCP server that reaches "
         "what the task needs, a subagent for independent work that can run alongside yours, a tool the "
         "task needs installed into the project (a dev dependency, a local environment), never "
         "system-wide. Where the plan, the code or a direct search of the repository answers, work "
         "directly: every extra call costs time and context. The project's rules come first.")


def build_phase_prompt(config: Config, phase: str) -> str:
    """Build-PhasePrompt: the header, where the files are, every note that holds, then the block."""
    block = _read_block(config, phase)
    plan_name = os.path.basename(config.plan)
    prompts_name = os.path.basename(config.prompts)
    is_task = "." in phase

    if not block and is_task:
        generic = _read_block(config, "task")
        if generic:
            block = net_replace(generic, r"\{\{TASK\}\}", phase)
            write_host(f"Using the generic '## task' block for {phase}.")

    plan_exists = os.path.exists(config.plan)
    where_lines = []
    if plan_exists:
        where_lines.append(f"  {plan_name} is at {config.plan}")
    where_lines.append(f"  {prompts_name} is at {config.prompts}")
    where_lines.append(f"  the code repository is {config.code_dir}")
    where = "Paths, because your working directory is not where these files live:\n" + "\n".join(where_lines) + "\n\n"

    known = ""
    known += _quietly(lambda: fast_mode_note(config, phase))
    known += _quietly(lambda: green_gates_note(config, phase))
    known += _quietly(lambda: handoff_note(config, phase))
    known += _quietly(lambda: lessons_note(config))
    known += _quietly(lambda: backend_note(config, ps_str(config.model)))

    if not block:
        write_host(f"No '## Phase {phase}' block in {prompts_name} — falling back to a pointer prompt.")
        return (where + known + f"Read {plan_name} and {prompts_name}, then carry out the Phase {phase} prompt "
                f"from {prompts_name} exactly as it is written there, including its CHECK FIRST step. "
                "Do not go beyond that phase.")

    # -match finds {{SECTION}} in any case; String.Replace replaces only this spelling.
    if re.search(r"\{\{SECTION\}\}", block, _I):
        section = plan_section_text(config, phase)
        if section:
            block = block.replace("{{SECTION}}", section)
        else:
            write_host(f"No section for {phase} in {plan_name} - the prompt will point at the file instead.")
            pointer = f"(Not found in {plan_name}. Read the file and find {phase} yourself.)"
            block = block.replace("{{SECTION}}", pointer)

    what = f"task {phase}" if is_task else f"phase {phase}"
    of = f" of {plan_name}" if plan_exists else ""
    header = (f"You are executing {what}{of}, unattended, in a headless session.\n"
              f"The instructions below are the prompt for it, copied verbatim from {prompts_name}.\n"
              "Follow them exactly. Do not go beyond what they ask for.\n"
              f"{MEANS}\n\n")
    return header + where + known + block


def orphaned_work_prompt(config: Config, target: str, handover: str = "") -> str:
    """
    Get-OrphanedWorkPrompt: finishing work whose conversation is gone. With `handover`, the
    reason a session on another model or CLI takes over a branch that may carry commits already.
    """
    if handover:
        main = main_branch(config)
        text = f"""Another session has been working on {target}, on a different model or CLI, and its
conversation is not available to you. Its work so far is on the branch that is already
checked out: the commits since {main} (`git log {main}..HEAD`, `git diff {main}`) and any
uncommitted changes (`git status`). Read all of it as a reviewer, not as its author.

Why you are taking over:
{handover}

Then carry the task to the end, following its prompt below. Its CHECK FIRST step may ask
for a clean tree or no commits yet; those conditions do not apply here. Commit following
the project's rules on commits (fold your changes into this task's commit if they ask for
one commit per task), and tick the {target} row in the ledger if it is not ticked yet.

---------------------------------------------------------------------------
"""
        return text + build_phase_prompt(config, target)

    preamble = f"""An earlier attempt at {target} ended without committing, and its conversation is gone, so
you are picking up work you have not seen. The changes are still on disk, on the branch
that is already checked out.

Start there, before anything else:

1. Read the diff - `git status` then `git diff` - and read it as a reviewer, not as
   its author. It is unfinished by definition: the attempt that wrote it did not get to
   the end.
2. Compare it against the task below. Finish whatever is missing, and correct whatever is
   wrong. If some of it is wrong-headed rather than incomplete, discard that part and do
   it properly - you are not obliged to keep it.
3. Run the gates in the FOREGROUND and let each call block until it returns. Read each
   result and fix what is red.
4. Make one commit with all of it, new files included, then tick the {target} row in the
   ledger.

The task that work was meant to carry out follows. It is the ordinary prompt for it,
unchanged, which means its CHECK FIRST step asks for a clean working tree. That one
condition does not apply here and is not a reason to stop: the tree is dirty because the
work you are picking up is sitting in it. Check the rest of that step as written.

---------------------------------------------------------------------------
"""
    return preamble + build_phase_prompt(config, target)


def unfinished_work_answer(target: str) -> str:
    """Get-UnfinishedWorkAnswer: what to say to a task that ended its turn with the work uncommitted."""
    return f"""You ended your turn with the work of {target} still uncommitted, on a branch that carries
no commits. If you left anything running in the background, ending the turn ended the
process and killed it too: nothing will report back, and no notification is coming.

Nothing is lost - the changes are still on disk. Finish it now, in this turn, without
ending the turn in between:

1. Run the gates in the FOREGROUND and let each call block, however long they take. Do
   not start anything in the background, do not use a monitor, and do not say you will
   check back later. There is no later.
2. Read each result, and fix whatever is red.
3. Make one commit with all of it, new files included.
4. Tick the {target} row in the ledger.

Then stop."""


# `$script:ContinuePrompt`: picking up an interrupted conversation. It asks the agent to
# re-establish reality from the gates and the git log rather than from its own memory.
CONTINUE_PROMPT = """Continue where you stopped. First re-read the progress ledger and run the gates to
establish what actually landed before the interruption — check `git log` and `git status`,
because a task can be half-done with edits on disk and no commit. Then finish the target
you were interrupted on, under the same rules, and nothing beyond it. Do not redo work
that is already committed.

Stop as soon as that target is committed and its ledger box is ticked. Do not start the
next target, and do not create a branch for it: the runner merges this branch into the
main branch before the next target begins, and a branch stacked on one that has not been
merged yet leaves the runner verifying a branch it is no longer on, which stops the
sequence and needs a person."""


# ---------------------------------------------------------------------------
# The command line
# ---------------------------------------------------------------------------

def session_file(config: Config, phase: str) -> str:
    """Get-SessionFile."""
    return join_path(config.log_dir, f"phase-{safe_name(phase)}.session")


def pinned_session(config: Config, phase: str) -> str | None:
    """Get-PinnedSession: the first line of the session file, trimmed; None without one.

    An empty file (pwsh stopped on it with a null-method error) is no session either: the
    sequence goes on with `-c`, as with no file, instead of stopping on a file a crash emptied.
    """
    path = session_file(config, phase)
    if not os.path.exists(path):
        return None
    lines = re.split(r"\r\n|\r|\n", read_replaced_bytes(path).decode("utf-8-sig", errors="replace"))
    return net_trim(lines[0]) or None


def resume_args(session_id: str | None) -> list[str]:
    """Get-ResumeArgs: `--resume <id>`, or `-c` with a warning when no session is pinned."""
    if session_id:
        return ["--resume", session_id]
    write_host("No pinned session id — falling back to -c, which may resume the wrong conversation.")
    return ["-c"]


def resumed_command(resume: list[str], prompt: str, common: list[str]) -> list[str]:
    """`(Get-ResumeArgs ...) + @('-p', $prompt) + $common`, keeping `-c` as a separate arg."""
    return [*resume, "-p", prompt, *common]


def common_args(config: Config, target: str = "") -> list[str]:
    """
    Get-CommonArgs: the flags every claude invocation of a run carries. `target`: a run that
    writes code on it, which gets the SessionStart hook printing the context notice after every
    compaction and resume (phasekit.loopguard.context_hook_settings).
    """
    out = ["--permission-mode", ps_str(config.permission_mode), "--model", ps_str(config.model), "--effort",
           ps_str(config.effort), "--output-format", "stream-json", "--verbose"]
    if ps_truthy(config.auto_compact) and ps_str(config.auto_compact).lower() not in ("off", "none"):
        out += ["--autocompact", ps_str(config.auto_compact)]
    if config.strict_mcp:
        out.append("--strict-mcp-config")
    if target:
        from phasekit.loopguard import context_hook_settings  # loopguard imports this module
        out += ["--settings", context_hook_settings(config, target)]
    return out
