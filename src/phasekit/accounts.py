"""
The Claude accounts, as far as reading them goes: which `.claude*` directories are accounts,
which one the next claude runs under, and whether claude is logged in there. The Python
counterpart of the account readers of lib/PhaseKit.ps1.

PLAN.md 3.10 owns the accounts. `status` and `doctor` (3.4) read them, so the readers come
first; choosing an account, switching and the session copy stay with 3.10.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass

from phasekit.plan import read_lines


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
    return sorted(found, key=lambda a: (a.name.lower() != "main", a.name.lower()))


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
