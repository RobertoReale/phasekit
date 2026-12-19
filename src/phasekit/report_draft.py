"""
`phasekit draft -File <report>`: a plan written from a report, unattended, and checked.

A verified audit (blindjury's FINAL.md, or any report that ends with an index of issues, one
`ISSUE | <ID> | <P0..P3> | <where>` line each) is turned into tasks by one headless session. Then
phasekit checks what it wrote: every issue to cover is quoted in a task or in a "Not planned"
list, `phasekit lint` passes, no file but the plan files changed, nothing was committed and no
ticked ledger row was lost. When a check fails, the same conversation is told what is wrong and
asked again, a few times at most. Nothing is committed: the person reads the plan and commits it.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from phasekit import config as config_module
from phasekit import plan as plan_module
from phasekit.config import Config, ps_str
from phasekit.gates import join_path, write_host

ROUNDS = 3
# What the fake claude of the tests, and a person reading a log, recognise the session by.
MARKER = "You are turning a verified report into tasks of a phasekit plan."
FIX_MARKER = "phasekit checked the plan you wrote and found these problems."
RULES_FILE = "AGENT-RULES.md"

# One line of the index, also inside a list, a quote or a table: `ISSUE | SE-01 | P1 | where`.
_ISSUE_LINE = re.compile(
    r"^[\s>*|-]*ISSUE\s*\|\s*`?([^\s|`]+)`?\s*\|\s*`?(P[0-3])`?\s*\|\s*([^|\n]*?)\s*\|?\s*$", re.MULTILINE)
_TICKED = re.compile(r"^\s*- \[[xX]\]\s+(\S+)")
_HEADING = re.compile(r"^#{1,6}\s")
_NOT_PLANNED = re.compile(r"\bnot\s+planned\b", re.IGNORECASE)


class DraftError(Exception):
    """A report or a project that cannot be used: the message on stderr, exit 1."""


@dataclass(frozen=True)
class Issue:
    id: str
    severity: str = ""
    place: str = ""


# ---------------------------------------------------------------------------
# The report and the issues to cover
# ---------------------------------------------------------------------------

def read_report(path: str) -> tuple[str, list[Issue]]:
    """
    The report to plan from and its issue index. A blindjury `issues.json` names its verdict
    (`FINAL.md` beside it), which is the report; any other file is the report itself.
    """
    source = Path(path).expanduser().resolve()
    try:
        text = source.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise DraftError(f"cannot read the report {source}: {exc.strerror or exc}") from exc
    if source.suffix.lower() == ".json":
        try:
            data = json.loads(text)
            raw = data["issues"]
            issues = [Issue(ps_str(i["id"]).strip(), ps_str(i.get("severity")), ps_str(i.get("place")))
                      for i in raw]
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise DraftError(f"{source} is not an issue list (blindjury's issues.json): {exc}") from exc
        verdict = source.with_name(ps_str(data.get("verdict")) or "FINAL.md")
        if not verdict.is_file():
            raise DraftError(f"the report {verdict} that {source.name} belongs to is not there")
        return str(verdict), [i for i in issues if i.id]
    seen: dict[str, Issue] = {}
    for ident, severity, place in _ISSUE_LINE.findall(text):
        seen.setdefault(ident, Issue(ident, severity, place.strip("` ")))
    return str(source), list(seen.values())


def select_issues(issues: list[Issue], wanted: str | None) -> list[Issue]:
    """
    The issues to cover: all of the index, or those `wanted` names, a comma-separated list of
    IDs and of places (an entry of the index's last column takes every issue there). With no
    index, the IDs are taken as they are given.
    """
    if not wanted:
        if not issues:
            raise DraftError("the report has no issue index (lines 'ISSUE | <ID> | <P0-P3> | <where>'): "
                             "give the IDs to cover with -Issues")
        return issues
    names = [w.strip() for w in wanted.split(",") if w.strip()]
    if not issues:
        return [Issue(n) for n in names]
    chosen: list[Issue] = []
    for name in names:
        matched = [i for i in issues if name.lower() in (i.id.lower(), i.place.lower())]
        if not matched:
            raise DraftError(f"'{name}' is neither an issue ID nor a place of the report's index")
        chosen += [i for i in matched if i not in chosen]
    return chosen


# ---------------------------------------------------------------------------
# The repository before and after
# ---------------------------------------------------------------------------

def _git(directory: str, *args: str) -> str:
    done = subprocess.run(["git", "-C", directory, *args], capture_output=True, stdin=subprocess.DEVNULL,
                          check=False)
    if done.returncode:
        message = done.stderr.decode("utf-8", "replace").strip() or f"exit {done.returncode}"
        raise DraftError(f"git {' '.join(args)}: {message}")
    return done.stdout.decode("utf-8", "replace")


def _changed(top: str) -> set[str]:
    """The files `git status` lists, untracked ones included, relative to the repository's top."""
    out = _git(top, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    entries = out.split("\0")
    files: set[str] = set()
    i = 0
    while i < len(entries):
        entry = entries[i]
        i += 1
        if len(entry) < 4:
            continue
        files.add(entry[3:])
        if entry[0] in "RC":  # a rename names the old path next
            i += 1
    return files


@dataclass
class Snapshot:
    top: str
    head: str
    allowed: set[str]
    ticked: set[str]


def _relative(top: str, path: str) -> str:
    return os.path.relpath(os.path.abspath(path), top).replace("\\", "/")


def _ticked(plan: str) -> set[str]:
    try:
        lines = plan_module.read_lines(plan)
    except OSError:
        return set()
    return {m.group(1).lower() for line in lines if (m := _TICKED.match(line))}


def take_snapshot(cfg: Config) -> Snapshot:
    try:
        top = os.path.abspath(_git(cfg.config_dir, "rev-parse", "--show-toplevel").strip())
    except DraftError as exc:
        raise DraftError(f"the plan is not in a git repository ({cfg.config_dir}): {exc}") from exc
    allowed = {_relative(top, p) for p in (cfg.plan, cfg.prompts, cfg.config_path,
                                          os.path.join(cfg.config_dir, RULES_FILE))}
    head = _git(top, "rev-parse", "--verify", "-q", "HEAD").strip()
    snap = Snapshot(top, head, allowed, _ticked(cfg.plan))
    other = sorted(f for f in _changed(top) - allowed if not _in_log_dir(cfg, top, f))
    if other:
        shown = ", ".join(other[:8]) + (f" and {len(other) - 8} more" if len(other) > 8 else "")
        raise DraftError(f"commit or stash these first, so that what the session changes can be checked: {shown}")
    return snap


def _in_log_dir(cfg: Config, top: str, file: str) -> bool:
    logs = _relative(top, cfg.log_dir).rstrip("/") + "/"
    return file.startswith(logs)


# ---------------------------------------------------------------------------
# The checks
# ---------------------------------------------------------------------------

def _mentions(text: str, ident: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(ident)}(?![\w-])", text, re.IGNORECASE) is not None


def coverage(plan_lines: list[str], issues: list[Issue]) -> dict[str, str]:
    """Where each issue is: `task <id>`, `not planned`, or "" when the plan does not quote it."""
    # A "Not planned" list runs from its title (a heading or a line) to the next heading; one
    # after the last task of a phase is not part of that task.
    excluded: set[int] = set()
    inside = False
    for i, line in plan_module._iter_unfenced(plan_lines):
        if _HEADING.match(line):
            inside = bool(_NOT_PLANNED.search(line))
            continue
        if _NOT_PLANNED.search(line):
            inside = True
        if inside:
            excluded.add(i)
    not_planned = "\n".join(plan_lines[i] for i in sorted(excluded))
    outline = plan_module.plan_outline(plan_lines)
    tasks = {
        t.target: "\n".join(plan_lines[i] for i in range(t.line, t.line + 1 + len(t.body)) if i not in excluded)
        for t in outline.targets.values()
    }
    where: dict[str, str] = {}
    for issue in issues:
        task = next((t for t, text in tasks.items() if _mentions(text, issue.id)), None)
        where[issue.id] = f"task {task}" if task else "not planned" if _mentions(not_planned, issue.id) else ""
    return where


def plan_problems(cfg: Config, issues: list[Issue], snap: Snapshot) -> list[str]:
    """What is wrong with the plan on disk, in words the session can act on."""
    problems: list[str] = []
    head = _git(snap.top, "rev-parse", "--verify", "-q", "HEAD").strip()
    if head != snap.head:
        problems.append(f"you made a commit. Undo it (git reset --soft {snap.head[:12]}), keeping the changes "
                        "in the working tree: phasekit leaves the commit to the person.")
    other = sorted(f for f in _changed(snap.top) - snap.allowed if not _in_log_dir(cfg, snap.top, f))
    if other:
        problems.append(f"these files must not change; put them back as they were: {', '.join(other)}")
    try:
        fresh = config_module.load_config(cfg.config_path)
    except config_module.ConfigError as exc:
        return [*problems, f"phasekit.json cannot be used: {exc}"]
    errors = [f for f in plan_module.lint_plan(fresh) if f.level == "error"]
    if errors:
        listed = "\n".join(f"    {f.where}: {f.message}" for f in errors[:30])
        problems.append(f"`phasekit lint` finds {len(errors)} error(s):\n{listed}")
    lost = sorted(snap.ticked - _ticked(fresh.plan))
    if lost:
        problems.append(f"these ledger rows were ticked and are not any more: {', '.join(lost)}")
    try:
        lines = plan_module.read_lines(fresh.plan)
    except OSError:
        return [*problems, f"the plan {fresh.plan} cannot be read"]
    for issue in issues:
        if not coverage(lines, [issue])[issue.id]:
            what = ", ".join(x for x in (issue.severity, issue.place) if x)
            problems.append(f"issue {issue.id}{f' ({what})' if what else ''} is quoted in no task and in no "
                            "\"Not planned\" list")
    return problems


# ---------------------------------------------------------------------------
# The prompt and the session
# ---------------------------------------------------------------------------

def report_prompt(cfg: Config, report: str, issues: list[Issue], text: str | None, root: Path) -> str:
    template = (root / "templates" / "DRAFT-REPORT.md").read_bytes().decode("utf-8-sig")
    listed = "\n".join(
        f"- `{i.id}`" + (f" ({', '.join(x for x in (i.severity, i.place) if x)})" if i.severity or i.place else "")
        for i in issues)
    seed = f"\nWhat the person adds, in their own words:\n{text.strip()}\n" if text else ""
    values = {
        "{{MARKER}}": MARKER, "{{PROJECT}}": cfg.config_dir, "{{REPORT}}": report, "{{PHASEKIT}}": str(root),
        "{{PHASEKIT_CMD}}": "phasekit", "{{TODAY}}": datetime.now().strftime("%Y-%m-%d"),
        "{{PLAN}}": cfg.plan, "{{PROMPTS}}": cfg.prompts, "{{RULES}}": os.path.join(cfg.config_dir, RULES_FILE),
        "{{CONFIG}}": cfg.config_path, "{{ISSUES}}": listed, "{{COUNT}}": str(len(issues)), "{{SEED}}": seed,
    }
    for key, value in values.items():
        template = template.replace(key, value)
    return template


def fix_prompt(problems: list[str]) -> str:
    return (f"{FIX_MARKER} Fix every one, in the same files and under the same rules, then run "
            "`phasekit lint` again:\n\n" + "\n".join(f"- {p}" for p in problems) + "\n")


def run_report_draft(file: str, wanted: str | None, text: str | None, *, config: str | None, model: str | None,
                     effort: str | None, dry_run: bool, root: Path) -> int:
    from phasekit import limits, streams
    from phasekit import prompt as prompt_module

    try:
        cfg = config_module.load_config(config)
    except config_module.ConfigError as exc:
        raise DraftError(f"{exc}\nA plan is written into a project: run  phasekit init  first.") from exc
    report, index = read_report(file)
    issues = select_issues(index, wanted)
    cfg = dataclasses.replace(cfg, model=model or "opus", effort=effort or "xhigh")
    prompt = report_prompt(cfg, report, issues, text, root)

    write_host("")
    write_host(f"  Report: {report}")
    write_host(f"  Issues to cover: {len(issues)}  ({', '.join(i.id for i in issues[:12])}"
               f"{', ...' if len(issues) > 12 else ''})")
    if dry_run:
        write_host("\n--- prompt ---\n" + prompt)
        return 0

    snap = take_snapshot(cfg)
    os.makedirs(cfg.log_dir, exist_ok=True)
    log = join_path(cfg.log_dir, f"draft-{datetime.now():%Y%m%d-%H%M%S}.log")
    session_file = join_path(cfg.log_dir, "draft.session")
    common = prompt_module.common_args(cfg)
    write_host(f"  {ps_str(cfg.model)} / {ps_str(cfg.effort)} writes the plan; nothing is committed.")
    write_host(f"  Log: {log}")
    os.chdir(cfg.working_dir)

    args = ["-p", prompt, *common]
    problems: list[str] = []
    for round_number in range(1, ROUNDS + 1):
        streams.STATE.session_id = None if round_number == 1 else streams.STATE.session_id
        code = limits.invoke_agent_with_limit_retry(cfg, "draft", args, log, session_file, common)
        problems = plan_problems(cfg, issues, snap)
        if code != 0:
            problems.insert(0, f"the session ended with exit code {code}")
        if not problems:
            break
        write_host("")
        write_host(f"  Round {round_number}: {len(problems)} problem(s) with the plan")
        for problem in problems[:10]:
            write_host(f"    - {problem.splitlines()[0]}")
        if round_number < ROUNDS:
            session = streams.STATE.session_id
            message = fix_prompt(problems)
            args = (prompt_module.resumed_command(prompt_module.resume_args(session), message, common) if session
                    else ["-p", prompt + "\n\n" + message, *common])

    write_host("")
    if problems:
        write_host(f"  The plan does not pass the checks after {ROUNDS} rounds. Nothing is committed; fix it by hand")
        write_host("  or run  phasekit draft  again with the same -File: it continues from the files on disk.")
        write_host("")
        return 1
    lines = plan_module.read_lines(cfg.plan)
    where = coverage(lines, issues)
    tasks = sorted({w for w in where.values() if w.startswith("task ")})
    excluded = [i for i, w in where.items() if w == "not planned"]
    write_host(f"  The plan covers all {len(issues)} issue(s): in {len(tasks)} task(s)"
               + (f", {len(excluded)} not planned ({', '.join(excluded)})" if excluded else "") + ".")
    write_host("  Nothing is committed. Read it, then:")
    files = sorted(f for f in _changed(snap.top) & snap.allowed)
    write_host(f"    git add {' '.join(files)}" if files else "    git add PLAN.md")
    write_host('    git commit -m "docs(plan): plan the fixes of the report"')
    write_host("")
    return 0
