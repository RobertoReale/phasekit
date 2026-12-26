"""
The plan, the ledger and the prompts: what phasekit reads out of PLAN.md and PROMPTS.md, and
the lint that checks them.

The port of Read-PhasePrompt, Get-PlanSectionText, Get-TextFingerprint, Get-GatesFingerprint,
Get-GateFingerprint, Get-LedgerLabels, Get-PlanOutline, Get-PlanReferenceFindings and
Test-PlanLint (legacy/pwsh/lib/PhaseKit.ps1), and of the renderers behind `phasekit steps` (Show-Steps,
Get-StepMark, Split-Wrapped, Limit-Text in legacy/pwsh/bin/phasekit.ps1).

PowerShell's reading is kept where it shows: `-match` and `-eq` are case-insensitive, and so is
a hashtable's key (`### a.1` and `### A.1` are one target), which CaseInsensitiveDict mirrors.
"""

from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import subprocess
from collections.abc import Iterable, Iterator, Mapping, MutableMapping
from dataclasses import dataclass, field
from typing import Any, TypeVar

from phasekit.config import Config, _is_rooted, ps_str, ps_truthy
from phasekit.models import SequenceEntry, SequenceError, agent_backend, agy_executable, auto_sequence

V = TypeVar("V")

_I = re.IGNORECASE


class CaseInsensitiveDict(MutableMapping[str, V]):
    """A PowerShell hashtable with string keys: case-insensitive, the first spelling kept."""

    def __init__(self, initial: Mapping[str, V] | Iterable[tuple[str, V]] | None = None) -> None:
        self._data: dict[str, tuple[str, V]] = {}
        if initial is not None:
            self.update(initial)

    @staticmethod
    def _fold(key: str) -> str:
        return key.casefold()

    def __getitem__(self, key: str) -> V:
        return self._data[self._fold(key)][1]

    def __setitem__(self, key: str, value: V) -> None:
        folded = self._fold(key)
        old = self._data.get(folded)
        self._data[folded] = (old[0] if old else key, value)

    def __delitem__(self, key: str) -> None:
        del self._data[self._fold(key)]

    def __iter__(self) -> Iterator[str]:
        return (spelled for spelled, _ in self._data.values())

    def __len__(self) -> int:
        return len(self._data)

    def __contains__(self, key: object) -> bool:
        return isinstance(key, str) and self._fold(key) in self._data

    def copy(self) -> CaseInsensitiveDict[V]:
        out: CaseInsensitiveDict[V] = CaseInsensitiveDict()
        out._data = dict(self._data)
        return out

    def __repr__(self) -> str:
        return f"{type(self).__name__}({dict(self.items())!r})"


# ---------------------------------------------------------------------------
# Reading files as Get-Content does
# ---------------------------------------------------------------------------

def read_lines(path: str | os.PathLike[str]) -> list[str]:
    """
    Get-Content -LiteralPath: the lines of a text file, without their line ends and without
    an empty last line after a final newline. UTF-8 unless a byte-order mark says otherwise.
    """
    with open(path, "rb") as handle:
        data = handle.read()
    if data.startswith(b"\xef\xbb\xbf"):
        text = data[3:].decode("utf-8", errors="replace")
    elif data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16", errors="replace")
    else:
        text = data.decode("utf-8", errors="replace")
    if not text:
        return []
    lines = re.split(r"\r\n|\r|\n", text)
    if lines[-1] == "":
        lines.pop()
    return lines


_TAIL_CHUNK = 65536


def tail_lines(path: str | os.PathLike[str], count: int) -> list[str]:
    """
    Read the last `count` lines of a file by seeking backward from EOF, matching
    `read_lines(path)[-count:]` without loading multi-MB files into memory.
    """
    if count <= 0:
        with open(path, "rb"):
            return []
    with open(path, "rb") as handle:
        handle.seek(0, os.SEEK_END)
        size = handle.tell()
        if size == 0:
            return []
        if size >= 2:
            handle.seek(0)
            head = handle.read(2)
            if head in (b"\xff\xfe", b"\xfe\xff"):
                return read_lines(path)[-count:]
        pos = size
        chunks: list[bytes] = []
        nl_count = 0
        while pos > 0 and nl_count <= count:
            next_pos = max(0, pos - _TAIL_CHUNK)
            handle.seek(next_pos)
            buf = handle.read(pos - next_pos)
            chunks.append(buf)
            nl_count += buf.count(b"\n")
            pos = next_pos
    raw = b"".join(reversed(chunks))
    if pos > 0:
        first_nl = raw.find(b"\n")
        if first_nl >= 0:
            raw = raw[first_nl + 1:]
        text = raw.decode("utf-8", errors="replace")
    elif raw.startswith(b"\xef\xbb\xbf"):
        text = raw[3:].decode("utf-8", errors="replace")
    else:
        text = raw.decode("utf-8", errors="replace")
    if not text:
        return []
    lines = re.split(r"\r\n|\r|\n", text)
    if lines[-1] == "":
        lines.pop()
    return lines[-count:]


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

def _read_phase_prompt_lines(lines: list[str], phase: str) -> str | None:
    heading = re.compile(r"^##\s+(Phase\s+)?" + re.escape(phase) + r"(?=$|\s|[:\u2014\u2013-])", _I)
    start = next((i for i, line in enumerate(lines) if heading.search(line)), -1)
    if start < 0:
        return None

    in_fence = False
    body: list[str] = []
    for line in lines[start + 1:]:
        if not in_fence and re.search(r"^##\s", line):
            break
        if re.search(r"^\s*```", line):
            if in_fence:
                break
            in_fence = True
            continue
        if in_fence:
            body.append(line)
    if not body:
        return None
    return "\n".join(body).strip()


def read_phase_prompt(prompts_file: str, phase: str) -> str | None:
    """
    Read-PhasePrompt: the first fenced block after `## Phase <phase>` (or `## <phase>`),
    trimmed; None when there is no heading or no block before the next `##` heading.
    """
    if not os.path.exists(prompts_file):
        raise FileNotFoundError(f"Prompts file not found: {prompts_file}")
    return _read_phase_prompt_lines(read_lines(prompts_file), phase)


# ---------------------------------------------------------------------------
# Fingerprints
# ---------------------------------------------------------------------------

def to_json_compressed(value: Any) -> str:
    """ConvertTo-Json -Compress of a value read from JSON: keys in order, non-ASCII kept."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def text_fingerprint(text: str | None) -> str:
    """Get-TextFingerprint: the first 8 bytes of the text's SHA-256, in hex."""
    return hashlib.sha256((text or "").encode("utf-8")).digest()[:8].hex()


def gates_fingerprint(config: Config) -> str:
    """
    Get-GatesFingerprint. `@($gates) | ConvertTo-Json` takes the gates one by one off the
    pipeline: no gates is no text at all, one gate is that gate, two or more are an array.
    """
    gates = list(config.gates)
    if not gates:
        return text_fingerprint("")
    return text_fingerprint(to_json_compressed(gates[0] if len(gates) == 1 else gates))


def gate_fingerprint(gate: Any) -> str:
    """Get-GateFingerprint: one gate, as it is written."""
    return text_fingerprint(to_json_compressed(gate))


# ---------------------------------------------------------------------------
# The ledger and the outline
# ---------------------------------------------------------------------------

# The dashes a heading may put between its key and its title: em, en and hyphen.
_DASHES = chr(0x2014) + chr(0x2013) + "-"
_LEDGER_LABEL = re.compile(r"^\s*- \[( |x)\]\s+(?P<target>\S+)\s+(?P<label>.+?)\s*$", _I)
_PHASE_HEADING = re.compile(
    rf"^##\s+(?:[\w]+\.\s*)?PHASE\s+(?P<keys>[^{_DASHES}]+?)\s*[{_DASHES}]+\s*(?P<title>.+?)\s*$", _I)
_TARGET_HEADING = re.compile(rf"^###\s+(?P<target>[A-Za-z0-9]+\.\d+)\s*[{_DASHES}]*\s*(?P<title>.*?)\s*$", _I)
_LEDGER_ROW = re.compile(r"^\s*- \[( |x|X)\]\s+(?P<id>[A-Za-z0-9]+\.\d+)\b", _I)
_SKIPPED_PARAGRAPH = (
    re.compile(r"^(\*\*)?(Files|Vincolo|Constraint|Acceptance|Scope)\b", _I),
    re.compile(r"^(?:[-+>|#]\s|\*\s|\|)", _I),
)


_OPEN_FENCE = re.compile(r"^ {0,3}(?:(`{3,})[^`]*|(~{3,}).*)$")


def _step_fence(line: str, fence: tuple[str, int] | None) -> tuple[str, int] | None:
    """Update active code-fence state `(char, length)` for one Markdown line."""
    if fence is None:
        m = _OPEN_FENCE.match(line)
        if not m:
            return None
        marker = m.group(1) or m.group(2)
        return (marker[0], len(marker))
    ch, length = fence
    if re.match(rf"^ {{0,3}}{re.escape(ch)}{{{length},}}[ \t]*$", line):
        return None
    return fence


def _iter_unfenced(lines: Iterable[str], start: int = 0) -> Iterator[tuple[int, str]]:
    """Yield `(index, line)` pairs outside Markdown fenced code blocks."""
    fence: tuple[str, int] | None = None
    for i, line in enumerate(lines, start=start):
        next_fence = _step_fence(line, fence)
        fenced = fence is not None or next_fence is not None
        fence = next_fence
        if not fenced:
            yield i, line


def ledger_labels(plan_lines: Iterable[str]) -> CaseInsensitiveDict[str]:
    """Get-LedgerLabels: target -> the label of its first ledger row."""
    labels: CaseInsensitiveDict[str] = CaseInsensitiveDict()
    for _, line in _iter_unfenced(plan_lines):
        m = _LEDGER_LABEL.search(line)
        if m and m["target"] not in labels:
            labels[m["target"]] = m["label"]
    return labels


@dataclass
class Target:
    """One `### <target> - <title>` section: line is 0-based, body runs to the next heading."""

    target: str
    title: str
    summary: str = ""
    line: int = 0
    body: list[str] = field(default_factory=list)


@dataclass
class Outline:
    """Get-PlanOutline: phase key -> title, target -> Target (in the order of the plan)."""

    phases: CaseInsensitiveDict[str]
    targets: CaseInsensitiveDict[Target]


def _summary(body: list[str]) -> str:
    """The opening paragraph of a section that is prose, as one line of up to 170 characters."""
    para: list[str] = []
    current: list[str] = []
    skip = False
    for b in [*body, ""]:
        trim = b.strip()
        if not trim:
            if not skip and current:
                para = list(current)
                break
            current.clear()
            skip = False
            continue
        if not current and any(p.search(trim) for p in _SKIPPED_PARAGRAPH):
            skip = True
        current.append(trim)
    if not para:
        return ""
    text = re.sub(r"\s+", " ", " ".join(para))
    text = text.replace("`", "").replace("**", "").replace("*", "")
    if len(text) <= 170:
        return text
    cuts = list(re.finditer(r"[.:;]\s", text[:170]))
    return text[:cuts[-1].start() + 1] if cuts else text[:170]


def plan_outline(plan_lines: Iterable[str]) -> Outline:
    """Get-PlanOutline: the plan read as a table of contents."""
    lines = list(plan_lines)
    phases: CaseInsensitiveDict[str] = CaseInsensitiveDict()
    targets: CaseInsensitiveDict[Target] = CaseInsensitiveDict()

    for i, line in _iter_unfenced(lines):
        m = _PHASE_HEADING.search(line)
        if m:
            for key in re.split(r"(?:\s+and\s+|\s*,\s*|\s*/\s*)", m["keys"], flags=_I):
                k = key.strip()
                if k:
                    phases[k] = m["title"]
            continue
        m = _TARGET_HEADING.search(line)
        if m and m["target"] not in targets:
            targets[m["target"]] = Target(target=m["target"], title=m["title"], line=i)

    for t in targets.values():
        start = t.line + 1
        end = next(
            (j for j, line in _iter_unfenced(lines[start:], start=start) if re.search(r"^#{1,3}\s", line)),
            len(lines),
        )
        t.body = lines[start:end]
        t.summary = _summary(t.body)

    return Outline(phases=phases, targets=targets)


def plan_section_text(config: Config, phase: str) -> str:
    """Get-PlanSectionText: one target's section, its heading included; "" when there is none."""
    if not os.path.exists(config.plan):
        return ""
    outline = plan_outline(read_lines(config.plan))
    if phase not in outline.targets:
        return ""
    t = outline.targets[phase]
    head = f"### {phase} - {t.title}" if t.title else f"### {phase}"
    return "\n".join([head, *t.body])


# ---------------------------------------------------------------------------
# The lint
# ---------------------------------------------------------------------------

@dataclass
class Finding:
    """One lint finding: level is "error" or "warning"."""

    level: str
    where: str
    message: str


def _error(where: str, message: str) -> Finding:
    return Finding("error", where, message)


def _warning(where: str, message: str) -> Finding:
    return Finding("warning", where, message)


CONFIG_WHERE = "phasekit.json"


def format_finding(level: str, where: str, message: str) -> str:
    """The line Write-LintFindings and Write-DoctorFindings print."""
    return f"  {level:<7}  {where:<24} {message}"


def _flat(values: Iterable[Any]) -> list[Any]:
    """@(...) over values that may themselves be arrays: one level unrolled."""
    out: list[Any] = []
    for v in values:
        out.extend(v if isinstance(v, list) else [v])
    return out


def _paragraph_refs(target: Target, label: re.Pattern[str]) -> list[tuple[str, int]]:
    """The backticked names after the label in each paragraph of a section, with their lines."""
    refs: list[tuple[str, int]] = []
    para: list[str] = []
    para_start = 0
    for k, text in enumerate([*target.body, ""]):
        if text.strip():
            if not para:
                para_start = k
            para.append(text)
            continue
        if not para:
            continue
        joined = "\n".join(para)
        para.clear()
        prose = re.sub(r"`[^`]*`", lambda s: " " * len(s.group(0)), joined)
        m = label.search(prose)
        if not m:
            continue
        start = m.end()
        for b in re.finditer(r"`([^`]+)`", joined[start:]):
            name = b.group(1).strip()
            if not name:
                continue
            offset = joined[:start + b.start()].count("\n")
            refs.append((name, target.line + 2 + para_start + offset))
    return refs


def _is_path(name: str) -> bool:
    return bool(re.search(r"[\\/]", name)) and not re.search(r"^\w+://", name) and not _is_rooted(name)


def _git(args: list[str]) -> tuple[int, list[str]]:
    """`& git @args 2>&1`: the exit code and the lines of both streams."""
    try:
        done = subprocess.run(["git", *args], capture_output=True, stdin=subprocess.DEVNULL, check=False)
    except OSError as exc:
        return 2, [str(exc)]
    text = done.stdout.decode("utf-8", errors="replace") + done.stderr.decode("utf-8", errors="replace")
    return done.returncode, text.splitlines()


def plan_reference_findings(config: Config, outline: Outline, task_ids: Iterable[str], plan_name: str) -> list[Finding]:
    """Get-PlanReferenceFindings: the cited paths that do not exist, the cited names git grep cannot find."""
    label = config.plan_reference_label.strip().rstrip(":").strip()
    if not label:
        return []
    label_pattern = re.compile(r"(?i)(?<![\w-])" + re.escape(label) + r"(?:,[^:`]*)?:")

    refs: list[tuple[str, str, int]] = []
    for task_id in task_ids:
        if task_id in outline.targets:
            refs += [(task_id, name, line) for name, line in _paragraph_refs(outline.targets[task_id], label_pattern)]
    if not refs:
        return []

    code_dir = config.code_dir
    # `$missing = @{}`: case-insensitive, so a name missing under one spelling marks every
    # spelling the plan cites it under, while `names` and `found` stay case-sensitive as in pwsh.
    missing: CaseInsensitiveDict[str] = CaseInsensitiveDict()
    for _, name, _ in refs:
        if _is_path(name):
            full = os.path.join(code_dir, name)
            there = bool(glob.glob(full)) if re.search(r"[*?]", name) else os.path.exists(full)
            if not there:
                missing[name] = "path"

    names = list(dict.fromkeys(name for _, name, _ in refs if not _is_path(name)))
    exclude: list[str] = []
    for f in (config.plan, config.prompts):
        if not f:
            continue
        try:
            rel = os.path.relpath(f, code_dir)
        except ValueError:  # another drive: GetRelativePath gives the path back, rooted
            continue
        if not _is_rooted(rel) and not rel.startswith(".."):
            exclude.append(":(exclude)" + rel.replace("\\", "/"))

    found: set[str] = set()
    failed: str | None = None
    for c in range(0, len(names), 50):
        chunk = names[c:c + 50]
        patterns = [arg for n in chunk for arg in ("-e", n)]
        code, lines = _git(["-C", code_dir, "grep", "-F", "-w", "-I", "-o", "-h", *patterns, "--", *exclude])
        if code > 1:
            failed = next((line for line in reversed(lines) if line.strip()), None)
            break
        found.update(line.strip() for line in lines)

    out: list[Finding] = []
    if failed:
        out.append(_warning(plan_name, "the names the tasks cite as references were not checked: "
                                       f"git grep failed in {code_dir}: {failed}"))
    else:
        for n in names:
            if n in found:
                continue
            code, _ = _git(["-C", code_dir, "grep", "-q", "-F", "-w", "-I", "-e", n, "--", *exclude])
            if code != 0:
                missing[n] = "name"

    for task_id, name, line in refs:
        if name not in missing:
            continue
        what = (f"{name}, which does not exist in {code_dir}" if missing[name] == "path"
                else f"`{name}`, which git grep -F -w finds nowhere in {code_dir}")
        out.append(Finding("warning", f"{plan_name} line {line}",
                           f"task {task_id} cites {what} (fine only if an earlier task creates it)"))
    return out


def _has_label(body: list[str], label: str) -> bool:
    pattern = re.compile(r"(?i)^\s*(?:\*\*|__|#+\s*)?\s*" + re.escape(label) + r"\b")
    return any(pattern.search(line) for line in body)


def _structure_findings(lines: list[str], outline: Outline, labels: list[str], plan_name: str,
                        ledger: CaseInsensitiveDict[bool]) -> list[Finding]:
    """The headings, the ledger rows and the sections: what a plan needs to be walked at all."""
    out: list[Finding] = []
    headings: CaseInsensitiveDict[list[int]] = CaseInsensitiveDict()
    for i, line in _iter_unfenced(lines):
        m = _TARGET_HEADING.search(line)
        if m:
            headings.setdefault(m["target"], []).append(i + 1)
    for h, at in headings.items():
        if len(at) >= 2:
            out.append(_error(f"{plan_name} line {at[1]}",
                              f"### {h} is the heading of {len(at)} sections (lines {', '.join(map(str, at))}): "
                              f"only the first is read, so task {h} would get the text of line {at[0]}. "
                              "Renumber the others"))

    for i, line in _iter_unfenced(lines):
        m = _LEDGER_ROW.search(line)
        if m:
            if m["id"] in ledger:
                out.append(_error(f"{plan_name} line {i + 1}", f"ledger row {m['id']} appears twice"))
            else:
                ledger[m["id"]] = m.group(1) != " "
    if not ledger:
        out.append(_error(plan_name, 'no ledger rows ("- [ ] <id> <title>"): nothing records what is done'))

    for task_id in ledger:
        if task_id not in outline.targets:
            out.append(_error(plan_name, f"ledger row {task_id} has no task section (### {task_id} - <title>): "
                                         "the agent would get no instructions"))
    # Test-PlanLint walks a hashtable here, in no stated order; the plan's order is kept.
    for task_id, t in outline.targets.items():
        if task_id in ledger:
            continue
        if labels and all(_has_label(t.body, label) for label in labels):
            out.append(_error(f"{plan_name} line {t.line + 1}",
                              f"task {task_id} has no ledger row (- [ ] {task_id} <title>): "
                              "nothing would record it as done"))
    for task_id in ledger:
        if task_id not in outline.targets:
            continue
        t = outline.targets[task_id]
        out += [_error(f"{plan_name} line {t.line + 1}", f"task {task_id} has no '{label}' section")
                for label in labels if not _has_label(t.body, label)]
    return out


_SECTION_LABEL = re.compile(r"^\s*(?:\*\*|__)(?P<label>[^*_]+?)[.:]?(?:\*\*|__)")
_ROUNDS = (r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+(?:\w+\s+){0,2}"
           r"(?:rounds?|tries|try|attempts?|iterations?|passes)\b")
_AFTER_ROUNDS = re.compile(rf"\bafter\s+(?:at most\s+|up to\s+)?{_ROUNDS}", _I)
_STOPS = re.compile(r"\b(?:stop|give up|giving up|report(?:ing)?)\b", _I)
_STOP_AND_REPORT = re.compile(r"\bstop and report\b", _I)
# A Done when that says what happens then: an "or" branch, or a word on the rounds themselves.
# A bare "or" is not one: "no blocker or major open".
_OTHER_BRANCH = re.compile(r"[,;]\s*or\b|\beither\b|\botherwise\b|\bunless\b|\bwhichever\b|"
                           r"\b(?:rounds?|tries|attempts?|iterations?)\b|\breport(?:s|ed)?\b", _I)


def _labelled_text(body: list[str], *labels: str) -> str:
    """The prose of the sections of a task that carry one of `labels`, as one line."""
    out: list[str] = []
    inside = False
    for _, line in _iter_unfenced(body):
        m = _SECTION_LABEL.match(line)
        if m:
            inside = any(m["label"].strip().casefold() == label.casefold() for label in labels)
        if inside:
            out.append(line)
    return re.sub(r"\s+", " ", " ".join(out))


def _give_up_clause(change: str) -> str:
    """The words with which a task's Change lets the agent stop without succeeding; "" when none do."""
    for sentence in re.split(r"(?<=[.!?])\s+", change):
        m = _STOP_AND_REPORT.search(sentence) or (_AFTER_ROUNDS.search(sentence) if _STOPS.search(sentence) else None)
        if m:
            return m.group(0)
    return ""


def _give_up_findings(outline: Outline, ledger: CaseInsensitiveDict[bool], plan_name: str) -> list[Finding]:
    """
    The tasks still to do whose Change allows giving up while their Done when has no branch for it:
    the agent stops as it was told, and the task's own condition is false (2026-12-24). It reads
    the English labels and words of templates/DRAFT.md, so a plan in another language gets none.
    """
    out: list[Finding] = []
    for task_id, ticked in ledger.items():
        if ticked or task_id not in outline.targets:
            continue
        t = outline.targets[task_id]
        done = _labelled_text(t.body, "Done when")
        clause = _give_up_clause(_labelled_text(t.body, "Change", "What to do"))
        if done and clause and not _OTHER_BRANCH.search(done):
            out.append(_warning(f"{plan_name} line {t.line + 1}",
                                f"task {task_id} may give up (\"{clause}\") but its 'Done when' does not say what "
                                "happens then: add an \"or\" branch to it, or have the task stop and ask"))
    return out


def _sequence_findings(config: Config, ledger: CaseInsensitiveDict[bool],
                       plan_name: str) -> tuple[list[Finding], list[SequenceEntry]]:
    """The sequence against the ledger and the prompts."""
    out: list[Finding] = []
    seq: list[SequenceEntry] = []
    if ps_truthy(config.auto_sequence):
        try:
            seq = auto_sequence(config)
        except SequenceError as exc:
            out.append(_error(CONFIG_WHERE, str(exc)))
    else:
        out.append(_warning(CONFIG_WHERE, "no autoSequence: `phasekit auto` has nothing to walk unless given -Targets"))

    prompts_lines = read_lines(config.prompts) if seq and os.path.exists(config.prompts) else None
    task_block_loaded = False
    task_block: str | None = None
    prompts_name = os.path.basename(config.prompts)
    seen: CaseInsensitiveDict[bool] = CaseInsensitiveDict()
    for s in seq:
        t = s.target
        if t in seen:
            out.append(_error(CONFIG_WHERE, f"autoSequence lists {t} twice"))
            continue
        seen[t] = True
        folded = t.casefold()
        if not any(k.casefold() == folded or k.casefold().startswith(folded + ".") for k in ledger):
            out.append(_error(CONFIG_WHERE, f"autoSequence names {t}, which has no ledger row in {plan_name}"))
        if prompts_lines is not None:
            block = _read_phase_prompt_lines(prompts_lines, t)
            if not block and "." in t:
                if not task_block_loaded:
                    task_block = _read_phase_prompt_lines(prompts_lines, "task")
                    task_block_loaded = True
                block = task_block
            if not block:
                out.append(_warning(prompts_name, f"no prompt block for {t} (neither '## Phase {t}' nor a generic "
                                                  "'## task'): it would get a bare pointer prompt"))
    if seq:
        for task_id, ticked in ledger.items():
            phase = re.sub(r"\.\d+$", "", task_id)
            if not ticked and task_id not in seen and phase not in seen:
                out.append(_error(CONFIG_WHERE, f"task {task_id} is not done and autoSequence never reaches it"))
    return out, seq


def _agy_findings(config: Config, seq: list[SequenceEntry]) -> list[Finding]:
    """The agy models, when agy is not installed."""
    def bare(value: Any) -> str:
        return re.sub(r"/.*$", "", ps_str(value))

    models = _flat([config.model, config.review_models, *(s.model for s in seq)])
    models += [bare(m) for m in config.fix_rounds] + [bare(m) for m in config.limit_fallback]
    if config.tiers:
        models += [bare(m) for m in config.tiers.values()]
    agy = list(dict.fromkeys(ps_str(m) for m in models if ps_truthy(m) and agent_backend(ps_str(m)) == "agy"))
    if agy and not agy_executable():
        return [_error(CONFIG_WHERE, f"{', '.join(agy)} need the Antigravity CLI (agy), which is not installed: "
                                     "https://antigravity.google/docs/getting-started?tab=cli")]
    return []


def _gate_findings(config: Config) -> list[Finding]:
    out: list[Finding] = []
    gates = [g for g in config.gates if ps_truthy(g)]
    if not gates:
        out.append(_warning(CONFIG_WHERE, "no gates: nothing checks the work before a merge"))
    for g in gates:
        given = g if isinstance(g, dict) else {}
        name, run, cwd = ps_str(given.get("name")), ps_str(given.get("run")), given.get("cwd")
        if not ps_truthy(given.get("name")) or not ps_truthy(given.get("run")):
            out.append(_error(CONFIG_WHERE, f"a gate has no name or no run command: {to_json_compressed(g)}"))
            continue
        if re.search(r"^\s*echo\s+replace me\s*$", run, _I):
            out.append(_error(CONFIG_WHERE, f"gate '{name}' is still the template's placeholder"))
        if ps_truthy(cwd) and not os.path.exists(os.path.join(config.config_dir, ps_str(cwd))):
            out.append(_warning(CONFIG_WHERE, f"gate '{name}' runs in {ps_str(cwd)}, which does not exist yet"))
    return out


def _date_format_findings(config: Config) -> list[Finding]:
    fmt = ps_str(config.date_format)
    if fmt and "mm" in fmt and "HH" not in fmt and "MM" not in fmt:
        return [_warning(
            CONFIG_WHERE,
            f"dateFormat '{fmt}' uses 'mm' without 'HH' or 'MM' - did you mean 'MM' for month? 'mm' means minutes",
        )]
    return []


def lint_plan(config: Config) -> list[Finding]:
    """Test-PlanLint: the plan, the sequence, the models and the gates, checked without a model."""
    plan_name = os.path.basename(config.plan)
    if not os.path.exists(config.plan):
        return [_error(plan_name, f"the plan file does not exist: {config.plan}")]
    out: list[Finding] = []
    if not os.path.exists(config.prompts):
        out.append(_error(os.path.basename(config.prompts), f"the prompts file does not exist: {config.prompts}"))

    lines = read_lines(config.plan)
    outline = plan_outline(lines)
    labels = [label for label in config.plan_sections if label]
    ledger: CaseInsensitiveDict[bool] = CaseInsensitiveDict()
    out += _structure_findings(lines, outline, labels, plan_name, ledger)
    out += _give_up_findings(outline, ledger, plan_name)
    out += plan_reference_findings(config, outline, list(ledger), plan_name)
    sequence_findings, seq = _sequence_findings(config, ledger, plan_name)
    out += sequence_findings
    out += _agy_findings(config, seq)
    out += _gate_findings(config)
    out += _date_format_findings(config)
    out += [_warning(CONFIG_WHERE, w) for w in config.key_warnings]
    return out


def count_ledger_tasks(plan: str) -> int:
    """The ledger rows Invoke-Lint counts; a plan that cannot be read has none."""
    try:
        lines = read_lines(plan)
    except OSError:
        return 0
    return sum(1 for line in lines if _LEDGER_ROW.search(line))


# ---------------------------------------------------------------------------
# `phasekit steps`: the renderers (the frame they draw is Get-DashboardFrame, PLAN.md 3.11)
# ---------------------------------------------------------------------------

@dataclass
class StepRow:
    target: str
    state: str
    label: str
    about: str = ""
    note: str = ""


@dataclass
class PhaseProgress:
    phase: str
    title: str
    done: int
    total: int


@dataclass
class StepsFrame:
    """What Show-Steps reads of a dashboard frame."""

    name: str
    rows: list[StepRow]
    phases: list[PhaseProgress]
    outline: Outline


def step_mark(state: str) -> str:
    """Get-StepMark: one character for a state."""
    return {"done": "x", "running": ">", "merging": ">", "stalled": "!"}.get(state.lower(), " ")


def split_wrapped(text: str, width: int) -> list[str]:
    """Split-Wrapped: the words of a text, in lines of up to width characters."""
    out: list[str] = []
    line = ""
    for word in re.split(r"\s+", text):
        if not word:
            continue
        if line and len(line) + 1 + len(word) > width:
            out.append(line)
            line = word
        else:
            line = f"{line} {word}" if line else word
    if line:
        out.append(line)
    return out


def limit_text(text: str | None, width: int) -> str:
    """Limit-Text: a text cut to width characters, an ellipsis marking the cut."""
    if not text:
        return ""
    if len(text) <= width:
        return text
    return text[:max(1, width - 1)] + "…"


def _phase_of(target: str) -> str:
    return target.split(".")[0]


def show_steps(frame: StepsFrame, only: str | None = None) -> str:
    """Show-Steps: the sequence written out, or one phase of it, or one target in full."""
    rows = list(frame.rows)
    if only:
        wanted = only.casefold()
        rows = [r for r in rows if r.target.casefold() == wanted or _phase_of(r.target).casefold() == wanted]
        if not rows:
            return (f"\n  Nothing in the sequence matches '{only}'.\n"
                    "  Try a phase (G) or a target (G.2), or run  phasekit steps  for all of them.\n\n")

    out = ["", f"  phasekit  {frame.name} — the plan, step by step", ""]
    if only and "." in only and len(rows) == 1:
        row = rows[0]
        t = frame.outline.targets.get(row.target)
        out += [f"  {row.target}  {t.title if t else row.label}", f"  {row.state}", ""]
        if t:
            body = list(t.body)
            while body and not body[0].strip():
                body.pop(0)
            while body and not body[-1].strip():
                body.pop()
            out += [f"  {line}" for line in body]
        else:
            out.append("  The plan has no section for this target — it is in the sequence but not written up.")
        out.append("")
        return "\n".join(out) + "\n"

    seen: set[str] = set()
    for row in rows:
        key = _phase_of(row.target)
        folded_key = key.casefold()
        if folded_key not in seen:
            seen.add(folded_key)
            ph = next((p for p in frame.phases if p.phase.casefold() == folded_key), None)
            title = ph.title if ph and ph.title else ""
            out.append("")
            head = f"  PHASE {key}  {title}"
            if ph:
                pad = max(1, 66 - 8 - len(key) - len(title))
                head += " " * pad + f"{ph.done}/{ph.total}"
            out.append(head)
        out.append(f"    [{step_mark(row.state)}] {row.target:<6}{limit_text(row.label, 64)}")
        if row.state.lower() != "done" and row.about:
            out += [f"           {chunk}" for chunk in split_wrapped(row.about, 62)]
        if row.note:
            for n, chunk in enumerate(split_wrapped(row.note, 56)):
                out.append(f"           {'note: ' if n == 0 else '      '}{chunk}")

    out += ["", "  [x] landed   [>] running   [!] quiet   [ ] not started",
            "  One target in full:  phasekit steps G.2", ""]
    return "\n".join(out) + "\n"
