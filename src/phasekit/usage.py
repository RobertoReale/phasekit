"""
What a target has used, read back from its logs: the subset of lib/PhaseKit.ps1's usage
functions the stream renderer needs for its "so far" line (Get-LogSpend, Get-CostIncrement,
Get-TargetSpend, Format-TokenCount, Format-SpendLine).

Ported with the streams (PLAN.md 3.9), ahead of the rest of the usage area (3.11), because the
line under every DONE in `phasekit logs` is made of them; docs/port-notes.md says so.
"""

from __future__ import annotations

import json
import math
import os
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from phasekit.config import ps_truthy
from phasekit.git import safe_name
from phasekit.plan import read_lines
from phasekit.prompt import _no_duplicates, _prop

NOTE_MARKER = "[phasekit]"

_COST = re.compile(r'"total_cost_usd":([\d.eE+-]+)')
_AGENT_RESPONSE = re.compile(r'"step_type":"agent_response"', re.IGNORECASE)
_USAGE = re.compile(r'"usage"', re.IGNORECASE)
_REQUEST_ID = re.compile(r'"request_id"', re.IGNORECASE)
_NET_FLOAT = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")


# ---------------------------------------------------------------------------
# .NET numbers
# ---------------------------------------------------------------------------

def net_double(value: float) -> str:
    """
    [string] of a double in PowerShell: 15 significant digits (0.1 + 0.2 is "0.3"), "1E+15"
    from 1e15 up and "9E-05" below 1e-4, as a probe of pwsh 7 shows.
    """
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "Infinity" if value > 0 else "-Infinity"
    return f"{value:.15g}".upper()


def json_double(value: float) -> str:
    """
    A double as ConvertTo-Json writes it: the shortest round-trip form ("R"), "1E+17" from 1e17
    up and "9E-05" below 1e-4, and ".0" after a whole number.
    """
    if math.isnan(value):
        return '"NaN"'
    if math.isinf(value):
        return '"Infinity"' if value > 0 else '"-Infinity"'
    if value == 0:
        return "-0.0" if math.copysign(1.0, value) < 0 else "0.0"
    sign, digits, exponent = Decimal(repr(value)).normalize().as_tuple()
    assert isinstance(exponent, int)
    text = "".join(str(d) for d in digits)
    point = len(text) + exponent  # where the decimal point falls in `text`
    scientific = point - 1
    if scientific >= max(len(text), 17) or scientific < -4:
        mantissa = text[0] + ("." + text[1:] if len(text) > 1 else "")
        out = f"{mantissa}E{'+' if scientific >= 0 else '-'}{abs(scientific):02d}"
    elif point <= 0:
        out = "0." + "0" * -point + text
    elif point >= len(text):
        out = text + "0" * (point - len(text)) + ".0"
    else:
        out = text[:point] + "." + text[point:]
    return ("-" if sign else "") + out


def round_away(value: float, digits: int) -> float:
    """[math]::Round(value, digits, AwayFromZero), as .NET computes it: scaled, then rounded."""
    power = 10.0 ** digits
    scaled = value * power
    whole = math.trunc(scaled)
    if abs(scaled - whole) >= 0.5:
        whole += 1 if scaled > 0 else -1
    return whole / power


def round_even(value: float, digits: int = 0) -> float:
    """[math]::Round(value, digits): banker's rounding of the scaled value."""
    power = 10.0 ** digits
    return round(value * power) / power


def to_int64(value: Any) -> int:
    """[int64] $value: null is 0, a double rounds half to even, a numeric string is parsed."""
    if value is None or value is False:
        return 0
    if value is True:
        return 1
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"Cannot convert {value} to Int64")
        return round(value)
    if isinstance(value, str):
        text = value.strip()
        if text == "":
            return 0
        if _NET_FLOAT.match(text):
            return round(float(text)) if not re.match(r"^[+-]?\d+$", text) else int(text)
    raise ValueError(f'Cannot convert value "{value}" to type "System.Int64"')


# ---------------------------------------------------------------------------
# One log
# ---------------------------------------------------------------------------

@dataclass
class LogSpend:
    requests: int = 0
    peak: int = 0
    last: int = 0
    read: int = 0
    write: int = 0
    fresh: int = 0
    output: int = 0
    weighted: int = 0
    usd: float = 0.0


@dataclass
class _Record:
    ctx: int
    read: int
    write: int
    fresh: int
    out: int
    seg: int | None


def _json(line: str) -> Any:
    return json.loads(line, object_pairs_hook=_no_duplicates)


def cost_increment(total: float, previous: list[float]) -> float:
    """
    Get-CostIncrement: what one result record adds. Within one claude process the totals run
    on, so only the growth counts; a total smaller than the last one is a new process.
    `previous` is the one-element box pwsh passes as [ref].
    """
    add = total - previous[0] if total >= previous[0] else total
    previous[0] = total
    return add


def log_spend(log_path: str, tail_lines: int = 0) -> LogSpend:
    """Get-LogSpend: what one attempt cost, read back from its own log."""
    empty = LogSpend()
    if not os.path.exists(log_path):
        return empty
    try:
        lines = read_lines(log_path)
    except OSError:
        lines = []
    if tail_lines > 0:
        lines = lines[-tail_lines:]
    seen: dict[str, _Record] = {}
    last_ctx = 0
    usd = 0.0
    segment = 0
    closed: dict[int, Any] = {}
    proc_usd = [0.0]
    for line in lines:
        if line.startswith(NOTE_MARKER):
            proc_usd[0] = 0.0
            continue
        m = _COST.search(line)
        if m:
            usd += cost_increment(float(m.group(1)), proc_usd)
            try:
                r = _json(line)
                usage = _prop(r, "usage")
                if ps_truthy(usage) and _prop(usage, "output_tokens") is not None:
                    closed[segment] = usage
            except ValueError:
                pass
            segment += 1
            continue
        if _AGENT_RESPONSE.search(line) and _USAGE.search(line):
            try:
                ev = _json(line)
            except ValueError:
                continue
            s = _prop(ev, "step_update")
            if not ps_truthy(s) or not ps_truthy(_prop(s, "usage")):
                continue
            u = _prop(s, "usage")
            fresh = to_int64(_prop(u, "input_tokens"))
            read = to_int64(_prop(u, "cache_read_tokens"))
            rec = _Record(ctx=fresh + read, read=read, write=0, fresh=fresh,
                          out=to_int64(_prop(u, "output_tokens")) + to_int64(_prop(u, "thinking_tokens")), seg=None)
            key = f"agy:{_text(_prop(s, 'conversation_id'))}:{_text(_prop(s, 'step_index'))}"
            seen[key.casefold()] = rec
            last_ctx = rec.ctx
            continue
        if not _REQUEST_ID.search(line):
            continue
        try:
            ev = _json(line)
        except ValueError:
            continue
        if not isinstance(_prop(ev, "type"), str) or _prop(ev, "type").casefold() != "assistant":
            continue
        rid = _text(_prop(ev, "request_id"))
        u = _prop(_prop(ev, "message"), "usage")
        if not rid or not ps_truthy(u):
            continue
        fresh = to_int64(_prop(u, "input_tokens"))
        write = to_int64(_prop(u, "cache_creation_input_tokens"))
        read = to_int64(_prop(u, "cache_read_input_tokens"))
        rec = _Record(ctx=fresh + write + read, read=read, write=write, fresh=fresh,
                      out=to_int64(_prop(u, "output_tokens")), seg=segment)
        seen[rid.casefold()] = rec  # a PowerShell hashtable's keys ignore case
        last_ctx = rec.ctx

    if not seen:
        empty.usd = usd
        return empty
    vals = list(seen.values())
    read_sum = sum(v.read for v in vals)
    write_sum = sum(v.write for v in vals)
    fresh_sum = sum(v.fresh for v in vals)
    out_sum = sum(v.out for v in vals)
    peak = max(v.ctx for v in vals)
    weighted = round(float(fresh_sum) + read_sum * 0.1 + write_sum * 1.25 + out_sum * 5)
    if closed:
        # A record without a segment (agy's) is never one a closed segment accounts for.
        still_open = [v for v in vals if v.seg is None or v.seg not in closed]
        read_sum = sum(v.read for v in still_open)
        write_sum = sum(v.write for v in still_open)
        fresh_sum = sum(v.fresh for v in still_open)
        out_sum = sum(v.out for v in still_open)
        for u in closed.values():
            read_sum += to_int64(_prop(u, "cache_read_input_tokens"))
            write_sum += to_int64(_prop(u, "cache_creation_input_tokens"))
            fresh_sum += to_int64(_prop(u, "input_tokens"))
            out_sum += to_int64(_prop(u, "output_tokens"))
    return LogSpend(requests=len(seen), peak=peak, last=last_ctx, read=read_sum, write=write_sum,
                    fresh=fresh_sum, output=out_sum, weighted=weighted, usd=usd)


def _text(value: Any) -> str:
    """[string] $value for the ids: null is empty, a number keeps its digits."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, float):
        return net_double(value)
    return str(value)


# ---------------------------------------------------------------------------
# One target
# ---------------------------------------------------------------------------

@dataclass
class TargetSpend:
    requests: int = 0
    fresh: int = 0
    read: int = 0
    write: int = 0
    output: int = 0
    weighted: int = 0
    usd: float = 0.0
    context: int = 0
    review_usd: float = 0.0
    review_requests: int = 0


# A finished log never changes; parsing it again after every turn of a long run would.
_LOG_SPEND_CACHE: dict[str, LogSpend] = {}


def target_spend(log_dir: str, target: str) -> TargetSpend:
    """Get-TargetSpend: what one target has used so far, every attempt and every review included."""
    name = safe_name(target)
    total = TargetSpend()
    if not os.path.exists(log_dir):
        return total
    wanted = re.compile("^(phase|review)-" + re.escape(name) + "-.*\\.log$", re.IGNORECASE | re.DOTALL)
    try:
        files = [e for e in os.scandir(log_dir) if e.is_file() and wanted.match(e.name)]
    except OSError:
        return total
    files.sort(key=lambda e: e.stat().st_mtime_ns)
    for f in files:
        st = f.stat()
        key = f"{f.path}|{st.st_size}|{st.st_mtime_ns}"
        one = _LOG_SPEND_CACHE.get(key)
        if one is None:
            one = log_spend(f.path)
            _LOG_SPEND_CACHE[key] = one
        if f.name.casefold().startswith("review-"):
            total.review_usd += one.usd
            total.review_requests += one.requests
        elif one.last > 0:
            total.context = one.last
        total.requests += one.requests
        total.fresh += one.fresh
        total.read += one.read
        total.write += one.write
        total.output += one.output
        total.weighted += one.weighted
        total.usd += one.usd
    return total


# ---------------------------------------------------------------------------
# Words
# ---------------------------------------------------------------------------

def format_token_count(n: float) -> str:
    """Format-TokenCount: 950, 1.5k, 37k, 1.2M."""
    if n >= 1e6:
        return net_double(round_away(n / 1e6, 1)) + "M"
    if n >= 1e4:
        return net_double(round_away(n / 1e3, 0)) + "k"
    if n >= 1e3:
        return net_double(round_away(n / 1e3, 1)) + "k"
    return str(round(n))


def format_spend_line(spend: TargetSpend) -> str:
    """Format-SpendLine: what kinds of tokens, how many, and how heavy that is."""
    parts = [
        f"{spend.requests} requests",
        f"{format_token_count(spend.fresh)} new in",
        f"{format_token_count(spend.read)} cache read",
        f"{format_token_count(spend.write)} cache write",
        f"{format_token_count(spend.output)} out",
    ]
    if spend.usd > 0:
        parts.append(f"~${round_even(spend.usd, 2):.2f} at API prices")
    return ", ".join(parts)
