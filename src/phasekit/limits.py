"""
Usage limits: why an agent stopped, read from its log (a spent allowance, an expired login, a
dropped link, a full context window, or anything else), how long the allowance says it is
gone, the wait until then, and the retry loop that carries a run through all of it - another
account (`switchAccounts`), another model (`limitFallback`), a fresh conversation, or the same
one resumed. With them the two things a long wait needs: a machine that stays awake, and a
notice when a person is wanted. The Python counterpart of the limit, notice and keep-awake
functions of legacy/pwsh/lib/PhaseKit.ps1 (PLAN.md 3.10).
"""

from __future__ import annotations

import contextlib
import itertools
import json
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from phasekit import accounts, agent, loopguard, models, streams, testhooks
from phasekit import prompt as prompt_module
from phasekit.config import Config, atomic_write_bytes, claude_env_command, ps_str, ps_truthy
from phasekit.failures import NOT_A_JSON_VALUE, NOT_MILLISECONDS, STATUS_FIELD
from phasekit.gates import join_path, write_auto_progress, write_host
from phasekit.lessons import _NET_WS, ieq, lower_invariant, net_len, net_trim
from phasekit.prompt import _has, _prop
from phasekit.usage import NOTE_MARKER, is_rate_limit_line, rate_limit_readings

# ---------------------------------------------------------------------------
# What the log says
# ---------------------------------------------------------------------------

LIMIT_PATTERN = r"usage limit|session limit|weekly limit|rate limit|resets at|resets \d|\b429\b"

# What agy says when its Google login is gone (agy 1.5.12, 2026-11-20): the OAuth URL, a wait
# for a code, "authentication failed or timed out"; its own log, "not logged into Antigravity".
AGY_AUTH_PATTERN = (r"Authentication required|authentication failed or timed out|accounts\.google\.com/o/oauth2|"
                    r"not logged into Antigravity")

# What Claude Code says when the account's login is gone, and agy's words for the same: the
# backend that ran says whose login it is.
AUTH_PATTERN = (r"Failed to authenticate|OAuth (session|token) (has )?expired|authentication_failed|"
                r"Invalid API key|Please run /login|Not logged in|" + AGY_AUTH_PATTERN)

# Where a subscription Claude Code refuses (accounts.BILLING_PATTERN) is put right.
BILLING_PAGE = "https://claude.ai/settings/billing"

# A dropped link: the one failure worth retrying at once. Kept narrow on purpose.
TRANSIENT_PATTERN = (r"Connection closed mid-response|connection error|Unable to connect to API|ECONNRESET|"
                     r"ECONNREFUSED|ENOTFOUND|EAI_AGAIN|ENETUNREACH|ETIMEDOUT|EPIPE|socket hang up|Overloaded|"
                     rf"{STATUS_FIELD}|{NOT_A_JSON_VALUE}\b(502|503|504|529)\b{NOT_MILLISECONDS}|"
                     r"Internal server error")

# A conversation that outgrew its window. Matched only against what the runtime wrote.
CONTEXT_PATTERN = (r"prompt is too long|input length and .{0,16}max_tokens.{0,16} exceed|"
                   r"exceeds? (?:the )?(?:maximum )?context (?:window|limit|length)|context_length_exceeded|"
                   r"context length exceeded|conversation is too long|compaction failed|failed to compact")

# Antigravity's own words for a spent quota, matched only against what agy itself reports.
AGY_LIMIT_PATTERN = r"quota|RESOURCE_EXHAUSTED|rate.?limit|usage limit|\b429\b|exhausted"

_AGY_LIMIT = "usage limit (Antigravity)"


def _match(text: str, pattern: str) -> bool:
    """`$text -match $pattern`: case-insensitive."""
    return re.search(pattern, text, re.IGNORECASE) is not None


def limit_signal(log_tail: str, runtime_only: bool = False) -> str:
    """
    Get-LimitSignal: the text of a log tail that speaks for the runtime, never for the
    workload - lines the CLI wrote outside the JSON stream, the `result` of a result record,
    and assistant prose (left out with `runtime_only`). Tool results, tool inputs and thinking
    are not read: that is where quoted numbers live. phasekit's own notes are skipped.
    """
    parts: list[str] = []
    for line in log_tail.split("\n"):
        trimmed = net_trim(line)
        if not trimmed:
            continue
        if trimmed.startswith(NOTE_MARKER):
            continue
        # Not JSON: the CLI's own stderr, where its limit banner lands. agy writes its
        # errors there as "error: ...": a spent quota in its words is said in phasekit's.
        if not trimmed.startswith("{"):
            parts.append(trimmed)
            if _match(trimmed, "^error:") and _match(trimmed, AGY_LIMIT_PATTERN):
                parts.append(_AGY_LIMIT)
            continue
        try:
            d = json.loads(trimmed, object_pairs_hook=accounts.from_json_object)
        except ValueError:
            parts.append(trimmed)
            continue
        if not isinstance(d, dict):
            continue
        # Antigravity's result. A failed one carries the runtime's own error text.
        if _has(d, "event") and not _has(d, "type"):
            event = _prop(d, "event")
            result = _prop(d, "result")
            step = _prop(d, "step_update")
            if (ieq(event, "result") and ps_truthy(result) and not ieq(_prop(result, "status"), "SUCCESS")
                    and ps_truthy(_prop(result, "error"))):
                error = streams._s(_prop(result, "error"))
                parts.append(error)
                if _match(error, AGY_LIMIT_PATTERN):
                    parts.append(_AGY_LIMIT)
            elif (not runtime_only and ieq(event, "step_update")
                  and ieq(_prop(step, "step_type"), "agent_response") and ps_truthy(_prop(step, "text_delta"))):
                parts.append(streams._s(_prop(step, "text_delta")))
            continue
        # switch ($d.type): each value of it in turn; `break` leaves the whole switch.
        for kind in streams._items(_prop(d, "type")):
            if ieq(kind, "result"):
                if ps_truthy(_prop(d, "result")):
                    parts.append(streams._s(_prop(d, "result")))
            elif ieq(kind, "assistant"):
                if runtime_only:
                    break
                for c in streams._items(_prop(_prop(d, "message"), "content")):
                    if ieq(_prop(c, "type"), "text") and ps_truthy(_prop(c, "text")):
                        parts.append(streams._s(_prop(c, "text")))
    return "\n".join(parts)


def last_attempt_tail(lines: list[str]) -> str:
    """
    Get-LastAttemptTail: the lines the latest attempt wrote. Every retry, switch and wait
    appends its note before the next attempt runs, so what follows the last note is the
    latest attempt alone.
    """
    last = -1
    for i, line in enumerate(lines):
        if ps_str(line).lstrip(_NET_WS).startswith(NOTE_MARKER):
            last = i
    if 0 <= last < len(lines) - 1:
        return "\n".join(lines[last + 1:])
    return "\n".join(lines)


StopReason = Literal["context", "billing", "auth", "limit", "transient", "stop"]


def stop_reason(log_tail: str) -> StopReason:
    """
    Get-StopReason: why the agent stopped, in one word. Context first ("the context limit"
    says limit), and context, billing and auth on the runtime's word alone.
    """
    runtime = limit_signal(log_tail, runtime_only=True)
    if _match(runtime, CONTEXT_PATTERN):
        return "context"
    if _match(runtime, accounts.BILLING_PATTERN):
        return "billing"
    if _match(runtime, AUTH_PATTERN):
        return "auth"
    signal = limit_signal(log_tail)
    if _match(signal, LIMIT_PATTERN):
        return "limit"
    if _match(signal, TRANSIENT_PATTERN):
        return "transient"
    return "stop"


def _resolve_tz(name: str) -> Any:
    key = name.strip()
    if not key:
        return None
    if key.upper() in ("UTC", "GMT", "Z", "ETC/UTC", "ETC/GMT"):
        return timezone.utc
    try:
        return ZoneInfo(key)
    except (ZoneInfoNotFoundError, KeyError, ValueError):
        return None


def reset_wait_minutes(log_tail: str) -> int | None:
    """
    Get-ResetWaitMinutes: the minutes until the reset the limit message announces ("resets
    10:50pm" or "resets 5pm (UTC)"), two of margin included. None when no time can be read, or
    the answer is implausible (more than 12 hours). Antigravity's "Resets in 4h34m50s" (agy
    1.5.12) is a duration, read with the same margin and no such limit; the later of the two
    forms wins.
    """
    # The LAST match that has minutes or a meridiem: "resets 23 minutes from now" is no time.
    found = None
    for m in re.finditer(r"(?i)resets\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?(?:\s*\(([^)]+)\))?", log_tail):
        if m.group(2) is not None or m.group(3) is not None:
            found = m
    durations = list(re.finditer(r"(?i)resets\s+in\s+((?:\d+[dhms])+)(?![a-z])", log_tail))
    if durations and (found is None or durations[-1].start() > found.start()):
        seconds = 0.0
        for part in re.finditer(r"(?i)(\d+)([dhms])", durations[-1].group(1)):
            seconds += float(part.group(1)) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[part.group(2).lower()]
        if seconds <= 0:
            return None
        return int(math.ceil(seconds / 60) + 2)
    if found is None:
        return None
    hour = int(found.group(1))
    minute = int(found.group(2)) if found.group(2) is not None else 0
    mer = lower_invariant(found.group(3) or "")
    if mer == "pm" and hour < 12:
        hour += 12
    if mer == "am" and hour == 12:
        hour = 0
    if hour > 23 or minute > 59:
        return None
    tz = _resolve_tz(found.group(4) or "")
    if tz is not None:
        now_utc = datetime.now().astimezone().astimezone(timezone.utc)
        now_in_tz = now_utc.astimezone(tz)
        day = now_in_tz.date()
        target_in_tz = datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz)
        target_utc = target_in_tz.astimezone(timezone.utc)
        if target_utc <= now_utc:
            next_day = day + timedelta(days=1)
            target_in_tz = datetime(next_day.year, next_day.month, next_day.day, hour, minute, tzinfo=tz)
            target_utc = target_in_tz.astimezone(timezone.utc)
        wait = math.ceil((target_utc - now_utc).total_seconds() / 60) + 2
    else:
        now = datetime.now()
        target = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(hours=hour, minutes=minute)
        if target <= now:  # a reset time already past is tomorrow's
            target += timedelta(days=1)
        wait = math.ceil((target - now).total_seconds() / 60) + 2
    if wait <= 0 or wait > 720:
        return None
    return int(wait)


def _rejected_resets(line: str) -> list[float]:
    """The reset (unix seconds) of every window one rate_limit_event line says is spent."""
    spent = [r.resets_at for r in rate_limit_readings(line) if ieq(r.status, "rejected")]
    if spent:
        return spent
    # A line whose windows carry no status of their own: the event's own status speaks for it.
    try:
        info = _prop(json.loads(line), "rate_limit_info")
    except ValueError:
        return []
    resets = _prop(info, "resetsAt") if isinstance(info, dict) else None
    if isinstance(info, dict) and ieq(_prop(info, "status"), "rejected") and isinstance(resets, (int, float)):
        return [float(resets)]
    return []


def rejected_reset_at(log_tail: str) -> float | None:
    """
    When the allowance is back by Claude's own reading: the rate_limit_event the CLI writes
    into the stream names each spent window and its reset in unix seconds, with no clock face
    or time zone to misread. The last such event of the tail decides (a later one that allows
    means the stop was something else); of its spent windows, the latest reset. None when the
    last event allows, or there is none.
    """
    last: list[float] | None = None
    for line in log_tail.split("\n"):
        trimmed = line.strip()
        if is_rate_limit_line(trimmed):
            last = _rejected_resets(trimmed)
    return max(last) if last else None


# A week and a day: past that, a reading of the reset is not one.
_MAX_STRUCTURED_WAIT = 8 * 24 * 60


def announced_wait_minutes(log_tail: str, signal: str, now: float | None = None) -> int | None:
    """
    The minutes until the spent allowance is back, two of margin included: from the
    rate_limit_event when the tail has one that rejects, else from the limit message's words
    (`reset_wait_minutes`). The event is what makes a weekly limit a wait: its message ("resets
    Mon 12:00am") names a day the words do not read, and the run spent its retries on the
    fixed interval and stopped long before the reset. None when neither says.
    """
    reset = rejected_reset_at(log_tail)
    at = time.time() if now is None else now
    if reset is not None and at < reset:
        wait = int(math.ceil((reset - at) / 60) + 2)
        if wait <= _MAX_STRUCTURED_WAIT:
            return wait
    return reset_wait_minutes(signal)


def limit_wait_file(log_dir: str) -> str:
    """
    `auto-limit-wait.json`: the target a run is waiting on, why (a spent allowance or a dropped
    connection), under which account and until when. There only while the wait lasts.
    """
    return os.path.join(log_dir, "auto-limit-wait.json")


def quota_file(log_dir: str) -> str:
    """
    `auto-quota-spent.json`: the Antigravity models a run found spent, and until when. Only the
    forecast reads it: a run always tries the model again.
    """
    return os.path.join(log_dir, "auto-quota-spent.json")


def read_spent_quotas(log_dir: str) -> dict[str, datetime]:
    """Model, lower case -> when its quota is expected back (local). What cannot be read is left out."""
    try:
        with open(quota_file(log_dir), encoding="utf-8-sig") as f:
            raw = json.loads(f.read())
    except (OSError, ValueError):
        return {}
    out: dict[str, datetime] = {}
    for model, until in raw.items() if isinstance(raw, dict) else ():
        with contextlib.suppress(ValueError, OverflowError, OSError):
            at = datetime.fromisoformat(ps_str(until))
            out[lower_invariant(model)] = at.astimezone().replace(tzinfo=None) if at.tzinfo is not None else at
    return out


def note_quota(log_dir: str, model: str, until: datetime | None) -> None:
    """
    Writes down that an Antigravity model's quota is spent until `until`, or, with None, that
    the model works. Never raises: the record is only the forecast's.
    """
    if not log_dir or models.agent_backend(model) != "agy":
        return
    with contextlib.suppress(Exception):
        spent = read_spent_quotas(log_dir)
        key = lower_invariant(model)
        if until is None and key not in spent:
            return
        spent.pop(key, None)
        if until is not None:
            spent[key] = until
        body = {m: at.astimezone(timezone.utc).isoformat(timespec="seconds") for m, at in sorted(spent.items())}
        atomic_write_bytes(quota_file(log_dir), (json.dumps(body) + "\n").encode("utf-8"))


def _add_content(path: str, value: str) -> None:
    """Add-Content -Value: one line appended, UTF-8 without a BOM."""
    with open(path, "a", encoding="utf-8", newline="") as f:
        f.write(value + os.linesep)


def _announce_wait_break(log_path: str, note: str, journal: str) -> None:
    write_host(note)
    if log_path:
        _add_content(log_path, note)
    write_auto_progress(journal)


def _check_wait_break(account: str, account_dir: str | None, login_at_start: str, log_path: str,
                      switch_accounts: bool, had_active_limit: bool) -> bool:
    switched_to = accounts.chosen_account_name()
    if switched_to and not ieq(switched_to, account):
        _announce_wait_break(
            log_path,
            f"{NOTE_MARKER} Account switched to {switched_to} - resuming now instead of waiting "
            f"out the limit on {account}.",
            f"  account switched to {switched_to} - the wait on {account} ends",
        )
        return True
    login_now = accounts.account_login(account_dir)
    if login_at_start and login_now and not ieq(login_now, login_at_start):
        _announce_wait_break(
            log_path,
            f"{NOTE_MARKER} Account {account} now holds another login - resuming now instead of "
            "waiting out the old one's limit.",
            f"  account {account} holds another login - the wait ends",
        )
        return True
    if had_active_limit:
        until_now = accounts.read_account_limits().get(account)
        if until_now is None or until_now <= datetime.now():
            _announce_wait_break(
                log_path,
                f"{NOTE_MARKER} Limit for {account} was cleared - resuming now instead of waiting out the deadline.",
                f"  limit cleared for {account} - the wait ends",
            )
            return True
    if switch_accounts:
        free = accounts.select_free_account(account)
        if free:
            accounts.set_active_account(free.name)
            _announce_wait_break(
                log_path,
                f"{NOTE_MARKER} Account {free.name} is usable again (its limit no longer applies) - "
                f"switching to it and resuming now instead of waiting out the limit on {account}.",
                f"  account {free.name} is usable again - switched to it, the wait on {account} ends",
            )
            return True
    return False


def _check_watch_claude(log_path: str) -> bool:
    usable = accounts.usable_claude_account()
    if usable is None:
        return False
    if not ieq(accounts.active_account().name, usable.name):
        accounts.set_active_account(usable.name)
    LIMITS.claude_account_back = usable.name
    _announce_wait_break(
        log_path,
        f"{NOTE_MARKER} Claude account {usable.name} is usable again - ending the wait on the "
        "fallback model and going back to Claude now.",
        f"  Claude account {usable.name} is usable again - the fallback's wait ends",
    )
    return True


def _back_first(account: str, switch_accounts: bool, watch_claude: bool,
                before: datetime) -> tuple[accounts.Account, datetime] | None:
    """
    The Claude account whose return ends this wait, and when, if that is sooner than `before`:
    another one than `account` with switchAccounts; any of them while a fallback model waits
    (`watch_claude`), its own quota being no Claude account's. None when no return ends it sooner.
    """
    if not (watch_claude or (account and switch_accounts)):
        return None
    back = None
    with contextlib.suppress(Exception):
        back = accounts.soonest_back("" if watch_claude else account)
    return back if back is not None and back[1] < before else None


def wait_until_deadline(deadline: datetime, log_path: str = "", account: str = "", poll_seconds: int = 60,
                        switch_accounts: bool = False, watch_claude: bool = False, quota: str = "") -> None:
    """
    Wait-UntilDeadline: sleeps until a wall-clock time in short steps against the clock, which
    a suspended machine cannot make drift. The countdown goes to the log as well, so a wait
    does not read as a dead run. With `account`, choosing another one with `phasekit account`,
    changing its login, or clearing its limit record ends the wait at the next look. With
    `switch_accounts`, every account is looked at: one whose record no longer applies is chosen
    and the wait ends, said in the log and the journal (2026-11-21). With `watch_claude` (a
    fallback model's wait, Python version only), a Claude account that is usable again ends the
    wait too: it is made the active one and named in LIMITS.claude_account_back. `quota` names
    whose allowance is waited for when it is not a Claude account's; the countdown says whose it
    is, and counts down to the return of the account that ends the wait first, when one does.
    """
    last_note = datetime.now()
    account_dir = None
    had_active_limit = False
    if account:
        a = next((a for a in accounts.claude_accounts() if ieq(a.name, account)), None)
        account_dir = a.dir if a else None
        initial_until = accounts.read_account_limits().get(account)
        had_active_limit = initial_until is not None and initial_until > last_note
    login_at_start = accounts.account_login(account_dir)
    while True:
        left = (deadline - datetime.now()).total_seconds()
        if left <= 0:
            break
        if watch_claude and _check_watch_claude(log_path):
            break
        if account and _check_wait_break(account, account_dir, login_at_start, log_path,
                                         switch_accounts, had_active_limit):
            break
        if (datetime.now() - last_note).total_seconds() / 60 >= 15:
            whose = f" on {quota}" if quota else f" on account {account}" if account else ""
            back = _back_first(account, switch_accounts, watch_claude, deadline)
            under = f" under account {back[0].name}, back first" if back else ""
            at = back[1] if back else deadline
            to_go = max(0.0, (at - datetime.now()).total_seconds() / 60)
            note = (f"{NOTE_MARKER} ... still waiting out the usage limit{whose}, {streams._n0(to_go)} min to go "
                    f"(resuming ~{at:%d/%m/%Y %H:%M}{under})")
            write_host(note)
            if log_path:
                _add_content(log_path, note)
            last_note = datetime.now()
        # [int] rounds half to even, as round() does.
        time.sleep(testhooks.capped_poll(min(poll_seconds, max(1, round(left)))))


# ---------------------------------------------------------------------------
# Notices
# ---------------------------------------------------------------------------

def apple_script_literal(text: str) -> str:
    """ConvertTo-AppleScriptLiteral: escaped for a double-quoted AppleScript literal, backslash first."""
    return text.replace("\\", "\\\\").replace('"', '\\"')


# The balloon pwsh draws with System.Windows.Forms, drawn by a child Windows PowerShell: the
# standard library has no tray icon (docs/port-notes.md, 3.10). The texts arrive in the
# environment, so nothing in them is read as code.
_BALLOON = (
    "Add-Type -AssemblyName System.Windows.Forms; Add-Type -AssemblyName System.Drawing; "
    "$tray = New-Object System.Windows.Forms.NotifyIcon; "
    "$tray.Icon = [System.Drawing.SystemIcons]::Information; $tray.Visible = $true; "
    "$tray.BalloonTipTitle = $env:PHASEKIT_NOTICE_TITLE; $tray.BalloonTipText = $env:PHASEKIT_NOTICE_TEXT; "
    "$tray.BalloonTipIcon = $env:PHASEKIT_NOTICE_ICON; $tray.ShowBalloonTip(30000); "
    "Start-Sleep -Seconds 12; $tray.Visible = $false; $tray.Dispose()"
)


def _bell() -> None:
    for _ in range(3):
        sys.stdout.write("\a")
        sys.stdout.flush()
        time.sleep(0.8)


def send_notice(title: str, message: str, kind: Literal["done", "attention"] = "done") -> None:
    """
    Send-PhaseKitNotice: sound, then a desktop notice, for the sequence finishing or stopping
    for a person. Every part is best-effort: no audio, no notification daemon or no desktop
    must not take a run down. The terminal bell is the last resort, and works over ssh.
    """
    attention = ieq(kind, "attention")
    try:
        if sys.platform == "win32":
            import winsound
            beep = winsound.MB_ICONEXCLAMATION if attention else winsound.MB_ICONASTERISK
            for _ in range(3):
                winsound.MessageBeep(beep)
                time.sleep(0.8)
        elif sys.platform == "darwin" and shutil.which("afplay"):
            sound = "/System/Library/Sounds/Sosumi.aiff" if attention else "/System/Library/Sounds/Glass.aiff"
            for _ in range(3):
                subprocess.run(["afplay", sound], stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               timeout=15, check=False)
                time.sleep(0.2)
        else:
            _bell()
    except Exception:  # pwsh's bare catch
        with contextlib.suppress(Exception):
            _bell()

    try:
        if sys.platform == "win32":
            exe = shutil.which("powershell") or shutil.which("pwsh")
            if exe:
                env = dict(os.environ, PHASEKIT_NOTICE_TITLE=title, PHASEKIT_NOTICE_TEXT=message,
                           PHASEKIT_NOTICE_ICON="Warning" if attention else "Info")
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                subprocess.Popen(
                    [exe, "-NoProfile", "-NonInteractive", "-Command", _BALLOON],
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=flags,
                )
        elif sys.platform == "darwin" and shutil.which("osascript"):
            # Both strings reach AppleScript as source: an unescaped quote would end the literal.
            script = (f'display notification "{apple_script_literal(message)}" '
                      f'with title "{apple_script_literal(title)}"')
            subprocess.run(["osascript", "-e", script], stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=15, check=False)
        elif shutil.which("notify-send"):
            # Arguments, not source: nothing to escape, but a leading dash would be an option.
            urgency = "critical" if attention else "normal"
            subprocess.run(["notify-send", f"--urgency={urgency}", "--expire-time=30000", "--", title, message],
                           stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, check=False)
    except Exception:  # pwsh's bare catch
        pass


def push_notice(url: str, title: str, message: str, kind: Literal["done", "attention"] = "done") -> bool:
    """
    "notifyUrl": the same notice, POSTed to a push service, so it reaches a phone when nobody
    is at the machine. The body is the message as plain text; the headers are ntfy's (ntfy.sh
    or a self-hosted ntfy shows them as the title and the priority), and any other webhook
    simply receives the text. Best-effort like the rest: no network must not take a run down.
    """
    import urllib.request

    def header(value: str) -> str:
        # HTTP headers are Latin-1 and single-line; strip CR/LF before encoding.
        cleaned = re.sub(r"[\r\n]+", " ", value).strip()
        return cleaned.encode("latin-1", errors="replace").decode("latin-1")

    attention = ieq(kind, "attention")
    request = urllib.request.Request(url, data=message.encode("utf-8"), method="POST", headers={
        "Title": header(title),
        "Priority": "high" if attention else "default",
        "Tags": "warning" if attention else "white_check_mark",
        "Content-Type": "text/plain; charset=utf-8",
    })
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            status: int = response.status
            return 200 <= status < 300
    except Exception:  # an unreachable service, a timeout, a refusal: the run goes on
        return False


def notify_owner(cfg: Config, title: str, message: str, kind: Literal["done", "attention"] = "done") -> None:
    """Every notice of a run: on the desktop when "notify" is on, and to "notifyUrl" when one is set."""
    if ps_truthy(cfg.notify):
        send_notice(title, message, kind=kind)
    if cfg.notify_url and not push_notice(cfg.notify_url, title, message, kind=kind):
        write_host(f"  The notice could not be sent to notifyUrl ({cfg.notify_url}).")


# ---------------------------------------------------------------------------
# Keeping the machine awake
# ---------------------------------------------------------------------------

def set_machine_awake(off: bool = False, *, quiet: bool = False) -> None:
    """
    Set-MachineAwake: delegates wake-lock management to the shared controller in
    `phasekit.wakelock` so nested callers share one idle inhibitor.
    """
    from phasekit import wakelock as wakelock_module

    if off:
        wakelock_module.release_wake_lock()
    else:
        wakelock_module.acquire_wake_lock(quiet=quiet)


# ---------------------------------------------------------------------------
# A prompt too long for a command line
# ---------------------------------------------------------------------------

# Measured on Windows 11 (2026-11-18): claude.exe and agy.exe start with a whole command line
# of 32,766 characters. 8,000 leaves room for the flags and the escaping, and keeps most runs
# under cmd.exe's 8,191 for an npm-installed claude.cmd (docs/port-notes.md).
MAX_COMMAND_LINE_PROMPT = 8000


def prompt_file_prompt(path: str, length: int) -> str:
    """Get-PromptFilePrompt: what goes on the command line instead. The fakes find the file by its last line."""
    return ("Your instructions are longer than a command line can carry (" + str(length) + " characters), so "
            "phasekit wrote them to a file. Read that file first, all of it (in parts if your file tool limits "
            "one read), and then follow it exactly, as if its text were this message. It is your whole task.\n"
            "Prompt file: " + path)


def prompt_file_args(claude_args: list[str], directory: str, target: str,
                     max_chars: int = MAX_COMMAND_LINE_PROMPT) -> tuple[list[str], str | None]:
    """
    ConvertTo-PromptFileArgs: the same arguments, with a `-p` prompt longer than `max_chars`
    written to <dir>/prompt-<target>-<stamp>.md and replaced by a short prompt that says to
    read it. Returns the arguments and the file (None when the prompt stayed as it was).
    """
    a = list(claude_args)
    i = a.index("-p") if "-p" in a else -1  # [array]::IndexOf: case-sensitive
    if i < 0 or i + 1 >= len(a) or net_len(ps_str(a[i + 1])) <= max_chars:
        return a, None
    text = ps_str(a[i + 1])
    os.makedirs(directory, exist_ok=True)
    safe = re.sub(r"[^\w.-]", "_", target)
    stamp = f"{datetime.now():%Y%m%d-%H%M%S}"
    file = join_path(directory, f"prompt-{safe}-{stamp}.md")
    n = 2
    while os.path.exists(file):  # a reviewer and its resume can start within the same second
        file = join_path(directory, f"prompt-{safe}-{stamp}-{n}.md")
        n += 1
    with open(file, "w", encoding="utf-8", newline="") as f:  # WriteAllText, UTF-8 without a BOM
        f.write(text)
    full = os.path.abspath(file)
    copy = list(a)
    copy[i + 1] = prompt_file_prompt(full, net_len(text))
    return copy, full


# ---------------------------------------------------------------------------
# The retry loop
# ---------------------------------------------------------------------------

@dataclass
class LimitState:
    allow_limit_fallback: bool = False  # $script:AllowLimitFallback: only the sequence hands over
    limit_fallback_pending: bool = False  # $script:LimitFallbackPending
    limit_fallback_list: list[str] | None = field(default=None)  # $script:LimitFallbackList
    limit_fallback_reason: str = ""  # Python version only: the stop reason that decided to fall back
    last_stop_reason: str = ""  # $script:LastStopReason
    # Python version only. Set by `phasekit auto` while the last model of limitFallback waits out
    # its own reset for a target that started on Claude: the wait then watches the Claude
    # accounts too, and ends as soon as one is usable, so the target goes back to Claude instead
    # of waiting hours for the fallback's quota (2026-12-03: a 4h50m wait with an account free).
    watch_claude_accounts: bool = False
    claude_account_back: str = ""  # the account found usable, which ended that wait

    def reset(self) -> None:
        self.allow_limit_fallback = False
        self.limit_fallback_pending = False
        self.limit_fallback_list = None
        self.limit_fallback_reason = ""
        self.last_stop_reason = ""
        self.watch_claude_accounts = False
        self.claude_account_back = ""


LIMITS = LimitState()


LOGIN_GONE: dict[str, datetime] = {}  # $script:LoginGone: the CLIs whose login is gone in this run


def test_agent_login_gone(model: str) -> bool:
    """Test-AgentLoginGone: whether the CLI that runs `model` has lost its login in this run."""
    return models.agent_backend(model) in LOGIN_GONE


def set_agent_login_gone(backend: str, cfg: Config | None, phase: str) -> None:
    """
    Set-AgentLoginGone: writes down that `backend`'s login is gone. The first time, one line
    in the journal and a notice that says how to log in again; after that, nothing more.
    """
    if backend in LOGIN_GONE:
        return
    LOGIN_GONE[backend] = datetime.now()
    how = "run  agy  in a terminal, then log in"
    write_auto_progress(f"{phase} : the Antigravity (agy) login is gone - agy models are skipped for the "
                        f"rest of this run. To log in again: {how}")
    if cfg is not None:
        notify_owner(cfg, "phasekit: agy needs a login",
                     f"agy asked for a new Google login, so the run goes on without it.\n\nTo log in again: {how}.",
                     kind="attention")


def _note(log_path: str, note: str) -> None:
    """A note on the console and in the log, each after an empty line."""
    write_host("")
    write_host(note)
    _add_content(log_path, "")
    _add_content(log_path, note)


def _resume(common: list[str]) -> list[str]:
    """`(Get-ResumeArgs -SessionId $script:SessionId) + @('-p', $script:ContinuePrompt) + $Common`."""
    return prompt_module.resumed_command(prompt_module.resume_args(streams.STATE.session_id),
                                         prompt_module.CONTINUE_PROMPT, common)


def invoke_agent_retries(cfg: Config, phase: str, first_args: list[str], log_path: str, session_file: str,
                         common: list[str]) -> int:
    """
    Invoke-AgentRetries: runs the agent, and when it stops on a spent allowance waits and
    resumes the SAME conversation. A stall is resumed, a dropped link backed off from, a full
    context window restarted in a fresh conversation, a spent or logged-out account left for
    another one (`switchAccounts`) or another model (`limitFallback`). Anything else stops and
    shows the tail of the log: an agent that stops to ask a question looks like a failure.
    """
    allow_credits = ps_truthy(cfg.agy_credits)
    LIMITS.last_stop_reason = ""
    retries = _Retries(cfg, phase, log_path, session_file, common, allow_credits, float(cfg.stall_minutes))

    # The loop guard watches a run that writes code; a reviewer or an arbiter never changes the
    # tree. Every resume carries `live`: `common` with the ceiling a loop guard resume raised,
    # until a fresh conversation.
    read_only = "--allowedTools" in [*first_args, *common]
    loopguard.GUARD = None if read_only else loopguard.new_loop_guard(
        cfg.code_dir or "", float(cfg.no_progress_minutes or 0), log_path)
    exit_code = retries.run(first_args)
    # A stop by the loop guard is handled even once stalls and waits have used up maxRetries:
    # it is no retry, and left alone it read as a plain exit 1 with nothing said.
    while exit_code != 0 and (retries.attempt < cfg.max_retries
                              or (loopguard.GUARD is not None and bool(loopguard.GUARD.action))):
        loop = loopguard.GUARD
        if loop is not None and loop.action:
            resumed = retries.after_loop_guard(loop)
        elif agent.AGENT.stalled:
            resumed = retries.after_stall()
        else:
            resumed = retries.after_stop(exit_code)
        # None: the run stops here, with the exit code of its last attempt.
        if resumed is None:
            return exit_code
        exit_code = resumed

    if exit_code == 0 and ieq(agent.AGENT.backend, "agy"):
        note_quota(cfg.log_dir, retries.model, None)
    return exit_code


class _Retries:
    """
    Invoke-AgentRetries' state across one run: the retries, the fresh conversations and the
    account switches spent so far, and `live`, the arguments every resume carries. Each
    `after_*` handles one way the agent stopped: the exit code of the run that picks it up, or
    None when the run stops there.
    """

    def __init__(self, cfg: Config, phase: str, log_path: str, session_file: str, common: list[str],
                 allow_credits: bool, stall: float) -> None:
        self.cfg = cfg
        self.phase = phase
        self.log_path = log_path
        self.session_file = session_file
        self.common = common
        self.allow_credits = allow_credits
        self.stall = stall
        self.live = list(common)
        self.model = next((ps_str(v) for flag, v in itertools.pairwise(common) if flag == "--model"), "")
        self.attempt = 0
        self.restarts = 0
        self.switches = 0

    def run(self, claude_args: list[str]) -> int:
        return agent.invoke_agent(claude_args, self.log_path, self.session_file, allow_credits=self.allow_credits,
                                  stall_minutes=self.stall)

    def _note_and_journal(self, note: str) -> None:
        """A note in the log, and the same words in the journal."""
        _note(self.log_path, note)
        write_auto_progress(f"{self.phase} : " + note[len(NOTE_MARKER) + 1:])

    def after_loop_guard(self, loop: loopguard.LoopGuard) -> int | None:
        """
        Stopped by the loop guard (agent._guard_line): the first two pairs, or the first stretch,
        resume the same conversation with a nudge (a pair with a higher ceiling); the third pair,
        or the second stretch, a fresh conversation handed the notes file, counted against
        maxContextRestarts. Not counted against maxRetries; this always ends in a resume, a fresh
        conversation or a stop.
        """
        cfg, phase = self.cfg, self.phase
        action, loop.action = loop.action, ""
        why = loopguard.loop_guard_why(loop, action)
        fresh = loop.pairs >= 3 if action == "loop" else loop.stretches >= 2
        loop.looping = True
        loopguard.write_loop_guard_mark(loop, "looping")
        if not fresh:
            return self._nudge(action, why, loop)
        nudged = "even after two nudges" if action == "loop" else "even after a nudge"
        if self.restarts >= cfg.max_context_restarts:
            self._note_and_journal(
                f"{NOTE_MARKER} Loop guard: {phase} {why}, {nudged}, and has had "
                f"{self.restarts} fresh conversation(s) of {cfg.max_context_restarts} already. Stopping: "
                "split the target, or narrow what it has to read, then run it again.")
            notify_owner(cfg, f"phasekit: {phase} keeps looping",
                         f"{phase} {why}, {nudged} and {self.restarts} fresh conversation(s). "
                         "The run stops here.", kind="attention")
            write_host(f"Full log: {self.log_path}")
            return None
        self.restarts += 1
        self._note_and_journal(
            f"{NOTE_MARKER} Loop guard: {phase} {why}, {nudged}. Picking it up in a fresh "
            f"conversation (restart {self.restarts} of {cfg.max_context_restarts}), handed its notes file.")
        notify_owner(cfg, f"phasekit: {phase} was looping",
                     f"{phase} {why}, {nudged}. It goes on in a fresh conversation, "
                     "handed its notes file.", kind="attention")
        loopguard.reset_loop_guard(loop)
        self.live = list(self.common)
        streams.STATE.session_id = None
        # The notes make this prompt long: past what a command line holds, it goes through a file.
        directory = cfg.log_dir if cfg.log_dir else os.path.dirname(self.log_path)
        handover, file = prompt_file_args(["-p", loopguard.loop_handover_prompt(cfg, phase, why), *self.live],
                                          directory, phase)
        if file:
            loop.prompt_files.append(file)
        return self.run(handover)

    def _nudge(self, action: str, why: str, loop: loopguard.LoopGuard) -> int:
        """The loop guard's resume of the same conversation, told to write code now."""
        ceiling = None
        if action == "loop":
            self.live, ceiling = loopguard.raised_ceiling_args(self.live)
        what = f"pair {loop.pairs} of 3" if action == "loop" else "first stretch of 2"
        higher = f", its context ceiling raised to {ceiling}" if ceiling else ""
        self._note_and_journal(f"{NOTE_MARKER} Loop guard: {self.phase} {why} ({what}). Resuming the same "
                               f"conversation with a nudge to write code now{higher}.")
        return self.run(prompt_module.resumed_command(prompt_module.resume_args(streams.STATE.session_id),
                                                      loopguard.loop_nudge(self.phase, why, ceiling), self.live))

    def after_stall(self) -> int:
        """Stopped by the stall guard: the conversation is intact up to where it hung."""
        self.attempt += 1
        note = (f"{NOTE_MARKER} Resuming the same conversation after the stall "
                f"(attempt {self.attempt} of {self.cfg.max_retries}).")
        write_host(note)
        _add_content(self.log_path, note)
        return self.run(_resume(self.live))

    def after_stop(self, exit_code: int) -> int | None:
        """Any other stop: read from the tail of the log what it was, and act on that."""
        cfg, phase, log_path = self.cfg, self.phase, self.log_path
        tail = last_attempt_tail(agent._tail(log_path, 40)) if os.path.exists(log_path) else ""
        signal = limit_signal(tail)
        reason = stop_reason(tail)

        # A restart that overflows again is a loop, not a recovery.
        if reason == "context" and self.restarts >= cfg.max_context_restarts:
            write_host("")
            write_host(f"The conversation outgrew its context window {self.restarts} times on this target.")
            write_host("Starting it again would spend the allowance re-reading the same plan.")
            write_host("Split the target, or narrow what it has to read, then run it again.")
            write_host("")
            write_host(f"Full log: {log_path}")
            return None

        # agy's login is gone: no wait brings it back, and it is the same for every agy model.
        # Said once, in the journal and as a notice; the sequence skips agy from here on.
        if reason == "auth" and ieq(agent.AGENT.backend, "agy"):
            set_agent_login_gone("agy", cfg, phase)

        # Written down before the target is handed on or waits: the forecast must not count on it.
        if reason == "limit" and ieq(agent.AGENT.backend, "agy"):
            minutes = announced_wait_minutes(tail, signal) or cfg.wait_minutes
            note_quota(cfg.log_dir, self.model, datetime.now() + timedelta(minutes=minutes))

        if reason in ("limit", "auth", "billing") and ieq(agent.AGENT.backend, "claude"):
            switched = self._switch_account(reason, signal, tail)
            if switched is not None:
                return switched

        if self._stops_here(reason, signal, tail, exit_code):
            return None

        self.attempt += 1

        if reason == "context":
            # Not a resume: --resume replays the transcript that overflowed. A fresh
            # conversation reads the ledger, the gates and the git log instead.
            self.restarts += 1
            _note(log_path, f"{NOTE_MARKER} Context window full. Picking the same target up in a fresh "
                            f"conversation (restart {self.restarts} of {cfg.max_context_restarts}) - the branch, "
                            "the commits and the ledger carry what was done.")
            # The stream reader then pins the new conversation's id the moment it arrives.
            streams.STATE.session_id = None
            # A new conversation: the loop guard counts its compactions from nothing.
            loopguard.reset_loop_guard(loopguard.GUARD)
            self.live = list(self.common)
            return self.run(["-p", prompt_module.CONTINUE_PROMPT, *self.common])

        return self._wait_and_resume(reason, signal, tail)

    def _switch_account(self, reason: str, signal: str, tail: str) -> int | None:
        """
        A Claude account's allowance ran out, its login did, or its subscription was refused:
        written down, then with switchAccounts the same conversation carries on under an account
        that is not spent. None when there is no account to carry on under.
        """
        cfg = self.cfg
        spent = accounts.active_account()
        # An account that says its allowance is spent is one whose subscription works.
        if reason != "auth":
            with contextlib.suppress(Exception):
                accounts.set_account_refused(spent.name, reason == "billing")
        if reason in ("auth", "billing"):
            until = datetime.now() + timedelta(hours=6)
        else:
            announced = announced_wait_minutes(tail, signal)
            until = datetime.now() + timedelta(minutes=announced if announced else cfg.wait_minutes)
        if spent.name and not ieq(spent.name, "(environment)"):
            with contextlib.suppress(Exception):
                accounts.set_account_limited(spent.name, until)
        free = None
        if ps_truthy(cfg.switch_accounts) and self.switches < 2 * len(accounts.claude_accounts()):
            known = [a.name for a in accounts.refused_accounts()]
            free = accounts.select_free_account(spent.name, live=True)
            # Refused when they were read just now: never run, so nothing else would say it.
            for a in accounts.refused_accounts():
                if a.name not in known:
                    self._note_and_journal(f"{NOTE_MARKER} account {a.name} is skipped for the rest of this run: its "
                                           f"subscription cannot be used. Fix the billing: {BILLING_PAGE}")
        if not free:
            return None
        self.switches += 1
        accounts.set_active_account(free.name)
        if reason == "auth":
            what = f"The login of account {spent.name} has expired (log in again to use it)."
        elif reason == "billing":
            what = f"The subscription of account {spent.name} cannot be used (fix the billing: {BILLING_PAGE})."
        else:
            what = f"Usage limit reached on account {spent.name} (back ~{until:%d/%m/%Y %H:%M})."
        _note(self.log_path, f"{NOTE_MARKER} {what} Carrying on now under account {free.name}, "
                             "in the same conversation.")
        return self.run(_resume(self.live))

    def _stops_here(self, reason: str, signal: str, tail: str, exit_code: int) -> bool:
        """
        The stops no wait helps: the target handed to limitFallback, a login that is gone, a
        subscription that is refused, or a stop that is neither a usage limit nor a dropped
        connection. Each says what to do.
        """
        cfg, phase, log_path = self.cfg, self.phase, self.log_path
        # Somewhere else to go: `phasekit auto` hands the target to the next model in
        # limitFallback instead of waiting. A run by hand waits as it always did.
        if reason in ("limit", "auth", "billing") and LIMITS.allow_limit_fallback and len(cfg.limit_fallback) > 0:
            if reason == "auth" and ieq(agent.AGENT.backend, "agy"):
                why = "The Antigravity (agy) login is gone; agy is skipped for the rest of this run."
            elif reason == "auth":
                why = "The account's login has expired."
            elif reason == "billing":
                why = "The account's subscription cannot be used (billing)."
            else:
                why = "Usage limit reached."
            _note(log_path, f"{NOTE_MARKER} {why} Handing the target to the next model in limitFallback "
                            "instead of waiting.")
            LIMITS.limit_fallback_pending = True
            LIMITS.limit_fallback_list = list(cfg.limit_fallback)
            LIMITS.limit_fallback_reason = reason
            return True

        if reason == "auth" and ieq(agent.AGENT.backend, "agy"):
            write_host("")
            write_host("The Antigravity (agy) login is gone. Waiting would change nothing.")
            write_host("Log in again, then carry on:")
            write_host("    agy      in a terminal, then log in")
            write_host(f"    phasekit continue {phase}")
            write_host(f"Full log: {log_path}")
            LIMITS.last_stop_reason = "auth"
            return True

        if reason == "auth":
            who = accounts.active_account().name
            write_host("")
            write_host(f"The Claude login has expired (account {who}). Waiting would change nothing.")
            write_host("Log in again, then carry on:")
            write_host(f"    {claude_env_command(accounts.active_account().dir)}      then /login")
            write_host(f"    phasekit continue {phase}")
            write_host(f"Full log: {log_path}")
            LIMITS.last_stop_reason = "auth"
            return True

        if reason == "billing":
            who = accounts.active_account().name
            write_host("")
            write_host(f"Claude Code cannot use the subscription of account {who}, usually because a payment is")
            write_host("past due. Waiting would change nothing. Fix the billing, then carry on:")
            write_host(f"    {BILLING_PAGE}")
            write_host(f"    phasekit continue {phase}")
            write_host("Or carry on under another account:  phasekit account <name>")
            write_host(f"Full log: {log_path}")
            LIMITS.last_stop_reason = "billing"
            return True

        if reason == "stop":
            write_host("")
            write_host("Stopped for a reason that is neither a usage limit nor a dropped connection "
                       f"(exit {exit_code}).")
            write_host("Last lines of the log — an agent that stops to ask a question looks like this too:")
            write_host(signal if signal else tail)
            write_host("")
            write_host(f"Full log: {log_path}")
            write_host(f'Answer it without losing its context:  phasekit reply {phase} -Text "your answer"')
            return True
        return False

    def _wait_and_resume(self, reason: str, signal: str, tail: str) -> int | None:
        """
        A dropped connection or a spent allowance: wait, keeping the machine awake, then resume.
        None when the wait of a fallback model ended because a Claude account is usable again:
        the run stops here, and `phasekit auto` takes the target back to Claude.
        """
        cfg = self.cfg
        wait_account = quota = ""
        switch_to, switch_at = "", None
        watch_claude = (reason != "transient" and LIMITS.watch_claude_accounts
                        and not ieq(agent.AGENT.backend, "claude"))
        if reason == "transient":
            wait = min(5, self.attempt)
            note = (f"{NOTE_MARKER} Connection dropped. Waiting {wait} min, resuming at "
                    f"~{datetime.now() + timedelta(minutes=wait):%d/%m/%Y %H:%M} "
                    f"(attempt {self.attempt} of {cfg.max_retries}).")
        else:
            announced = announced_wait_minutes(tail, signal)
            wait = announced if announced else cfg.wait_minutes
            source = "until the announced reset" if announced else "fixed interval"
            note = (f"{NOTE_MARKER} Usage limit reached. Waiting {wait} min ({source}), resuming at "
                    f"~{datetime.now() + timedelta(minutes=wait):%d/%m/%Y %H:%M} "
                    f"(attempt {self.attempt} of {cfg.max_retries}).")
            # Only a spent Claude allowance is worth leaving for another account; agy's quota
            # is not a Claude account's.
            if ieq(agent.AGENT.backend, "claude"):
                wait_account = accounts.active_account().name
                note += f" The allowance spent is account {wait_account}'s."
            else:
                quota = "Antigravity (agy)"
                note += f" The quota spent is {quota}'s."
            # The wait ends when another account comes back, often hours before this one: say
            # which and when (2026-12-19: "resuming ~18:52" was read as three hours lost; the run
            # carried on at 15:30 under the account back first). So does a fallback's wait
            # (2026-12-31: agy's reset, 64 hours away, was all it said; b was back in under four).
            back = _back_first(wait_account, ps_truthy(cfg.switch_accounts), watch_claude,
                               datetime.now() + timedelta(minutes=wait))
            if back is not None:
                switch_to, switch_at = back[0].name, back[1]
                note += (f" Every {'Claude' if quota else 'other'} account is spent too; account {switch_to} is "
                         f"back first: the run carries on under it at ~{switch_at:%d/%m/%Y %H:%M}.")
            elif wait_account and len(accounts.claude_accounts()) - len(accounts.refused_accounts()) > 1:
                note += " Or carry on now under another account:  phasekit account next"
        # And into the journal, where a person looks first: a wait the machine slept through
        # (2026-11-19) had no line there, and read as a runner that had stopped without a word.
        self._note_and_journal(note)

        deadline = datetime.now() + timedelta(seconds=testhooks.capped_wait(wait * 60))
        marker = limit_wait_file(cfg.log_dir)
        with contextlib.suppress(OSError):
            # What the dashboard reads: a run waiting out a limit writes nothing for a long
            # while, and would read as a target gone quiet.
            os.makedirs(cfg.log_dir, exist_ok=True)
            body: dict[str, object] = {"target": self.phase, "reason": reason, "account": wait_account,
                                       "until": deadline.isoformat(timespec="seconds"), "pid": os.getpid(),
                                       "machine": socket.gethostname()}
            if quota:
                body["quota"] = quota
            if switch_at is not None:
                body["switchTo"] = switch_to
                body["switchAt"] = switch_at.isoformat(timespec="seconds")
            with open(marker, "w", encoding="utf-8", newline="") as f:
                f.write(json.dumps(body) + "\n")
        set_machine_awake()
        LIMITS.claude_account_back = ""
        try:
            wait_until_deadline(deadline, self.log_path,
                                "" if reason == "transient" else wait_account,
                                switch_accounts=ps_truthy(cfg.switch_accounts), watch_claude=watch_claude,
                                quota=quota)
        finally:
            set_machine_awake(off=True)
            with contextlib.suppress(OSError):
                os.remove(marker)

        if LIMITS.claude_account_back:
            return None
        return self.run(_resume(self.live))


def invoke_agent_with_limit_retry(cfg: Config, phase: str, first_args: list[str], log_path: str,
                                  session_file: str, common: list[str]) -> int:
    """
    Invoke-AgentWithLimitRetry: invoke_agent_retries, with a prompt too long for a command
    line passed through a file that lives as long as the run, every wait and resume included.
    """
    directory = cfg.log_dir if cfg.log_dir else os.path.dirname(log_path)
    args, file = prompt_file_args(first_args, directory, phase)
    try:
        return invoke_agent_retries(cfg, phase, args, log_path, session_file, common)
    finally:
        if file:
            with contextlib.suppress(OSError):
                os.remove(file)
        loopguard.close_loop_guard()
