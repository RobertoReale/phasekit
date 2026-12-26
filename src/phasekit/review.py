"""
The independent reviewer, the fix rounds and the arbiter, PLAN.md 3.12: the Python counterpart
of `Test-ReviewWanted`, `Get-FixRounds`, `Get-ReviewPrompt`, `ConvertFrom-ReviewVerdict`,
`Get-RejectionMessage`, `Get-ArbiterPrompt`, `ConvertFrom-ArbiterDecision` and
`Add-ArbiterDecision` of legacy/pwsh/lib/PhaseKit.ps1, and of `Invoke-Review`, `Resume-RefusedReadOnlyRun`,
`Invoke-OneReview` and `Invoke-Arbiter` of legacy/pwsh/bin/phasekit.ps1.

The reviewer and the arbiter are read-only (PLAN.md invariant 7): a Claude one is given only the
tools that read files and run read-only git commands, an Antigravity one runs with `--mode plan`
(models.convert_to_agent_command) and is told its allow rule up front, and a repository that
changed while either ran voids what it said. Refused a command, an Antigravity run is resumed
once (1.8).

The fix-round loop and the arbiter step that use these live in `Invoke-Auto`, and are wired
with the sequence (3.14).
"""

from __future__ import annotations

import contextlib
import dataclasses
import os
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from phasekit import agent, limits, loopguard, streams
from phasekit import git as git_module
from phasekit import prompt as prompt_module
from phasekit.config import Config, ps_str, ps_truthy
from phasekit.gates import join_path, write_auto_progress, write_host
from phasekit.git import safe_name
from phasekit.lessons import _NET_WS, _S, _log_tail, ieq, net_len, net_trim
from phasekit.models import SequenceEntry, agent_backend, agy_denial, agy_read_only_note, format_model_label
from phasekit.plan import plan_section_text
from phasekit.prompt import _prop
from phasekit.usage import NOTE_MARKER

_I = re.IGNORECASE

# How much of the diff an Antigravity reviewer's prompt carries ($script:ReviewDiffMaxChars).
REVIEW_DIFF_MAX_CHARS = 20000

# The tools a read-only run is given and refused, in pwsh's order. `git diff:*` also allows
# `git diff --output=<file>`, which writes that file: the deny rule refuses it (a deny beats an
# allow), as AGY_READ_ONLY_REGEX does for Antigravity. git takes no abbreviation of --output.
_READ_ONLY_TOOLS = [
    "--allowedTools", "Read", "Grep", "Glob", "Bash(git diff:*)", "Bash(git log:*)", "Bash(git show:*)",
    "Bash(git status:*)", "Bash(git blame:*)",
    "--disallowedTools", "Edit", "Write", "NotebookEdit", "WebFetch", "WebSearch", "Bash(git *--output*)",
]


# ---------------------------------------------------------------------------
# UTF-16 string helpers: .NET's Length, Substring and LastIndexOf count code units
# ---------------------------------------------------------------------------

def _units(text: str) -> bytes:
    return text.encode("utf-16-le", "surrogatepass")


def _from_units(data: bytes) -> str:
    return data.decode("utf-16-le", "replace")


def utf16_head(text: str, count: int) -> str:
    """`$text.Substring(0, $count)`."""
    return _from_units(_units(text)[:2 * count])


def utf16_tail(text: str, count: int) -> str:
    """`$text.Substring($text.Length - $count)`."""
    return prompt_module.utf16_tail(text, count)


def utf16_last_index_of(text: str, char: str, start: int) -> int:
    """`$text.LastIndexOf($char, $start)`: the last code unit equal to `char` at or before `start`."""
    data = _units(text)
    unit = _units(char)
    i = min(start, len(data) // 2 - 1)
    while i >= 0:
        if data[2 * i:2 * i + 2] == unit:
            return i
        i -= 1
    return -1


def _split_lines(text: str) -> list[str]:
    """`$Text -split "\\r?\\n"`."""
    return re.split(r"\r?\n", text)


def _native_lines(repo: str, *args: str) -> list[str]:
    """`@(git -C <repo> <args> 2>$null)`: the lines of stdout, split where pwsh splits them."""
    try:
        done = subprocess.run(["git", "-C", repo, *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              stdin=subprocess.DEVNULL, check=False)
    except OSError:
        return []
    lines = re.split(r"\r\n|\r|\n", done.stdout.decode("utf-8", errors="replace"))
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def _add_content(path: str, value: str) -> None:
    """Add-Content -Value: the value and a line break, UTF-8 without a BOM."""
    with open(path, "a", encoding="utf-8", errors="replace", newline="") as f:
        f.write(value + os.linesep)


def _set_content(path: str, value: str) -> None:
    """Set-Content -Value: the value and a line break, UTF-8 without a BOM."""
    with open(path, "w", encoding="utf-8", errors="replace", newline="") as f:
        f.write(value + os.linesep)


def _log_text(path: str) -> str:
    """`(Get-Content -LiteralPath $log -Tail 400) -join "`n"`, "" when there is no log."""
    return _log_tail(Path(path), 400) if os.path.exists(path) else ""


# ---------------------------------------------------------------------------
# What the reviewer and the fix rounds are given
# ---------------------------------------------------------------------------

def review_wanted(config: Config, item: SequenceEntry | None) -> bool:
    """Test-ReviewWanted: the entry's own `review` when it has one, else the config's."""
    if item is not None and item.review is not None:
        return bool(item.review)
    return bool(config.review)


@dataclass
class FixRound:
    """One entry of Get-FixRounds: the model and effort it runs on, None for the target's own."""

    model: str | None
    effort: str | None
    label: str


def fix_rounds(config: Config) -> list[FixRound]:
    """Get-FixRounds: the rounds a rejected target gets, in order."""
    out: list[FixRound] = []
    for raw in config.fix_rounds or []:
        if not ps_truthy(raw):
            continue
        r = net_trim(ps_str(raw))
        if r == "same":
            out.append(FixRound(None, None, "same model"))
        else:
            m, _, e = r.partition("/")
            out.append(FixRound(m, e if e else None, r))
    return out


@dataclass
class PreviousReview:
    """A previous review of the target: its findings and the agent's answer to them."""

    findings: str
    answer: str


def _task_quote(config: Config, target: str) -> str:
    section = ""
    with contextlib.suppress(Exception):
        section = plan_section_text(config, target)
    if section:
        return (f"--- the task, quoted from {os.path.basename(config.plan.replace(chr(92), '/'))} ---\n"
                f"{section}\n--- end of the task ---")
    return f"The task is {target} in {config.plan}; read it there."


def _gate_names(config: Config) -> str:
    names = []
    for g in config.gates or []:
        if not ps_truthy(g):
            continue
        name = _prop(g, "name") if isinstance(g, dict) else None
        if name is not None:
            names.append(ps_str(name))
    return ", ".join(names)


def _done_label(config: Config) -> str:
    """The plan's own label for a task's completion condition: "Done when", or the last of planSections."""
    labels = [net_trim(ps_str(label)) for label in config.plan_sections or [] if ps_truthy(label)]
    return next((label for label in labels if ieq(label, "Done when")), labels[-1] if labels else "Done when")


def review_prompt(config: Config, target: str, base: str, branch: str, previous: PreviousReview | None = None,
                  diff: str = "", diff_stat: str = "") -> str:
    """Get-ReviewPrompt: what the reviewer is asked. `diff` is given to an Antigravity reviewer."""
    task = _task_quote(config, target)
    gates = _gate_names(config)
    again = ""
    if previous is not None:
        again = (f"\nA previous review of this target raised these findings:\n{previous.findings}\n"
                 f"The agent that did the work then answered:\n{previous.answer}\n"
                 "Judge the answers. Accept one that shows evidence (a file and line, a test, a quoted "
                 "requirement). Raise a finding again only if its answer does not resolve it.\n")
    start = (f"Start with:\n  git diff {base}..{branch} --stat\n  git diff {base}..{branch}\n"
             f"  git log --format=%B {base}..{branch}")
    if diff:
        d = diff
        mx = REVIEW_DIFF_MAX_CHARS
        length = net_len(diff)
        if length > mx:
            # Cut at a line end, so no line of the diff reaches the reviewer half-read.
            cut = utf16_last_index_of(diff, "\n", mx)
            if cut <= 0:
                cut = mx
            stat = diff_stat.rstrip(_NET_WS) if diff_stat else f"(run git diff {base}..{branch} --stat for it)"
            d = (utf16_head(diff, cut)
                 + f"\n[... the diff is {length} characters and stops here, after {cut}. Every file it changes "
                 f"(git diff {base}..{branch} --stat):\n{stat}\n"
                 f"Read the rest of it one file at a time with git diff {base}..{branch} -- <path>, or git show "
                 f"{branch}:<path> for a whole file, or with your file-viewing tools.]")
        start = (f"Here it is (git diff {base}..{branch}); read any file in full where you need more."
                 f"\n--- diff ---\n{d}\n--- end of diff ---")
    # An Antigravity reviewer is refused any command outside its allow rule, and a refusal ends
    # its run with no verdict: it is told the rule up front.
    if agent_backend(ps_str(config.review_model)) == "agy":
        start += f"\n\n{agy_read_only_note()}"
    return f"""You are an independent reviewer of {target}, unattended, in a headless session. Another agent
did this work. You did not, and you cannot change anything: your tools read files and run
read-only git commands, and nothing else.

Paths: the plan is {config.plan}; the code repository is {config.code_dir}.
The work is the commits on {branch} since {base}. {start}

{task}

Your only job is to find reasons this work is wrong or incomplete. phasekit runs the gates
itself ({gates}); do not try to run them. Look for:
- a requirement of the task that is not met, or only appears to be;
- behaviour that contradicts the plan or the project's own rules;
- tests that do not test what they claim, were weakened or skipped, or assert the
  implementation instead of the behaviour;
- a regression in code the task touched;
- a report, ledger or commit message that claims more than the commit contains.

The task is done only when the "{_done_label(config)}" section of its text holds (every task's, when
{target} is a whole phase). Split that section into its separate conditions and check each one
against the files and the commits. Write one line per condition in your final
message, before the verdict, in one of these forms:
  DONE WHEN: MET - <the condition> - <file:line or commit that shows it>
  DONE WHEN: NOT MET - <the condition> - <file:line or commit that shows it>
  DONE WHEN: NOT CHECKED - <the condition> - <what you would have to run>
NOT CHECKED is for a condition only a command you cannot run would show, and is no reason to
reject. Any NOT MET makes the verdict FAIL, even when another part of the task let the agent stop
early: only an exception written in that section itself counts. A commit message that says
something did not pass or is still open is evidence of NOT MET.

Report only what you can point at, a file and line with the reason, and what you are
confident is a defect. Not style, not preferences, not work outside this task's scope. If
nothing meets that bar the verdict is PASS: a finding invented to look thorough costs a
round of work and teaches nothing.
{again}
End your final message with a line that reads exactly VERDICT: PASS or VERDICT: FAIL. After
FAIL, list the findings, numbered, one per line: file:line - what is wrong - what shows it."""


@dataclass
class Verdict:
    """What ConvertFrom-ReviewVerdict returns."""

    verdict: str = "INCONCLUSIVE"
    findings: str = ""


_VERDICT_LINE = re.compile(rf"^{_S}*[*_#> ]*VERDICT[*_ ]*:{_S}*[*_ ]*(?P<v>PASS|FAIL)\b", _I)


_UNMET_LINE = re.compile(rf"^{_S}*[-*_#> ]*DONE WHEN[*_ ]*:{_S}*[*_ ]*NOT MET\b", _I)


def review_verdict(text: str | None) -> Verdict:
    """
    ConvertFrom-ReviewVerdict: PASS, FAIL or INCONCLUSIVE, and the findings, from the reviewer's
    last message. Only the last VERDICT line counts: an earlier one is the reviewer quoting the format.
    A PASS over a condition the reviewer itself reports as NOT MET is a FAIL (Python version only).
    """
    out = Verdict()
    if not text:
        return out
    lines = _split_lines(text)
    for i in range(len(lines) - 1, -1, -1):
        m = _VERDICT_LINE.search(lines[i])
        if m:
            out.verdict = m.group("v").upper()
            after = net_trim("\n".join(lines[i + 1:])) if i < len(lines) - 1 else ""
            before = net_trim("\n".join(lines[:i])) if i > 0 else ""
            f = after if after else before
            if net_len(f) > 6000:
                f = "[...] " + utf16_tail(f, 6000)
            unmet = "\n".join(net_trim(line) for line in lines[:i] if _UNMET_LINE.search(line))
            if out.verdict == "PASS" and unmet:
                out.verdict = "FAIL"
                out.findings = unmet
            elif out.verdict == "FAIL":
                # `before` holds those lines already; what follows the verdict does not.
                out.findings = f"{unmet}\n{f}" if unmet and after else f
            return out
    return out


def rejection_message(target: str, kind: str, detail: str, round_text: str = "") -> str:
    """
    Get-RejectionMessage: what a rejected target (`kind` review or gates) is told in its own
    conversation: why, what to do, and what never to do about it.
    """
    if kind not in ("review", "gates"):
        raise ValueError(f"Cannot validate argument on parameter 'Kind'. The argument \"{kind}\" does not "
                         'belong to the set "review,gates" specified by the ValidateSet attribute.')
    if kind == "review":
        intro = (f"An independent reviewer read your work on {target} and rejected it. Its findings:\n{detail}\n\n"
                 "For each finding: if it is a real defect, fix it. If it is not, do not change the code for "
                 "it; say in your report why, with evidence (a file and line, a test, the requirement quoted). "
                 "The reviewer will read your answer.")
    else:
        intro = (f"phasekit ran the gates on your branch before merging {target}, and they failed:\n{detail}\n\n"
                 "Reproduce the failure first, then find its cause and fix it. If it is not caused by this "
                 "task, show that with evidence and fix it anyway if it is within reach; otherwise say so "
                 "and stop.")
    on = f"\n\nThis is fix round {round_text}." if round_text else ""
    return intro + on + """

Never weaken, skip or delete a test or a gate to get through. When it is done, run the full
gates in the foreground, commit following your rules on commits (fold the fix into this
task's commit if they ask for one commit per task), and end with your usual final report."""


# ---------------------------------------------------------------------------
# The arbiter's prompt, its decision and the record of it
# ---------------------------------------------------------------------------

def arbiter_prompt(config: Config, target: str, problems: str = "", question: str = "") -> str:
    """Get-ArbiterPrompt: what the arbiter is asked when a target stops with a question."""
    task = _task_quote(config, target)
    q = question if question else "(the agent wrote nothing; read its branch and its log to see where it stopped)"
    if net_len(q) > 12000:
        q = "[...] " + utf16_tail(q, 12000)
    # An Antigravity arbiter is refused any command outside its allow rule, and a refusal ends
    # its run with no decision: it is told the rule up front.
    agy_note = f"\n{agy_read_only_note()}" if agent_backend(ps_str(config.arbiter_model)) == "agy" else ""
    return f"""You are the ARBITER for an unattended build that phasekit runs one task at a time. The agent
working on {target} stopped and is waiting for an answer. The owner of the project has handed
you the questions whose answer is technical; product choices stay with the owner. You cannot
change anything: your tools read files and run read-only git commands. Read whatever you need -
the plan ({config.plan}), the project's rules, the code in {config.code_dir}, the branch -
and decide.{agy_note}

What phasekit saw: {problems}

--- what the agent said last ---
{q}
--- end ---

{task}

ANSWER IT YOURSELF only if all of these hold:
1. The answer is technical: how to build, test, measure or structure something, or which
   reading of the plan the plan itself supports.
2. It changes nothing a user of the product would see, do or be asked: no feature added,
   removed or changed, no visible text, no default, no data kept, sent or deleted.
3. It lowers no bar: no test, gate, check, security or data-safety rule is weakened, skipped
   or worked around to get the task through. A number in the plan may be adjusted only when it
   is internal (not something the plan promises users), and you say why the new one is right.
4. The plan, the task and the code give you enough to be confident.
An answer that amends the plan is allowed when it meets all four: say exactly which line
changes, and tell the agent to make that change in the plan and record it in the project's
decision log, in the same commit as the task.

OTHERWISE ESCALATE. The owner decides. When in doubt, escalate: an unnecessary question costs
the owner a minute, a wrong decision taken in their name costs the project.

End your final message in exactly one of these two forms.

DECISION: ANSWER
<the answer for the agent, in English, addressed to it: what to do and why, precise enough to
act on without asking again, ending with what to do next - finish the task, run the gates one
after the other, commit, report>

DECISION: ESCALATE
<for the owner, in plain words: what the question is, the options, which one you recommend and
why, and what is on the branch now>"""


@dataclass
class Decision:
    """What ConvertFrom-ArbiterDecision returns."""

    decision: str = "NONE"
    text: str = ""


_DECISION_LINE = re.compile(rf"^{_S}*[*_#> ]*DECISION[*_ ]*:{_S}*[*_ ]*(?P<d>ANSWER|ESCALATE)\b", _I)


def arbiter_decision(text: str | None) -> Decision:
    """
    ConvertFrom-ArbiterDecision: ANSWER, ESCALATE or NONE, and the text that follows, from the
    arbiter's last message. Only the last DECISION line counts: an earlier one is it quoting the format.
    """
    out = Decision()
    if not text:
        return out
    lines = _split_lines(text)
    for i in range(len(lines) - 1, -1, -1):
        m = _DECISION_LINE.search(lines[i])
        if m:
            out.decision = m.group("d").upper()
            out.text = net_trim("\n".join(lines[i + 1:])) if i < len(lines) - 1 else ""
            # An answer with nothing in it answers nothing.
            if out.decision == "ANSWER" and net_len(out.text) < 20:
                out.decision = "NONE"
            return out
    return out


DECISIONS_HEADER = (
    "# Decisions taken by the arbiter\n\nEach entry is a question an agent stopped on and the "
    "answer phasekit's arbiter gave in the owner's place. Read them; one you disagree with is fixed with a\n"
    "fix task, and a kind of question you want to keep answering yourself means turning the arbiter off.\n"
)


def add_arbiter_decision(log_dir: str, target: str, question: str | None, answer: str, model: str = "",
                         answered_by: str = "The arbiter") -> str:
    """
    Add-ArbiterDecision: one entry in decisions.md (when, which target, asked, answered). Returns
    the file. `answered_by` is "The owner" for an answer given while the sequence waited.
    """
    file = join_path(log_dir, "decisions.md")
    if not os.path.exists(file):
        _set_content(file, DECISIONS_HEADER)
    question = question or ""
    q = "[...] " + utf16_tail(question, 3000) if net_len(question) > 3000 else question
    entry = "\n".join([
        "",
        f"## {datetime.now():%Y-%m-%d %H:%M}  {target}  ({model})",
        "",
        "**The agent asked:**",
        "",
        "\n".join(f"> {line}" for line in _split_lines(q)),
        "",
        f"**{answered_by} answered:**",
        "",
        answer,
    ])
    _add_content(file, entry)
    return file


# ---------------------------------------------------------------------------
# Running them
# ---------------------------------------------------------------------------

@dataclass
class ReviewResult:
    """What Invoke-Review and Invoke-OneReview return."""

    verdict: str
    findings: str
    log: str


@dataclass
class ArbiterResult:
    """What Invoke-Arbiter returns."""

    decision: str
    text: str
    log: str


def _numbered_log(log_dir: str, kind: str, safe: str) -> str:
    """logDir/<kind>-<target>-yyyyMMdd-HHmmss[-n].log, a name no other log of that second has."""
    stamp = f"{datetime.now():%Y%m%d-%H%M%S}"
    log = join_path(log_dir, f"{kind}-{safe}-{stamp}.log")
    n = 2
    while os.path.exists(log):
        log = join_path(log_dir, f"{kind}-{safe}-{stamp}-{n}.log")
        n += 1
    return log


def resume_refused_read_only_run(config: Config, target: str, role: str, finish: str, log_path: str,
                                 session_file: str, common: list[str]) -> int | None:
    """
    Resume-RefusedReadOnlyRun: an Antigravity read-only run (`role` review or arbiter) refused a
    command ends at once with an empty answer; its conversation is resumed once, told which
    command was refused and the rule, and asked to finish (`finish`). Returns the resumed run's
    exit code, or None when there was nothing to resume.
    """
    if agent.AGENT.backend != "agy" or not streams.STATE.session_id or not os.path.exists(log_path):
        return None
    denial = agy_denial(_log_text(log_path))
    if not denial.denied:
        return None

    refused = net_trim(re.sub(rf"{_S}+", " ", denial.command))
    if net_len(refused) > 300:
        refused = utf16_head(refused, 300) + " [...]"
    what = f"a command ({refused})" if refused else "a command"
    note = (f"{NOTE_MARKER} The read-only {role} was refused {what} and ended with no answer: "
            "resuming the same conversation once.")
    write_host(note)
    _add_content(log_path, "")
    _add_content(log_path, note)
    write_auto_progress(f"{target} : the {role} was refused a command - resumed once")

    said = f"Your command was refused: {refused}\n" if refused else "Your last command was refused.\n"
    msg = (said + agy_read_only_note()
           + "\nDo not run that command again: you have what you need, or can read it with your file tools. " + finish)
    resume = prompt_module.resumed_command(prompt_module.resume_args(streams.STATE.session_id), msg, common)
    return limits.invoke_agent_with_limit_retry(config, target, resume, log_path, session_file, common)


# No hooks in a read-only session. `claude -p` runs the hooks of the project's .claude/settings.json
# unasked, and the agent under review, which runs with no permission checks, can write that file
# on its branch: its hooks would then speak inside the review of its own work. Flag settings win
# over the project's and the local ones (agy's conversion drops this flag).
_NO_HOOKS = ["--settings", '{"disableAllHooks":true}']


def _read_only_common(model: str, effort: str) -> list[str]:
    return ["--model", model, "--effort", effort, "--output-format", "stream-json", "--verbose", *_READ_ONLY_TOOLS,
            *_NO_HOOKS]


def _remove(path: str) -> None:
    with contextlib.suppress(OSError):
        os.remove(path)


def one_review(config: Config, target: str, previous: PreviousReview | None = None) -> ReviewResult:
    """
    Invoke-OneReview: the independent reviewer on a finished target's branch, and its verdict:
    PASS, FAIL (with findings), INCONCLUSIVE (no verdict, or the session failed) or TAMPERED (the
    repository changed while it ran, which a read-only reviewer must not do).
    """
    report = git_module.phase_ready(config, target, allow_no_commits=True)
    base = report.base if report.base else git_module.main_branch(config)
    branch = f"{ps_str(config.branch_prefix)}{target}"
    tree_before = loopguard.tree_fingerprint(config.code_dir)

    safe = safe_name(target)
    # Not phase-<target>-*.log: those are the target's own runs, and the handoff, the stop notes
    # and the pace statistics read them as such.
    log = _numbered_log(config.log_dir, "review", safe)
    session_file = join_path(config.log_dir, f"review-{safe}.session")
    _remove(session_file)

    review_model = ps_str(config.review_model)
    diff = ""
    diff_stat = ""
    if agent_backend(review_model) == "agy":
        diff = "\n".join(_native_lines(config.code_dir, "diff", f"{base}..{branch}"))
        diff_stat = "\n".join(_native_lines(config.code_dir, "diff", "--stat", f"{base}..{branch}"))
    prompt = review_prompt(config, target, base, branch, previous, diff, diff_stat)
    common = _read_only_common(review_model, ps_str(config.review_effort))
    if ps_truthy(config.auto_compact) and ps_str(config.auto_compact).lower() not in ("off", "none"):
        common += ["--autocompact", ps_str(config.auto_compact)]
    if config.strict_mcp:
        common.append("--strict-mcp-config")

    write_host("")
    write_host(f"  Independent review of {target}  ({review_model} / {ps_str(config.review_effort)}, read-only)")
    write_host(f"  Log: {log}")

    # A copy of the config that never restarts on a full context: that restart picks the TARGET
    # up again with its continue prompt, which is not what a reviewer is for.
    rc = dataclasses.replace(config, max_context_restarts=0)
    saved_session = streams.STATE.session_id
    streams.STATE.session_id = None

    def read_verdict() -> Verdict:
        words = prompt_module.agent_last_words(_log_text(log), max_chars=12000) if os.path.exists(log) else ""
        return review_verdict(words)

    resumed = False
    failure: str | None = None
    exit_code = 0
    try:
        exit_code = limits.invoke_agent_with_limit_retry(rc, target, ["-p", prompt, *common], log, session_file,
                                                         common)
        if read_verdict().verdict == "INCONCLUSIVE":
            again = resume_refused_read_only_run(
                rc, target, "review", "Finish the review and give your verdict, ending with the VERDICT line "
                "in the form you were given.", log, session_file, common)
            if again is not None:
                exit_code = again
                resumed = True
    except Exception as exc:
        # Caught here, below the tamper check, so a reviewer that ran before it failed is still
        # checked for that.
        failure = str(exc)
    finally:
        streams.STATE.session_id = saved_session

    if loopguard.tree_fingerprint(config.code_dir) != tree_before:
        return ReviewResult("TAMPERED", "the repository changed while the read-only reviewer ran", log)
    if failure is not None:
        note = f"{NOTE_MARKER} The reviewer failed: {failure}"
        write_host(f"  {note}")
        with contextlib.suppress(OSError):
            _add_content(log, note)
        return ReviewResult("INCONCLUSIVE", f"the reviewer failed: {failure}", log)
    v = read_verdict()
    if exit_code != 0 and v.verdict == "INCONCLUSIVE":
        v.findings = f"the review session ended with exit {exit_code}"
    elif resumed and v.verdict == "INCONCLUSIVE":
        v.findings = "the reviewer was refused a command, resumed once, and still gave no verdict"
    write_host(f"  Review verdict: {v.verdict}")
    return ReviewResult(v.verdict, v.findings, log)


def review(config: Config, target: str, previous: PreviousReview | None = None) -> ReviewResult:
    """
    Invoke-Review: every reviewer in reviewModel, one after the other, and one verdict out of
    them: TAMPERED if any changed the repository (the rest are not asked), FAIL if any rejected
    the work (with every rejecting reviewer's findings, each named), PASS if at least one passed
    it and none rejected it, INCONCLUSIVE if none could say. A reviewer that fails is
    INCONCLUSIVE on its own, with the error as its finding.
    """
    def review_one(review_config: Config) -> ReviewResult:
        try:
            return one_review(review_config, target, previous)
        except Exception as exc:
            why = f"the reviewer failed: {exc}"
            write_host(f"  {why}")
            return ReviewResult("INCONCLUSIVE", why, "")

    models = [m for m in config.review_models or [] if ps_truthy(m)]
    if len(models) <= 1:
        return review_one(config)

    results: list[tuple[str, ReviewResult]] = []
    for m in models:
        r = review_one(dataclasses.replace(config, review_model=m))
        results.append((m, r))
        if r.verdict == "TAMPERED":
            break
    logs = ", ".join(r.log for _, r in results if r.log)
    tampered = [r for _, r in results if r.verdict == "TAMPERED"]
    if tampered:
        return ReviewResult("TAMPERED", tampered[0].findings, logs)
    failed = [(m, r) for m, r in results if r.verdict == "FAIL"]
    if failed:
        text = "\n\n".join(f"[reviewer {m}]\n{r.findings}" for m, r in failed)
        return ReviewResult("FAIL", text, logs)
    if any(r.verdict == "PASS" for _, r in results):
        return ReviewResult("PASS", "", logs)
    return ReviewResult("INCONCLUSIVE", "; ".join(f"{m}: {r.findings}" for m, r in results), logs)


def arbiter(config: Config, target: str, problems: str = "", question: str = "") -> ArbiterResult:
    """
    Invoke-Arbiter: asks the arbiter about a target that stopped with a question, read-only as
    the reviewer is. Returns ANSWER (with the text for the agent), ESCALATE (with a summary for
    the owner) or NONE (no usable decision: the stop goes to a person).
    """
    safe = safe_name(target)
    # Not phase-<target>-*.log: those are the target's own runs.
    log = _numbered_log(config.log_dir, "arbiter", safe)
    session_file = join_path(config.log_dir, f"arbiter-{safe}.session")
    _remove(session_file)

    tree_before = loopguard.tree_fingerprint(config.code_dir)

    prompt = arbiter_prompt(config, target, problems, question)
    common = _read_only_common(ps_str(config.arbiter_model), ps_str(config.arbiter_effort))
    if config.strict_mcp:
        common.append("--strict-mcp-config")

    write_host("")
    write_host(f"  The arbiter reads {target}'s question  "
               f"({format_model_label(config.arbiter_model, config.arbiter_effort)}, read-only)")
    write_host(f"  Log: {log}")

    rc = dataclasses.replace(config, max_context_restarts=0)
    saved_session = streams.STATE.session_id
    streams.STATE.session_id = None

    def read_decision() -> Decision:
        words = prompt_module.agent_last_words(_log_text(log), max_chars=12000) if os.path.exists(log) else ""
        return arbiter_decision(words)

    failure: str | None = None
    try:
        limits.invoke_agent_with_limit_retry(rc, target, ["-p", prompt, *common], log, session_file, common)
        if read_decision().decision == "NONE":
            resume_refused_read_only_run(
                rc, target, "arbiter", "Finish and give your decision, ending your message with DECISION: ANSWER "
                "or DECISION: ESCALATE in the form you were given.", log, session_file, common)
    except Exception as exc:
        failure = str(exc)
    finally:
        streams.STATE.session_id = saved_session

    if loopguard.tree_fingerprint(config.code_dir) != tree_before:
        write_host("  The repository changed while the read-only arbiter ran - its decision is void.")
        return ArbiterResult("NONE", "the repository changed while the arbiter ran", log)
    if failure is not None:
        note = f"{NOTE_MARKER} The arbiter failed: {failure}"
        write_host(f"  {note}")
        with contextlib.suppress(OSError):
            _add_content(log, note)
        return ArbiterResult("NONE", f"the arbiter failed: {failure}", log)
    d = read_decision()
    write_host(f"  The arbiter: {d.decision}")
    return ArbiterResult(d.decision, d.text, log)
