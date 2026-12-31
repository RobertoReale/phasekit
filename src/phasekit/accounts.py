"""
The Claude accounts: which `.claude*` directories are accounts, which one the next claude
runs under, choosing one (`phasekit account`), carrying a conversation across to it, and
the record of which accounts have spent their allowance until when. The Python counterpart
of the account functions of legacy/pwsh/lib/PhaseKit.ps1 (PLAN.md 3.4 for the readers, 3.10 for the rest).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from phasekit.config import atomic_write_bytes, claude_env_command, file_lock, ps_str
from phasekit.lessons import ieq, lower_invariant, to_json
from phasekit.plan import CaseInsensitiveDict, read_lines
from phasekit.prompt import _prop
from phasekit.streams import local, parse_instant
from phasekit.usage import AccountReading, Readings


@dataclass
class Account:
    name: str
    dir: str
    chosen: bool = False


# What says which Claude accounts a sequence may use. A runner started again (resume, the
# watchdog) gets the values the stopped one had, not those of the window that starts it: a
# sequence limited to some accounts must not come back on all of them.
ACCOUNT_VARIABLES = ("PHASEKIT_HOME", "PHASEKIT_CLAUDE_HOME", "CLAUDE_CONFIG_DIR")


def account_environment(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The ACCOUNT_VARIABLES set (and not empty) in `environ`, this process's by default."""
    source = os.environ if environ is None else environ
    return {name: source[name] for name in ACCOUNT_VARIABLES if source.get(name)}


def recorded_environment(value: Any) -> dict[str, str] | None:
    """The account variables a mark or a pause recorded; None when it recorded none (older files)."""
    if not isinstance(value, dict):
        return None
    return {k: v for k, v in value.items() if k in ACCOUNT_VARIABLES and isinstance(v, str) and v}


def with_account_environment(env: dict[str, str], recorded: dict[str, str] | None) -> dict[str, str]:
    """`env` with the account variables replaced by the recorded ones; unchanged when none were recorded."""
    if recorded is None:
        return env
    out = {k: v for k, v in env.items() if k not in ACCOUNT_VARIABLES}
    out.update(recorded)
    return out


def same_accounts(recorded: dict[str, str]) -> bool:
    """
    Whether a process with these account variables sees the accounts this one sees: the same
    choice and records, in the same directories. CLAUDE_CONFIG_DIR alone is no difference: it
    only says which account is used while none is chosen.
    """
    def places(env: Mapping[str, str]) -> tuple[str, str]:
        user = os.path.expanduser("~")
        return (_place(env.get("PHASEKIT_HOME") or os.path.join(user, ".phasekit")),
                _place(env.get("PHASEKIT_CLAUDE_HOME") or user))

    return places(recorded) == places(os.environ)


def _place(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def account_state_file() -> str:
    """Get-AccountStateFile: `$PHASEKIT_HOME/account`, or `~/.phasekit/account`."""
    home = os.environ.get("PHASEKIT_HOME") or os.path.join(os.path.expanduser("~"), ".phasekit")
    return os.path.join(home, "account")


def accounts_home() -> str:
    """Get-AccountsHome: where the `.claude*` directories are."""
    return os.environ.get("PHASEKIT_CLAUDE_HOME") or os.path.expanduser("~")


def claude_accounts(home_dir: str | None = None) -> list[Account]:
    """
    Get-ClaudeAccounts: every `.claude` or `.claude-<name>` directory that holds a login or has
    run a conversation. `.claude` is `main`, `.claude-b` is `b`; main first, then by name.
    """
    home = accounts_home() if home_dir is None else home_dir
    try:
        entries = [e for e in os.scandir(home) if e.is_dir() and e.name.lower().startswith(".claude")]
    except OSError:
        return []
    found: list[Account] = []
    for d in entries:
        m = re.search(r"^\.claude(?:-(?P<name>[\w.-]+))?$", d.name, re.IGNORECASE)
        if not m:
            continue
        full = os.path.join(home, d.name)
        if not any(os.path.exists(os.path.join(full, f)) for f in (".credentials.json", "projects")):
            continue
        found.append(Account(name=m.group("name") or "main", dir=full))
    # Sort-Object { $_.name -ne 'main' }, name: the culture's order, `_x` before `1`.
    return sorted(found, key=lambda a: (a.name.lower() != "main", _culture_key(a.name)))


def chosen_account_name() -> str:
    """Get-ChosenAccountName: the account picked with `phasekit account`, or ""."""
    f = account_state_file()
    if not os.path.exists(f):
        return ""
    lines = read_lines(f)
    return lines[0].strip() if lines else ""


def active_account(home_dir: str | None = None) -> Account:
    """
    Get-ActiveAccount: the account the next claude runs under. The chosen one when there is
    one (`chosen` true); otherwise CLAUDE_CONFIG_DIR's, labelled with the account it is, or
    "(environment)".
    """
    home = accounts_home() if home_dir is None else home_dir
    accounts = claude_accounts(home)
    name = chosen_account_name()
    if name:
        a = next((a for a in accounts if a.name.lower() == name.lower()), None)
        if a:
            return Account(name=a.name, dir=a.dir, chosen=True)
    directory = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(home, ".claude")
    same = next((a for a in accounts if a.dir.rstrip("\\/").lower() == directory.rstrip("\\/").lower()), None)
    return Account(name=same.name if same else "(environment)", dir=directory, chosen=False)


def claude_logged_in(config_dir: str = "") -> bool:
    """
    Test-ClaudeLogin: `claude auth status` exits 0 when logged in. Free: no model is asked
    anything. An empty `config_dir` is the account claude would use anyway.
    """
    exe = shutil.which("claude")
    if not exe:
        return False
    env = dict(os.environ)
    if config_dir:
        env["CLAUDE_CONFIG_DIR"] = config_dir
    try:
        done = subprocess.run([exe, "auth", "status"], capture_output=True, stdin=subprocess.DEVNULL,
                              env=env, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0


class AccountError(Exception):
    """What pwsh throws from Set-ActiveAccount: the message is the whole report."""


def _trim_dir(path: str) -> str:
    """`.TrimEnd('\\', '/')`, compared with -ieq."""
    return lower_invariant(path.rstrip("\\/"))


def set_active_account(name: str, home_dir: str | None = None) -> Account:
    """
    Set-ActiveAccount: chooses the account by name, or `next` for the one after the current,
    and remembers it in the state file. Returns it.
    """
    home = accounts_home() if home_dir is None else home_dir
    accounts = claude_accounts(home)
    if not accounts:
        raise AccountError(f"No Claude account found in {home} (looked for .claude and .claude-<name>).")
    names = [a.name for a in accounts]
    f = account_state_file()
    with file_lock(f"{f}.lock"):
        if ieq(name, "next"):
            current = active_account(home).name
            # [array]::IndexOf is case-sensitive: an active account it cannot find starts at the first.
            i = names.index(current) if current in names else -1
            pick = accounts[(i + 1) % len(accounts)]
        else:
            # By name, or by the email of the login it holds.
            found = next((a for a in accounts if ieq(a.name, name)), None)
            if found is None and "@" in name:
                found = next((a for a in accounts if ieq(account_email(a.dir), name)), None)
            if found is None:
                raise AccountError(f"No account called '{name}'. Known: {', '.join(names)}")
            pick = found
        atomic_write_bytes(f, (pick.name + os.linesep).encode("utf-8", errors="replace"))
    return pick


def _directories(path: str) -> list[os.DirEntry[str]]:
    """Get-ChildItem -Directory -ErrorAction SilentlyContinue, in name order."""
    try:
        return sorted((e for e in os.scandir(path) if e.is_dir()), key=lambda e: lower_invariant(e.name))
    except OSError:
        return []


def copy_session_to_account(session_id: str, to_dir: str, accounts: list[Account] | None = None) -> bool:
    """
    Copy-SessionToAccount: a conversation lives in the account that started it, and
    `--resume <id>` under another one answers "No conversation found". The transcript is a
    local file, so it is copied across into a project folder of the same name, with what sits
    beside it under the id (subagent transcripts, large tool results). Picks the newest copy
    across `to_dir` and all `accounts` so switching back never rewinds to a stale copy.
    Returns whether the target account now has the conversation.
    """
    accounts = claude_accounts() if accounts is None else accounts
    file = f"{session_id}.jsonl"
    to_trim = _trim_dir(to_dir)
    dirs: list[str] = []
    seen: set[str] = set()
    for d in [to_dir, *(a.dir for a in accounts)]:
        if not d:
            continue
        trimmed = _trim_dir(d)
        if trimmed not in seen:
            seen.add(trimmed)
            dirs.append(d)

    best_key: tuple[int, int] | None = None
    best_dir = ""
    best_project_name = ""
    best_project_path = ""
    best_src = ""
    for d in dirs:
        for p in _directories(os.path.join(d, "projects")):
            src = os.path.join(p.path, file)
            try:
                st = os.stat(src)
            except OSError:
                continue
            key = (st.st_mtime_ns, st.st_size)
            if best_key is None or key > best_key:
                best_key = key
                best_dir = d
                best_project_name = p.name
                best_project_path = p.path
                best_src = src

    if best_key is None:
        return False
    if _trim_dir(best_dir) == to_trim:
        return True

    dest = os.path.join(to_dir, "projects", best_project_name)
    os.makedirs(dest, exist_ok=True)
    shutil.copy2(best_src, dest)
    side = os.path.join(best_project_path, session_id)
    if os.path.isdir(side):
        # Copy-Item -Recurse into a folder that exists puts the copy inside it.
        shutil.copytree(side, os.path.join(dest, session_id), dirs_exist_ok=True)
    elif os.path.exists(side):
        shutil.copy2(side, dest)
    return True


# Which accounts are known to be spent, and until when. Written whenever a run meets a usage
# limit, read before switching: without the record, two spent accounts hand the target back
# and forth, and limitFallback is never reached.

def account_limits_file() -> str:
    """Get-AccountLimitsFile: `account-limits.json` beside the state file."""
    return os.path.join(os.path.dirname(account_state_file()), "account-limits.json")


_ACCOUNT_UUID = re.compile(r'"accountUuid"\s*:\s*"([^"]+)"')
_EMAIL = re.compile(r'"emailAddress"\s*:\s*"([^"]+)"')
_CLAUDE_IDENTITY_CACHE: dict[str, tuple[int, int, str, str]] = {}


def _read_claude_identity(directory: str | None) -> tuple[str, str]:
    """Read `(accountUuid, emailAddress)` from `.claude.json`, caching by `(path, size, mtime_ns)`."""
    if not directory:
        return "", ""
    f = os.path.join(directory, ".claude.json")
    key = os.path.normcase(os.path.abspath(f))
    try:
        st = os.stat(f)
    except OSError:
        _CLAUDE_IDENTITY_CACHE.pop(key, None)
        return "", ""
    cached = _CLAUDE_IDENTITY_CACHE.get(key)
    if cached is not None and cached[0] == st.st_size and cached[1] == st.st_mtime_ns:
        return cached[2], cached[3]
    try:
        with open(f, encoding="utf-8-sig", errors="replace") as handle:
            raw = handle.read()
    except OSError:
        _CLAUDE_IDENTITY_CACHE.pop(key, None)
        return "", ""
    login = ""
    email = ""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        m_login = _ACCOUNT_UUID.search(raw)
        m_email = _EMAIL.search(raw)
        login = m_login.group(1) if m_login else ""
        email = m_email.group(1) if m_email else ""
    else:
        if isinstance(data, dict):
            oauth = data.get("oauthAccount")
            if isinstance(oauth, dict):
                uid = oauth.get("accountUuid")
                addr = oauth.get("emailAddress")
                if isinstance(uid, str):
                    login = uid
                if isinstance(addr, str):
                    email = addr
    _CLAUDE_IDENTITY_CACHE[key] = (st.st_size, st.st_mtime_ns, login, email)
    return login, email


def account_login(directory: str | None) -> str:
    """
    Get-AccountLogin: which Claude login an account directory holds now, the `accountUuid`
    Claude Code keeps in its .claude.json. "" when it cannot be read.
    """
    return _read_claude_identity(directory)[0]


def account_email(directory: str | None) -> str:
    """
    The email of the Claude login an account directory holds, as Claude Code keeps it in its
    .claude.json (`oauthAccount.emailAddress`). "" when there is none or it cannot be read.
    """
    return _read_claude_identity(directory)[1]


def account_labels(accounts: list[Account]) -> CaseInsensitiveDict[str]:
    """name -> how a person knows the account: the email of its login, else its name."""
    labels: CaseInsensitiveDict[str] = CaseInsensitiveDict()
    for a in accounts:
        labels[a.name] = account_email(a.dir) or a.name
    return labels


@dataclass
class LimitRecord:
    until: datetime  # local wall clock, naive like a pwsh [datetime]
    login: str


def _until(value: Any) -> datetime | None:
    """
    The record's time as local wall clock. pwsh reads an ISO time in JSON as a [datetime]
    already, or parses the string with the invariant culture; only the ISO forms are read
    here, which are the ones Set-AccountLimited writes (docs/port-notes.md, 3.10).
    """
    if value is None or isinstance(value, (dict, list, bool)):
        return None
    at = parse_instant(ps_str(value))
    return local(at) if at is not None else None


def from_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """
    ConvertFrom-Json on an object: an empty key, or two keys that differ only in case, is
    refused; the very same key twice is taken, the last one winning.
    """
    seen: dict[str, str] = {}
    for key, _ in pairs:
        if key == "":
            raise ValueError("empty property name")
        folded = key.casefold()
        if folded in seen and seen[folded] != key:
            raise ValueError(f"keys with different casing: {key}")
        seen[folded] = key
    return dict(pairs)


def read_account_limit_records() -> CaseInsensitiveDict[LimitRecord]:
    """Read-AccountLimitRecords: name -> until and login, either shape (older records are a bare time)."""
    records: CaseInsensitiveDict[LimitRecord] = CaseInsensitiveDict()
    f = account_limits_file()
    if not os.path.exists(f):
        return records
    try:
        with open(f, encoding="utf-8-sig", errors="replace") as handle:
            raw = json.loads(handle.read(), object_pairs_hook=from_json_object)
        if not isinstance(raw, dict):
            return records
        for name, value in raw.items():
            plain = isinstance(value, str)
            until = _until(value if plain else _prop(value, "until"))
            if until is None:
                continue
            login = "" if plain else ps_str(_prop(value, "login"))
            records[name] = LimitRecord(until=until, login=login)
    except (OSError, ValueError):
        pass
    return records


def _logins(accounts: list[Account]) -> CaseInsensitiveDict[str]:
    """name -> the login its directory holds now ("" when it cannot be read)."""
    out: CaseInsensitiveDict[str] = CaseInsensitiveDict()
    for a in accounts:
        out[a.name] = account_login(a.dir)
    return out


def login_groups(accounts: list[Account]) -> list[list[Account]]:
    """
    The accounts, those whose directories hold the same login together: two directories
    logged in to one subscription share one allowance. In the order `phasekit account` lists
    them, each group where its first account is; an account whose login cannot be read is alone.
    """
    logins = _logins(accounts)
    groups: list[list[Account]] = []
    by_login: dict[str, list[Account]] = {}
    for a in accounts:
        login = lower_invariant(logins[a.name])
        if login and login in by_login:
            by_login[login].append(a)
            continue
        group = [a]
        groups.append(group)
        if login:
            by_login[login] = group
    return groups


def read_account_limits(accounts: list[Account] | None = None) -> CaseInsensitiveDict[datetime]:
    """
    Read-AccountLimits: name -> when its allowance is expected back. A record made under
    another login than the one the account's directory holds now is about a subscription
    that is no longer there, and is left out. The allowance belongs to the login, so a record
    holds for every account whose directory holds that login: switching from a spent account
    to another directory logged in to the same subscription would only meet the limit again.
    """
    accounts = claude_accounts() if accounts is None else accounts
    limits: CaseInsensitiveDict[datetime] = CaseInsensitiveDict()
    records = read_account_limit_records()
    logins = _logins(accounts)
    spent_logins: list[tuple[str, datetime]] = []
    for name in records:
        r = records[name]
        now = logins.get(name, "")
        if r.login and now and not ieq(now, r.login):
            continue
        limits[name] = r.until
        if r.login or now:
            spent_logins.append((r.login or now, r.until))
    # Python version only: a window read as full (the shared readings) is spent until it resets,
    # whatever a record says. A record holds the 5-hour reset a stop announced; a full weekly
    # window outlasts it by days, and an account chosen at that 5-hour reset only met the limit
    # again (2026-12-03).
    now_unix = datetime.now().timestamp()
    shared = read_shared_readings(now_unix, accounts)
    # One login has one 5-hour and one weekly window: where two directories holding it disagree,
    # the latest reading is the true one. A reading kept under a directory's name from before it
    # was logged in to another subscription otherwise keeps a usable login spent for days
    # (2026-12-08: b's old weekly 100%, relabelled with c's login, held c back until Friday).
    latest: dict[tuple[str, str], float] = {}
    for name, windows in shared.items():
        login = lower_invariant(logins.get(name, "")) or f"\x00{lower_invariant(name)}"
        for window, rd in windows.items():
            latest[(login, window)] = max(latest.get((login, window), rd.t), rd.t)
    for name, windows in shared.items():
        login = lower_invariant(logins.get(name, "")) or f"\x00{lower_invariant(name)}"
        full = [rd.resets_at for window, rd in windows.items()
                if rd.pct >= 1.0 and rd.resets_at > now_unix and rd.t >= latest[(login, window)]]
        if full:
            spent_logins.append((logins.get(name, ""), datetime.fromtimestamp(max(full))))
            until = datetime.fromtimestamp(max(full))
            if name not in limits or limits[name] < until:
                limits[name] = until
    for login, until in spent_logins:
        if not login:
            continue
        for a in accounts:
            if ieq(logins[a.name], login) and (a.name not in limits or limits[a.name] < until):
                limits[a.name] = until
    return limits


def _write_account_limit_records_unlocked(f: str, records: CaseInsensitiveDict[LimitRecord]) -> None:
    """Serialize and atomically write account limit records; caller holds `f.lock`."""
    out = {k: {"until": _utc_round_trip(records[k].until), "login": records[k].login}
           for k in sorted(records, key=_culture_key)}
    atomic_write_bytes(f, to_json(out).encode("utf-8", errors="replace"))


# What Claude Code says when the account is logged in but its subscription cannot be used
# (2026-12-23: "Claude Code can't use your Claude subscription, usually because a payment is past
# due"), whatever its apostrophe is.
BILLING_PATTERN = r"can\W{0,6}\w{0,5}t use your Claude subscription"

# The subscriptions refused in this run (by login, else by account name). No reset brings one
# back, so nothing moves to it on its own again while this process lives; its record in
# account-limits.json keeps the other runs away for a while.
REFUSED: set[str] = set()


def _allowance_key(name: str, logins: CaseInsensitiveDict[str]) -> str:
    """What an account's allowance belongs to: the login its directory holds, else its name."""
    return lower_invariant(logins.get(name, "")) or f"\x00{lower_invariant(name)}"


def set_account_refused(name: str, refused: bool = True) -> None:
    """Writes down that `name`'s subscription was refused in this run, or that it works after all."""
    key = _allowance_key(name, _logins(claude_accounts()))
    if refused:
        REFUSED.add(key)
    else:
        REFUSED.discard(key)


def refused_accounts(home_dir: str | None = None) -> list[Account]:
    """The accounts whose subscription was refused in this run."""
    if not REFUSED:
        return []
    accounts = claude_accounts(home_dir)
    logins = _logins(accounts)
    return [a for a in accounts if _allowance_key(a.name, logins) in REFUSED]


def usable_claude_account(home_dir: str | None = None) -> Account | None:
    """
    The Claude account a run can use right now: the active one when its allowance is not known
    to be spent, else the next free one (select_free_account). None when every one is spent.
    Python version only.
    """
    accounts = claude_accounts(home_dir)
    if not accounts:
        return None
    active = active_account(home_dir)
    limits = read_account_limits(accounts)
    mine = next((a for a in accounts if ieq(a.name, active.name)), None)
    if (mine is not None and not (mine.name in limits and limits[mine.name] > datetime.now())
            and _allowance_key(mine.name, _logins(accounts)) not in REFUSED):
        return mine
    return select_free_account(active.name, home_dir)


def clear_account_limits(name: str, accounts: list[Account] | None = None) -> None:
    """
    Choosing an account by hand vouches for it (a login renewed, a limit known to be over): the
    records of every account holding its login no longer keep automatic switches away from it.
    """
    accounts = claude_accounts() if accounts is None else accounts
    logins = _logins(accounts)
    login = logins.get(name, "")
    f = account_limits_file()
    with file_lock(f"{f}.lock"):
        records = read_account_limit_records()
        past = datetime.now() - timedelta(minutes=1)
        changed = False
        for other in list(records):
            held = logins.get(other, "")
            shares = ieq(other, name) or (login and (ieq(held, login) or ieq(records[other].login, login)))
            if shares and records[other].until > past:
                a = next((acct for acct in accounts if ieq(acct.name, other)), None)
                records[other] = LimitRecord(until=past, login=account_login(a.dir if a else None))
                changed = True
        if changed:
            _write_account_limit_records_unlocked(f, records)


def _utc_round_trip(at: datetime) -> str:
    """`.ToUniversalTime().ToString('o')` of a local [datetime]: seven digits and a Z."""
    utc = at.astimezone(timezone.utc)
    return f"{utc:%Y-%m-%dT%H:%M:%S}.{utc.microsecond:06d}0Z"


def _culture_key(name: str) -> str:
    """
    Sort-Object on names: case-insensitive and culture-aware, which puts `_` before `-` and
    `.`, and those before digits and letters (ordinal puts `_` after the digits).
    """
    return lower_invariant(name).translate({ord("_"): "\x01", ord("-"): "\x02", ord("."): "\x03"})


def set_account_limited(name: str, until: datetime, accounts: list[Account] | None = None) -> None:
    """Set-AccountLimited: records that `name` is spent until `until`, under the login it holds now."""
    accounts = claude_accounts() if accounts is None else accounts
    f = account_limits_file()
    with file_lock(f"{f}.lock"):
        records = read_account_limit_records()
        a = next((a for a in accounts if ieq(a.name, name)), None)
        records[name] = LimitRecord(until=until, login=account_login(a.dir if a else None))
        _write_account_limit_records_unlocked(f, records)


def used_shares(accounts: list[Account]) -> dict[str, float]:
    """
    name -> the share of its fullest window, 5-hour or weekly, as last read: the one that stops
    it first. A window that has reset since counts as empty, and so does an account never read.
    Of one login's readings the latest wins, as in read_account_limits. Python version only.
    """
    now_unix = datetime.now().timestamp()
    logins = _logins(accounts)

    def allowance(name: str) -> str:
        return _allowance_key(name, logins)

    latest: dict[str, dict[str, AccountReading]] = {}
    for name, windows in read_shared_readings(now_unix, accounts).items():
        mine = latest.setdefault(allowance(name), {})
        for window, r in windows.items():
            if window not in mine or r.t >= mine[window].t:
                mine[window] = r
    return {a.name: max((r.pct for r in latest.get(allowance(a.name), {}).values() if r.resets_at > now_unix),
                        default=0.0)
            for a in accounts}


def soonest_back(exclude: str, home_dir: str | None = None) -> tuple[Account, datetime] | None:
    """
    Of the other accounts, all known to be spent, the one whose allowance comes back first, and
    when: where a run waiting out `exclude`'s limit will carry on with switchAccounts, since its
    wait looks at them every minute. None when one is usable already, or none is known. An
    account holding `exclude`'s login is left out: it comes back with it. So is one whose
    subscription was refused: a payment has no reset. With `exclude` empty, of all of them: what
    ends the wait of a fallback model. Python version only.
    """
    accounts = claude_accounts(home_dir)
    limits = read_account_limits(accounts)
    logins = _logins(accounts)
    shared = logins.get(exclude, "")
    now = datetime.now()
    best: tuple[Account, datetime] | None = None
    for a in accounts:
        if ieq(a.name, exclude) or (shared and ieq(logins[a.name], shared)):
            continue
        if _allowance_key(a.name, logins) in REFUSED:
            continue
        until = limits.get(a.name)
        if until is None or until <= now:
            return None
        if best is None or until < best[1]:
            best = (a, until)
    return best


# A reading younger than this is trusted when switching; an older one is read again first. The
# dashboard marks a reading old at the same age (forecast.STALE_READING_MINUTES).
LIVE_READING_MINUTES = 15
# How long a switch waits for the readings it asks for, every account at once.
LIVE_READING_TIMEOUT = 60.0


def refresh_readings(candidates: list[Account], accounts: list[Account]) -> list[str]:
    """
    Reads again, at the same time, the candidates whose allowance was last read more than
    LIVE_READING_MINUTES ago or never (one tiny Haiku call each, as `phasekit account -Live`),
    and shares what they say with every project. One directory per login is read: they share
    one allowance. Returns the names read. A run reads only the account it uses, so without
    this a switch chose by a reading hours old (2026-12-19: one account shown with a stale
    17% was at 100%). Python version only.
    """
    import time
    from concurrent.futures import ThreadPoolExecutor

    now_unix = time.time()
    logins = _logins(accounts)

    def allowance(name: str) -> str:
        return _allowance_key(name, logins)

    last: dict[str, float] = {}
    for name, windows in read_shared_readings(now_unix, accounts).items():
        for r in windows.values():
            last[allowance(name)] = max(last.get(allowance(name), 0.0), r.t)
    todo: list[Account] = []
    for a in candidates:
        key = allowance(a.name)
        if now_unix - last.get(key, 0.0) > LIVE_READING_MINUTES * 60 and all(allowance(t.name) != key for t in todo):
            todo.append(a)
    if not todo:
        return []
    with ThreadPoolExecutor(max_workers=len(todo)) as pool:
        results = list(pool.map(lambda a: probe_account(a, LIVE_READING_TIMEOUT), todo))
    found: Readings = CaseInsensitiveDict()
    for result in results:
        if result.refused:
            set_account_refused(result.account)
        if result.readings:
            found[result.account] = result.readings
    if found:
        share_readings(found, time.time(), accounts)
    return [a.name for a in todo]


def select_free_account(exclude: str, home_dir: str | None = None, live: bool = False) -> Account | None:
    """
    Select-FreeAccount: of the other accounts whose allowance is not known to be spent, the one
    with the most room as last read (used_shares; Python version only); of equals, the next
    after `exclude` in the order `phasekit account` lists them. None when every other one ran
    out. An account whose directory holds the same login as `exclude` shares its allowance, so
    it is no way out of `exclude`'s limit; neither is one refused in this run. With `live` (a
    switch about to happen, not a look), the candidates whose reading is old are read again
    first (refresh_readings).
    """
    accounts = claude_accounts(home_dir)
    if len(accounts) < 2:
        return None
    logins = _logins(accounts)
    shared = logins.get(exclude, "")
    names = [a.name for a in accounts]
    start = names.index(exclude) if exclude in names else -1  # [array]::IndexOf: case-sensitive
    n = len(accounts)

    def not_spent() -> list[Account]:
        limits = read_account_limits(accounts)
        now = datetime.now()
        out: list[Account] = []
        for i in range(1, n + 1):
            a = accounts[(start + i + n) % n]
            if ieq(a.name, exclude) or (shared and ieq(logins[a.name], shared)):
                continue
            if _allowance_key(a.name, logins) in REFUSED:
                continue
            if a.name in limits and limits[a.name] > now:
                continue
            out.append(a)
        return out

    free = not_spent()
    if live and free:
        try:
            if refresh_readings(free, accounts):
                free = not_spent()
        except Exception:  # a reading that cannot be made costs the switch nothing
            pass
    if len(free) < 2:
        return free[0] if free else None
    used = used_shares(accounts)
    return min(free, key=lambda a: used[a.name])  # min keeps the first of equals


# What each account's allowance was last read at, shared by every project on the machine.
# The allowance belongs to the account, not to a project: a reading one project's run made, or
# `phasekit account -Live` made, is as true on another project's dashboard. Python version only.

def account_readings_file() -> str:
    """`account-readings.json` beside the state file."""
    return os.path.join(os.path.dirname(account_state_file()), "account-readings.json")


def _merge_one(into: Readings, name: str, window: str, r: AccountReading) -> bool:
    """
    One reading into `into`, as account_readings keeps them: a later window replaces an earlier
    one; within one window the share only grows, and the time is the latest it was read at.
    True when `into` changed.
    """
    if name not in into:
        into[name] = CaseInsensitiveDict()
    mine = into[name]
    prev = mine.get(window)
    if prev is None or r.resets_at > prev.resets_at:
        mine[window] = AccountReading(r.pct, r.resets_at, r.t)
        return True
    if r.resets_at < prev.resets_at:
        return False
    merged = AccountReading(max(prev.pct, r.pct), prev.resets_at, max(prev.t, r.t))
    if merged == prev:
        return False
    mine[window] = merged
    return True


def merge_readings(into: Readings, other: Readings) -> bool:
    """Every reading of `other` into `into` (_merge_one). True when `into` changed."""
    changed = False
    for name in other:
        for window in other[name]:
            changed = _merge_one(into, name, window, other[name][window]) or changed
    return changed


# A reading whose window reset longer ago than this says nothing worth showing.
KEEP_RESET_DAYS = 8


def read_shared_readings(now_unix: float, accounts: list[Account] | None = None) -> Readings:
    """
    The shared readings, those of a window that reset in the last KEEP_RESET_DAYS days
    included (the dashboard says it reset). Those of an account whose directory now holds
    another login are about a subscription that is no longer there, and are left out.
    """
    out: Readings = CaseInsensitiveDict()
    f = account_readings_file()
    if not os.path.exists(f):
        return out
    try:
        with open(f, encoding="utf-8-sig", errors="replace") as handle:
            raw = json.loads(handle.read())
    except (OSError, ValueError):
        return out
    if not isinstance(raw, dict):
        return out
    accounts = claude_accounts() if accounts is None else accounts
    for name, value in raw.items():
        if not isinstance(value, dict) or not isinstance(value.get("windows"), dict):
            continue
        login = ps_str(value.get("login"))
        if login:
            a = next((a for a in accounts if ieq(a.name, name)), None)
            now_login = account_login(a.dir if a else None)
            if now_login and not ieq(now_login, login):
                continue
        for window, w in value["windows"].items():
            try:
                r = AccountReading(float(w["used"]), float(w["resetsAt"]), float(w["readAt"]))
            except (KeyError, TypeError, ValueError):
                continue
            if r.resets_at > now_unix - KEEP_RESET_DAYS * 86400:
                _merge_one(out, name, window, r)
    return out


def _write_shared_readings_unlocked(readings: Readings, accounts: list[Account] | None = None) -> None:
    """Serialize and atomically write shared readings; caller must hold the readings lock."""
    accounts = claude_accounts() if accounts is None else accounts
    out: dict[str, Any] = {}
    for name in sorted(readings, key=_culture_key):
        a = next((a for a in accounts if ieq(a.name, name)), None)
        windows = {w: {"used": r.pct, "resetsAt": r.resets_at, "readAt": r.t}
                   for w, r in sorted(readings[name].items())}
        out[name] = {"login": account_login(a.dir if a else None), "windows": windows}
    atomic_write_bytes(account_readings_file(), (json.dumps(out, indent=2) + "\n").encode("utf-8", errors="replace"))


def write_shared_readings(readings: Readings, accounts: list[Account] | None = None) -> None:
    """The whole store, replaced in one move under an exclusive lock so readers never meet half a file."""
    with file_lock(f"{account_readings_file()}.lock"):
        _write_shared_readings_unlocked(readings, accounts)


def share_readings(readings: Readings, now_unix: float, accounts: list[Account] | None = None) -> Readings:
    """
    `readings` (one project's logs) with every shared reading added, the store brought up to
    date with them in turn. A store that cannot be written costs nothing but the sharing.
    """
    merged: Readings = CaseInsensitiveDict()
    try:
        with file_lock(f"{account_readings_file()}.lock"):
            shared = read_shared_readings(now_unix, accounts)
            merge_readings(merged, shared)
            if merge_readings(merged, readings):
                _write_shared_readings_unlocked(merged, accounts)
            return merged
    except OSError:
        merged = CaseInsensitiveDict()
        merge_readings(merged, read_shared_readings(now_unix, accounts))
        merge_readings(merged, readings)
        return merged


# `phasekit account -Live`: one tiny Haiku call under each account, for the reading Claude
# sends before it answers (a rate_limit_event). A few thousand tokens, a tenth of a cent.
PROBE_PROMPT = "Reply with the single word ok."
PROBE_ARGS = ["--model", "haiku", "--output-format", "stream-json", "--verbose", "--max-turns", "1",
              "--no-session-persistence", "--strict-mcp-config"]


# `phasekit account add`: a new account directory, logged in by the person at the keyboard.

# The words `phasekit account` reads as commands, and `main`, which is `.claude` itself.
RESERVED_ACCOUNT_NAMES = ("main", "next", "add")


@dataclass
class AddedAccount:
    name: str
    dir: str
    email: str
    login: str
    # Accounts whose directories hold the same login: one allowance, nothing gained.
    twins: list[str]


def next_account_name(home_dir: str | None = None) -> str:
    """The first of b, c, d, ... that no `.claude-<name>` directory uses yet."""
    home = accounts_home() if home_dir is None else home_dir
    for letter in "bcdefghijklmnopqrstuvwxyz":
        if not os.path.exists(os.path.join(home, f".claude-{letter}")):
            return letter
    raise AccountError("Every name from b to z is taken: give one, e.g.  phasekit account add work")


_CREATED_ACCOUNT_DIRS: set[str] = set()


def _created_dir_key(directory: str) -> str:
    """Normalize `directory` preserving case on POSIX while folding case on Windows."""
    trimmed = directory.rstrip("\\/") or directory
    return os.path.normcase(os.path.abspath(trimmed))


def _cleanup_unauthenticated_account_dir(directory: str) -> None:
    """Remove a freshly created or empty account directory if no login credentials were written."""
    key = _created_dir_key(directory)
    created = key in _CREATED_ACCOUNT_DIRS
    _CREATED_ACCOUNT_DIRS.discard(key)
    if not os.path.isdir(directory):
        return
    if os.path.exists(os.path.join(directory, ".credentials.json")) or account_email(directory) or account_login(
        directory
    ):
        return
    if created:
        shutil.rmtree(directory, ignore_errors=True)
        return
    with contextlib.suppress(OSError), os.scandir(directory) as entries:
        if next(entries, None) is None:
            os.rmdir(directory)


def new_account_dir(name: str, home_dir: str | None = None) -> str:
    """
    The directory `phasekit account add <name>` logs into, created when missing. Refused: a name
    that is not a plain word, a reserved one, or a directory that already holds a login.
    """
    home = accounts_home() if home_dir is None else home_dir
    if not re.fullmatch(r"[\w.-]+", name) or name.startswith("."):
        raise AccountError(f"'{name}' cannot name an account: use letters, digits, '-', '_' or '.'.")
    if name.lower() == "main":
        raise AccountError("'main' is the account in .claude itself: choose another name.")
    if name.lower() in RESERVED_ACCOUNT_NAMES:
        raise AccountError(f"'{name}' is a word phasekit account reads as a command: choose another name.")
    directory = os.path.join(home, f".claude-{name}")
    if os.path.exists(os.path.join(directory, ".credentials.json")) or account_email(directory):
        who = account_email(directory)
        raise AccountError(f"Account {name} already holds a login{f' ({who})' if who else ''}: {directory}. "
                           f"To log it in again:  {claude_env_command(directory)}  then /login")
    existed = os.path.exists(directory)
    os.makedirs(directory, mode=0o700, exist_ok=True)
    if os.name != "nt":
        os.chmod(directory, 0o700)
    if not existed:
        _CREATED_ACCOUNT_DIRS.add(_created_dir_key(directory))
    return directory


def login_new_account(name: str, directory: str, home_dir: str | None = None) -> AddedAccount | None:
    """
    Claude Code, interactive, on the new directory: the person logs in there (a new directory
    starts with Claude's own setup, which asks for the login; `/login` does it otherwise), then
    leaves it. Returns what the directory holds afterwards, None when no login was made.
    """
    try:
        exe = shutil.which("claude")
        if not exe:
            raise AccountError("No claude CLI on PATH: install Claude Code first.")
        env = dict(os.environ)
        env["CLAUDE_CONFIG_DIR"] = directory
        subprocess.run([exe], env=env, check=False)  # the person's own terminal, in and out
        email = account_email(directory)
        login = account_login(directory)
        if not email and not login:
            _cleanup_unauthenticated_account_dir(directory)
            return None
        _CREATED_ACCOUNT_DIRS.discard(_created_dir_key(directory))
        if not any(os.path.exists(os.path.join(directory, f)) for f in (".credentials.json", "projects")):
            # A login kept in the system's keychain (macOS) leaves no credentials file: the folder
            # Claude makes for conversations is what marks the directory as an account.
            os.makedirs(os.path.join(directory, "projects"), mode=0o700, exist_ok=True)
        others = [a for a in claude_accounts(home_dir) if _trim_dir(a.dir) != _trim_dir(directory)]
        twins = [a.name for a in others if login and ieq(account_login(a.dir), login)]
        return AddedAccount(name=name, dir=directory, email=email, login=login, twins=twins)
    except BaseException:
        _cleanup_unauthenticated_account_dir(directory)
        raise


@dataclass
class ProbeResult:
    account: str
    readings: CaseInsensitiveDict[AccountReading]
    problem: str = ""
    refused: bool = False  # logged in, but its subscription cannot be used (BILLING_PATTERN)


def probe_account(a: Account, timeout: float = 120) -> ProbeResult:
    """One call under `a`, out of any project (no CLAUDE.md, no session kept): its readings."""
    import tempfile
    import time

    from phasekit.usage import is_rate_limit_line, rate_limit_readings

    holder: Readings = CaseInsensitiveDict()
    holder[a.name] = CaseInsensitiveDict()
    found = holder[a.name]
    exe = shutil.which("claude")
    if not exe:
        return ProbeResult(a.name, found, "no claude CLI on PATH")
    env = dict(os.environ)
    env["CLAUDE_CONFIG_DIR"] = a.dir
    try:
        done = subprocess.run([exe, "-p", PROBE_PROMPT, *PROBE_ARGS], capture_output=True, stdin=subprocess.DEVNULL,
                              env=env, cwd=tempfile.gettempdir(), timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return ProbeResult(a.name, found, f"no answer in {int(timeout)}s")
    except OSError as exc:
        return ProbeResult(a.name, found, str(exc))
    text = (done.stdout or b"").decode("utf-8", errors="replace") + "\n" + \
        (done.stderr or b"").decode("utf-8", errors="replace")
    if re.search(BILLING_PATTERN, text, re.IGNORECASE):
        return ProbeResult(a.name, found, "refused (billing): its subscription cannot be used, usually a payment past "
                                          "due - https://claude.ai/settings/billing", refused=True)
    now = time.time()
    for line in text.splitlines():
        if not is_rate_limit_line(line):
            continue
        for r in rate_limit_readings(line):
            pct = 1.0 if r.status.lower() == "rejected" else r.util
            if pct is not None and r.resets_at > now:
                _merge_one(holder, a.name, r.window, AccountReading(pct, r.resets_at, now))
    if found:
        return ProbeResult(a.name, found)
    if re.search(r"hit your (usage )?limit", text, re.IGNORECASE):
        return ProbeResult(a.name, found, "allowance spent (Claude gave no share)")
    if re.search(r"authenticat|not logged in|/login", text, re.IGNORECASE):
        return ProbeResult(a.name, found, "not logged in")
    last = next((ln for ln in reversed(text.splitlines()) if ln.strip()), "")
    return ProbeResult(a.name, found, f"no reading in Claude's answer (exit {done.returncode}) {last[:120]}".rstrip())
