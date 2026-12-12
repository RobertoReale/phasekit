"""
What an agent prints, as phasekit shows it: claude's stream-json and agy's events rendered
line by line, the log files they are kept in, and `phasekit logs [-Follow] [-Full]`.

The pwsh originals are Write-StreamLine and its helpers in legacy/pwsh/lib/PhaseKit.ps1, and New-LogPath,
Write-LogHeader, Get-NewestLog, Watch-Logs and Invoke-Logs in legacy/pwsh/bin/phasekit.ps1. The values
come from ConvertFrom-Json, so a property is read case-insensitively and missing is $null
(prompt._prop), a value is shown as pwsh's [string] shows it (`_s`), and a comparison is
case-insensitive (lessons.ieq).
"""

from __future__ import annotations

import codecs
import errno
import json
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from stat import S_ISREG
from typing import Any

from phasekit import usage
from phasekit.config import Config, atomic_write_bytes, ps_truthy
from phasekit.gates import join_path, write_host
from phasekit.git import safe_name
from phasekit.lessons import _JSON_EXTRA, _NET_WS, _S, ieq, lower_invariant, net_len, net_trim, ps_array
from phasekit.plan import read_lines, tail_lines
from phasekit.prompt import _has, _prop


class StreamError(Exception):
    """What pwsh stops the command with: a method called on $null, a value it cannot convert."""


# ---------------------------------------------------------------------------
# State that pwsh keeps in $script: variables
# ---------------------------------------------------------------------------

@dataclass
class StreamState:
    last_time: datetime | None = None  # $script:LastStreamTime, local
    full: bool = False  # $script:StreamFull
    log_path: str | None = None  # $script:StreamLogPath
    session_id: str | None = None  # $script:SessionId
    log_lines_lost: int = 0  # $script:LogLinesLost

    def reset(self) -> None:
        self.last_time = None
        self.full = False
        self.log_path = None
        self.session_id = None
        self.log_lines_lost = 0


STATE = StreamState()


def reset_stream_clock() -> None:
    """Reset-StreamClock: the next log starts with no stamp carried over from the last one."""
    STATE.last_time = None


# ---------------------------------------------------------------------------
# The clock
# ---------------------------------------------------------------------------

_INSTANT = re.compile(
    r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[T ](\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?)?"
    r"[ \t]*(Z|[+-]\d{2}(?::?\d{2})?)?$",
    re.IGNORECASE,
)


def parse_instant(text: str) -> datetime | None:
    """An ISO 8601 instant, aware; without an offset it is UTC (AssumeUniversal, ToLocalTime)."""
    m = _INSTANT.match(text)
    if not m:
        return None
    year, month, day, hour, minute, second, fraction, zone = m.groups()
    try:
        micro = int((fraction or "0")[:6].ljust(6, "0"))
        at = datetime(int(year), int(month), int(day), int(hour or 0), int(minute or 0), int(second or 0), micro)
        if not zone or zone.upper() == "Z":
            tz = timezone.utc
        else:
            digits = zone[1:].replace(":", "")
            offset = timedelta(hours=int(digits[:2]), minutes=int(digits[2:4] or 0))
            tz = timezone(-offset if zone[0] == "-" else offset)
    except ValueError:
        return None
    return at.replace(tzinfo=tz)


def local(at: datetime) -> datetime | None:
    """The instant as this machine's wall clock, naive like a pwsh [datetime]."""
    try:
        return at.astimezone().replace(tzinfo=None)
    except (OverflowError, OSError, ValueError):
        return None


def now() -> datetime:
    """Get-PhaseKitNow: the local time, or the instant PHASEKIT_NOW freezes it at."""
    frozen = os.environ.get("PHASEKIT_NOW")
    if frozen:
        at = parse_instant(net_trim(frozen))
        moment = local(at) if at is not None else None
        if moment is not None:
            return moment
    return datetime.now()


def _hms(at: datetime) -> str:
    return at.strftime("%H:%M:%S")


# ---------------------------------------------------------------------------
# Values as pwsh shows them
# ---------------------------------------------------------------------------

def _scalar(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, float):
        return usage.net_double(value)
    return str(value)


def _member(value: Any) -> str:
    """A value inside a list or an object's @{...} form: a list is its type name, an object empty."""
    if isinstance(value, list):
        return "System.Object[]"
    if isinstance(value, dict):
        return ""
    return _scalar(value)


def _s(value: Any) -> str:
    """[string] $value, or "$value": a list space-joined, an object as @{name=value; ...}."""
    if isinstance(value, list):
        return " ".join(_member(v) for v in value)
    if isinstance(value, dict):
        if not value:
            return ""
        return "@{" + "; ".join(f"{k}={_member(v)}" for k, v in value.items()) + "}"
    return _scalar(value)


def _items(value: Any) -> list[Any]:
    """foreach ($x in $value), or @($value): nothing for $null, a list's items, else the value."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


_TYPE_NAMES = {bool: "System.Boolean", int: "System.Int64", float: "System.Double", list: "System.Object[]",
               dict: "System.Management.Automation.PSCustomObject"}


def _trim(value: Any) -> str:
    """$value.Trim(), which stops the command on $null or on a value that is not a string."""
    if isinstance(value, str):
        return net_trim(value)
    if value is None:
        raise StreamError("You cannot call a method on a null-valued expression.")
    name = _TYPE_NAMES.get(type(value), "System.Object")
    raise StreamError(f"Method invocation failed because [{name}] does not contain a method named 'Trim'.")


def _utf16_head(text: str, count: int) -> str:
    """$text.Substring(0, $count): the first `count` UTF-16 code units."""
    data = text.encode("utf-16-le", "surrogatepass")
    return data[: 2 * count].decode("utf-16-le", "replace")


_WHITESPACE_RUN = re.compile(_S + "+")
_SURROGATE = re.compile("[\ud800-\udfff]")


def _squeeze(text: str) -> str:
    """-replace '\\s+', ' '."""
    return _WHITESPACE_RUN.sub(" ", text)


def _say(text: str) -> None:
    """Write-Host; a lone surrogate (a JSON "\\ud800") reaches the console as U+FFFD."""
    if _SURROGATE.search(text):
        text = text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
    write_host(text)


# ConvertTo-Json -Depth n -Compress, as Json.NET writes what ConvertFrom-Json read.
_DEPTH_WARNING = "WARNING: Resulting JSON is truncated as serialization has exceeded the set depth of {0}."


def _json_string(text: str) -> str:
    out = json.dumps(text, ensure_ascii=False)
    for char, escape in _JSON_EXTRA.items():
        out = out.replace(char, escape)
    return out


def _json_value(value: Any, level: int, depth: int, cut: list[bool]) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return usage.json_double(value)
    if isinstance(value, str):
        return _json_string(value)
    if level > depth:
        cut[0] = True
        return _json_string(_s(value))
    if isinstance(value, list):
        return "[" + ",".join(_json_value(v, level + 1, depth, cut) for v in value) + "]"
    if isinstance(value, dict):
        return "{" + ",".join(_json_string(str(k)) + ":" + _json_value(v, level + 1, depth, cut)
                              for k, v in value.items()) + "}"
    return _json_string(str(value))


def to_json_compressed(value: Any, depth: int) -> str | None:
    """
    `$value | ConvertTo-Json -Depth n -Compress`. The pipeline unrolls a list: an empty one
    gives no output at all, a one-item list is that item. Past the depth an object becomes
    its [string] form, with pwsh's warning about it.
    """
    if isinstance(value, list):
        if not value:
            return None
        if len(value) == 1:
            value = value[0]
    cut = [False]
    out = _json_value(value, 0, depth, cut)
    if cut[0]:
        _say(_DEPTH_WARNING.format(depth))
    return out


# ---------------------------------------------------------------------------
# Rendering one line of a stream
# ---------------------------------------------------------------------------

def format_stream_block(text: str, prefix: str = "      ", max_lines: int = 12, max_chars: int = 2000) -> list[str]:
    """Format-StreamBlock: a multi-line value indented under its event, cut to a few lines."""
    if not text:
        return []
    t = text.rstrip(_NET_WS)
    cut = False
    if net_len(t) > max_chars:
        t = _utf16_head(t, max_chars)
        cut = True
    lines = re.split(r"\r?\n", t)
    more = 0
    if len(lines) > max_lines:
        more = len(lines) - max_lines
        lines = lines[:max_lines]
    out = [prefix + line for line in lines]
    if more > 0:
        out.append(f"{prefix}... {more} more line(s)")
    elif cut:
        out.append(f"{prefix}... (cut)")
    return out


def write_stream_tool_use(time_text: str, tool: Any) -> None:
    """Write-StreamToolUse: a tool call in full, as `logs -Full` shows it."""
    i = _prop(tool, "input")
    name = _prop(tool, "name")
    head = f"{time_text}  -> {_s(name)}"
    body: list[str] = []
    key = lower_invariant(_s(name))
    if key in ("bash", "powershell"):
        if ps_truthy(_prop(i, "description")):
            head += f"  ({_s(_prop(i, 'description'))})"
        body = format_stream_block(_s(_prop(i, "command")), max_lines=20)
    elif key == "read":
        head += f" {_s(_prop(i, 'file_path'))}"
        if ps_truthy(_prop(i, "offset")) or ps_truthy(_prop(i, "limit")):
            head += f"  (from line {_s(_prop(i, 'offset'))}, {_s(_prop(i, 'limit'))} lines)"
    elif key == "edit":
        head += f" {_s(_prop(i, 'file_path'))}"
        body = (format_stream_block(_s(_prop(i, "old_string")), "      - ", 8)
                + format_stream_block(_s(_prop(i, "new_string")), "      + ", 8))
    elif key == "write":
        head += f" {_s(_prop(i, 'file_path'))}"
        body = format_stream_block(_s(_prop(i, "content")), "      + ", 8)
    elif key in ("grep", "glob"):
        head += f" {_s(_prop(i, 'pattern'))}"
        if ps_truthy(_prop(i, "path")):
            head += f"  in {_s(_prop(i, 'path'))}"
        if ps_truthy(_prop(i, "glob")):
            head += f"  ({_s(_prop(i, 'glob'))})"
    elif key == "todowrite":
        # `$i.todos | % {...}`: $null goes down the pipeline once, as one empty item.
        for todo in ps_array(_prop(i, "todos")):
            status = lower_invariant(_s(_prop(todo, "status")))
            mark = "[x]" if status == "completed" else "[>]" if status == "in_progress" else "[ ]"
            body.append(f"      {mark} {_s(_prop(todo, 'content'))}")
    else:
        text = to_json_compressed(i, 4) or ""
        if net_len(text) > 300:
            text = _utf16_head(text, 300) + "..."
        head += f" {text}"
    _say(head)
    for line in body:
        _say(line)


def write_stream_tool_result(result: Any) -> None:
    """Write-StreamToolResult: what a tool gave back, as `logs -Full` shows it."""
    content = _prop(result, "content")
    if isinstance(content, str):
        text = content
    else:
        parts: list[Any] = []
        for item in _items(content):
            if ieq(_prop(item, "type"), "text"):
                # `% { $_.text }`: a $null goes down the pipeline, a list goes item by item.
                text_value = _prop(item, "text")
                parts.extend([None] if text_value is None else _items(text_value))
        text = "\n".join(_s(p) for p in parts)
    if not text or not net_trim(text):
        _say("      | (no output)")
        return
    for line in format_stream_block(text, "      | ", 12):
        _say(line)


def _set_content(path: str, value: str) -> None:
    """Set-Content -Value: the value and a line break, UTF-8 without a BOM.

    Written whole or not at all: a stop mid-write must not leave the session file empty.
    """
    atomic_write_bytes(path, (value + os.linesep).encode("utf-8", errors="replace"))


def _stream_instant(value: Any) -> datetime | None:
    """([datetime] $value).ToLocalTime(), for the strings a stream stamps its events with."""
    if not isinstance(value, str):
        return None
    at = parse_instant(net_trim(value))
    return local(at) if at is not None else None


_DETAIL_FIELDS = {"bash": "command", "powershell": "command", "read": "file_path", "edit": "file_path",
                  "write": "file_path", "grep": "pattern", "glob": "pattern", "task": "description"}


def _cost(value: Any) -> str:
    """'  $' + [math]::Round($ev.total_cost_usd, 2)."""
    if not ps_truthy(value):
        return ""
    try:
        amount = float(value)
    except (TypeError, ValueError) as exc:
        raise StreamError(f'Cannot convert argument "a", with value: "{_s(value)}", for "Round" '
                          'to type "System.Double".') from exc
    return "  $" + usage.net_double(usage.round_even(amount, 2))


def write_stream_line(line: str, session_file: str | None = None) -> None:
    """Write-StreamLine: one line of claude's stream-json (or agy's events) as a person reads it."""
    if not re.match("^" + _S + r"*\{", line):
        if net_trim(line):
            _say(line)
        return
    try:
        ev = usage._json(line)
    except ValueError:
        return
    if not isinstance(ev, dict):
        return

    # Antigravity speaks its own shape: {"event": ...}. Claude's events have "type".
    if _has(ev, "event") and not _has(ev, "type"):
        write_agy_stream_event(ev, session_file)
        return

    # A result event carries no stamp: the last one the stream supplied dates it.
    if ps_truthy(_prop(ev, "timestamp")):
        at = _stream_instant(_prop(ev, "timestamp"))
        if at is not None:
            STATE.last_time = at
    t = _hms(STATE.last_time or now())

    session_id = _prop(ev, "session_id")
    if session_file and ps_truthy(session_id) and not ieq(session_id, STATE.session_id):
        STATE.session_id = _s(session_id)
        _set_content(session_file, _s(session_id))

    kind = lower_invariant(_s(_prop(ev, "type")))
    if kind == "system":
        _write_system_event(ev, t, session_id)
    elif kind == "assistant":
        for c in _items(_prop(_prop(ev, "message"), "content")):
            _write_assistant_content(c, t)
    elif kind == "user":
        if STATE.full:
            for c in _items(_prop(_prop(ev, "message"), "content")):
                if ps_truthy(c) and ieq(_prop(c, "type"), "tool_result"):
                    write_stream_tool_result(c)
    elif kind == "result":
        _write_result_event(ev, t)


def _write_system_event(ev: dict[str, Any], t: str, session_id: Any) -> None:
    """A system event: the session's start, or a compaction."""
    if ieq(_prop(ev, "subtype"), "init"):
        _say(f"{t}  session {_s(session_id)}  cwd {_s(_prop(ev, 'cwd'))}")
    elif ieq(_prop(ev, "subtype"), "compact_boundary"):
        # Each compaction gets a line, so a log shows a conversation that loops (PLAN.md 1.15).
        m = _prop(ev, "compact_metadata")
        pre, post = _prop(m, "pre_tokens"), _prop(m, "post_tokens")
        sizes = ""
        if m and pre and post:
            sizes = f" ({usage.format_token_count(float(pre))} -> {usage.format_token_count(float(post))} tokens)"
        _say(f"{t}  context compacted{sizes}")


def _write_assistant_content(c: Any, t: str) -> None:
    """One part of an assistant message: its text, its thinking, or a tool it calls."""
    ctype = lower_invariant(_s(_prop(c, "type")))
    if ctype == "text":
        text = _trim(_prop(c, "text"))
        if text:
            _say(f"{t}  {text}")
    elif ctype == "thinking":
        if STATE.full:
            _say(f"{t}  (thinking)")
    elif ctype == "tool_use":
        if STATE.full:
            write_stream_tool_use(t, c)
            return
        name = _prop(c, "name")
        field = _DETAIL_FIELDS.get(lower_invariant(_s(name)))
        detail = _squeeze(_s(_prop(_prop(c, "input"), field) if field else ""))
        if net_len(detail) > 100:
            detail = _utf16_head(detail, 100) + "..."
        _say(f"{t}  -> {_s(name)} {detail}")


def _write_result_event(ev: dict[str, Any], t: str) -> None:
    """The result event: DONE or FAILED, what the target has used so far, and the last answer."""
    cost = _cost(_prop(ev, "total_cost_usd"))
    _say("")
    if ps_truthy(_prop(ev, "is_error")):
        _say(f"{t}  FAILED  {_s(_prop(ev, 'subtype'))}  turns={_s(_prop(ev, 'num_turns'))}{cost}")
        for e in _items(_prop(ev, "errors")):
            msg = e if isinstance(e, str) else _prop(e, "message")
            if ps_truthy(msg):
                _say(f"          {_s(msg)}")
    else:
        _say(f"{t}  DONE  turns={_s(_prop(ev, 'num_turns'))}{cost}")
    write_target_so_far()
    if ps_truthy(_prop(ev, "result")):
        _say(_s(_prop(ev, "result")))


_TARGET_LOG = re.compile(r"^(phase|review)-(?P<target>.+)-\d{8}-\d{6}(?:-\d+)?\.log\Z", re.IGNORECASE)


def write_target_so_far() -> None:
    """Write-TargetSoFar: under a run's result, what its target has used across every attempt."""
    path = STATE.log_path
    if not path or not os.path.exists(path):
        return
    m = _TARGET_LOG.match(os.path.basename(path))
    if not m:
        return
    try:
        spend = usage.target_spend(os.path.dirname(path), m.group("target"))
        if spend.requests <= 0:
            return
        ctx = f"; context now {usage.format_token_count(spend.context)}" if spend.context > 0 else ""
        _say(f"          {m.group('target')} so far: {usage.format_spend_line(spend)}{ctx}")
    except Exception:  # pwsh's bare catch
        return


# ---------------------------------------------------------------------------
# Antigravity's events
# ---------------------------------------------------------------------------

def agy_conversation_id(event: Any) -> str:
    """Get-AgyConversationId: the conversation an agy event belongs to, wherever it carries it."""
    for part in (_prop(event, "init"), _prop(event, "step_update"), _prop(event, "result"), event):
        if isinstance(part, dict) and _has(part, "conversation_id") and ps_truthy(_prop(part, "conversation_id")):
            return _s(_prop(part, "conversation_id"))
    return ""


def _property_values(value: Any) -> list[Any]:
    """$value.PSObject.Properties | % { $_.Value }: an object's values, a string's Length."""
    if isinstance(value, dict):
        return list(value.values())
    if isinstance(value, str):
        return [net_len(value)]
    return []


def write_agy_stream_event(event: Any, session_file: str | None = None) -> None:
    """Write-AgyStreamEvent: one agy event, in the same shape as claude's."""
    t = _hms(now())
    cid = agy_conversation_id(event)
    if session_file and cid and not ieq(f"agy:{cid}", STATE.session_id):
        STATE.session_id = f"agy:{cid}"
        _set_content(session_file, f"agy:{cid}")

    kind = lower_invariant(_s(_prop(event, "event")))
    if kind == "init":
        init = _prop(event, "init")
        model = f"  model {_s(_prop(init, 'model'))}" if ps_truthy(_prop(init, "model")) else ""
        _say(f"{t}  session agy:{cid}{model}  cwd {_s(_prop(init, 'cwd'))}")
    elif kind == "step_update":
        step = _prop(event, "step_update")
        if not ieq(_prop(step, "state"), "DONE"):
            return
        step_type = lower_invariant(_s(_prop(step, "step_type")))
        if step_type == "agent_response":
            delta = _prop(step, "text_delta")
            if ps_truthy(delta) and _trim(delta):
                _say(f"{t}  {_trim(delta)}")
        elif step_type == "tool":
            info = _prop(step, "tool_info")
            params = _prop(info, "parameters")
            values: list[str] = []
            if ps_truthy(params):
                values = [v for v in (_s(x) for x in _property_values(params)) if v]
            if STATE.full:
                _say(f"{t}  -> {_s(_prop(step, 'tool_name'))}")
                for v in values:
                    for line in format_stream_block(v, max_lines=20):
                        _say(line)
                output = _prop(info, "output")
                if ps_truthy(output):
                    for line in format_stream_block(_s(output), "      | ", 12):
                        _say(line)
            else:
                detail = _squeeze(values[0] if values else "")
                if net_len(detail) > 100:
                    detail = _utf16_head(detail, 100) + "..."
                _say(f"{t}  -> {_s(_prop(step, 'tool_name'))} {detail}")
    elif kind == "result":
        res = _prop(event, "result")
        _say("")
        if ieq(_prop(res, "status"), "SUCCESS"):
            _say(f"{t}  DONE  turns={_s(_prop(res, 'num_turns'))}")
        else:
            _say(f"{t}  FAILED  {_s(_prop(res, 'status'))}")
            if ps_truthy(_prop(res, "error")):
                _say(f"          {_s(_prop(res, 'error'))}")
        write_target_so_far()
        if ps_truthy(_prop(res, "response")):
            _say(_s(_prop(res, "response")))


# ---------------------------------------------------------------------------
# Log files
# ---------------------------------------------------------------------------

_IGNORED_LOGS = frozenset({"auto-progress.log", "watchdog.log"})


def _is_sharing_violation(exc: OSError) -> bool:
    """True only for Windows sharing/lock violations (32, 33) or POSIX EAGAIN/EWOULDBLOCK."""
    if getattr(exc, "winerror", None) in (32, 33):
        return True
    return exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK)


def add_log_line(log_path: str, line: str) -> None:
    """
    Add-LogLine: one line onto the log, through a lock held by someone else for up to 10 s.
    A line given up on is counted, and the next line written says how many were lost.
    """
    if STATE.log_lines_lost > 0:
        line = '{"type":"phasekit","subtype":"log_lines_lost","count":' + str(STATE.log_lines_lost) + "}\n" + line
    for _ in range(50):
        try:
            with open(log_path, "a", encoding="utf-8", errors="replace", newline="") as f:
                f.write(line + os.linesep)
            STATE.log_lines_lost = 0
            return
        except OSError as exc:
            if not _is_sharing_violation(exc):
                raise
            time.sleep(0.2)
    STATE.log_lines_lost += 1
    _say(f"  log busy for 10 s - one line of output not written to {log_path}")


def new_log_path(config: Config, phase: str) -> str:
    """New-LogPath: logDir/phase-<target>-yyyyMMdd-HHmmss[-N].log, disambiguated if existing."""
    stem = f"phase-{safe_name(phase)}-{datetime.now():%Y%m%d-%H%M%S}"
    candidate = join_path(config.log_dir, f"{stem}.log")
    n = 2
    while os.path.exists(candidate):
        candidate = join_path(config.log_dir, f"{stem}-{n}.log")
        n += 1
    return candidate


def auto_journal_file(config: Config) -> str:
    """Get-AutoJournalFile."""
    return join_path(config.log_dir, "auto-progress.log")


def write_log_header(path: str) -> None:
    """Write-LogHeader."""
    _say("")
    _say("-" * 72)
    _say(f"  {os.path.basename(path)}")
    _say("-" * 72)
    _say("")


def creation_time(st: os.stat_result) -> float:
    """FileInfo.CreationTime: the birth time where the system keeps one."""
    born = getattr(st, "st_birthtime", None)
    if born is not None:
        return float(born)
    if os.name == "nt":
        return st.st_ctime
    return min(st.st_ctime, st.st_mtime)


def newest_log(log_dir: str, *, by_mtime: bool = False) -> str | None:
    """Get-NewestLog: the *.log file in the folder created (or written, with by_mtime) last."""
    try:
        entries = list(os.scandir(log_dir))
    except OSError:
        return None
    best_stamp: float | None = None
    best_name = ""
    best_path: str | None = None
    for entry in entries:
        low = entry.name.casefold()
        if not low.endswith(".log") or low in _IGNORED_LOGS:
            continue
        try:
            st = entry.stat()
        except OSError:
            continue
        if not S_ISREG(st.st_mode):
            continue
        stamp = st.st_mtime if by_mtime else creation_time(st)
        if best_stamp is None or stamp > best_stamp or (stamp == best_stamp and low < best_name):
            best_stamp = stamp
            best_name = low
            best_path = entry.path
    return best_path


def _n0(value: float) -> str:
    """'{0:N0}': rounded half away from zero, with thousands separators."""
    whole = int(Decimal(repr(value)).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    return f"{whole:,}"


def _read_marker(path: str) -> list[str]:
    try:
        return read_lines(path)
    except OSError:
        return []


def _check_end_marker(stop_file: str, done_file: str, started_at: float) -> int | None:
    for marker in (stop_file, done_file):
        try:
            if os.path.exists(marker) and os.path.getmtime(marker) > started_at:
                _say("")
                for line in _read_marker(marker):
                    _say(f"  {line}")
                _say("")
                return 0 if marker == done_file else 1
        except OSError:
            pass
    return None


def _runner_alive_here(config: Config) -> bool:
    from phasekit.sequence_state import runner_state

    state = runner_state(config)
    return bool(state and state.here and state.alive)


def _wait_for_first_log(config: Config, stop_file: str, done_file: str, journal: str,
                        journal_at: int, started_at: float) -> tuple[str | None, int, int | None]:
    current = newest_log(config.log_dir)
    last_life = started_at
    while not current:
        if os.path.exists(journal):
            journal_at, advanced = _follow_journal(journal, journal_at)
            if advanced:
                last_life = time.time()
        current = newest_log(config.log_dir)
        if current:
            break
        ended = _check_end_marker(stop_file, done_file, started_at)
        if ended is not None:
            return None, journal_at, ended
        if _runner_alive_here(config):
            last_life = time.time()
        elif time.time() - last_life > 60:
            _say("No log appeared in 60s — the run never started.")
            return None, journal_at, 1
        time.sleep(1)
        current = newest_log(config.log_dir)
    return current, journal_at, None


def _same_path(a: str, b: str) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _watch_logs_loop(config: Config, stop_file: str, done_file: str, journal: str,
                     journal_at: int, started_at: float) -> int:
    current, journal_at, early_code = _wait_for_first_log(
        config, stop_file, done_file, journal, journal_at, started_at,
    )
    if early_code is not None:
        return early_code
    assert current is not None

    tail = 40
    last_data = last_notice = time.time()
    while True:
        write_log_header(current)
        created_at = creation_time(os.stat(current))
        reset_stream_clock()
        STATE.log_path = os.path.abspath(current)
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        pending = ""
        primed = False
        roll_to: str | None = None
        with open(current, "rb") as fs:
            while True:
                length = os.fstat(fs.fileno()).st_size
                if fs.tell() < length:
                    data = fs.read(min(length - fs.tell(), 1 << 20))
                    if data:
                        pending += decoder.decode(data)
                        parts = pending.split("\n")
                        pending = parts[-1]
                        lines = parts[:-1]
                        if not primed and tail > 0 and len(lines) > tail:
                            lines = lines[-tail:]
                        for line in lines:
                            write_stream_line(line.rstrip("\r"))
                        if lines:
                            last_data = last_notice = time.time()
                    primed = True
                    continue
                primed = True
                newest = newest_log(config.log_dir)
                # Only another log is a roll-over: where the system keeps no birth time (Linux),
                # creation_time moves with every write, and the log being followed would look
                # newer than itself and be printed again.
                if (newest and not _same_path(newest, current)
                        and creation_time(os.stat(newest)) > created_at):
                    roll_to = newest
                    break
                ended = _check_end_marker(stop_file, done_file, started_at)
                if ended is not None:
                    return ended
                if os.path.exists(journal):
                    journal_at, advanced = _follow_journal(journal, journal_at)
                    if advanced:
                        last_data = last_notice = time.time()
                quiet = (time.time() - last_data) / 60
                if quiet > 3 and (time.time() - last_notice) / 60 > 5:
                    _say(f"  ... quiet for {_n0(quiet)} min - a usage-limit wait, or a gate that prints nothing "
                         "until it ends")
                    last_notice = time.time()
                time.sleep(1)
        current = roll_to
        tail = 0


def watch_logs(config: Config) -> int:
    """
    Watch-Logs: follows a run as it happens, across phases. It reads by byte offset, rolls
    over to any log created after the one it is on, and ends at the marker auto leaves.
    """
    stop_file = join_path(config.log_dir, "auto-stopped.txt")
    done_file = join_path(config.log_dir, "auto-finished.txt")
    started_at = time.time()
    journal = auto_journal_file(config)
    journal_at = 0
    if os.path.exists(journal):
        recent = _read_marker(journal)[-6:]
        if recent:
            _say("")
            _say("  Where the sequence is:")
            for line in recent:
                _say(f"  | {line}")
        journal_at = os.path.getsize(journal)

    try:
        return _watch_logs_loop(config, stop_file, done_file, journal, journal_at, started_at)
    except KeyboardInterrupt:
        return 0


def _follow_journal(journal: str, journal_at: int) -> tuple[int, bool]:
    """
    The whole journal lines written since byte `journal_at`, printed: the new offset, and
    whether there was a line to read (which counts as the run showing life).
    """
    size = os.path.getsize(journal)
    if size < journal_at:
        journal_at = 0
    if size <= journal_at:
        return journal_at, False
    with open(journal, "rb") as f:
        f.seek(journal_at)
        raw = f.read(min(size - journal_at, 256 * 1024))
    cut = raw.rfind(b"\n")
    if cut < 0:
        return journal_at, False
    text = raw[:cut].decode("utf-8", errors="replace")
    journal_at += cut + 1
    for line in text.split("\n"):
        if net_trim(line):
            _say("  | " + line.rstrip("\r"))
    return journal_at, True


def invoke_logs(config: Config, follow: bool = False, full: bool = False) -> int:
    """Invoke-Logs: the newest log, as a person reads it; -Follow keeps reading."""
    STATE.full = full
    reset_stream_clock()
    if follow:
        return watch_logs(config)
    newest = newest_log(config.log_dir)
    if not newest:
        _say("No logs yet.")
        return 0
    written = datetime.fromtimestamp(os.stat(newest).st_mtime)
    age = usage.round_even((now() - written).total_seconds() / 60)
    _say("")
    _say(f"  {os.path.basename(newest)}")
    _say(f"  last written {_hms(written)}  ({usage.net_double(age)} min ago)")
    if age > 5:
        _say("  Nothing has been written for a while - this run is finished, waiting out a usage limit, or dead.")
    _say("")
    STATE.log_path = os.path.abspath(newest)
    for line in tail_lines(newest, 200):
        write_stream_line(line)
    return 0
