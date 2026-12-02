"""
The lessons store (lib/PhaseKit.ps1, "Lessons"): what earlier agents learned the hard way, kept
in <logDir>/lessons.json, scored up and down by later agents and retired at zero or over the cap.

Every target is a fresh conversation, so what an agent learned died with it. The agent ends its
final message with a LESSONS block, phasekit applies it here, and the next prompt lists what is
kept (lessons_note). The store is edited one operation at a time and never rewritten whole.

The store is shared with the pwsh implementation, byte for byte: the same JSON, the same lock
file. A pwsh and a Python writer serialise on lessons.json.lock, which .NET opens with
FileShare.None: on Windows that open fails while any other handle is open, and a Python writer
holds an open handle with byte 0 locked (msvcrt) so that two Python writers exclude each other
too; elsewhere .NET emulates FileShare.None with an exclusive flock, which is what Python takes.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from phasekit.config import Config, ConfigError, _to_int, ps_str, ps_truthy
from phasekit.gates import write_auto_progress, write_host
from phasekit.plan import text_fingerprint

LESSON_OPS = ("ADD", "CONFIRM", "WRONG", "EDIT")
LESSON_LIMITS = {"when": 200, "lesson": 400, "evidence": 300}

LOCK_TIMEOUT = 10.0
LOCK_RETRY = 0.2


class LessonsError(Exception):
    """What pwsh throws out of the lessons code: the message is the whole report."""


# ---------------------------------------------------------------------------
# .NET strings
# ---------------------------------------------------------------------------

# char.IsWhiteSpace: the separators (Zs, Zl, Zp), \t to \r, and U+0085. str.strip() would also
# take \x1c-\x1f, which String.Trim() keeps.
_NET_WS = "".join(
    chr(c) for c in range(0x10000)
    if 0x09 <= c <= 0x0D or c == 0x85 or unicodedata.category(chr(c)) in ("Zs", "Zl", "Zp")
)
_S = "[" + re.escape(_NET_WS) + "]"  # .NET's \s


def net_trim(text: str) -> str:
    """String.Trim()."""
    return text.strip(_NET_WS)


def net_len(text: str) -> int:
    """String.Length: UTF-16 code units, so a character outside the BMP counts twice."""
    return len(text) + sum(1 for c in text if ord(c) > 0xFFFF)


def lower_invariant(text: str) -> str:
    """
    ToLowerInvariant: the simple mapping, one character to one. Python's lower() maps U+0130
    to two characters and a final sigma to ς, which .NET does not.
    """
    return "".join("i" if c == chr(0x130) else (c.lower() if len(c.lower()) == 1 else c) for c in text)


def ieq(a: Any, b: Any) -> bool:
    """PowerShell's -eq between two strings: case-insensitive."""
    return lower_invariant(ps_str(a)) == lower_invariant(ps_str(b))


def ps_array(value: Any) -> list[Any]:
    """@($value): a list stays one, anything else is one element. @($null) is one null."""
    return list(value) if isinstance(value, list) else [value]


def ps_contains(items: Any, value: str) -> bool:
    """@($items) -contains $value: case-insensitive for strings."""
    return any(x is not None and ieq(x, value) for x in ps_array(items))


def ps_ljust(value: Any, width: int) -> str:
    """'{0,-n}' -f $value: left-aligned in n UTF-16 code units."""
    text = ps_str(value)
    return text + " " * max(0, width - net_len(text))


def ps_int(value: Any) -> int:
    """[int] $value. What pwsh cannot convert throws there and raises LessonsError here."""
    try:
        return _to_int(value)
    except ConfigError as exc:
        raise LessonsError(str(exc)) from exc


# ---------------------------------------------------------------------------
# The store
# ---------------------------------------------------------------------------

def lessons_file(config: Config) -> Path:
    """Get-LessonsFile."""
    return Path(config.log_dir) / "lessons.json"


def new_lesson_store() -> dict[str, Any]:
    """New-LessonStore."""
    return {"version": 1, "nextId": 1, "lessons": [], "retired": [], "applied": []}


@dataclass
class ReadStore:
    ok: bool
    store: dict[str, Any] | None
    why: str = ""


def read_lesson_store(config: Config) -> ReadStore:
    """
    Read-LessonStore: the store, or a fresh one when there is none yet. A file that cannot be
    read is reported (ok False) and must never be overwritten: losing every lesson to a
    half-written file is worse than not learning one more.
    """
    file = lessons_file(config)
    if not file.exists():
        return ReadStore(True, new_lesson_store())
    try:
        raw = _read_text(file)
        if not net_trim(raw):
            return ReadStore(True, new_lesson_store())
        d = json.loads(raw)
        if not isinstance(d, dict) or "lessons" not in d:
            raise LessonsError("not a lessons file")
        store = new_lesson_store()
        for k in ("version", "nextId"):
            if k in d:
                store[k] = ps_int(d[k])
        for k in ("lessons", "retired", "applied"):
            if k in d and ps_truthy(d[k]):
                store[k] = ps_array(d[k])
        return ReadStore(True, store)
    except (OSError, ValueError, LessonsError) as exc:
        return ReadStore(False, None, f"{file} could not be read ({exc}); it was left untouched")


def _read_text(path: Path) -> str:
    """Get-Content -Raw: a byte order mark picks the encoding, UTF-8 otherwise."""
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    return data.decode("utf-8-sig", errors="replace")


# Newtonsoft, which ConvertTo-Json uses, escapes these three on top of what json.dumps escapes.
_JSON_EXTRA = {chr(c): json.dumps(chr(c), ensure_ascii=True)[1:-1] for c in (0x85, 0x2028, 0x2029)}


def to_json(value: Any) -> str:
    """ConvertTo-Json -Depth 8 | Set-Content: two-space indent, the platform's line breaks."""
    text = json.dumps(value, indent=2, ensure_ascii=False)
    for char, escape in _JSON_EXTRA.items():
        text = text.replace(char, escape)
    # json.dumps escapes every newline inside a string, so each "\n" left is a line break.
    return text.replace("\n", os.linesep) + os.linesep


def save_lesson_store(config: Config, store: dict[str, Any]) -> None:
    """
    Save-LessonStore: written to a temporary file and moved into place, so a reader never sees
    half a file and a crash mid-write leaves the previous version.
    """
    file = lessons_file(config)
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(f"{file}.{os.getpid()}.tmp")
    tmp.write_bytes(to_json(store).encode("utf-8", errors="replace"))
    # Windows refuses to replace a file another process has open, and a prompt being built
    # reads this one without the lock. That read takes milliseconds, so a few tries win.
    attempt = 1
    while True:
        try:
            os.replace(tmp, file)
            return
        except OSError:
            if attempt >= 5:
                with suppress(OSError):
                    tmp.unlink()
                raise
            time.sleep(0.1 * attempt)
            attempt += 1


# ---------------------------------------------------------------------------
# The lock
# ---------------------------------------------------------------------------

def _try_lock(path: Path) -> int | None:
    """The lock file open and locked, as a descriptor, or None while another process holds it."""
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o666)
    except OSError:
        return None  # Windows: pwsh has it open with FileShare.None
    try:
        if sys.platform == "win32":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return None
    return fd


def _unlock(fd: int) -> None:
    try:
        if sys.platform == "win32":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass
    finally:
        os.close(fd)


@contextmanager
def lesson_lock(config: Config) -> Iterator[None]:
    """
    Invoke-WithLessonLock: the runner and a person adding a lesson by hand may write at the
    same moment. The lock file serialises them, pwsh and Python alike; after ten seconds the
    caller gets an error rather than a lost update.
    """
    lock = Path(f"{lessons_file(config)}.lock")
    lock.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + LOCK_TIMEOUT
    while True:
        fd = _try_lock(lock)
        if fd is not None:
            break
        if time.monotonic() > deadline:
            raise LessonsError(f"the lessons file is locked by another process ({lock})")
        time.sleep(LOCK_RETRY)
    try:
        yield
    finally:
        _unlock(fd)


# ---------------------------------------------------------------------------
# The LESSONS block
# ---------------------------------------------------------------------------

_LESSONS_LINE = re.compile(rf"^{_S}*(?:#+{_S}*|\*\*)?[Ll][Ee][Ss][Ss][Oo][Nn][Ss]\b")
_OP_WITH_COLON = re.compile(rf"^(?P<op>[A-Za-z]+){_S}*(?P<id>[Ll]\d+)?{_S}*:{_S}*(?P<body>.*)$")
_OP_ID_ALONE = re.compile(rf"^(?P<op>[A-Za-z]+){_S}+(?P<id>[Ll]\d+){_S}*(?P<body>)$")
_BULLET = re.compile(rf"^[-*]{_S}+")
_BACKTICKS = re.compile(r"^`(.*)`$")
_NONE = re.compile(r"^[Nn][Oo][Nn][Ee]\.?$")
_WHEN = re.compile(rf"^[Ww][Hh][Ee][Nn]{_S}*:?{_S}*")
_EVIDENCE = re.compile(rf"^[Ee][Vv][Ii][Dd][Ee][Nn][Cc][Ee]{_S}*:?{_S}*")
# What agents write besides the exact format, and mean the same by (Python version): the id
# after the colon ("CONFIRM: L2 (why)", "WRONG: L3 - evidence"), and several lessons confirmed
# on one line ("CONFIRM: L4, L10, L11", "CONFIRM L4 and L10"). Seen in real runs, where each
# such line was refused and the confirmation lost.
_ID_LIST = rf"[Ll]\d+(?:{_S}*(?:,|;|&|\band\b){_S}*[Ll]\d+)*"
# What may stand between the id and the rest: a colon, a hyphen, an en dash or an em dash.
_AFTER_ID = "[:\\-" + chr(0x2013) + chr(0x2014) + "]?"
_CONFIRM_MANY = re.compile(rf"^(?P<op>[Cc][Oo][Nn][Ff][Ii][Rr][Mm]){_S}*:?{_S}*(?P<ids>{_ID_LIST})(?!\w)"
                           rf"{_S}*{_AFTER_ID}{_S}*(?P<body>.*)$")
_ID_FIRST = re.compile(rf"^(?P<id>[Ll]\d+)(?!\w){_S}*{_AFTER_ID}{_S}*(?P<body>.*)$")
_ONE_ID = re.compile(r"[Ll]\d+")


def _canonical_lines(line: str) -> list[str]:
    """
    A line in the exact format ("CONFIRM L4: why"), or the lines it means when the strict
    format would refuse it for want of an id that is there after all: written after the colon,
    or several ids for one CONFIRM. Any other line is returned as it is, to be judged as before.
    """
    strict = _OP_WITH_COLON.match(line) or _OP_ID_ALONE.match(line)
    if strict and strict["id"]:
        return [line]
    m = _CONFIRM_MANY.match(line)
    if m:
        note = net_trim(m["body"])
        ids = dict.fromkeys(i.upper() for i in _ONE_ID.findall(m["ids"]))
        return [f"CONFIRM {i}: {note}" if note else f"CONFIRM {i}" for i in ids]
    if strict and strict["op"].upper() in ("WRONG", "EDIT"):
        first = _ID_FIRST.match(net_trim(strict["body"]))
        if first:
            return [f"{strict['op'].upper()} {first['id'].upper()}: {net_trim(first['body'])}"]
    return [line]


def _lines(text: str) -> list[str]:
    return re.split(r"\r?\n", text)


def remove_lessons_block(text: str | None) -> str:
    """
    Remove-LessonsBlock: the text without its trailing LESSONS block, everything from the last
    line that reads LESSONS (as a heading, bold or plain) to the end.
    """
    if not text:
        return ""
    lines = _lines(text)
    for i in range(len(lines) - 1, -1, -1):
        if _LESSONS_LINE.search(lines[i]):
            if i == 0:
                return ""
            return "\n".join(lines[:i]).rstrip(_NET_WS)
    return text


@dataclass
class LessonOp:
    op: str
    id: str = ""
    note: str = ""
    when: str = ""
    lesson: str = ""
    evidence: str = ""


@dataclass
class Rejected:
    line: str
    why: str


@dataclass
class ParsedOps:
    ops: list[LessonOp] = field(default_factory=list)
    rejected: list[Rejected] = field(default_factory=list)
    found: bool = False


def parse_lesson_ops(text: str | None) -> ParsedOps:
    """
    ConvertFrom-LessonOps: the operations in the LESSONS block that ends an agent's final
    message. Only the last block counts: an earlier one is usually the agent quoting the
    format. Returns the valid operations and the rejected lines, each with its reason.
    """
    result = ParsedOps()
    if not text:
        return result
    lines = _lines(text)
    start = next((i for i in range(len(lines) - 1, -1, -1) if _LESSONS_LINE.search(lines[i])), -1)
    if start < 0:
        return result
    result.found = True
    for line in lines[start + 1:]:
        l = net_trim(line)  # noqa: E741 - the name of the original
        if not l or l.startswith("```"):
            continue
        l = _BACKTICKS.sub(r"\1", _BULLET.sub("", l, count=1), count=1)  # noqa: E741
        if _NONE.match(l):
            continue
        for one in _canonical_lines(l):
            _parse_op_line(one, result, shown=l)
    return result


def _parse_op_line(line: str, result: ParsedOps, shown: str) -> None:
    """
    One operation line of a LESSONS block, onto `result`: an operation, or a refusal with its
    reason. A refusal quotes `shown`, the line as the agent wrote it.
    """
    # The colon may be left out after an id: "CONFIRM L1" alone says all a confirmation
    # needs to.
    m = _OP_WITH_COLON.match(line) or _OP_ID_ALONE.match(line)
    if not m:
        result.rejected.append(Rejected(shown, "not an operation (ADD, CONFIRM, WRONG, EDIT)"))
        return
    op = m["op"].upper()
    id_ = m["id"].upper() if m["id"] else ""
    body = net_trim(m["body"])
    why = ""
    if op not in LESSON_OPS:
        why = f"unknown operation '{op}'"
    elif op in ("CONFIRM", "WRONG", "EDIT") and not id_:
        why = f"{op} needs a lesson id, such as {op} L3"
    elif op == "ADD" and id_:
        why = "ADD takes no id; phasekit assigns one"
    elif op == "WRONG" and not body:
        why = "WRONG needs the evidence that the lesson is wrong"
    if why:
        result.rejected.append(Rejected(shown, why))
        return
    entry = LessonOp(op, id_, body)
    if op in ("ADD", "EDIT"):
        why = _fill_lesson(entry, body)
        if why:
            result.rejected.append(Rejected(shown, why))
            return
    result.ops.append(entry)


def _fill_lesson(entry: LessonOp, body: str) -> str:
    """The when, lesson and evidence of an ADD or EDIT, onto `entry`: why it is refused, or ''."""
    parts = [net_trim(p) for p in body.split("|")]
    if len(parts) != 3:
        return "needs three parts: when <condition> | <lesson> | evidence: <evidence>"
    entry.when = net_trim(_WHEN.sub("", parts[0], count=1))
    entry.lesson = parts[1]
    entry.evidence = net_trim(_EVIDENCE.sub("", parts[2], count=1))
    fields = {"when": entry.when, "lesson": entry.lesson, "evidence": entry.evidence}
    missing = [k for k, v in fields.items() if not v]
    if missing:
        return f"empty: {', '.join(missing)}"
    long = [f"{k} over {LESSON_LIMITS[k]} characters" for k, v in fields.items() if net_len(v) > LESSON_LIMITS[k]]
    return ", ".join(long)


# ---------------------------------------------------------------------------
# Applying operations
# ---------------------------------------------------------------------------

def lesson_key(text: Any) -> str:
    """
    Get-LessonKey: lower case, every run of what is not a letter or a decimal digit made one
    space. .NET's regex sees UTF-16, so a character outside the BMP is two surrogates, neither
    a letter.
    """
    out: list[str] = []
    gap = False
    for c in lower_invariant(ps_str(text)):
        if ord(c) <= 0xFFFF and (unicodedata.category(c).startswith("L") or unicodedata.category(c) == "Nd"):
            if gap:
                out.append(" ")
                gap = False
            out.append(c)
        else:
            gap = True
    if gap:
        out.append(" ")
    return net_trim("".join(out))


def _get(lesson: Any, key: str) -> Any:
    return lesson.get(key) if isinstance(lesson, dict) else None


def _append(items: Any, value: str) -> list[Any]:
    """@(@($items) + $value | Where-Object { $_ })."""
    return [x for x in [*ps_array(items), value] if ps_truthy(x)]


def rank_lessons(lessons: list[Any]) -> list[Any]:
    """
    The lessons best first: by score, then the newer first (Sort-Object, both descending).
    Sort-Object makes no promise between equals; this keeps the store's order.
    """
    return sorted(lessons, key=lambda x: (ps_int(_get(x, "score")), ps_str(_get(x, "added"))), reverse=True)


@dataclass
class Outcome:
    done: list[str] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)


def now_minute() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def update_lesson_store(store: dict[str, Any], ops: list[LessonOp], source: str, max_kept: int = 30) -> Outcome:
    """
    Update-LessonStore: applies operations to a store, in order, and returns what happened.

    - ADD starts a lesson at score 2. The same lesson worded the same way again is a
      confirmation of the first, not a second copy.
    - CONFIRM raises a lesson by 1, once per target, and never by the target that added it.
    - WRONG lowers it by 2, so one contradiction with evidence retires a new lesson.
    - EDIT rewrites it, keeping its id and score.
    - A lesson at 0 or below is retired, and so are the lowest when the list is over its cap.
    - The same operation from the same target is applied once, however often it is read.
    """
    outcome = Outcome()
    now = now_minute()
    lessons = [x for x in ps_array(store.get("lessons")) if ps_truthy(x)]
    retired = [x for x in ps_array(store.get("retired")) if ps_truthy(x)]
    applied = [ps_str(x) for x in ps_array(store.get("applied")) if ps_truthy(x)]

    def find(id_: str) -> Any:
        return next((x for x in lessons if ieq(_get(x, "id"), id_)), None)

    def retire(lesson: dict[str, Any], why: str) -> None:
        lessons.remove(lesson)
        lesson["retired"] = now
        lesson["why"] = why
        retired.append(lesson)

    for op in ops:
        key = text_fingerprint(f"{source}|{op.op}|{op.id}|{op.note}")
        if key in applied:
            continue
        if op.op == "ADD":
            wanted = lesson_key(op.lesson)
            same = next((x for x in lessons if lesson_key(_get(x, "lesson")) == wanted), None)
            if same is not None:
                if not ieq(same.get("from"), source) and not ps_contains(same.get("confirmedBy"), source):
                    same["score"] = min(10, ps_int(same.get("score")) + 1)
                    same["confirmedBy"] = _append(same.get("confirmedBy"), source)
                    outcome.done.append(f"{ps_str(same.get('id'))} added again by {source} - counted as a confirmation")
                else:
                    outcome.done.append(f"{ps_str(same.get('id'))} already known")
            else:
                id_ = f"L{ps_str(store['nextId'])}"
                store["nextId"] = ps_int(store["nextId"]) + 1
                lessons.append({"id": id_, "when": op.when, "lesson": op.lesson, "evidence": op.evidence,
                                "from": source, "added": now, "score": 2, "confirmedBy": [], "history": []})
                outcome.done.append(f"{id_} added")
        elif op.op == "CONFIRM":
            lesson = find(op.id)
            if lesson is None:
                outcome.refused.append(f"CONFIRM {op.id}: no such lesson")
            elif ieq(lesson.get("from"), source):
                outcome.refused.append(f"CONFIRM {op.id}: a target cannot confirm its own lesson")
            elif not ps_contains(lesson.get("confirmedBy"), source):
                lesson["score"] = min(10, ps_int(lesson.get("score")) + 1)
                lesson["confirmedBy"] = _append(lesson.get("confirmedBy"), source)
                outcome.done.append(f"{op.id} confirmed (score {lesson['score']})")
        elif op.op == "WRONG":
            lesson = find(op.id)
            if lesson is None:
                outcome.refused.append(f"WRONG {op.id}: no such lesson")
            else:
                lesson["score"] = ps_int(lesson.get("score")) - 2
                lesson["history"] = _append(lesson.get("history"), f"{now} {source} WRONG: {op.note}")
                if lesson["score"] <= 0:
                    retire(lesson, f"contradicted by {source}: {op.note}")
                    outcome.done.append(f"{op.id} retired as wrong")
                else:
                    outcome.done.append(f"{op.id} doubted (score {lesson['score']})")
        elif op.op == "EDIT":
            lesson = find(op.id)
            if lesson is None:
                outcome.refused.append(f"EDIT {op.id}: no such lesson")
            else:
                lesson["history"] = _append(
                    lesson.get("history"),
                    f"{now} {source} EDIT, was: when {ps_str(lesson.get('when'))} | {ps_str(lesson.get('lesson'))}")
                lesson["when"] = op.when
                lesson["lesson"] = op.lesson
                lesson["evidence"] = op.evidence
                outcome.done.append(f"{op.id} edited")
        applied.append(key)

    # Over the cap: the lowest score goes first, and between equals the oldest.
    for lesson in rank_lessons(lessons)[max(0, max_kept):]:
        retire(lesson, f"over the cap of {max_kept}")
        outcome.done.append(f"{ps_str(lesson.get('id'))} retired (over the cap)")

    store["lessons"] = lessons
    store["retired"] = retired[-100:]
    store["applied"] = applied[-500:]
    return outcome


# ---------------------------------------------------------------------------
# After a run, and in the prompt
# ---------------------------------------------------------------------------

def _log_tail(path: Path, count: int) -> str:
    """(Get-Content -Tail n) -join "`n"."""
    lines = re.split(r"\r\n|\r|\n", _read_text(path))
    if lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines[-count:])


def update_lessons_from_log(config: Config, phase: str, log_path: str | Path,
                            last_words: Callable[[str], str]) -> Outcome | None:
    """
    Update-LessonsFromLog: reads the LESSONS block at the end of the agent's last message in
    this log and applies it. Called after every agent run, whatever its outcome. Never raises:
    learning is a bonus and must not take a run down.

    `last_words` is Get-AgentLastWords -MaxChars 20000 -KeepLessons on a log tail; it reads the
    agents' streams, which a later task ports, and that task passes it in.
    """
    if not config.lessons:
        return None
    try:
        path = Path(log_path)
        if not path.exists():
            return None
        parsed = parse_lesson_ops(last_words(_log_tail(path, 600)))
        if not parsed.found:
            return None
        max_kept = config.lessons_max if config.lessons_max else 30
        with lesson_lock(config):
            read = read_lesson_store(config)
            if not read.ok or read.store is None:
                outcome = Outcome(refused=[read.why])
            else:
                outcome = update_lesson_store(read.store, parsed.ops, phase, max_kept)
                save_lesson_store(config, read.store)
        refused = outcome.refused + [f"'{r.line}': {r.why}" for r in parsed.rejected]
        for d in outcome.done:
            write_host(f"  lesson  {d}")
            write_auto_progress(f"{phase} : lesson {d}")
        for r in refused:
            write_host(f"  lesson refused  {r}")
            write_auto_progress(f"{phase} : lesson refused - {r}")
        return Outcome(outcome.done, refused)
    except Exception as exc:  # the original catches everything
        write_host(f"  lessons not updated: {exc}")
        return None


def format_lesson(lesson: dict[str, Any]) -> str:
    """Format-Lesson."""
    return (f"{ps_str(lesson.get('id'))} [score {ps_str(lesson.get('score'))}, from {ps_str(lesson.get('from'))}] "
            f"when {ps_str(lesson.get('when'))}: {ps_str(lesson.get('lesson'))} "
            f"(evidence: {ps_str(lesson.get('evidence'))})")


def lessons_note(config: Config) -> str:
    """
    Get-LessonsNote: the prompt section, the lessons kept so far, best first and within a
    character budget, and how to report new ones. Present whenever lessons are on, even with
    none kept yet, because the first agent is the one that starts the list.
    """
    if not config.lessons:
        return ""
    budget = config.lessons_max_chars if config.lessons_max_chars else 6000
    read = read_lesson_store(config)
    lines: list[str] = []
    if read.ok and read.store is not None:
        used = 0
        for lesson in rank_lessons([x for x in ps_array(read.store["lessons"]) if ps_truthy(x)]):
            text = "  " + format_lesson(lesson)
            if used + net_len(text) > budget:
                break
            lines.append(text)
            used += net_len(text) + 1
    listed = "\n".join(lines) if lines else "  (none yet)"
    return ("LESSONS FROM EARLIER TARGETS: what earlier agents on this project hit, checked and "
            "wrote down, ranked by how many later agents confirmed them. They are hints, not rules: "
            "the repository, the plan and the gates decide. A lesson never replaces running a gate or "
            "reproducing a failure, and never makes a red gate acceptable. If one does not match what "
            "you see, trust what you see.\n" + listed + "\n"
            "At the very end of your final message, after everything else, add a block whose first "
            "line is LESSONS, then one operation per line, or the single line NONE:\n"
            "  ADD: when <condition> | <what happens, and what to do about it> | "
            "evidence: <the test, command, log line or file that shows it>\n"
            "  CONFIRM L<n>: <how it saved you work in this target>\n"
            "  WRONG L<n>: <the evidence that it is wrong or out of date>\n"
            "  EDIT L<n>: when <condition> | <the corrected lesson> | evidence: <...>\n"
            "ADD a lesson only when it cost you real time, you verified it, and it would cost the "
            "next agent on this project the same: a trap in the tools, a flaky test and its exact "
            "signature, a command that behaves unexpectedly. Keep its condition: a lesson without its "
            "'when' turns into a wrong rule. Never add what the plan, the rules or the code already "
            "say, a decision about the product, or a guess. Limits: condition 200 characters, lesson "
            "400, evidence 300. Use WRONG, with evidence, for a lesson that misled you.\n\n")


# ---------------------------------------------------------------------------
# `phasekit lessons`
# ---------------------------------------------------------------------------

def _add(config: Config, text: str) -> int:
    parsed = parse_lesson_ops("LESSONS\nADD: " + net_trim(text))
    if not parsed.ops:
        for r in parsed.rejected:
            write_host(f"  Not added: {r.why}")
        return 1
    with lesson_lock(config):
        read = read_lesson_store(config)
        if not read.ok or read.store is None:
            raise LessonsError(read.why)
        outcome = update_lesson_store(read.store, parsed.ops, "owner", ps_int(config.lessons_max))
        save_lesson_store(config, read.store)
    for d in outcome.done:
        write_host(f"  {d}")
    for d in outcome.refused:
        write_host(f"  refused: {d}")
    return 0


def _drop(config: Config, item: str, text: str | None) -> int:
    id_ = item.upper()
    why = f"dropped by hand: {text}" if text else "dropped by hand"
    with lesson_lock(config):
        read = read_lesson_store(config)
        if not read.ok or read.store is None:
            raise LessonsError(read.why)
        store = read.store
        lesson = next((x for x in ps_array(store["lessons"]) if ps_truthy(x) and ieq(_get(x, "id"), id_)), None)
        if isinstance(lesson, dict):
            store["lessons"] = [x for x in ps_array(store["lessons"])
                                if ps_truthy(x) and not ieq(_get(x, "id"), id_)]
            lesson["retired"] = now_minute()
            lesson["why"] = why
            store["retired"] = [x for x in [*ps_array(store["retired"]), lesson] if ps_truthy(x)][-100:]
            save_lesson_store(config, store)
    if isinstance(lesson, dict):
        write_host(f"  {id_} retired.")
        return 0
    write_host(f"  No lesson {id_}.")
    return 1


def _list(config: Config) -> int:
    read = read_lesson_store(config)
    write_host("")
    if not read.ok or read.store is None:
        write_host(f"  {read.why}")
        return 1
    if not config.lessons:
        write_host('  Lessons are off ("lessons": false in phasekit.json): agents are not told them.')
    ranked = rank_lessons([x for x in ps_array(read.store["lessons"]) if ps_truthy(x)])
    if not ranked:
        write_host("  No lessons yet.")
    for lesson in ranked:
        write_host(f"  {ps_ljust(_get(lesson, 'id'), 4)} score {ps_ljust(_get(lesson, 'score'), 2)} "
                   f"from {ps_ljust(_get(lesson, 'from'), 8)} added {ps_str(_get(lesson, 'added'))}")
        write_host(f"       when {ps_str(_get(lesson, 'when'))}")
        write_host(f"       {ps_str(_get(lesson, 'lesson'))}")
        write_host(f"       evidence: {ps_str(_get(lesson, 'evidence'))}")
        confirmed = ps_array(_get(lesson, "confirmedBy"))
        if confirmed:
            write_host(f"       confirmed by: {', '.join(ps_str(x) for x in confirmed)}")
    write_host("")
    write_host(f"  {len(ranked)} kept (cap {config.lessons_max}), {len(ps_array(read.store['retired']))} retired.  "
               f"{lessons_file(config)}")
    write_host("")
    return 0


def run_lessons(config: Config, sub: str | None, item: str | None, text: str | None, file: str | None) -> int:
    """
    Invoke-Lessons: `phasekit lessons` lists what the agents learned, `add` records one by hand,
    `drop <id>` retires one. Hand-added lessons come from "owner" and follow the agents' rules.
    Raises LessonsError for what pwsh throws.
    """
    sub = sub.lower() if sub else "list"
    if sub == "add":
        if file:
            try:
                text = _read_text(Path(file))
            except OSError as exc:
                raise LessonsError(f"Cannot find path '{file}' because it does not exist.") from exc
        if not text:
            raise LessonsError(
                'What lesson? phasekit lessons add -Text "when <condition> | <lesson> | evidence: <what shows it>"'
            )
        return _add(config, text)
    if sub == "drop":
        if not item:
            raise LessonsError("Which lesson? e.g.  phasekit lessons drop L3")
        return _drop(config, item, text)
    return _list(config)
