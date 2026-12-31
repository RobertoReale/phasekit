"""
The text `spend` and `dashboard` draw: Show-Spend, Show-Dashboard and Get-ProgressBar. The
handlers that read the config and write the screen, `run_spend` and `run_dashboard`, are in
cli.py.
"""

from __future__ import annotations

import os
import re
import sys
from typing import TYPE_CHECKING

from phasekit import config as config_module

if TYPE_CHECKING:
    from phasekit import forecast as forecast_module
    from phasekit import plan as plan_module
    from phasekit import usage as usage_module


def progress_bar(done: int, total: int, width: int) -> str:
    """Get-ProgressBar: `width` cells, the done share of them full."""
    from phasekit import usage as usage_module

    if total <= 0:
        return ""
    filled = min(int(usage_module.round_even(width * done / total)), width)
    return "█" * filled + "░" * (width - filled)


def _sequence_or_logs(cfg: config_module.Config, targets: str | None,
                      stats: plan_module.CaseInsensitiveDict[usage_module.LogStats]) -> list[str]:
    """Show-Spend's targets: the sequence, else whatever the log folder holds, by first attempt."""
    from phasekit import models as models_module
    from phasekit import usage as usage_module

    try:
        sequence = [e.target for e in models_module.auto_sequence(cfg, targets)]
    except Exception:  # pwsh: try { ... } catch { }
        sequence = []
    if not sequence:
        sequence = usage_module.net_sort(list(stats), key=lambda k: stats[k].first)
    return sequence


def show_spend(cfg: config_module.Config, targets: str | None) -> list[str]:
    """Show-Spend: what each target has cost, every attempt of it, read back out of the logs."""
    import fnmatch

    from phasekit import git as git_module
    from phasekit import usage as usage_module

    stats = usage_module.target_log_stats(cfg.log_dir)
    by_target: dict[str, list[os.DirEntry[str]]] = {}
    extra: list[os.DirEntry[str]] = []
    if stats:
        try:
            with os.scandir(cfg.log_dir) as it:
                for e in it:
                    low = e.name.lower()
                    if not low.startswith("phase-") or not low.endswith(".log") or not e.is_file():
                        continue
                    m = usage_module._PHASE_LOG.match(e.name)
                    if m:
                        by_target.setdefault(m.group("target").casefold(), []).append(e)
                    else:
                        extra.append(e)
        except OSError:
            pass
    out = ["", f"  phasekit  {os.path.basename(cfg.code_dir.rstrip(chr(92) + '/'))} - what the sequence has spent", "",
           "  target   attempts  requests   peak ctx    weighted   API price"]
    total = 0
    total_usd = 0.0
    rows = 0
    for target in _sequence_or_logs(cfg, targets, stats):
        name = git_module.safe_name(target)
        if name not in stats:
            continue
        # Every attempt, not just the last: a target restarted three times was paid for three times.
        requests = peak = weighted = 0
        usd = 0.0
        files = list(by_target.get(name.casefold(), ()))
        if extra:
            pattern = f"phase-{name}-*.log".lower()
            files.extend(e for e in extra if fnmatch.fnmatchcase(e.name.lower(), pattern))
        for f in files:
            one = usage_module.log_spend(f.path)
            requests += one.requests
            weighted += one.weighted
            usd += one.usd
            peak = max(peak, one.peak)
        if requests == 0:
            continue
        total += weighted
        total_usd += usd
        rows += 1
        cells = (target, str(stats[name].attempts), str(requests),
                 usage_module.net_double(usage_module.round_even(peak / 1000)) + "k",
                 usage_module.net_fixed(weighted / 1e6, 1, group=True) + "M",
                 "$" + usage_module.net_custom_fixed(usd, 2) if usd > 0 else "-")
        out.append("  {:<8} {:>8} {:>9} {:>10} {:>11} {:>11}".format(*cells))
    average = total / rows / 1e6 if rows else 0.0
    in_total = usage_module.net_fixed(total / 1e6, 1, group=True)
    each = usage_module.net_fixed(average, 1, group=True)
    out += ["", f"  {rows} targets measured, {in_total}M in total, {each}M each on average"]
    if total_usd > 0:
        out += [f"  ~${usage_module.net_custom_fixed(total_usd, 0)} at API prices in total. On a subscription "
                "nothing is billed by the token: this",
                "  is what the same work would cost on the API, the one figure that prices every model alike."]
    out += ["",
            "  weighted: one unit is a full-price input token. A cached read counts a tenth,",
            "  writing the cache a quarter more, output five. Only the ratios are real -",
            "  the number is for putting two targets next to each other.",
            "",
            f"  context compacts at {config_module.ps_str(cfg.auto_compact)}; a target that peaks far above it",
            "  was run before that ceiling existed.",
            ""]
    return out


class _NullMethodCall(Exception):
    """pwsh's "You cannot call a method on a null-valued expression.", mid-screen."""


def _wall(ticks: int | None, fmt: str = "dd/MM/yyyy HH:mm") -> str:
    """`.ToString(fmt)` of a time kept as ticks."""
    from phasekit import forecast as forecast_module
    from phasekit import usage as usage_module

    if ticks is None:
        raise _NullMethodCall("You cannot call a method on a null-valued expression.")
    return forecast_module.invariant(usage_module.from_ticks(ticks), fmt)


def screen_width() -> int:
    """
    The width the dashboard fills: the terminal's, within reason, when it draws on one; 80
    when its output goes elsewhere (a file, a pipe, a test), so that output never changes.
    """
    import shutil

    if not sys.stdout.isatty():
        return 80
    return min(max(shutil.get_terminal_size((80, 24)).columns, 60), 160)


def show_dashboard(frame: forecast_module.Frame, out: list[str], width: int = 80,
                   date_format: str = "") -> None:
    """
    Show-Dashboard: one screen, on purpose - how far, what now, how much longer. The lines go
    into `out`, so a failure half-way still leaves what was drawn before it. `width` is the
    screen's (screen_width): the header's clock sits at its edge, the phases wrap inside it.
    """
    from phasekit import forecast as forecast_module
    from phasekit import gates as gates_module
    from phasekit import models as models_module
    from phasekit import plan as plan_module
    from phasekit import usage as usage_module

    fmts = forecast_module.date_formats(date_format)
    pct = int(usage_module.round_even(100 * frame.done_count / frame.total)) if frame.total > 0 else 0
    stamp = forecast_module.invariant(frame.now, fmts.stamp)
    out += ["", f"  phasekit  {frame.name}" + f"{stamp:>{max(1, width - 18 - len(frame.name))}}", "",
            "  " + progress_bar(frame.done_count, frame.total, 50) + f"   {frame.done_count} / {frame.total}   {pct}%",
            ""]

    _dashboard_now(frame, out, fmts)
    if frame.spend and frame.spend.requests > 0:
        out.append("  so far    " + usage_module.format_spend_line(frame.spend))
    _dashboard_runner(frame, out, fmts)

    queued = [r.target for r in frame.rows if r.state == "queued"][:3]
    if queued:
        out.append("  next      " + "  ".join(queued))

    # A target that overrides the model or the effort is named.
    off = [r for r in frame.rows if r.custom and r.state != "done"]
    model = f"  model     {models_module.format_model_label(frame.model, frame.effort, ' / effort ')}"
    if off:
        named = [f"{r.target} {models_module.format_model_label(r.model, r.effort)}" for r in off[:4]]
        more = f", +{len(off) - 4}" if len(off) > 4 else ""
        model += "   except " + ", ".join(named) + more
    out.append(model)

    _dashboard_pace(frame, out)

    out += [line.text for line in forecast_module.format_forecast_lines(frame.forecast, walking=frame.walking,
                                                                         date_format=date_format)]

    # The run's own clock, then the accounts it runs on: the run first, the machine after.
    if frame.started is not None:
        took = usage_module.format_duration(frame.elapsed)
        if frame.ended is not None:
            out.append(f"  ran       {_wall(frame.started, fmts.stamp)} to {_wall(frame.ended, fmts.stamp)}   ({took})")
        else:
            out.append(f"  since     {_wall(frame.started, fmts.stamp)}   ({took} elapsed)")
    accounts = forecast_module.format_account_lines(frame.readings, active=frame.account, now=frame.now,
                                                    date_format=date_format)
    if accounts:
        out.append("")
        out += [line.text for line in accounts]

    _dashboard_phases(frame, out, width)

    out += ["", "            what each phase and target is:  phasekit steps"]
    if frame.finished:
        if frame.remaining > 0 and not frame.walking:
            # A run given -Targets finished them; the rest of the sequence was never its job.
            left = "the target left was" if frame.remaining == 1 else f"the {frame.remaining} targets left were"
            out += ["", f"  FINISHED  the last run walked every target it was given; {left} not in it."]
        else:
            out += ["", "  FINISHED  the sequence walked every target it was given."]
            _dashboard_summary(frame, out, width)

    if frame.stop:
        out.append("")
        why = [t for t in frame.stop.text if re.match(r"^Why:", t, re.IGNORECASE)][:1]
        text = why[0] if why else "see auto-stopped.txt"
        if frame.stop.stale:
            stamp = _wall(frame.stop.when, fmts.stamp)
            out += [f"  note      a stop marker from {stamp} is still lying around, but work has ",
                    "            happened since — the next sequence clears it."]
        else:
            out += [f"  STOPPED   {_wall(frame.stop.when, fmts.stamp)}  {plan_module.limit_text(text, 60)}",
                    f"            full reason: {gates_module.join_path(frame.log_dir, 'auto-stopped.txt')}"]
    out.append("")


def _dashboard_on_line(r: forecast_module.Row) -> str:
    """The line under a target that is on now: its model and effort, and its context so far."""
    from phasekit import models as models_module
    from phasekit import usage as usage_module

    kilo = usage_module.net_double(usage_module.round_even(r.context / 1000))
    spent = f"   context {kilo}k" if r.context > 0 else ""
    return f"            on {models_module.format_model_label(r.model, r.effort, ' / effort ')}{spent}"


# A target that landed after more than one attempt, in the phases' bars.
RETRIED_CELL = "▓"


def _dashboard_phases(frame: forecast_module.Frame, out: list[str], width: int) -> None:
    """
    Per phase, so a long sequence reads as a shape rather than a number: one cell per target,
    full when it landed, darker when it took more than one attempt, wrapped inside `width`.
    """
    by_phase: dict[str, list[forecast_module.Row]] = {}
    for r in frame.rows:
        by_phase.setdefault(r.target.split(".")[0].casefold(), []).append(r)
    out.append("")
    line = "  "
    retried = False
    for ph in frame.phases:
        rows = by_phase.get(ph.phase.casefold(), [])
        done = [r for r in rows if r.state == "done"]
        if len(rows) == ph.total:
            # Landed first, in sequence order, then what is still to come, as the bar fills.
            cells = "".join(RETRIED_CELL if r.attempts > 1 else "█" for r in done) + "░" * (ph.total - len(done))
            retried = retried or any(r.attempts > 1 for r in done)
        else:
            cells = progress_bar(ph.done, ph.total, ph.total)
        cell = f"{ph.phase} {cells} {ph.done}/{ph.total}   "
        if len(line) + len(cell) > width - 2:
            out.append(line.rstrip())
            line = "  "
        line += cell
    if line.strip():
        out.append(line.rstrip())
    if retried:
        out.append(f"            {RETRIED_CELL} landed after more than one attempt")


def _named_list(items: list[str], shown: int = 5) -> str:
    """The first `shown` items, then how many more."""
    more = f"   +{len(items) - shown} more" if len(items) > shown else ""
    return "   ".join(items[:shown]) + more


def _dashboard_summary(frame: forecast_module.Frame, out: list[str], width: int = 80) -> None:
    """
    Under FINISHED: what the whole sequence used, the targets that took longest, and those that
    needed more than one go - more attempts, more reviews, a question to the arbiter - which is
    where the plan was hard, and where to look first.
    """
    from phasekit import usage as usage_module

    fmt = usage_module.format_duration
    if frame.total_spend is not None and frame.total_spend.requests > 0:
        # Wrapped between its parts, never inside one ("3.3M out" stays whole).
        used = [""]
        for part in usage_module.format_spend_line(frame.total_spend).split(", "):
            joined = f"{used[-1]}, {part}" if used[-1] else part
            if used[-1] and 12 + len(joined) + 1 > width:
                used[-1] += ","
                used.append(part)
            else:
                used[-1] = joined
        out += [("  used      " if i == 0 else " " * 12) + part for i, part in enumerate(used)]
    work = [r for r in frame.rows if r.minutes is not None]
    if work:
        agent = sum(float(r.minutes or 0) for r in work)
        out.append(f"  work      {fmt(agent)} of agent time over {len(work)} target{'s' if len(work) != 1 else ''}")
        slow = sorted(work, key=lambda r: -float(r.minutes or 0))[:3]
        out.append("  slowest   " + "   ".join(f"{r.target} {fmt(r.minutes)}" for r in slow))
    retried = sorted((r for r in frame.rows if r.attempts > 1), key=lambda r: (-r.attempts, r.target))
    if retried:
        out.append("  retried   " + _named_list([f"{r.target} x{r.attempts}" for r in retried]))
    reviewed = sorted((r for r in frame.rows if r.reviews > 1), key=lambda r: (-r.reviews, r.target))
    if reviewed:
        out.append("  reviewed  " + _named_list([f"{r.target} x{r.reviews}" for r in reviewed]))
    asked = [r for r in frame.rows if r.asked > 0]
    if asked:
        out.append("  arbiter   asked at " + _named_list([r.target for r in asked]))


def _dashboard_waiting(frame: forecast_module.Frame, out: list[str],
                       fmts: forecast_module.DateFormats | None = None) -> bool:
    """
    Show-Dashboard's "now" while a live run waits: for the owner's answer, for a usage limit to
    reset, or for a dropped connection. Such a run writes little for a long while and would
    otherwise read as a target gone quiet. False when nothing waits.
    """
    from phasekit import accounts as accounts_module
    from phasekit import forecast as forecast_module
    from phasekit import gates as gates_module
    from phasekit import plan as plan_module
    from phasekit import usage as usage_module

    if fmts is None:
        fmts = forecast_module.DEFAULT_DATE_FORMATS
    w = frame.waiting
    if w is None:
        return False
    row = next((r for r in frame.rows if r.target.casefold() == w.target.casefold()), None)
    label = plan_module.limit_text(row.label, 43) if row else ""
    left = max(0.0, (w.until - frame.now.replace(tzinfo=None)).total_seconds() / 60)
    until = forecast_module.invariant(
        w.until, fmts.wait_other_day if w.until.date() != frame.now.date() else fmts.wait_same_day
    )
    if w.kind == "owner":
        out += [f"  now       {w.target:<6}{label:<44}waiting for you",
                f'            answer by {until}:  phasekit reply {w.target} -Text "..."',
                f"            the question: {gates_module.join_path(frame.log_dir, 'auto-waiting.txt')}"]
    elif w.kind == "limit":
        on, under = f" on {w.quota}" if w.quota else "", ""
        if w.account or w.switch_to:
            try:
                labels = accounts_module.account_labels(accounts_module.claude_accounts())
            except Exception:
                labels = plan_module.CaseInsensitiveDict()
            if w.account:
                on = f" on {labels.get(w.account) or w.account}"
            if w.resumes() != w.until:
                under = f" under {labels.get(w.switch_to) or w.switch_to}"
                at = w.resumes()
                left = max(0.0, (at - frame.now.replace(tzinfo=None)).total_seconds() / 60)
                until = forecast_module.invariant(
                    at, fmts.wait_other_day if at.date() != frame.now.date() else fmts.wait_same_day)
        out += [f"  now       {w.target:<6}{label:<44}waiting for a reset",
                f"            usage limit{on}: resumes ~{until}{under} (in {usage_module.format_duration(left)})"]
    else:
        out += [f"  now       {w.target:<6}{label:<44}waiting to retry",
                f"            the connection dropped: resumes ~{until} (in {usage_module.format_duration(left)})"]
    return True


def _dashboard_now(frame: forecast_module.Frame, out: list[str],
                   fmts: forecast_module.DateFormats | None = None) -> None:
    """Show-Dashboard's "now": what is waiting, merging, running or quiet, or nothing."""
    from phasekit import forecast as forecast_module
    from phasekit import loopguard as loopguard_module
    from phasekit import plan as plan_module
    from phasekit import usage as usage_module

    if fmts is None:
        fmts = forecast_module.DEFAULT_DATE_FORMATS
    if _dashboard_waiting(frame, out, fmts):
        return
    now_ticks = usage_module.ticks_of(frame.now)
    running = [r for r in frame.rows if r.state == "running"]
    merging = [r for r in frame.rows if r.state == "merging"]
    stalled = [r for r in frame.rows if r.state == "stalled"]
    parked = [r for r in frame.rows if r.state == "parked"]
    if merging and not running:
        # Committed, gates running, no log growing: not a stall.
        for r in merging:
            out.append(f"  now       {r.target:<6}{plan_module.limit_text(r.label, 43):<44}committed, merging")
            out.append(_dashboard_on_line(r))
    elif running:
        for r in running:
            assert r.latest is not None
            since = usage_module.format_duration(usage_module.total_minutes(now_ticks - r.latest))
            # Its compactions so far, and whether the loop guard is acting on it (PLAN.md 1.15).
            rows = loopguard_module.compaction_summary(frame.log_dir, str(r.target))
            row = loopguard_module.lookup(rows, str(r.target))
            state = f"looping, running {since}" if row is not None and row.looping else f"running {since}"
            out.append(f"  now       {r.target:<6}{plan_module.limit_text(r.label, 43):<44}{state}")
            out.append(_dashboard_on_line(r) + loopguard_module.format_compaction_note(row))
    elif stalled:
        for r in stalled:
            assert r.last is not None
            quiet = usage_module.format_duration(usage_module.total_minutes(now_ticks - r.last))
            out.append(f"  now       {r.target:<6}{plan_module.limit_text(r.label, 43):<44}quiet for {quiet}")
            out.append(_dashboard_on_line(r))
    elif parked:
        # The sequence stopped with this branch committed and not merged: STOPPED below says why.
        for r in parked:
            out.append(f"  now       {r.target:<6}{plan_module.limit_text(r.label, 43):<44}committed, not merged")
            out.append(_dashboard_on_line(r))
    elif frame.remaining > 0:
        out.append("  now       nothing running")


def _dashboard_runner(frame: forecast_module.Frame, out: list[str],
                      fmts: forecast_module.DateFormats | None = None) -> None:
    """
    Show-Dashboard's "runner". Everything above it outlives the process that wrote it: this
    line tells a killed run apart.
    """
    from phasekit import forecast as forecast_module

    if fmts is None:
        fmts = forecast_module.DEFAULT_DATE_FORMATS
    rn = frame.runner
    if rn and not rn.alive:
        if rn.here:
            out += [f"  runner    no process — the runner was killed on {rn.target}, it did not stop",
                    "            nothing else records this: restart with  phasekit auto -Push -Detach"]
        else:
            out.append(f"  runner    marked as running on {rn.machine}, which is not this machine")
    elif rn and rn.alive:
        if rn.started is None:
            raise _NullMethodCall("You cannot call a method on a null-valued expression.")
        out.append(f"  runner    process {rn.pid}, since {forecast_module.invariant(rn.started, fmts.stamp)}")
    elif frame.paused is not None:
        where = f" at {frame.paused.target}" if frame.paused.target else ""
        when = f" since {forecast_module.invariant(frame.paused.since, fmts.stamp)}" if frame.paused.since else ""
        out.append(f"  runner    PAUSED{where}{when} — phasekit resume carries on")
        reason = getattr(frame.paused, "reason", "")
        if reason:
            out.append(f"            for the owner's check {reason}")
    elif frame.live:
        out.append("  runner    unmarked — something is running that did not leave a mark")
    elif frame.remaining > 0 and not frame.finished:
        out.append("  runner    none — no sequence is walking these targets")


def _dashboard_pace(frame: forecast_module.Frame, out: list[str]) -> None:
    """Show-Dashboard's "pace" and "left", once a target's time has been measured."""
    from phasekit import usage as usage_module

    p = frame.pace
    if p.samples > 0:
        typical = usage_module.format_duration(p.typical_minutes)
        quick = usage_module.format_duration(p.quick_minutes)
        # The agent's time is in its logs; the gates, the review and the merge after it are the
        # forecast's overhead, so "left" adds up to the same time the forecast walks.
        fmt = usage_module.format_duration
        f = frame.forecast
        if f is not None and f.typical is not None and f.typical_target is not None:
            # The forecast's own numbers, so that "left" and the date it gives agree.
            agent, between = f.typical_target, f.overhead_minutes
            basis = f"from the last {f.samples} targets" if f.samples > 1 else "from 1 target"
            out += ["", f"  pace      typical target {fmt(agent + between)}: {fmt(agent)} agent, "
                        f"{fmt(between)} gates, review and merge   ({basis})", ""]
            work: float | None = f.typical.work_minutes + between * frame.remaining
            waits = f.typical.waits
        else:
            out += ["", f"  pace      typical target {typical}   quickest quarter {quick}   ({p.samples} measured)", ""]
            work, waits = p.working_left, 0
        if frame.remaining == 0:
            out.append("  left      nothing — every target in the sequence has landed")
        else:
            # Two clocks, each named for what it counts: the work, and the wall clock so far.
            word = "target" if frame.remaining == 1 else "targets"
            reset = ""
            if waits:
                reset = f", and {waits} wait{'s' if waits > 1 else ''} for an allowance to reset"
            out += [f"  left      {frame.remaining} {word}",
                    f"            ~{fmt(work)} at the typical pace{reset}"]
            if p.observed_left is not None and p.observed_minutes is not None:
                out.append(f"            ~{usage_module.format_duration(p.observed_left)} at the pace so far: "
                           f"{usage_module.format_duration(p.observed_minutes)} per target, "
                           "sleep, stops and waits included")
