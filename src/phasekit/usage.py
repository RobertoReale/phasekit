"""
What the logs say about cost and time: the usage functions of legacy/pwsh/lib/PhaseKit.ps1.

- one attempt and one target (Get-LogSpend, Get-CostIncrement, Get-TargetSpend), ported with
  the streams (PLAN.md 3.9) for the "so far" line under every DONE in `phasekit logs`;
- the log directory (Get-TargetLogStats), Claude's allowance readings (Get-RateLimitReadings,
  Read-LogReadings, Get-AccountReadings), the pace (Get-RunPace, Get-Percentile), and what the
  forecast reads (Read-LogUsage, Get-UsageHistory, New-SpendIndex, Get-SpendBefore,
  Get-FirstRequestAfter, Get-SpendBetween), ported in 3.11;
- the words and numbers a person reads (Format-TokenCount, Format-SpendLine, Format-Duration).

pwsh's Sort-Object is .NET's introsort, which is not stable: `net_sort` is that sort, so equal
keys come out in the order pwsh puts them in. Times that pwsh subtracts are kept as .NET ticks
(100 ns), so a difference in minutes is the same double in both implementations.
"""

from __future__ import annotations

import bisect
import contextlib
import json
import math
import os
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal
from typing import Any, TypeVar

from phasekit.config import atomic_write_bytes, file_lock, ps_truthy
from phasekit.git import safe_name
from phasekit.lessons import _JSON_EXTRA, lower_invariant, ps_array
from phasekit.plan import CaseInsensitiveDict
from phasekit.plan import tail_lines as _tail_lines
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


def _log_spend_from_lines(lines: Iterable[str]) -> LogSpend:
    empty = LogSpend()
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


def log_spend(log_path: str, tail_lines: int = 0) -> LogSpend:
    """Get-LogSpend: what one attempt cost, read back from its own log."""
    if not os.path.exists(log_path):
        return LogSpend()
    if tail_lines > 0:
        try:
            return _log_spend_from_lines(_tail_lines(log_path, tail_lines))
        except OSError:
            return LogSpend()
    try:
        with open(log_path, encoding="utf-8-sig", errors="replace") as fh:
            return _log_spend_from_lines(raw[:-1] if raw.endswith("\n") else raw for raw in fh)
    except OSError:
        return LogSpend()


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


def _norm_cache_path(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _prune_dir_cache(cache: dict[str, Any], norm_dir: str, live_paths: set[str]) -> None:
    stale = [k for k in cache if os.path.dirname(k) == norm_dir and k not in live_paths]
    for k in stale:
        del cache[k]


# A finished log never changes; parsing it again after every turn of a long run would.
_LOG_SPEND_CACHE: dict[str, tuple[int, int, LogSpend]] = {}
_SPEND_LOG = re.compile(r"^(?:phase|review)-(?P<target>.+)-\d{8}-\d{6}(?:-\d+)?\.log$", re.IGNORECASE)


def _index_spend_logs(log_dir: str) -> tuple[dict[str, list[os.DirEntry[str]]], list[os.DirEntry[str]]]:
    """Scan `log_dir` once, prune vanished entries from `_LOG_SPEND_CACHE`, and index spend logs."""
    by_target: dict[str, list[os.DirEntry[str]]] = {}
    extra: list[os.DirEntry[str]] = []
    norm_dir = _norm_cache_path(log_dir)
    if not os.path.exists(log_dir):
        _prune_dir_cache(_LOG_SPEND_CACHE, norm_dir, set())
        return by_target, extra
    try:
        with os.scandir(log_dir) as it:
            all_files = [e for e in it if e.is_file()]
    except OSError:
        _prune_dir_cache(_LOG_SPEND_CACHE, norm_dir, set())
        return by_target, extra
    live_paths = {_norm_cache_path(e.path) for e in all_files}
    _prune_dir_cache(_LOG_SPEND_CACHE, norm_dir, live_paths)
    for e in all_files:
        low = e.name.lower()
        if not low.endswith(".log") or not low.startswith(("phase-", "review-")):
            continue
        m = _SPEND_LOG.match(e.name)
        if m:
            by_target.setdefault(m.group("target").casefold(), []).append(e)
        else:
            extra.append(e)
    return by_target, extra


def _target_spend_from_entries(
    target: str,
    by_target: dict[str, list[os.DirEntry[str]]],
    extra: list[os.DirEntry[str]],
) -> TargetSpend:
    name = safe_name(target)
    total = TargetSpend()
    candidates = list(by_target.get(name.casefold(), ()))
    if extra:
        wanted = re.compile("^(phase|review)-" + re.escape(name) + "-.*\\.log$", re.IGNORECASE | re.DOTALL)
        candidates.extend(e for e in extra if wanted.match(e.name))
    matched: list[tuple[os.DirEntry[str], os.stat_result]] = []
    for e in candidates:
        try:
            st = e.stat()
        except OSError:
            _LOG_SPEND_CACHE.pop(_norm_cache_path(e.path), None)
            continue
        matched.append((e, st))
    matched.sort(key=lambda pair: pair[1].st_mtime_ns)
    for f, st in matched:
        key = _norm_cache_path(f.path)
        cached = _LOG_SPEND_CACHE.get(key)
        if cached is not None and cached[0] == st.st_size and cached[1] == st.st_mtime_ns:
            one = cached[2]
        else:
            one = log_spend(f.path)
            _LOG_SPEND_CACHE[key] = (st.st_size, st.st_mtime_ns, one)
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


def target_spend(log_dir: str, target: str) -> TargetSpend:
    """Get-TargetSpend: what one target has used so far, every attempt and every review included."""
    by_target, extra = _index_spend_logs(log_dir)
    return _target_spend_from_entries(target, by_target, extra)


def sequence_spend(log_dir: str, targets: Iterable[str]) -> TargetSpend:
    """Total spend across all `targets` using a single `os.scandir` of `log_dir`."""
    total = TargetSpend()
    by_target, extra = _index_spend_logs(log_dir)
    for target in targets:
        try:
            one = _target_spend_from_entries(target, by_target, extra)
        except Exception:
            continue
        total.requests += one.requests
        total.fresh += one.fresh
        total.read += one.read
        total.write += one.write
        total.output += one.output
        total.weighted += one.weighted
        total.usd += one.usd
        total.review_usd += one.review_usd
        total.review_requests += one.review_requests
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


def format_duration(minutes: float | None) -> str:
    """Format-Duration: "--", "<1m", "45m", "2h 5m", "3d 4h"."""
    if minutes is None:
        return "--"
    if minutes < 1:
        return "<1m"
    total = int(round_even(minutes))
    if total < 60:
        return f"{total}m"
    hours = total // 60
    mins = total % 60
    if hours < 24:
        return f"{hours}h {mins}m" if mins > 0 else f"{hours}h"
    days = hours // 24
    rest = hours % 24
    return f"{days}d {rest}h" if rest > 0 else f"{days}d"


# ---------------------------------------------------------------------------
# Numbers as .NET writes them
# ---------------------------------------------------------------------------

def net_fixed(value: float, decimals: int, group: bool = False) -> str:
    """
    `value.ToString("F<n>")`, or "N<n>" with `group`, in the invariant culture: the exact value
    of the double rounded to n places, a tie to the even digit (.NET's Dragon4, like Python's).
    """
    return f"{value:,.{decimals}f}" if group else f"{value:.{decimals}f}"


def net_custom_fixed(value: float, decimals: int) -> str:
    """
    `value.ToString('0.00')` (or '0'), invariant: a custom format rounds the double to 15
    significant digits first, then half away from zero, so 2.675 is "2.68" where F2 says "2.67".
    """
    digits = Decimal(f"{value:.14e}")
    rounded = digits.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)
    if rounded == 0:
        rounded = abs(rounded)
    return f"{rounded:f}"


def net_percent0(value: float) -> str:
    """
    `'{0:p0}' -f $value` as en-US (and it-IT) write it: "31%". The exact value times a hundred,
    a tie to the even digit. The invariant culture would write "31 %" (docs/port-notes.md, 3.11).
    """
    whole = (Decimal(value) * 100).quantize(Decimal(1), rounding=ROUND_HALF_EVEN)
    return f"{int(whole):,}%"


def ps_double(value: Any) -> float:
    """[double] $value: null is 0, a number is itself, a string is parsed; anything else throws."""
    if value is None:
        return 0.0
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip()
        return 0.0 if text == "" else float(text)
    if isinstance(value, list) and len(value) == 1:
        return ps_double(value[0])
    raise ValueError(f'Cannot convert value "{value}" to type "System.Double"')


# ---------------------------------------------------------------------------
# Sort-Object
# ---------------------------------------------------------------------------

T = TypeVar("T")
_SORT_THRESHOLD = 16  # Array.IntrosortSizeThreshold


def net_sort(items: Iterable[T], key: Callable[[T], Any] | None = None, descending: bool = False) -> list[T]:
    """
    `Sort-Object` by `key` (`-Descending`): .NET's introspective sort, which pwsh runs and which is
    not stable above 16 items. This is the same sort, so equal keys end in pwsh's order. Text
    compares as the culture does (accounts._culture_key); a null key comes first.
    """
    from phasekit.accounts import _culture_key  # accounts imports streams, which imports this module

    pairs: list[tuple[Any, T]] = []
    for item in items:
        k = item if key is None else key(item)
        pairs.append((_culture_key(k) if isinstance(k, str) else k, item))
    sign = -1 if descending else 1

    def cmp(p: tuple[Any, T], q: tuple[Any, T]) -> int:
        a, b = p[0], q[0]
        if a is None or b is None:
            return sign * ((a is not None) - (b is not None))
        return sign * int((a > b) - (a < b))

    if len(pairs) > 1:
        _intro_sort(pairs, 0, len(pairs), 2 * len(pairs).bit_length(), cmp)
    return [item for _, item in pairs]


def _swap_if_greater(a: list[Any], cmp: Callable[[Any, Any], int], i: int, j: int) -> None:
    if cmp(a[i], a[j]) > 0:
        a[i], a[j] = a[j], a[i]


def _intro_sort(a: list[Any], lo: int, hi: int, depth: int, cmp: Callable[[Any, Any], int]) -> None:
    """ArraySortHelper<T>.IntroSort over a[lo:hi]."""
    size = hi - lo
    while size > 1:
        if size <= _SORT_THRESHOLD:
            if size == 2:
                _swap_if_greater(a, cmp, lo, lo + 1)
            elif size == 3:
                _swap_if_greater(a, cmp, lo, lo + 1)
                _swap_if_greater(a, cmp, lo, lo + 2)
                _swap_if_greater(a, cmp, lo + 1, lo + 2)
            else:
                _insertion_sort(a, lo, lo + size, cmp)
            return
        if depth == 0:
            _heap_sort(a, lo, lo + size, cmp)
            return
        depth -= 1
        p = _partition(a, lo, lo + size, cmp)
        _intro_sort(a, p + 1, lo + size, depth, cmp)
        size = p - lo


def _partition(a: list[Any], lo: int, hi: int, cmp: Callable[[Any, Any], int]) -> int:
    """PickPivotAndPartition: the median of three, then Hoare's partition."""
    top = hi - 1 - lo
    middle = top >> 1
    _swap_if_greater(a, cmp, lo, lo + middle)
    _swap_if_greater(a, cmp, lo, lo + top)
    _swap_if_greater(a, cmp, lo + middle, lo + top)
    pivot = a[lo + middle]
    a[lo + middle], a[lo + top - 1] = a[lo + top - 1], a[lo + middle]
    left, right = 0, top - 1
    while left < right:
        left += 1
        while cmp(a[lo + left], pivot) < 0:
            left += 1
        right -= 1
        while cmp(pivot, a[lo + right]) < 0:
            right -= 1
        if left >= right:
            break
        a[lo + left], a[lo + right] = a[lo + right], a[lo + left]
    if left != top - 1:
        a[lo + left], a[lo + top - 1] = a[lo + top - 1], a[lo + left]
    return lo + left


def _heap_sort(a: list[Any], lo: int, hi: int, cmp: Callable[[Any, Any], int]) -> None:
    n = hi - lo
    for i in range(n >> 1, 0, -1):
        _down_heap(a, lo, i, n, cmp)
    for i in range(n, 1, -1):
        a[lo], a[lo + i - 1] = a[lo + i - 1], a[lo]
        _down_heap(a, lo, 1, i - 1, cmp)


def _down_heap(a: list[Any], lo: int, i: int, n: int, cmp: Callable[[Any, Any], int]) -> None:
    d = a[lo + i - 1]
    while i <= n >> 1:
        child = 2 * i
        if child < n and cmp(a[lo + child - 1], a[lo + child]) < 0:
            child += 1
        if not cmp(d, a[lo + child - 1]) < 0:
            break
        a[lo + i - 1] = a[lo + child - 1]
        i = child
    a[lo + i - 1] = d


def _insertion_sort(a: list[Any], lo: int, hi: int, cmp: Callable[[Any, Any], int]) -> None:
    for i in range(lo, hi - 1):
        t = a[i + 1]
        j = i
        while j >= lo and cmp(t, a[j]) < 0:
            a[j + 1] = a[j]
            j -= 1
        a[j + 1] = t


def percentile(values: Iterable[float], p: float) -> float | None:
    """Get-Percentile: linear-interpolated, over an unsorted set; None for an empty one."""
    s = sorted(float(v) for v in values)
    if not s:
        return None
    if len(s) == 1:
        return s[0]
    index = (len(s) - 1) * p
    low = math.floor(index)
    high = math.ceil(index)
    if low == high:
        return s[low]
    return s[low] + (s[high] - s[low]) * (index - low)


# ---------------------------------------------------------------------------
# Times: .NET ticks and unix seconds
# ---------------------------------------------------------------------------

_NET_ZERO = datetime(1, 1, 1)
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
EPOCH_TICKS = 621355968000000000
TICKS_PER_SECOND = 10_000_000
TICKS_PER_MINUTE = 600_000_000
TICKS_PER_DAY = 864_000_000_000


def ticks_of(at: datetime) -> int:
    """A wall-clock [datetime]'s .Ticks (an aware one is taken as its own wall clock)."""
    d = at.replace(tzinfo=None) - _NET_ZERO
    return (d.days * 86400 + d.seconds) * TICKS_PER_SECOND + d.microseconds * 10


def from_ticks(ticks: int) -> datetime:
    """The wall-clock [datetime] of some ticks, to the microsecond Python keeps."""
    return _NET_ZERO + timedelta(microseconds=ticks // 10)


def total_minutes(ticks: int) -> float:
    """TimeSpan.TotalMinutes: the ticks as a double, divided once."""
    return ticks / TICKS_PER_MINUTE


def file_ticks(st: os.stat_result) -> tuple[int, int]:
    """A file's (LastWriteTime.Ticks, LastWriteTimeUtc.Ticks)."""
    ns = st.st_mtime_ns
    utc = ns // 100 + EPOCH_TICKS
    wall = ticks_of(datetime.fromtimestamp(ns // 1_000_000_000)) + (ns % 1_000_000_000) // 100
    return wall, utc


def unix_from_utc_ticks(ticks: int) -> float:
    """ConvertTo-UnixSeconds of a UTC [datetime]: whole milliseconds, as a double."""
    return ((ticks - EPOCH_TICKS) // 10_000) / 1000.0


def to_unix(when: datetime) -> float:
    """ConvertTo-UnixSeconds: a naive time is this machine's wall clock (ToUniversalTime)."""
    utc = when.astimezone(timezone.utc)
    return ((utc - EPOCH) // timedelta(milliseconds=1)) / 1000.0


def from_unix(seconds: float) -> datetime:
    """ConvertFrom-UnixSeconds: an aware UTC time, from [int64] (rounded, ties to even) milliseconds."""
    return EPOCH + timedelta(milliseconds=round(seconds * 1000))


def to_local(utc: datetime) -> datetime:
    """`.ToLocalTime()`: this machine's wall clock, naive."""
    return utc.astimezone().replace(tzinfo=None)


_ISO_UTC = re.compile(r"^(\d{4})-(\d\d)-(\d\d)T(\d{1,2}):(\d\d)(?::(\d\d)(?:\.(\d+))?)?Z$")


def utc_ticks(text: str) -> int:
    """
    `[datetime]::Parse(text, invariant, AdjustToUniversal -bor AssumeUniversal)` of the
    "...T10:30:00.000Z" a log carries, as UTC ticks. A time that is not one throws, as there.
    """
    m = _ISO_UTC.match(text)
    if not m:
        raise ValueError(f"String '{text}' was not recognized as a valid DateTime.")
    year, month, day, hour, minute, second, fraction = m.groups()
    base = datetime(int(year), int(month), int(day), int(hour), int(minute), int(second or 0))
    return ticks_of(base) + int((fraction or "0")[:7].ljust(7, "0"))


# ---------------------------------------------------------------------------
# The log directory
# ---------------------------------------------------------------------------

_PHASE_LOG = re.compile(r"^phase-(?P<target>.+)-(?P<stamp>\d{8}-\d{6})(?:-(?P<seq>\d+))?\.log$", re.IGNORECASE)


def _log_files(log_dir: str, prefix: str = "") -> list[os.DirEntry[str]]:
    """`Get-ChildItem -Path $LogDir -Filter '<prefix>*.log' -File`, in the directory's order."""
    try:
        with os.scandir(log_dir) as it:
            return [e for e in it if e.name.lower().startswith(prefix) and e.name.lower().endswith(".log")
                    and e.is_file()]
    except OSError:
        return []


def _stamp_ticks(stamp: str) -> int:
    """[datetime]::ParseExact(stamp, 'yyyyMMdd-HHmmss', $null), as ticks; a bad date throws."""
    return ticks_of(datetime(int(stamp[0:4]), int(stamp[4:6]), int(stamp[6:8]),
                             int(stamp[9:11]), int(stamp[11:13]), int(stamp[13:15])))


@dataclass
class LogStats:
    """One target in Get-TargetLogStats. The times are local wall-clock ticks."""

    target: str
    attempts: int
    minutes: float
    first: int
    last: int
    latest: int
    latest_log: str


def target_log_stats(log_dir: str) -> CaseInsensitiveDict[LogStats]:
    """
    Get-TargetLogStats: for each target (by the sanitised name its logs carry), its attempts, when
    it was first and last worked on, and the minutes its attempts spanned, summed.
    """
    stats: CaseInsensitiveDict[LogStats] = CaseInsensitiveDict()
    latest_seq: CaseInsensitiveDict[int] = CaseInsensitiveDict()
    if not os.path.exists(log_dir):
        return stats
    for f in _log_files(log_dir, "phase-"):
        m = _PHASE_LOG.match(f.name)
        if not m:
            continue
        name = m.group("target")
        start = _stamp_ticks(m.group("stamp"))
        seq = int(m.group("seq")) if m.group("seq") else 1
        wall, _ = file_ticks(f.stat())
        end = start if wall < start else wall
        if name not in stats:
            stats[name] = LogStats(target=name, attempts=0, minutes=0.0, first=start, last=end, latest=start,
                                   latest_log=f.path)
            latest_seq[name] = seq
        entry = stats[name]
        entry.attempts += 1
        entry.minutes += total_minutes(end - start)
        if start < entry.first:
            entry.first = start
        if end > entry.last:
            entry.last = end
        if (start, seq) > (entry.latest, latest_seq[name]):
            entry.latest = start
            latest_seq[name] = seq
            entry.latest_log = f.path
    return stats


# ---------------------------------------------------------------------------
# Claude's allowance readings
# ---------------------------------------------------------------------------

def _from_json(line: str) -> Any:
    """ConvertFrom-Json (pwsh 7.6): the same key twice is the last one; keys differing in case throw."""
    from phasekit.accounts import from_json_object  # accounts imports streams, which imports this module

    return json.loads(line, object_pairs_hook=from_json_object)


@dataclass
class RateReading:
    """One window of a rate_limit_event (Get-RateLimitReadings)."""

    window: str
    status: str
    util: float | None
    resets_at: float


_RL_TYPE = re.compile(r'"rateLimitType":"([a-z_]+)"')
_RL_STATUS = re.compile(r'"status":"([a-z_]+)"')
_RL_RESETS = re.compile(r'"resetsAt":(\d+)')
_RL_UTIL = re.compile(r'"utilization":([\d.]+)')


def rate_limit_readings(line: str) -> list[RateReading]:
    """
    Get-RateLimitReadings: one reading per window a `rate_limit_event` line names - every window
    of `unifiedWindows`, then the top-level one when it is not among them. A line that is not
    JSON (cut short) is read with the patterns, the first of each field.
    """
    out: list[RateReading] = []
    try:
        info = _prop(_from_json(line), "rate_limit_info")
    except ValueError:
        info = None
    if isinstance(info, dict):
        named: set[str] = set()
        unified = _prop(info, "unifiedWindows")
        if isinstance(unified, dict):
            for name, w in unified.items():
                if not isinstance(w, dict) or _prop(w, "resetsAt") is None:
                    continue
                named.add(name.casefold())
                util = _prop(w, "utilization")
                out.append(RateReading(name, _text(_prop(w, "status")), None if util is None else ps_double(util),
                                       ps_double(_prop(w, "resetsAt"))))
        kind = _text(_prop(info, "rateLimitType"))
        if (
            kind
            and kind.casefold() not in named
            and _prop(info, "resetsAt") is not None
            and _text(_prop(info, "status"))
        ):
            util = _prop(info, "utilization")
            out.append(RateReading(kind, _text(_prop(info, "status")), None if util is None else ps_double(util),
                                   ps_double(_prop(info, "resetsAt"))))
        return out
    kind_m, status_m, resets_m = _RL_TYPE.search(line), _RL_STATUS.search(line), _RL_RESETS.search(line)
    if kind_m and status_m and resets_m:
        util_m = _RL_UTIL.search(line)
        out.append(RateReading(kind_m.group(1), status_m.group(1), float(util_m.group(1)) if util_m else None,
                               float(resets_m.group(1))))
    return out


_ACCOUNT_NOTE = re.compile(re.escape(NOTE_MARKER) + r" account (\S+)")
_TIMESTAMP = re.compile(r'^\{.*?"timestamp"\s*:\s*"(\d{4}-\d\d-\d\dT[\d:.]+Z)"')
_TYPE_FIELD = re.compile(r'"type"\s*:\s*"(system|assistant|rate_limit_event|result)"', re.IGNORECASE)


def is_rate_limit_line(line: str) -> bool:
    """Whether `line` is a `rate_limit_event` JSON object regardless of key order."""
    if not line.lstrip().startswith("{") or "rate_limit_event" not in line:
        return False
    try:
        ev = json.loads(line)
        return isinstance(ev, dict) and str(ev.get("type", "")).lower() == "rate_limit_event"
    except ValueError:
        return bool(re.search(r'"type"\s*:\s*"rate_limit_event"', line))


@dataclass
class LogReading:
    """One allowance reading of Read-LogReadings: under which account, and when (unix seconds)."""

    account: str
    window: str
    pct: float
    resets_at: float
    t: float


def read_log_readings(log_path: str) -> list[LogReading]:
    """
    Read-LogReadings: every allowance reading in one log, with the account named by the last
    "[phasekit] account" line above it, and the latest timestamp above it (else the log's write).
    """
    account: str | None = None
    last: int | None = None
    written: float | None = None
    out: list[LogReading] = []
    with open(log_path, encoding="utf-8-sig", errors="replace") as fh:
        for raw_line in fh:
            line = raw_line[:-1] if raw_line.endswith("\n") else raw_line
            if line.startswith(NOTE_MARKER):
                m = _ACCOUNT_NOTE.search(line)
                if m:
                    account = m.group(1)
                continue
            if '"timestamp"' in line:
                ts = _TIMESTAMP.match(line)
                if ts:
                    t = utc_ticks(ts.group(1))
                    if last is None or t > last:
                        last = t
            if not account or not is_rate_limit_line(line):
                continue
            if last is not None:
                when = unix_from_utc_ticks(last)
            else:
                if written is None:
                    written = unix_from_utc_ticks(file_ticks(os.stat(log_path))[1])
                when = written
            for r in rate_limit_readings(line):
                if r.status.lower() == "rejected":
                    pct = 1.0
                elif r.util is not None:
                    pct = r.util
                else:
                    continue
                out.append(LogReading(account, r.window, pct, r.resets_at, when))
    return out


@dataclass
class AccountReading:
    """The latest reading of one account's window (Get-AccountReadings)."""

    pct: float
    resets_at: float
    t: float


# Parsed logs, keyed by normalized path -> (size, mtime_ns, readings), as pwsh's $script:ReadingsCache.
_READINGS_CACHE: dict[str, tuple[int, int, list[LogReading]]] = {}


Readings = CaseInsensitiveDict[CaseInsensitiveDict["AccountReading"]]


def account_readings(log_dir: str, now: datetime, days: int = 8) -> Readings:
    """
    Get-AccountReadings: for each account and each window, the latest reading of the logs written
    in the last `days` days. A reading whose window has since reset is kept: the dashboard says
    the window reset, instead of the window vanishing as if it had never been read.
    """
    out: Readings = CaseInsensitiveDict()
    norm_dir = _norm_cache_path(log_dir)
    if not os.path.exists(log_dir):
        _prune_dir_cache(_READINGS_CACHE, norm_dir, set())
        return out
    since = ticks_of(now) - days * TICKS_PER_DAY
    live_paths: set[str] = set()
    for f in _log_files(log_dir):
        try:
            st = f.stat()
        except OSError:
            continue
        key = _norm_cache_path(f.path)
        live_paths.add(key)
        wall, _ = file_ticks(st)
        if wall < since:
            continue
        cached = _READINGS_CACHE.get(key)
        if cached is not None and cached[0] == st.st_size and cached[1] == st.st_mtime_ns:
            found = cached[2]
        else:
            found = read_log_readings(f.path)
            _READINGS_CACHE[key] = (st.st_size, st.st_mtime_ns, found)
        for r in found:
            if r.account not in out:
                out[r.account] = CaseInsensitiveDict()
            mine = out[r.account]
            prev = mine.get(r.window)
            # Within one window the share only grows; a later window replaces an earlier one.
            if (prev is None or r.resets_at > prev.resets_at
                    or (r.resets_at == prev.resets_at
                        and (r.pct > prev.pct or (r.pct == prev.pct and r.t > prev.t)))):
                mine[r.window] = AccountReading(r.pct, r.resets_at, r.t)
    _prune_dir_cache(_READINGS_CACHE, norm_dir, live_paths)
    return out


def shared_account_readings(log_dir: str, now: datetime, days: int = 8) -> Readings:
    """
    account_readings, with what other projects and `phasekit account -Live` read added, and
    this project's readings shared with them in turn (accounts.share_readings).
    """
    from phasekit.accounts import share_readings  # accounts imports this module

    return share_readings(account_readings(log_dir, now, days), to_unix(now))


# ---------------------------------------------------------------------------
# Pace
# ---------------------------------------------------------------------------

@dataclass
class RunPace:
    """Get-RunPace: the median target over what is left, and the wall clock since the start."""

    samples: int
    typical_minutes: float | None
    quick_minutes: float | None
    observed_minutes: float | None
    working_left: float | None
    observed_left: float | None


def run_pace(target_minutes: list[float], elapsed_minutes: float | None, finished: int, remaining: int) -> RunPace:
    typical = percentile(target_minutes, 0.5)
    quick = percentile(target_minutes, 0.25)
    observed = None
    if finished > 0 and elapsed_minutes is not None and elapsed_minutes > 0:
        observed = elapsed_minutes / finished
    return RunPace(samples=len(target_minutes), typical_minutes=typical, quick_minutes=quick,
                   observed_minutes=observed,
                   working_left=None if typical is None else typical * remaining,
                   observed_left=None if observed is None else observed * remaining)


# Price ratio against Opus, for a target that will run on another model (Get-ModelCostRatio).
MODEL_COST_RATIO: dict[str, float] = {"opus": 1.0, "sonnet": 0.6, "haiku": 0.2}


def model_cost_ratio(model: Any) -> float:
    m = lower_invariant(_text(model))
    for k, ratio in MODEL_COST_RATIO.items():
        if k in m:
            return ratio
    return 1.0


# ---------------------------------------------------------------------------
# What the forecast reads: Read-LogUsage, Get-UsageHistory and the spend index
# ---------------------------------------------------------------------------

_RID = re.compile(r'"request_id"\s*:\s*"([^"]+)"')
_READ_TOKENS = re.compile(r'"cache_read_input_tokens"\s*:\s*(\d+)')
_WRITE_TOKENS = re.compile(r'"cache_creation_input_tokens"\s*:\s*(\d+)')
_FRESH_TOKENS = re.compile(r'"input_tokens"\s*:\s*(\d+)')


def _parse_usage_event(line: str) -> tuple[str, dict[str, Any] | None]:
    if not line.lstrip().startswith("{"):
        return "", None
    if not any(k in line for k in ('"init"', '"assistant"', '"rate_limit_event"', '"result"')):
        return "", None
    try:
        ev = json.loads(line)
        if isinstance(ev, dict):
            return str(ev.get("type", "")).lower(), ev
    except ValueError:
        m = _TYPE_FIELD.search(line)
        if m:
            return m.group(1).lower(), None
    return "", None


def _weight_from_event(line: str, ev: dict[str, Any] | None) -> tuple[str | None, float]:
    if ev is not None:
        rid_val = ev.get("request_id")
        rid = str(rid_val) if rid_val is not None and rid_val != "" else None
        msg = ev.get("message")
        usage = msg.get("usage") if isinstance(msg, dict) else None
        if isinstance(usage, dict):
            w = (
                float(usage.get("cache_read_input_tokens") or 0) * 0.1
                + float(usage.get("cache_creation_input_tokens") or 0) * 1.25
                + float(usage.get("input_tokens") or 0)
            )
            return rid, w
        return rid, _request_weight(line)
    m = _RID.search(line)
    return (m.group(1) if m else None), _request_weight(line)


@dataclass
class _Segment:
    requests: dict[str, tuple[float, float]] = field(default_factory=dict)  # folded id -> (t, w)
    usd: float | None = None


def read_log_usage(log_path: str) -> dict[str, Any]:
    """
    Read-LogUsage: one log reduced to what the forecast needs, in the shape usage-cache.json
    keeps: the requests as (t, usd, w), the allowance events, the minutes of real activity (gaps
    under a quarter of an hour), the measured cost, and the weight of a session still open.
    """
    segments: list[_Segment] = []
    current: _Segment | None = None
    limits: list[dict[str, Any]] = []
    prev: int | None = None
    last: int | None = None
    active = 0.0
    proc_usd = [0.0]
    with open(log_path, encoding="utf-8-sig", errors="replace") as fh:
        for raw_line in fh:
            line = raw_line[:-1] if raw_line.endswith("\n") else raw_line
            ts = _TIMESTAMP.match(line)
            if ts:
                t = utc_ticks(ts.group(1))
                if prev is not None:
                    gap = total_minutes(t - prev)
                    if 0 < gap < 15:
                        active += gap
                if prev is None or t > prev:
                    prev = t
                last = t

            if line.startswith(NOTE_MARKER):
                proc_usd[0] = 0.0
                continue

            ev_type, ev = _parse_usage_event(line)
            if ev_type == "system" and (
                (ev is not None and str(ev.get("subtype", "")).lower() == "init")
                or (ev is None and '"subtype"' in line and '"init"' in line)
            ):
                current = _Segment()
                segments.append(current)
                continue

            if ev_type == "assistant" and '"request_id"' in line:
                if current is None:
                    current = _Segment()
                    segments.append(current)
                rid, weight = _weight_from_event(line, ev)
                if not rid or last is None:
                    continue
                folded = rid.casefold()
                if folded not in current.requests:
                    current.requests[folded] = (unix_from_utc_ticks(last), weight)
                continue

            if ev_type == "rate_limit_event":
                found = rate_limit_readings(line)
                if not found:
                    continue
                when = (unix_from_utc_ticks(last) if last is not None
                        else unix_from_utc_ticks(file_ticks(os.stat(log_path))[1]))
                for r in found:
                    limits.append({"t": when, "type": r.window, "status": r.status, "resetsAt": r.resets_at,
                                   "util": r.util})
                continue

            if ev_type == "result" and '"total_cost_usd"' in line:
                raw_usd = ev.get("total_cost_usd") if ev is not None else None
                cost_val = (
                    float(raw_usd) if isinstance(raw_usd, (int, float)) and not isinstance(raw_usd, bool) else None
                )
                if cost_val is None:
                    cost = _COST.search(line)
                    cost_val = float(cost.group(1)) if cost else None
                if cost_val is not None and current is not None:
                    current.usd = cost_increment(cost_val, proc_usd)
                    current = None

    return _price_segments(segments, limits, active)


def _request_weight(line: str) -> float:
    """What one request weighs: cache reads at a tenth, cache writes at 1.25, fresh input whole."""
    read, write, fresh = _READ_TOKENS.search(line), _WRITE_TOKENS.search(line), _FRESH_TOKENS.search(line)
    weight = 0.0
    if read:
        weight += float(read.group(1)) * 0.1
    if write:
        weight += float(write.group(1)) * 1.25
    if fresh:
        weight += float(fresh.group(1))
    return weight


def _price_segments(segments: list[_Segment], limits: list[dict[str, Any]], active: float) -> dict[str, Any]:
    """
    The end of Read-LogUsage: the finished sessions priced, the open one left for the caller,
    in the shape (and the key order) usage-cache.json keeps.
    """
    requests: list[dict[str, Any]] = []
    usd = 0.0
    priced = True
    open_weight = 0.0
    for seg in segments:
        reqs = list(seg.requests.values())
        total = _measure_sum(w for _, w in reqs)
        if seg.usd is None:
            priced = False
            for at, w in reqs:
                requests.append({"t": at, "usd": None, "w": w})
                open_weight += w
            continue
        usd += seg.usd
        for at, w in reqs:
            share = seg.usd * w / total if total is not None and total > 0 else seg.usd / max(1, len(reqs))
            requests.append({"t": at, "usd": share, "w": w})
    priced_weight = _measure_sum(r["w"] for r in requests if r["usd"] is not None)
    return {"requests": requests, "limits": limits, "active": active, "usd": usd, "priced": priced,
            "openWeight": open_weight, "pricedWeight": 0.0 if priced_weight is None else priced_weight}


def _measure_sum(values: Iterable[float]) -> float | None:
    """(... | Measure-Object -Sum).Sum: the doubles added in order; nothing in is no sum."""
    total: float | None = None
    for v in values:
        total = (0.0 if total is None else total) + v
    return total


@dataclass
class TargetUsage:
    """One target in the spend index: its cost, its active minutes, its first and last request."""

    target: str
    usd: float = 0.0
    active: float = 0.0
    last_t: float = 0.0
    first_t: float = 0.0


@dataclass
class SpendIndex:
    """New-SpendIndex: the requests by time with a running total, the allowance events, the targets."""

    times: list[float]
    cum: list[float]
    limits: list[Any]
    targets: CaseInsensitiveDict[TargetUsage]
    usd_per_weight: float = 0.0


def new_spend_index(requests: list[dict[str, float]], limits: list[Any],
                    targets: CaseInsensitiveDict[TargetUsage] | None = None, usd_per_weight: float = 0.0) -> SpendIndex:
    ordered = net_sort(requests, key=lambda r: _prop(r, "t"))
    times: list[float] = []
    cum: list[float] = []
    run = 0.0
    for r in ordered:
        run += ps_double(_prop(r, "usd"))
        times.append(ps_double(_prop(r, "t")))
        cum.append(run)
    return SpendIndex(times=times, cum=cum, limits=net_sort(limits, key=lambda e: _prop(e, "t")),
                      targets=CaseInsensitiveDict() if targets is None else targets, usd_per_weight=usd_per_weight)


def spend_before(history: SpendIndex, at: float) -> float:
    """Get-SpendBefore: the total spent at or before `at`."""
    i = bisect.bisect_right(history.times, at) - 1
    return 0.0 if i < 0 else history.cum[i]


def first_request_after(history: SpendIndex, after: float) -> float | None:
    """Get-FirstRequestAfter: the time of the first request strictly after `after`."""
    i = bisect.bisect_right(history.times, after)
    return None if i >= len(history.times) else history.times[i]


def spend_between(history: SpendIndex, start: float, end: float) -> float:
    """Get-SpendBetween."""
    if end < start:
        return 0.0
    return spend_before(history, end) - spend_before(history, start - 0.0005)


CACHE_NAME = "usage-cache.json"


def _read_usage_cache(path: str) -> CaseInsensitiveDict[Any]:
    """The cache file's entries by log name; a file that cannot be read is an empty cache."""
    cache: CaseInsensitiveDict[Any] = CaseInsensitiveDict()
    if not os.path.exists(path):
        return cache
    try:
        with open(path, "rb") as handle:
            raw = _from_json(handle.read().decode("utf-8-sig"))
    except (OSError, ValueError):
        return cache
    if isinstance(raw, dict):
        for name, value in raw.items():
            cache[name] = value
    return cache


def _json_text(text: str) -> str:
    out = json.dumps(text, ensure_ascii=False)
    for char, escape in _JSON_EXTRA.items():
        out = out.replace(char, escape)
    return out


def json_compact(value: Any) -> str:
    """ConvertTo-Json -Compress of plain data: Newtonsoft's escapes and its doubles."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return json_double(value)
    if isinstance(value, str):
        return _json_text(value)
    if isinstance(value, list):
        return "[" + ",".join(json_compact(v) for v in value) + "]"
    if isinstance(value, dict):
        return "{" + ",".join(_json_text(str(k)) + ":" + json_compact(v) for k, v in value.items()) + "}"
    return _json_text(str(value))


def _cache_key_order(entry: Any) -> tuple[int, int]:
    """Return `(ticks, size)` for a usage cache entry so older parses never overwrite newer ones."""
    key = _prop(entry, "key") if isinstance(entry, dict) else None
    if not isinstance(key, str):
        return -1, -1
    parts = key.rsplit("|", 2)
    if len(parts) != 3:
        return -1, -1
    try:
        return int(parts[2]), int(parts[1])
    except ValueError:
        return -1, -1


def _write_usage_cache(
    cache_path: str,
    log_dir: str,
    files: CaseInsensitiveDict[tuple[str, Any]],
    cache: CaseInsensitiveDict[Any],
) -> None:
    """Write updated usage cache atomically under a lock, preserving concurrently added entries."""
    with file_lock(f"{cache_path}.lock"):
        disk_cache = _read_usage_cache(cache_path)
        keep: dict[str, Any] = {}
        for name in files:
            mine = cache[name]
            disk = disk_cache.get(name)
            keep[name] = disk if disk is not None and _cache_key_order(disk) > _cache_key_order(mine) else mine
        for name, entry in disk_cache.items():
            if name not in files and os.path.exists(os.path.join(log_dir, name)):
                keep[name] = entry
        atomic_write_bytes(cache_path, (json_compact(keep) + os.linesep).encode("utf-8", errors="replace"))


def usage_history(log_dir: str) -> SpendIndex:
    """
    Get-UsageHistory: every phase log of the directory, read once and kept in usage-cache.json
    by name, size and write time, so only the log being written is read again.
    """
    cache_path = os.path.join(log_dir, CACHE_NAME)
    cache = _read_usage_cache(cache_path)
    files: CaseInsensitiveDict[tuple[str, Any]] = CaseInsensitiveDict()  # name -> (target, usage)
    dirty = False
    for f in net_sort(_log_files(log_dir, "phase-"), key=lambda e: e.name):
        m = _PHASE_LOG.match(f.name)
        if not m:
            continue
        st = f.stat()
        # v2: a result's cost is the growth of its process's running total. v3: every window of
        # a rate_limit_event's unifiedWindows is read.
        key = f"v3|{f.name}|{st.st_size}|{file_ticks(st)[1]}"
        entry = cache.get(f.name)
        cached_key = _prop(entry, "key") if isinstance(entry, dict) else None
        if isinstance(cached_key, str) and cached_key.casefold() == key.casefold():
            usage = _prop(entry, "usage")
        else:
            usage = read_log_usage(f.path)
            cache[f.name] = {"key": key, "usage": usage}
            dirty = True
        files[f.name] = (m.group("target"), usage)

    if dirty:
        with contextlib.suppress(Exception):
            _write_usage_cache(cache_path, log_dir, files, cache)

    # One USD per weight unit, from the finished sessions, prices the open one.
    priced_usd = 0.0
    priced_w = 0.0
    for name in files:
        u = files[name][1]
        priced_usd += ps_double(_prop(u, "usd"))
        priced_w += ps_double(_prop(u, "pricedWeight"))
    usd_per_weight = priced_usd / priced_w if priced_w > 0 else 0.0

    requests: list[dict[str, float]] = []
    limits: list[Any] = []
    targets: CaseInsensitiveDict[TargetUsage] = CaseInsensitiveDict()
    for name in files:
        target, u = files[name]
        cost = ps_double(_prop(u, "usd")) + ps_double(_prop(u, "openWeight")) * usd_per_weight
        reqs = ps_array(_prop(u, "requests"))
        for r in reqs:
            usd = _prop(r, "usd")
            price = ps_double(usd) if usd is not None else ps_double(_prop(r, "w")) * usd_per_weight
            requests.append({"t": ps_double(_prop(r, "t")), "usd": price})
        limits.extend(ps_array(_prop(u, "limits")))  # @($null) is one null, as in pwsh
        if target not in targets:
            targets[target] = TargetUsage(target=target)
        tu = targets[target]
        tu.usd += cost
        tu.active += ps_double(_prop(u, "active"))
        stamps = [ps_double(_prop(r, "t")) for r in reqs]
        if stamps:
            latest, earliest = max(stamps), min(stamps)
            if latest > tu.last_t:
                tu.last_t = latest
            if tu.first_t == 0 or earliest < tu.first_t:
                tu.first_t = earliest
    return new_spend_index(requests, limits, targets, usd_per_weight)
