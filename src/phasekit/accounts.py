"""
The Claude accounts: which `.claude*` directories are accounts, which one the next claude
runs under, choosing one (`phasekit account`), carrying a conversation across to it, and
the record of which accounts have spent their allowance until when. The Python counterpart
of the account functions of lib/PhaseKit.ps1 (PLAN.md 3.4 for the readers, 3.10 for the rest).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from phasekit.config import ps_str
from phasekit.lessons import ieq, lower_invariant, to_json
from phasekit.plan import CaseInsensitiveDict, read_lines
from phasekit.prompt import _prop
from phasekit.streams import _set_content, local, parse_instant


@dataclass
class Account:
    name: str
    dir: str
    chosen: bool = False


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
                              env=env, check=False)
    except OSError:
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
    if ieq(name, "next"):
        current = active_account(home).name
        # [array]::IndexOf is case-sensitive: an active account it cannot find starts at the first.
        i = names.index(current) if current in names else -1
        pick = accounts[(i + 1) % len(accounts)]
    else:
        found = next((a for a in accounts if ieq(a.name, name)), None)
        if found is None:
            raise AccountError(f"No account called '{name}'. Known: {', '.join(names)}")
        pick = found
    f = account_state_file()
    os.makedirs(os.path.dirname(f), exist_ok=True)
    _set_content(f, pick.name)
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
    beside it under the id (subagent transcripts, large tool results). Returns whether the
    target account now has the conversation.
    """
    accounts = claude_accounts() if accounts is None else accounts
    file = f"{session_id}.jsonl"
    to_projects = os.path.join(to_dir, "projects")
    for p in _directories(to_projects):
        if os.path.exists(os.path.join(p.path, file)):
            return True
    for a in accounts:
        if _trim_dir(a.dir) == _trim_dir(to_dir):
            continue
        for p in _directories(os.path.join(a.dir, "projects")):
            src = os.path.join(p.path, file)
            if not os.path.exists(src):
                continue
            dest = os.path.join(to_projects, p.name)
            os.makedirs(dest, exist_ok=True)
            shutil.copy2(src, dest)
            side = os.path.join(p.path, session_id)
            if os.path.isdir(side):
                # Copy-Item -Recurse into a folder that exists puts the copy inside it.
                shutil.copytree(side, os.path.join(dest, session_id), dirs_exist_ok=True)
            elif os.path.exists(side):
                shutil.copy2(side, dest)
            return True
    return False


# Which accounts are known to be spent, and until when. Written whenever a run meets a usage
# limit, read before switching: without the record, two spent accounts hand the target back
# and forth, and limitFallback is never reached.

def account_limits_file() -> str:
    """Get-AccountLimitsFile: `account-limits.json` beside the state file."""
    return os.path.join(os.path.dirname(account_state_file()), "account-limits.json")


def account_login(directory: str | None) -> str:
    """
    Get-AccountLogin: which Claude login an account directory holds now, the `accountUuid`
    Claude Code keeps in its .claude.json. "" when it cannot be read.
    """
    if not directory:
        return ""
    f = os.path.join(directory, ".claude.json")
    if not os.path.exists(f):
        return ""
    try:
        with open(f, encoding="utf-8-sig", errors="replace") as handle:
            m = re.search(r'"accountUuid"\s*:\s*"([^"]+)"', handle.read())
        if m:
            return m.group(1)
    except OSError:
        pass
    return ""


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


def read_account_limits(accounts: list[Account] | None = None) -> CaseInsensitiveDict[datetime]:
    """
    Read-AccountLimits: name -> when its allowance is expected back. A record made under
    another login than the one the account's directory holds now is about a subscription
    that is no longer there, and is left out.
    """
    accounts = claude_accounts() if accounts is None else accounts
    limits: CaseInsensitiveDict[datetime] = CaseInsensitiveDict()
    records = read_account_limit_records()
    for name in records:
        r = records[name]
        if r.login:
            a = next((a for a in accounts if ieq(a.name, name)), None)
            now = account_login(a.dir if a else None)
            if now and not ieq(now, r.login):
                continue
        limits[name] = r.until
    return limits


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
    records = read_account_limit_records()
    a = next((a for a in accounts if ieq(a.name, name)), None)
    records[name] = LimitRecord(until=until, login=account_login(a.dir if a else None))
    out = {k: {"until": _utc_round_trip(records[k].until), "login": records[k].login}
           for k in sorted(records, key=_culture_key)}
    f = account_limits_file()
    os.makedirs(os.path.dirname(f), exist_ok=True)
    with open(f, "w", encoding="utf-8", newline="") as handle:  # ConvertTo-Json | Set-Content
        handle.write(to_json(out))


def select_free_account(exclude: str, home_dir: str | None = None) -> Account | None:
    """
    Select-FreeAccount: the next account after `exclude`, in the order `phasekit account` lists
    them, whose allowance is not known to be spent. None when every other one ran out.
    """
    accounts = claude_accounts(home_dir)
    if len(accounts) < 2:
        return None
    limits = read_account_limits(accounts)
    now = datetime.now()
    names = [a.name for a in accounts]
    start = names.index(exclude) if exclude in names else -1  # [array]::IndexOf: case-sensitive
    n = len(accounts)
    for i in range(1, n + 1):
        a = accounts[(start + i + n) % n]
        if ieq(a.name, exclude):
            continue
        if a.name in limits and limits[a.name] > now:
            continue
        return a
    return None
