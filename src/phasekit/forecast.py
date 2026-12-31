"""
When the sequence ends, allowance included, and what one screen of `phasekit dashboard` shows:
the port of Get-AllowanceModel, Invoke-ForecastWalk, Get-CompletionForecast,
ConvertTo-ForecastSummary, Format-ForecastLines, Format-AccountLines and Get-DashboardFrame
(legacy/pwsh/lib/PhaseKit.ps1).

The forecast walks the remaining work through the five-hour and the weekly allowance windows,
as the logs have measured them (usage.usage_history). Everything it reads comes from the logs,
the plan and the repository; the dashboard keeps no state of its own.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import socket
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from phasekit import accounts as accounts_module
from phasekit.config import Config, ps_str, ps_truthy, resolve_date_format
from phasekit.git import RepoSnapshot, repo_snapshot, safe_name, target_done
from phasekit.lessons import ieq, lower_invariant
from phasekit.models import SequenceEntry, agent_backend, auto_sequence, resolve_target_model
from phasekit.plan import CaseInsensitiveDict, Outline, ledger_labels, plan_outline, read_lines
from phasekit.prompt import _prop
from phasekit.resilience import pause_state
from phasekit.sequence_state import RunnerState, _process_start, runner_state
from phasekit.streams import now as phasekit_now
from phasekit.usage import (
    AccountReading,
    LogStats,
    RunPace,
    SpendIndex,
    TargetSpend,
    file_ticks,
    first_request_after,
    from_unix,
    json_compact,
    json_double,
    log_spend,
    model_cost_ratio,
    net_double,
    net_percent0,
    net_sort,
    percentile,
    ps_double,
    round_even,
    run_pace,
    sequence_spend,
    shared_account_readings,
    spend_between,
    target_log_stats,
    target_spend,
    ticks_of,
    to_local,
    to_unix,
    total_minutes,
    usage_history,
)

# The two windows of a subscription, and their length in hours ($script:AllowanceWindowHours).
ALLOWANCE_WINDOW_HOURS: dict[str, int] = {"five_hour": 5, "seven_day": 168}

# The smallest share a window's size is measured from: Claude rounds a share to two decimals.
ALLOWANCE_READING_FLOOR = 0.05

DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


@dataclass(frozen=True)
class DateFormats:
    """Resolved format strings for every date rendered by dashboard, forecast, and account."""

    stamp: str
    forecast: str
    reset: str
    read_same_day: str
    read_other_day: str
    wait_same_day: str
    wait_other_day: str
    range_same_day: str


def date_formats(spec: str = "") -> DateFormats:
    """Return the DateFormats for a user-supplied preset/pattern, or the defaults when empty."""
    resolved = resolve_date_format(spec)
    if not resolved:
        return DEFAULT_DATE_FORMATS
    return _expand_date_format(resolved)


def _expand_date_format(resolved: str) -> DateFormats:
    """Every kind of moment in one resolved date format, with the time and, where it helps, the weekday."""
    if "HH" in resolved or "mm" in resolved:
        return DateFormats(
            stamp=resolved,
            forecast=resolved,
            reset=resolved,
            read_same_day=resolved,
            read_other_day=resolved,
            wait_same_day=resolved,
            wait_other_day=resolved,
            range_same_day="HH:mm",
        )
    with_time = f"{resolved} HH:mm"
    with_day = with_time if "ddd" in resolved else f"ddd {with_time}"
    return DateFormats(
        stamp=with_time,
        forecast=with_day,
        reset=with_day,
        read_same_day=with_time,
        read_other_day=with_time,
        wait_same_day=with_time,
        wait_other_day=with_time,
        range_same_day="HH:mm",
    )


# With no "dateFormat" set, every moment reads day/month/year: an hour alone, or a day without
# its year, leaves the owner guessing which day a reset, a wait or a forecast means.
DEFAULT_DATE_FORMATS = _expand_date_format("dd/MM/yyyy")


def invariant(at: datetime, fmt: str) -> str:
    """`.ToString(fmt, [cultureinfo]::InvariantCulture)` for the formats used here."""
    out = fmt.replace("ddd", "\x00").replace("yyyy", f"{at.year:04d}").replace("dd", f"{at.day:02d}")
    out = out.replace("MM", f"{at.month:02d}").replace("HH", f"{at.hour:02d}").replace("mm", f"{at.minute:02d}")
    out = out.replace("ss", f"{at.second:02d}")
    return out.replace("\x00", DAY_NAMES[at.weekday()])


# ---------------------------------------------------------------------------
# The allowance
# ---------------------------------------------------------------------------

@dataclass
class Window:
    """One window of Get-AllowanceModel: its size in USD, how full it is now, when it resets."""

    type: str
    hours: int
    size: float | None
    readings: int
    used: float
    reading: float | None
    resets_at: float | None


def _reading_of(event: Any) -> float | None:
    if ieq(_prop(event, "status"), "rejected"):
        return 1.0
    util = _prop(event, "util")
    return None if util is None else ps_double(util)


def allowance_model(history: SpendIndex, now: float) -> dict[str, Window]:
    """
    Get-AllowanceModel: each window's size, measured from the last reading of each of its
    windows (the weekly size from the most recent week, the five-hour one as the median of the
    last ten), and how full the current window is.
    """
    model: dict[str, Window] = {}
    for kind, hours in ALLOWANCE_WINDOW_HOURS.items():
        length = hours * 3600.0
        events = net_sort([e for e in history.limits if ieq(_prop(e, "type"), kind)], key=lambda e: _prop(e, "t"))

        # Group-Object resetsAt, in the order the groups first appear, then by the number.
        groups: dict[float, list[Any]] = {}
        for e in events:
            groups.setdefault(ps_double(_prop(e, "resetsAt")), []).append(e)
        sizes: list[float] = []
        for resets in net_sort(list(groups), key=lambda k: float(net_double(k))):
            usable = [e for e in groups[resets]
                      if (u := _reading_of(e)) is not None and u >= ALLOWANCE_READING_FLOOR]
            last = net_sort(usable, key=lambda e: _prop(e, "t"))[-1:]
            if not last:
                continue
            u = _reading_of(last[0])
            assert u is not None
            spent = spend_between(history, float(net_double(resets)) - length, ps_double(_prop(last[0], "t")))
            if spent > 0:
                sizes.append(spent / u)
        size: float | None
        if not sizes:
            size = None
        elif kind == "seven_day":
            size = sizes[-1]
        else:
            size = percentile(sizes[-10:], 0.5)

        end: float | None = None
        if events:
            end = ps_double(_prop(events[-1], "resetsAt"))
            if kind == "seven_day":
                while end <= now:
                    end += length
            elif end <= now:
                # The window the logs last named has closed. If work went on after it, the first
                # request after the close opened the current one.
                opened = first_request_after(history, end)
                end = opened + length if opened is not None and opened + length > now else None

        used = 0.0
        measured: float | None = None
        if end is not None:
            reading = [
                e for e in events
                if (resets := _prop(e, "resetsAt")) is not None
                and ps_double(resets) == ps_double(end)
                and _reading_of(e) is not None
            ][-1:]
            if reading:
                measured = _reading_of(reading[0])
            if size is not None and size > 0:
                start = end - length
                base = 0.0
                # The reading already holds the request it came with: only what was spent after it.
                if reading:
                    base = measured if measured is not None else 0.0
                    start = ps_double(_prop(reading[0], "t")) + 0.001
                used = base + spend_between(history, start, now) / size
            elif measured is not None:
                used = measured

        model[kind] = Window(type=kind, hours=hours, size=size, readings=len(sizes), used=min(1.0, used),
                             reading=measured, resets_at=end)
    return model


@dataclass
class _WalkWindow:
    length: float
    size: float | None
    used: float
    end: float | None
    fixed: bool


@dataclass
class Walk:
    finish: float
    waits: int


@dataclass
class WalkAllowance:
    """What a walk starts from in one window: a Window, or a fresh one (-Elsewhere 'account')."""

    size: float | None
    used: float
    resets_at: float | None


def forecast_walk(work: list[tuple[float, float]], allowance: dict[str, Any], now: float,
                  overhead_minutes: float = 8, free_from: float | None = None) -> Walk:
    """
    Invoke-ForecastWalk: the work, (minutes, usd) pieces, walked through the windows minute by
    minute of work. A full window stops the clock until its reset; one of unknown size never does.
    From `free_from` on (unix seconds) no window does: a limitFallback that is spent is back then.
    """
    t = now
    wins: list[_WalkWindow] = []
    for kind, hours in ALLOWANCE_WINDOW_HOURS.items():
        a = allowance.get(kind)
        size: float | None = None
        used = 0.0
        if a is not None and a.size is not None and a.size != 0:  # `$a -and $a.size`
            size = float(a.size)
            used = float(a.used) * size
        wins.append(_WalkWindow(length=hours * 3600.0, size=size, used=used,
                                end=a.resets_at if a is not None else None, fixed=kind == "seven_day"))
    waits = 0
    for minutes, usd in work:
        left = minutes * 60.0
        if left <= 0:
            continue
        rate = usd / left
        guard = 0
        while left > 0.5 and guard < 100000:
            guard += 1
            if free_from is not None and t >= free_from:
                t += left
                break
            # Windows that ended give their room back.
            for w in wins:
                if w.end is not None and t >= w.end:
                    w.used = 0.0
                    if w.fixed:
                        while t >= w.end:
                            w.end += w.length
                    else:
                        w.end = None
                if w.end is None and not w.fixed:
                    w.end = t + w.length

            step = left if free_from is None else min(left, free_from - t)
            blocked: _WalkWindow | None = None
            for w in wins:
                if w.end is not None:
                    step = min(step, w.end - t)
                if w.size is None or rate <= 0:
                    continue
                room = w.size - w.used
                if room <= 1e-9:
                    if blocked is None or _gt(w.end, blocked.end):
                        blocked = w
                    continue
                step = min(step, room / rate)

            if blocked is not None:
                if blocked.end is None:
                    blocked.end = t + blocked.length
                t = blocked.end if free_from is None else min(blocked.end, free_from)
                waits += 1
                continue

            step = max(step, 1.0)
            t += step
            left -= step
            for w in wins:
                w.used += step * rate
        t += overhead_minutes * 60.0
    return Walk(finish=t, waits=waits)


def _gt(a: float | None, b: float | None) -> bool:
    """`$a -gt $b` with a null on either side: null is never greater, anything is greater than null."""
    if a is None:
        return False
    return True if b is None else a > b


# ---------------------------------------------------------------------------
# The forecast
# ---------------------------------------------------------------------------

@dataclass
class Finish:
    finish: datetime  # UTC, aware
    waits: int
    work_minutes: float


@dataclass
class Forecast:
    """Get-CompletionForecast: three walks, the quickest quarter, the typical and the slowest."""

    now: datetime
    samples: int
    overhead_minutes: float
    elsewhere: str
    allowance: dict[str, Window]
    quick: Finish | None = None
    typical: Finish | None = None
    slow: Finish | None = None
    # The median agent time of the targets measured, which the typical walk gives each target.
    typical_target: float | None = None
    # Every model of limitFallback has spent its quota: when the first is back (local).
    fallback_back: datetime | None = None


@dataclass
class _Sample:
    minutes: float
    usd_opus: float
    last_t: float


def completion_forecast(rows: list[Row], history: SpendIndex, recent: int = 12, at: datetime | None = None,
                        elsewhere: str = "none", fallback_back: datetime | None = None,
                        claude_back: datetime | None = None) -> Forecast:
    """
    Get-CompletionForecast: when the sequence ends, from the last `recent` finished targets. A
    target on another model is priced by the model ratio; one already running owes what is left
    of a typical one, never less than a tenth. `elsewhere` says where the work goes when the
    measured allowance is full: 'none' (it waits), 'account' (a free account, an empty
    allowance), 'fallback' (limitFallback: nothing waits). `fallback_back` is when a limitFallback
    whose quota is spent too is back: until then the work waits for Claude's resets, after it for
    none. With `elsewhere` 'back' every Claude account is spent as well and the first is back at
    `claude_back`, on an empty allowance: the work starts at the sooner of the two.
    """
    moment = at if at is not None else phasekit_now()
    now = to_unix(moment)

    samples: list[_Sample] = []
    for row in rows:
        if not ieq(row.state, "done"):
            continue
        name = safe_name(row.target)
        if name not in history.targets:
            continue
        h = history.targets[name]
        if h.active <= 0 or h.usd <= 0:
            continue
        samples.append(_Sample(minutes=h.active, usd_opus=h.usd / model_cost_ratio(row.model), last_t=h.last_t))
    samples = net_sort(samples, key=lambda s: s.last_t)[-recent:]

    # Between two targets the gates, the review and the merge run: the gap from one target's last
    # request to the next one's first. Two hours or more was a wait, not overhead.
    overhead = 8.0
    spans = net_sort([u for u in history.targets.values() if u.first_t > 0 and 0 < u.last_t <= now],
                     key=lambda u: u.first_t)
    gaps: list[float] = []
    for i in range(1, len(spans)):
        gap = (spans[i].first_t - spans[i - 1].last_t) / 60.0
        if 0 < gap < 120:
            gaps.append(gap)
    gaps = gaps[-recent:]
    if len(gaps) >= 3:
        median = percentile(gaps, 0.5)
        assert median is not None
        overhead = median

    allowance = allowance_model(history, now)
    free_from = to_unix(fallback_back) if fallback_back is not None else None
    start = now
    if free_from is not None and claude_back is not None:
        start = max(now, min(free_from, to_unix(claude_back)))
    walk_allowance: dict[str, Any]
    if elsewhere == "fallback":
        walk_allowance = {"five_hour": None, "seven_day": None}
    elif elsewhere in ("account", "back"):
        walk_allowance = {}
        for kind, hours in ALLOWANCE_WINDOW_HOURS.items():
            a = allowance.get(kind)
            # A five-hour window opens with the first request; a week is assumed to start now.
            walk_allowance[kind] = WalkAllowance(size=a.size if a is not None else None, used=0.0,
                                                 resets_at=start + hours * 3600.0 if kind == "seven_day" else None)
    else:
        walk_allowance = dict(allowance)

    result = Forecast(now=from_unix(now), samples=len(samples), overhead_minutes=overhead, elsewhere=elsewhere,
                      allowance=allowance, fallback_back=fallback_back)
    if not samples:
        return result

    pending = [row for row in rows if not ieq(row.state, "done")]
    for which, q in (("quick", 0.25), ("typical", 0.5), ("slow", 0.75)):
        minutes = percentile([s.minutes for s in samples], q)
        usd = percentile([s.usd_opus for s in samples], q)
        assert minutes is not None and usd is not None
        if which == "typical":
            result.typical_target = minutes
        work: list[tuple[float, float]] = []
        total = 0.0
        for row in pending:
            m = minutes
            c = usd * model_cost_ratio(row.model)
            if any(ieq(row.state, s) for s in ("running", "stalled", "merging", "parked")):
                name = safe_name(row.target)
                if name in history.targets:
                    h = history.targets[name]
                    m = max(minutes - h.active, minutes * 0.1)
                    c = max(c - h.usd, c * 0.1)
            work.append((m, c))
            total += m
        walk = forecast_walk(work, walk_allowance, start, overhead, free_from)
        waits = walk.waits + (1 if start > now else 0)
        setattr(result, which, Finish(finish=from_unix(walk.finish), waits=waits, work_minutes=total))
    return result


def _iso(utc: datetime | None) -> str | None:
    return None if utc is None else invariant(to_local(utc), "yyyy-MM-ddTHH:mm:ss")


def _window_summary(a: Window | None) -> dict[str, Any] | None:
    if a is None:
        return None
    return {
        "used": round_even(a.used, 3) if a.size is not None or a.reading is not None else None,
        "resetsAt": _iso(from_unix(a.resets_at)) if a.resets_at is not None else None,
        "sizeUsd": round_even(a.size, 1) if a.size is not None else None,
        "readings": a.readings,
    }


def forecast_summary(forecast: Forecast | None) -> dict[str, Any]:
    """ConvertTo-ForecastSummary: the forecast as plain data, local times in ISO 8601."""
    if forecast is None:
        return {"available": False}
    return {
        "available": forecast.typical is not None,
        "samples": forecast.samples,
        "quick": _iso(forecast.quick.finish) if forecast.quick else None,
        "typical": _iso(forecast.typical.finish) if forecast.typical else None,
        "slow": _iso(forecast.slow.finish) if forecast.slow else None,
        "workMinutes": round_even(forecast.typical.work_minutes) if forecast.typical else None,
        "fiveHour": _window_summary(forecast.allowance.get("five_hour")),
        "sevenDay": _window_summary(forecast.allowance.get("seven_day")),
    }


def json_pretty(value: Any, level: int = 0) -> str:
    """ConvertTo-Json (not -Compress) of plain data: two-space indent, "key": value, "\\n" breaks."""
    pad = "  " * (level + 1)
    if isinstance(value, dict):
        if not value:
            return "{}"
        items = [f"{pad}{json_compact(str(k))}: {json_pretty(v, level + 1)}" for k, v in value.items()]
        return "{\n" + ",\n".join(items) + "\n" + "  " * level + "}"
    if isinstance(value, list):
        if not value:
            return "[]"
        return "[\n" + ",\n".join(pad + json_pretty(v, level + 1) for v in value) + "\n" + "  " * level + "]"
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return json_double(value)
    return json_compact(str(value))


@dataclass
class Line:
    """One (text, colour) pair the dashboard prints."""

    text: str
    colour: str


def _forecast_range(forecast: Forecast, fmts: DateFormats = DEFAULT_DATE_FORMATS) -> str:
    """The quickest and the slowest walk, as precise as tells them apart: times on one day."""
    assert forecast.quick is not None and forecast.slow is not None
    quick, slow = to_local(forecast.quick.finish), to_local(forecast.slow.finish)
    fmt = fmts.range_same_day if quick.date() == slow.date() else fmts.forecast
    first, last = invariant(quick, fmt), invariant(slow, fmt)
    return "" if first == last else f"   (between {first} and {last})"


def format_forecast_lines(forecast: Forecast | None, walking: bool = True,
                          date_format: str = "") -> list[Line]:
    """
    Format-ForecastLines: when it ends, and how full each allowance window is. With nothing
    walking the sequence the date is when it would end if started now, and says so.
    """
    if forecast is None or forecast.typical is None:
        return []
    fmts = date_formats(date_format)
    when = invariant(to_local(forecast.typical.finish), fmts.forecast)
    head = (f"ends ~{when} at the typical pace" if walking
            else f"would end ~{when} if started now - nothing is running")
    lines = [Line(f"  forecast  {head}{_forecast_range(forecast, fmts)}", "Green")]
    parts: list[str] = []
    for kind, label in (("five_hour", "5h"), ("seven_day", "week")):
        a = forecast.allowance.get(kind)
        # A window whose size is not known yet still has Claude's own share, when it gave one.
        if a is None or (a.size is None and a.reading is None):
            parts.append(f"{label} not measured yet")
            continue
        reset = ""
        if a.resets_at is not None:
            reset = ", resets " + invariant(to_local(from_unix(a.resets_at)), fmts.reset)
        parts.append(f"{label} {net_percent0(a.used)} used{reset}")
    after = {"fallback": "; when spent, limitFallback takes over, so the forecast waits for no reset",
             "account": "; a free account takes over now",
             "back": "; every account is spent"}.get(forecast.elsewhere.lower(), "")
    if forecast.fallback_back is not None:
        after += (f"; limitFallback is spent until {invariant(forecast.fallback_back, fmts.reset)}, "
                  "so the forecast waits for resets until then")
    lines.append(Line("  allowance " + "   ".join(parts) + "   (estimated, account in use" + after + ")",
                      "DarkGray"))
    return lines


def format_account_lines(readings: CaseInsensitiveDict[CaseInsensitiveDict[AccountReading]],
                         accounts: list[accounts_module.Account] | None = None, active: str = "",
                         limits: CaseInsensitiveDict[datetime] | None = None,
                         now: datetime | None = None,
                         date_format: str = "") -> list[Line]:
    """
    Format-AccountLines: for each account, Claude's own readings - each window's share and reset,
    and when the latest was made - the record of a spent account, and which one runs use.
    """
    fmts = date_formats(date_format)
    accounts = accounts_module.claude_accounts() if accounts is None else accounts
    limits = accounts_module.read_account_limits() if limits is None else limits
    now = phasekit_now() if now is None else now
    now_unix = to_unix(now)
    # One entry per allowance: directories logged in to the same subscription are one line,
    # their readings merged, since what one of them spends the others no longer have.
    entries: list[list[str]] = [[a.name for a in group] for group in accounts_module.login_groups(accounts)]
    for n in readings:
        if not any(n in group for group in entries):  # Select-Object -Unique: case-sensitive
            entries.append([n])
    lines: list[Line] = []
    # Each account by the email of its login, as a person knows it; its name when there is none.
    labels = accounts_module.account_labels(accounts)
    shown: dict[str, str] = {}
    for group in entries:
        label = labels.get(group[0]) or group[0]
        if len(group) > 1:
            names = ", ".join(group)
            label = f"{label} ({names})" if label != group[0] else names
        shown[group[0]] = label
    width = max([6] + [len(s) for s in shown.values()])
    stale = False
    for index, group in enumerate(entries):
        n = group[0]
        mine: CaseInsensitiveDict[AccountReading] = CaseInsensitiveDict()
        if len(group) == 1:
            mine = readings.get(n, mine)
        else:
            merged: CaseInsensitiveDict[CaseInsensitiveDict[AccountReading]] = CaseInsensitiveDict()
            for member in group:
                if member in readings:
                    one: CaseInsensitiveDict[CaseInsensitiveDict[AccountReading]] = CaseInsensitiveDict()
                    one[n] = readings[member]
                    accounts_module.merge_readings(merged, one)
            mine = merged.get(n, mine)
        # The two windows Claude has always named first, then any other it names, by name.
        windows = [("five_hour", "5h"), ("seven_day", "week")]
        windows += [(k, k) for k in net_sort(list(mine))
                    if not any(ieq(k, w) for w in ("five_hour", "seven_day"))]
        label_width = max([4] + [len(label) for key, label in windows if mine.get(key)])
        texts: list[str] = []
        latest: float | None = None
        last_read = max((r.t for r in mine.values()), default=None)
        spent = False
        for key, label in windows:
            r = mine.get(key)
            if r:
                reset = invariant(to_local(from_unix(r.resets_at)), fmts.reset)
                if r.resets_at <= now_unix and last_read is not None and last_read > r.resets_at:
                    # Read again after its reset without it: nothing has been used in it since.
                    texts.append(f"{label:<{label_width}} {usage_bar(0)}   0%  reset {reset}")
                elif r.resets_at <= now_unix:
                    # Read before its reset: what was used since is not known, only that the
                    # window started again, so no share is shown rather than an old one.
                    texts.append(f"{label:<{label_width}} {usage_bar(0)}   --  reset {reset}, not read since")
                else:
                    pct = int(round_even(100 * r.pct))
                    spent = spent or pct >= 100
                    texts.append(f"{label:<{label_width}} {usage_bar(r.pct)} {pct:>3}%  resets {reset}")
                if latest is None or r.t > latest:
                    latest = r.t
        if latest is not None:
            at = to_local(from_unix(latest))
            old = (now - at).total_seconds() > STALE_READING_MINUTES * 60
            stale = stale or old
            fmt = fmts.read_same_day if at.date() == now.date() else fmts.read_other_day
            texts[-1] += "   read " + invariant(at, fmt)
            if old:
                texts[-1] += ", old: may be higher now"
        else:
            stale = True
            texts.append("no reading yet")
        until = max((limits[m] for m in group if m in limits), default=None)
        if until is not None and until > now:
            texts[-1] += "   set aside until " + invariant(until, fmts.reset)
        mark = "*" if any(ieq(m, active) for m in group) else " "
        head = "  accounts " if index == 0 else "           "
        colour = "Yellow" if spent else "DarkGray"
        for i, text in enumerate(texts):
            lead = f"{head}{mark} {shown[n]:<{width}} " if i == 0 else " " * (len(head) + width + 3)
            lines.append(Line(lead + text, colour))
    if stale:
        lines.append(Line("            read every account now:  phasekit account -Live   (a tiny Haiku call each)",
                          "DarkGray"))
    return lines


# A reading older than this is marked old: the share has grown since, if the account was used.
# A run reads only the account it uses, and one interactive session can spend most of another's
# five hours in half an hour (2026-12-18: 22% shown, 93% true, 35 minutes after the reading).
STALE_READING_MINUTES = 15


def usage_bar(share: float, width: int = 10) -> str:
    """`width` cells, the used share of them full: how much of a window is gone."""
    filled = min(max(int(width * share + 0.5), 0), width)  # half a cell or more fills it
    if share > 0 and filled == 0:
        filled = 1  # anything used shows
    return "█" * filled + "░" * (width - filled)


# ---------------------------------------------------------------------------
# One screen of the dashboard
# ---------------------------------------------------------------------------

@dataclass
class Row:
    """One target of the sequence as the dashboard sees it. Times are local wall-clock ticks."""

    target: str
    label: str
    about: str
    model: Any
    effort: Any
    context: int
    custom: bool
    note: Any
    state: str
    commits: int
    attempts: int
    minutes: float | None
    latest: int | None
    first: int | None
    last: int | None
    # How many times the reviewer looked at it, and how many times the arbiter was asked.
    reviews: int = 0
    asked: int = 0


@dataclass
class Phase:
    phase: str
    title: str
    total: int = 0
    done: int = 0


@dataclass
class Stop:
    when: int  # local wall-clock ticks
    stale: bool
    text: list[str]


@dataclass
class Frame:
    """Get-DashboardFrame: everything one screen shows, read fresh."""

    name: str
    now: datetime
    forecast: Forecast | None
    rows: list[Row]
    total: int
    done_count: int
    remaining: int
    started: int | None
    elapsed: float | None
    pace: RunPace
    phases: list[Phase]
    stop: Stop | None
    runner: RunnerState | None
    outline: Outline
    model: Any
    effort: Any
    auto_compact: Any
    log_dir: str
    finished: bool
    live: bool
    spend: TargetSpend | None
    # Something is walking the sequence: a runner alive (here, or marked on another machine),
    # or a log still being written.
    walking: bool = True
    readings: CaseInsensitiveDict[CaseInsensitiveDict[AccountReading]] = field(default_factory=CaseInsensitiveDict)
    account: str = ""
    # `phasekit pause`'s marker (resilience.PauseState), None when the sequence is not paused.
    paused: Any = None
    # What a live run waits for (waiting_state), None when it waits for nothing.
    waiting: Wait | None = None
    # When the run ended (local wall-clock ticks): the finish or the stop, with nothing walking.
    ended: int | None = None
    # A finished sequence: what every target used, attempts and reviews included.
    total_spend: TargetSpend | None = None


@dataclass
class Wait:
    """What a live run is waiting for: `owner` (an answer), `limit` (a reset) or `transient`."""

    kind: str
    target: str
    until: datetime  # local wall clock
    account: str = ""
    # Every account spent: the one back first, which ends the wait, and when (local).
    switch_to: str = ""
    switch_at: datetime | None = None
    quota: str = ""  # whose quota is spent when it is no Claude account's: "Antigravity (agy)"

    def resumes(self) -> datetime:
        """When the run carries on: under the account back first, when that is sooner."""
        return self.switch_at if self.switch_at is not None and self.switch_at < self.until else self.until


def _wait_marker(path: str) -> dict[str, Any] | None:
    """A wait marker, when the process that wrote it still runs (or runs on another machine)."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            m = json.loads(f.read())
    except (OSError, ValueError):
        return None
    if not isinstance(m, dict):
        return None
    machine = ps_str(m.get("machine"))
    if machine and not ieq(machine, socket.gethostname()):
        return m
    try:
        pid = int(m.get("pid") or 0)
    except (TypeError, ValueError):
        return None
    # A marker left by a process that is gone (killed mid-wait) says nothing.
    return m if pid > 0 and _process_start(pid)[0] else None


def waiting_state(config: Config) -> Wait | None:
    """
    What the sequence waits for, from the markers a live run leaves while it waits: an answer
    from the owner (auto-waiting.json, "escalationTimeoutHours") or a usage limit's reset, or a
    dropped connection (auto-limit-wait.json). None when nothing waits.
    """
    from phasekit.limits import limit_wait_file
    from phasekit.sequence_state import owner_wait_file

    for path, kind in ((owner_wait_file(config), "owner"), (limit_wait_file(config.log_dir), "")):
        m = _wait_marker(path)
        if m is None:
            continue
        try:
            until = datetime.fromisoformat(ps_str(m.get("until")))
        except ValueError:
            continue
        if until.tzinfo is not None:
            until = until.astimezone().replace(tzinfo=None)
        reason = kind or ("transient" if ieq(ps_str(m.get("reason")), "transient") else "limit")
        switch_at: datetime | None = None
        if m.get("switchAt"):
            with contextlib.suppress(ValueError):
                switch_at = datetime.fromisoformat(ps_str(m.get("switchAt")))
                if switch_at.tzinfo is not None:
                    switch_at = switch_at.astimezone().replace(tzinfo=None)
        return Wait(kind=reason, target=ps_str(m.get("target")), until=until, account=ps_str(m.get("account")),
                    switch_to=ps_str(m.get("switchTo")) if switch_at is not None else "", switch_at=switch_at,
                    quota=ps_str(m.get("quota")))
    return None


def _in(state: str, *states: str) -> bool:
    return any(ieq(state, s) for s in states)


def dashboard_frame(config: Config, targets: str | list[str] | None = None, live_minutes: int = 6) -> Frame:
    """
    Get-DashboardFrame: derived entirely from the repository, the plan and the log directory, so
    it is honest about a run it never saw start, one that died, and work done by hand.
    """
    sequence = auto_sequence(config, targets)
    snapshot = repo_snapshot(config)
    stats = target_log_stats(config.log_dir)
    labels = ledger_labels(snapshot.plan_lines)
    outline = plan_outline(snapshot.plan_lines)
    now = phasekit_now()
    now_ticks = ticks_of(now)

    rows = [_frame_row(config, item, snapshot, stats.get(safe_name(item.target)), labels, outline,
                       now_ticks, live_minutes)
            for item in sequence]
    counted = _side_logs(config.log_dir)
    for r in rows:
        r.reviews, r.asked = counted.get(lower_invariant(safe_name(r.target)), (0, 0))

    done_rows = [r for r in rows if r.state == "done"]
    remaining = len(rows) - len(done_rows)

    # Only logs belonging to this sequence set the clock.
    starts = [r.first for r in rows if r.first is not None]
    started = min(starts) if starts else None
    elapsed = total_minutes(now_ticks - started) if started is not None else None
    samples = [float(r.minutes) for r in done_rows if r.minutes is not None]
    pace = run_pace(samples, elapsed, len(done_rows), remaining)

    # Phases, in the order the sequence first reaches them: the part before the first dot.
    phases: CaseInsensitiveDict[Phase] = CaseInsensitiveDict()
    for row in rows:
        key = row.target.split(".")[0]
        if key not in phases:
            phases[key] = Phase(phase=key, title=outline.phases.get(key, ""))
        phases[key].total += 1
        if row.state == "done":
            phases[key].done += 1

    runner = runner_state(config)

    stop_file = os.path.join(config.log_dir, "auto-stopped.txt")
    done_file = os.path.join(config.log_dir, "auto-finished.txt")
    activity = [r.last for r in rows if r.last is not None]

    stop = None
    if os.path.exists(stop_file):
        when = file_ticks(os.stat(stop_file))[0]
        # A stop marker answered by hand is left behind; work carried on after it says so.
        stale = bool(activity) and max(activity) > when
        try:
            text = read_lines(stop_file)
        except OSError:
            text = []
        stop = Stop(when=when, stale=stale, text=text)

    try:
        paused = pause_state(config)
    except Exception:
        paused = None
    _park(rows, stop, paused, runner)
    live = any(_in(r.state, "running", "merging") for r in rows)
    walking = live or (runner is not None and (runner.alive or not runner.here))

    forecast = _frame_forecast(config, rows) if remaining > 0 else None

    finished = os.path.exists(done_file)
    ended = None
    if not walking:
        # The run is over: its clock stops where it finished, or where it stopped.
        if finished:
            # Never after now: a clock frozen (PHASEKIT_NOW) or set back keeps the run in the past.
            ended = min(file_ticks(os.stat(done_file))[0], now_ticks)
        elif stop is not None and not stop.stale:
            ended = stop.when
    if ended is not None and started is not None:
        elapsed = total_minutes(ended - started)
    try:
        waiting = waiting_state(config)
    except Exception:
        waiting = None
    total_spend = _sequence_spend(config, rows) if finished and remaining == 0 else None

    spend = None
    for r in rows:
        if _in(r.state, "running", "merging", "stalled", "parked"):
            try:
                spend = target_spend(config.log_dir, r.target)
            except Exception:
                spend = None
            break
    try:
        readings = shared_account_readings(config.log_dir, now)
    except Exception:
        readings = CaseInsensitiveDict()
    try:
        account = accounts_module.active_account().name
    except Exception:
        account = ""

    return Frame(name=os.path.basename(config.code_dir.rstrip("\\/")), now=now, forecast=forecast, rows=rows,
                 total=len(rows), done_count=len(done_rows), remaining=remaining, started=started, elapsed=elapsed,
                 pace=pace, phases=list(phases.values()), stop=stop, runner=runner, outline=outline,
                 model=config.model, effort=config.effort, auto_compact=config.auto_compact, log_dir=config.log_dir,
                 finished=finished, live=live,
                 spend=spend, readings=readings, account=account, walking=walking, paused=paused,
                 waiting=waiting, ended=ended, total_spend=total_spend)


def _fallback_back(config: Config) -> datetime | None:
    """
    When the first model of limitFallback is back, with every one of them known to be spent.
    None when one can take over now, which is what a model never found spent is taken for, and
    for a project whose own model is not Claude's: the allowance walked is not the one it uses.
    """
    from phasekit.limits import read_spent_quotas

    if agent_backend(ps_str(config.model)) != "claude":
        return None
    spent = read_spent_quotas(config.log_dir)
    backs = [spent.get(lower_invariant(ps_str(f).strip())) for f in config.limit_fallback if ps_truthy(f)]
    known = [b for b in backs if b is not None and b > phasekit_now()]
    return min(known) if known and len(known) == len(backs) else None


def _frame_forecast(config: Config, rows: list[Row]) -> Forecast | None:
    """The allowance-aware estimate: a failure here must never cost the rest of the dashboard."""
    try:
        history = usage_history(config.log_dir)
        fallback = any(ps_truthy(f) for f in config.limit_fallback)
        fallback_back = _fallback_back(config) if fallback else None
        if fallback_back is not None and accounts_module.usable_claude_account() is None:
            # Nothing to run on. The fallback's wait ends at the first Claude account back, with
            # or without switchAccounts, and that one starts on an empty window.
            soonest = accounts_module.soonest_back("")
            if soonest is not None:
                return completion_forecast(rows, history, elsewhere="back", fallback_back=fallback_back,
                                           claude_back=soonest[1])
        if fallback and fallback_back is None:
            elsewhere = "fallback"
        elif config.switch_accounts and accounts_module.select_free_account(
                accounts_module.active_account().name) is not None:
            elsewhere = "account"
        else:
            elsewhere = "none"
        if fallback_back is not None:
            return completion_forecast(rows, history, elsewhere=elsewhere, fallback_back=fallback_back)
        return completion_forecast(rows, history, elsewhere=elsewhere)
    except Exception:  # pwsh: catch { $forecast = $null }
        return None


def _sequence_spend(config: Config, rows: list[Row]) -> TargetSpend:
    """What every target of the sequence used, every attempt and review included."""
    return sequence_spend(config.log_dir, (r.target for r in rows))


_SIDE_LOG = re.compile(r"^(review|arbiter)-(.+)-\d{8}-\d{6}(?:-\d+)?\.log$", re.IGNORECASE)


def _side_logs(log_dir: str) -> dict[str, tuple[int, int]]:
    """Target (its log name, lower case) -> how many review logs and arbiter logs it has."""
    out: dict[str, tuple[int, int]] = {}
    try:
        names = [e.name for e in os.scandir(log_dir) if e.is_file()]
    except OSError:
        return out
    for name in names:
        m = _SIDE_LOG.match(name)
        if not m:
            continue
        key = lower_invariant(m.group(2))
        reviews, asked = out.get(key, (0, 0))
        out[key] = (reviews + 1, asked) if ieq(m.group(1), "review") else (reviews, asked + 1)
    return out


def _park(rows: list[Row], stop: Stop | None, paused: Any, runner: RunnerState | None) -> None:
    """
    A branch with commits is "merging" while a runner may be merging it. After a stop, with no
    runner left, nothing is: it is parked, and nothing is live because of it. Paused (`phasekit
    pause`) with no runner left, nothing is running either: a log written in the minutes before
    the pause is quiet.
    """
    if runner is not None and runner.alive:
        return
    if stop is not None and not stop.stale:
        for r in rows:
            if r.state == "merging":
                r.state = "parked"
            elif r.state == "running" and (runner is None or runner.here):
                # Its log was written in the minutes before the stop: nothing runs it now.
                r.state = "parked" if r.commits > 0 else "stalled"
    if paused is not None:
        for r in rows:
            if _in(r.state, "running", "merging"):
                r.state = "parked" if r.commits > 0 else "stalled"


def _frame_row(config: Config, item: SequenceEntry, snapshot: RepoSnapshot, log: LogStats | None,
               labels: CaseInsensitiveDict[str], outline: Outline, now_ticks: int, live_minutes: int) -> Row:
    """One target of Get-DashboardFrame: its state, its label, its model and what its logs say."""
    done = target_done(config, item.target, snapshot, allow_no_commits=item.allow_no_commits)
    branch = f"{ps_str(config.branch_prefix)}{item.target}"
    carries = snapshot.ahead.get(branch, 0)

    state = "queued"
    if done:
        state = "done"
    elif log and total_minutes(now_ticks - log.last) < live_minutes:
        state = "running"
    elif carries > 0:
        state = "merging"
    elif log:
        state = "stalled"

    if item.target in labels:
        label = labels[item.target]
    elif item.target in outline.targets:
        label = outline.targets[item.target].title
    else:
        label = ""
    about = outline.targets[item.target].summary if item.target in outline.targets else ""

    chosen = resolve_target_model(config, item)
    # A tier named without an effort ("standard": "opus") runs on the configured effort, so it
    # is shown with it and is no exception to the defaults. Antigravity's models take none.
    effort = chosen.effort
    if not ps_truthy(effort) and agent_backend(ps_str(chosen.model)) != "agy":
        effort = config.effort
    context = 0
    if state in ("running", "stalled") and log and log.latest_log:
        context = log_spend(log.latest_log, tail_lines=400).last

    return Row(target=item.target, label=label, about=about, model=chosen.model, effort=effort,
               context=context,
               custom=not ieq(chosen.model, config.model) or not ieq(effort, config.effort),
               note=item.note, state=state, commits=carries,
               attempts=log.attempts if log else 0, minutes=log.minutes if log else None,
               latest=log.latest if log else None, first=log.first if log else None,
               last=log.last if log else None)

