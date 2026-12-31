"""
The contract of usage limits and accounts (PLAN.md 2.5): a spent allowance detected and waited
out, `phasekit account` listing and switching, `switchAccounts` carrying the same conversation
on to another account, an expired login, and `limitFallback` handing the target to another
model with a prompt that says why.

Mirrors legacy/pwsh/tests/accounts.tests.ps1 (what counts as an account, switching by name and `next`, an
unknown name refused, a wait ended by a switch, the spent accounts written down) and the
sequence cases of legacy/pwsh/tests/models.tests.ps1 that live in models-accounts, models-fallback and
models-login (legacy/pwsh/tests/models.setup.ps1).

The accounts are directories under PHASEKIT_CLAUDE_HOME (the harness points it at
home/accounts): `.claude` is `main`, `.claude-b` is `b`. The fake claude records each call's
account in accounts.txt and answers with the usage-limit message on the accounts
PK_CLAUDE_LIMIT_ACCOUNTS names.

**The wait is not shortened by an environment variable**: the pwsh runner has none. It sleeps
until the announced reset (here "resets 9pm") or `usageLimit.waitMinutes`, and looks again every
60 s for a switch of account, which ends the wait. So the wait is ended the way a person would
end it, with `phasekit account b` (docs/port-notes.md, 2.5).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from conftest import add_plan, contains_in_order, git, guard_fakes, kill_tree, write

pytestmark = pytest.mark.area("limits")

FALLBACK = "agy:claude-opus-fake"


def auto(phasekit, **env):
    return phasekit("auto", env={k: str(v) for k, v in env.items()})


def calls(phasekit) -> list[str]:
    text = phasekit.fake_file("calls.txt")
    return [] if text is None else text.splitlines()


def accounts_used(phasekit) -> list[str]:
    text = phasekit.fake_file("accounts.txt")
    return [] if text is None else text.splitlines()


def merged(repo: Path) -> bool:
    return "Merge branch" in git(repo, "log", "main", "--oneline")


def add_accounts(phasekit, *dirs: str) -> Path:
    """Account directories with a login in them, as models.setup.ps1's Add-Accounts makes."""
    home = phasekit.home / "accounts"
    for d in dirs or (".claude", ".claude-b"):
        write(home / d / ".credentials.json", "{}")
    return home


def phase_logs(state) -> str:
    return "\n".join((state.log_dir / name).read_text(encoding="utf-8-sig", errors="replace")
                     for name in state.logs("phase", "A.1"))


def listed(phasekit) -> dict[str, str]:
    """`phasekit account`'s rows by account name: the whole row, its spacing collapsed."""
    r = phasekit("account")
    assert r.code == 0, r.output
    rows = {}
    for line in r.lines:
        m = re.match(r"^\s*(\*?)\s*(\S+)\s+(\S.*)$", line)
        if m and ("\\.claude" in line or "/.claude" in line):
            rows[m.group(2)] = " ".join(line.split())
    return rows


# --- phasekit account ---------------------------------------------------------------------


def test_the_accounts_are_the_claude_directories_with_a_login_or_a_conversation(empty_repo, phasekit):
    home = add_accounts(phasekit, ".claude")
    (home / ".claude-work" / "projects").mkdir(parents=True)  # a conversation, no login
    (home / ".claude-empty").mkdir()                          # neither: not an account
    (home / ".claudeish").mkdir()                             # not the pattern
    write(home / ".claude.json", "{}")                        # a file, not a directory
    rows = listed(phasekit)
    assert list(rows) == ["main", "work"], rows
    # Nothing chosen: runs use what CLAUDE_CONFIG_DIR says, by default .claude.
    assert rows["main"].startswith("* main ") and rows["main"].endswith("<- runs use this (CLAUDE_CONFIG_DIR)")


def test_an_account_is_chosen_by_name_and_remembered(empty_repo, phasekit, state):
    add_accounts(phasekit)
    r = phasekit("account", "b")
    assert r.code == 0, r.output
    assert any(line.strip().startswith("Runs now use account b ") for line in r.lines), r.output
    assert state.account() == "b"
    rows = listed(phasekit)
    assert rows["b"].startswith("* b ") and rows["b"].endswith("<- runs use this (chosen with phasekit account)")
    assert not rows["main"].startswith("*")


def test_next_cycles_through_the_accounts(empty_repo, phasekit, state):
    add_accounts(phasekit)
    assert phasekit("account", "next").code == 0
    assert state.account() == "b"
    assert phasekit("account", "next").code == 0
    assert state.account() == "main"


def test_an_unknown_account_is_refused_and_the_choice_left_alone(empty_repo, phasekit, state):
    add_accounts(phasekit)
    assert phasekit("account", "b").code == 0
    r = phasekit("account", "zz")
    assert r.code != 0
    assert "No account called 'zz'. Known: main, b" in r.output, r.output
    assert state.account() == "b"


def test_a_spent_account_is_shown_and_choosing_it_by_hand_clears_the_record(empty_repo, phasekit, state):
    add_accounts(phasekit)
    until = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
    write(phasekit.home / "account-limits.json", json.dumps({"b": {"until": until, "login": None}}))
    assert "(allowance spent, back ~" in listed(phasekit)["b"]
    assert phasekit("account", "b").code == 0
    assert "allowance spent" not in listed(phasekit)["b"]
    assert "b" in state.account_limits()


def test_live_reads_every_account_and_shares_what_it_read(empty_repo, phasekit):
    # One tiny Haiku call per account: main has used a quarter of its five hours, b is spent,
    # c sends no reading. The readings are listed with bars and kept for every project.
    add_accounts(phasekit, ".claude", ".claude-b", ".claude-c")
    r = phasekit("account", "-Live", env={"PK_PROBE": ".claude=0.25/0.5,.claude-b=1/1"})
    assert r.code == 0, r.output
    probes = (phasekit.fake_file("probes.txt") or "").splitlines()
    assert probes == [".claude haiku", ".claude-b haiku", ".claude-c haiku"], probes
    assert calls(phasekit) == [], "a probe is no run"
    usage = [" ".join(line.split()) for line in r.lines if line.startswith(("  usage ", "      "))]
    assert usage[0].startswith("usage * main 5h ███░░░░░░░ 25% resets "), r.output
    assert usage[1].startswith("week █████░░░░░ 50% resets ") and " read " in usage[1], r.output
    assert usage[2].startswith("b 5h ██████████ 100% resets "), r.output
    assert usage[4] == "c no reading yet", r.output
    assert any("no reading in Claude's answer" in line for line in r.lines), r.output
    shared = json.loads((phasekit.home / "account-readings.json").read_text(encoding="utf-8"))
    assert sorted(shared) == ["b", "main"], shared
    assert shared["b"]["windows"]["seven_day"]["used"] == 1.0, shared
    # Listed again without -Live: the same readings, and no call.
    again = phasekit("account")
    assert again.code == 0, again.output
    assert any(" ".join(line.split()).startswith("usage * main 5h ███░░░░░░░ 25%") for line in again.lines), again.output
    assert len((phasekit.fake_file("probes.txt") or "").splitlines()) == 3


def test_an_account_is_shown_by_its_email_and_chosen_by_it(empty_repo, phasekit, state):
    # The email of the login each directory holds, as Claude Code keeps it in .claude.json.
    home = add_accounts(phasekit, ".claude", ".claude-b")
    write(home / ".claude-b" / ".claude.json",
          '{"oauthAccount": {"accountUuid": "u-b", "emailAddress": "ada@example.com"}}')
    r = phasekit("account")
    assert r.code == 0, r.output
    rows = listed(phasekit)
    assert rows["b"].startswith("b ada@example.com "), rows
    usage = [" ".join(line.split()) for line in r.lines if line.startswith(("  usage ", "      "))]
    assert "ada@example.com no reading yet" in usage, r.output
    assert any(u.startswith("usage * main no reading yet") for u in usage), r.output
    assert phasekit("account", "ADA@example.com").code == 0
    assert state.account() == "b"


def one_login(home: Path, *dirs: str, login: str = "one-login") -> None:
    """The directories hold the same Claude login, as two `/login`s to one subscription leave them."""
    for d in dirs:
        write(home / d / ".claude.json", '{ "oauthAccount": { "accountUuid": "%s" } }\n' % login)


def test_account_add_opens_claude_on_a_new_directory_to_log_in(empty_repo, phasekit, state):
    # No name: the next free letter. The person logs in (the fake's PK_FAKE_LOGIN); the new
    # account is listed with its email, and runs keep the account they had.
    home = add_accounts(phasekit)
    assert phasekit("account", "b").code == 0
    r = phasekit("account", "add", env={"PK_FAKE_LOGIN": "ada@example.com"})
    assert r.code == 0, r.output
    assert "Account c added: ada@example.com" in r.output, r.output
    assert "phasekit account c" in r.output, r.output
    assert (home / ".claude-c" / ".credentials.json").exists()
    assert listed(phasekit)["c"].startswith("c ada@example.com "), listed(phasekit)
    assert state.account() == "b"
    assert calls(phasekit) == [], "logging in is no run"


def test_account_add_says_when_the_login_is_one_already_there(empty_repo, phasekit):
    home = add_accounts(phasekit, ".claude")
    one_login(home, ".claude", login="the-login")
    r = phasekit("account", "add", "work", env={"PK_FAKE_LOGIN": "ada@example.com/the-login"})
    assert r.code == 0, r.output
    assert "Account work added: ada@example.com" in r.output, r.output
    assert "same login as main: one allowance" in r.output, r.output
    assert listed(phasekit)["work"].endswith("(same login as main: one allowance)"), listed(phasekit)


def test_account_add_with_no_login_adds_nothing(empty_repo, phasekit):
    add_accounts(phasekit, ".claude")
    r = phasekit("account", "add", "work")
    assert r.code == 1, r.output
    assert "No login was made" in r.output and "phasekit account add work" in r.output, r.output
    assert "work" not in listed(phasekit)


def test_account_add_refuses_a_reserved_name_and_a_directory_with_a_login(empty_repo, phasekit):
    add_accounts(phasekit)
    for name, why in (("next", "reads as a command"), ("add", "reads as a command"), ("main", ".claude itself")):
        r = phasekit("account", "add", name, env={"PK_FAKE_LOGIN": "ada@example.com"})
        assert r.code == 1 and why in r.output, r.output
    r = phasekit("account", "add", "b", env={"PK_FAKE_LOGIN": "ada@example.com"})
    assert r.code == 1 and "already holds a login" in r.output, r.output
    assert list(listed(phasekit)) == ["main", "b"]


def test_directories_logged_in_to_one_subscription_share_its_allowance(empty_repo, phasekit, state):
    # main is spent; b holds the same login, so it is spent too, and says whose login it holds.
    # Choosing b by hand vouches for the login: neither is set aside any more.
    home = add_accounts(phasekit, ".claude", ".claude-b", ".claude-c")
    one_login(home, ".claude", ".claude-b")
    until = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
    write(phasekit.home / "account-limits.json", json.dumps({"main": {"until": until, "login": "one-login"}}))
    rows = listed(phasekit)
    assert "(allowance spent, back ~" in rows["main"], rows
    assert "(allowance spent, back ~" in rows["b"], rows
    assert rows["b"].endswith("(same login as main: one allowance)"), rows
    assert "allowance spent" not in rows["c"] and "same login" not in rows["c"], rows
    assert phasekit("account", "b").code == 0
    rows = listed(phasekit)
    assert "allowance spent" not in rows["main"] and "allowance spent" not in rows["b"], rows


# --- a usage limit waited out -------------------------------------------------------------

# What the tests that end a wait check is what ends it and what comes after, not how soon the
# runner looks: the wait itself is not shortened (above), but the Python runner looks every 2 s
# instead of every 60 s (PHASEKIT_TEST_POLL_SECONDS, tests/README.md); pwsh, the legacy version,
# has no such switch and looks every 60 s.
SHORT_POLLS = {"PHASEKIT_TEST_POLL_SECONDS": "2"}


# The tests below drive `auto`: they wait for the run and sequence ports (PLAN.md 3.13, 3.14).
@pytest.mark.area("streams", "runs", "sequence")
def test_a_usage_limit_is_waited_out_until_another_account_is_chosen(empty_repo, phasekit, state):
    """
    Neither switchAccounts nor limitFallback: the run waits. The note says how long and why;
    choosing account b ends the wait at the runner's next look (60 s at most), and the same
    conversation resumes there.
    """
    add_plan(empty_repo, {"usageLimit": {"waitMinutes": 45}}, good=True)
    add_accounts(phasekit)
    result = {}
    runner = threading.Thread(target=lambda: result.update(r=auto(phasekit, PK_CLAUDE_LIMIT_ACCOUNTS=".claude",
                                                                  **SHORT_POLLS)))
    runner.start()
    note = None
    deadline = time.monotonic() + 300
    while note is None and runner.is_alive() and time.monotonic() < deadline:
        time.sleep(1)
        m = re.search(r"\[phasekit\] Usage limit reached\. Waiting (\d+) min \((until the announced reset|fixed interval)\)"
                      r"[^\n]*", phase_logs(state)) if state.logs("phase", "A.1") else None
        note = m
    assert note is not None, "no wait note in the log"
    minutes, source = int(note.group(1)), note.group(2)
    # "resets 9pm" is honoured when it is at most twelve hours away; otherwise waitMinutes.
    assert (source == "fixed interval" and minutes == 45) or (source != "fixed interval" and 0 < minutes <= 722), note.group(0)
    assert "Or carry on now under another account:  phasekit account next" in note.group(0)
    # In the journal too (PLAN.md 1.14): a wait with no line there reads as a stopped runner.
    assert any(re.search(r"A\.1 : Usage limit reached\. Waiting \d+ min .*resuming at ~(?:\d\d/\d\d/\d{4} )?\d\d:\d\d", line)
               for line in state.journal()), state.journal()

    switched = time.monotonic()
    assert phasekit("account", "b").code == 0
    runner.join(timeout=600)
    assert not runner.is_alive()
    r = result["r"]
    assert r.code == 0, r.output
    assert time.monotonic() - switched < 240
    assert merged(empty_repo)
    assert calls(phasekit) == ["run sonnet medium", "resume sonnet medium"]
    assert accounts_used(phasekit) == [".claude", ".claude-b"]
    assert "Account switched to b - resuming now instead of waiting out the limit on main." in phase_logs(state)
    # The spent account is written down, so no automatic switch goes back to it too soon.
    assert "main" in state.account_limits()


# --- switchAccounts -----------------------------------------------------------------------


@pytest.mark.area("streams", "runs", "sequence")
def test_switch_accounts_carries_the_same_conversation_on_to_another_account(empty_repo, phasekit, state):
    add_plan(empty_repo, {"switchAccounts": True, "limitFallback": [FALLBACK]}, good=True)
    add_accounts(phasekit)
    r = auto(phasekit, PK_CLAUDE_LIMIT_ACCOUNTS=".claude")
    assert r.code == 0, r.output
    assert merged(empty_repo)
    # Before limitFallback: the same model, the same conversation, nothing handed over.
    assert calls(phasekit) == ["run sonnet medium", "resume sonnet medium"]
    assert accounts_used(phasekit) == [".claude", ".claude-b"]
    assert "main" in state.account_limits()
    assert "Carrying on now under account b" in r.output
    logs = phase_logs(state).splitlines()
    assert contains_in_order(logs, ["[phasekit] account main", "[phasekit] account b"],
                             match=lambda line, want: line.startswith(want)), logs


@pytest.mark.area("streams", "runs", "sequence")
def test_switch_accounts_passes_over_a_directory_holding_the_spent_login(empty_repo, phasekit, state):
    # main and b hold one login, c another. main's limit is b's too: the run carries on under c,
    # without a call on b that could only meet the same limit.
    add_plan(empty_repo, {"switchAccounts": True, "limitFallback": [FALLBACK]}, good=True)
    home = add_accounts(phasekit, ".claude", ".claude-b", ".claude-c")
    one_login(home, ".claude", ".claude-b")
    one_login(home, ".claude-c", login="c-login")
    assert phasekit("account", "main").code == 0
    r = auto(phasekit, PK_CLAUDE_LIMIT_LOGINS="one-login")
    assert r.code == 0, r.output
    assert merged(empty_repo)
    assert accounts_used(phasekit) == [".claude", ".claude-c"], accounts_used(phasekit)
    assert calls(phasekit) == ["run sonnet medium", "resume sonnet medium"]
    assert "Carrying on now under account c" in r.output


@pytest.mark.area("streams", "runs", "sequence")
def test_a_switch_reads_the_other_accounts_again_before_it_chooses(empty_repo, phasekit, state):
    # Read two hours ago, b had the most room; read now, b is spent and c is not. The run carries
    # on under c, and the readings are kept for every project. Python version only.
    add_plan(empty_repo, {"switchAccounts": True, "limitFallback": [FALLBACK]}, good=True)
    add_accounts(phasekit, ".claude", ".claude-b", ".claude-c")
    assert phasekit("account", "main").code == 0
    then = time.time() - 2 * 3600
    write(phasekit.home / "account-readings.json", json.dumps({
        name: {"login": None, "windows": {"five_hour": {"used": used, "resetsAt": then + 4 * 3600, "readAt": then}}}
        for name, used in (("b", 0.1), ("c", 0.5))}))
    r = auto(phasekit, PK_CLAUDE_LIMIT_ACCOUNTS=".claude", PK_PROBE=".claude-b=1/0.4,.claude-c=0.2/0.2")
    assert r.code == 0, r.output
    assert merged(empty_repo)
    assert sorted((phasekit.fake_file("probes.txt") or "").splitlines()) == [".claude-b haiku", ".claude-c haiku"]
    assert accounts_used(phasekit) == [".claude", ".claude-c"], accounts_used(phasekit)
    assert calls(phasekit) == ["run sonnet medium", "resume sonnet medium"]
    shared = json.loads((phasekit.home / "account-readings.json").read_text(encoding="utf-8"))
    assert shared["b"]["windows"]["five_hour"]["used"] == 1.0, shared


@pytest.mark.area("streams", "runs", "sequence")
def test_with_every_account_spent_the_target_goes_to_the_fallback(empty_repo, phasekit, state):
    add_plan(empty_repo, {"switchAccounts": True, "limitFallback": [FALLBACK]}, good=True)
    add_accounts(phasekit)
    r = auto(phasekit, PK_CLAUDE_LIMIT_ACCOUNTS=".claude,.claude-b")
    assert r.code == 0, r.output
    assert merged(empty_repo)
    assert calls(phasekit) == ["run sonnet medium", "resume sonnet medium", "agy-fresh claude-opus-fake "]
    assert {"main", "b"} <= set(state.account_limits())


@pytest.mark.area("streams", "runs", "sequence")
def test_without_switch_accounts_a_limit_goes_straight_to_the_fallback(empty_repo, phasekit):
    add_plan(empty_repo, {"limitFallback": [FALLBACK]}, good=True)
    add_accounts(phasekit)
    r = auto(phasekit, PK_CLAUDE_LIMIT_ACCOUNTS=".claude")
    assert r.code == 0, r.output
    assert calls(phasekit) == ["run sonnet medium", "agy-fresh claude-opus-fake "]


# --- an expired login ---------------------------------------------------------------------


@pytest.mark.area("streams", "runs", "sequence")
def test_an_expired_login_on_the_next_account_is_passed_over(empty_repo, phasekit, state):
    add_plan(empty_repo, {"switchAccounts": True, "limitFallback": [FALLBACK]}, good=True)
    add_accounts(phasekit)
    r = auto(phasekit, PK_CLAUDE_LIMIT_ACCOUNTS=".claude", PK_CLAUDE_AUTH_ACCOUNTS=".claude-b")
    assert r.code == 0, r.output
    assert merged(empty_repo)
    assert calls(phasekit) == ["run sonnet medium", "resume sonnet medium", "agy-fresh claude-opus-fake "]
    assert "login has expired" in r.output
    assert "b" in state.account_limits()


@pytest.mark.area("streams", "runs", "sequence")
def test_an_expired_login_with_nowhere_to_go_stops_and_says_how_to_log_in(empty_repo, phasekit):
    add_plan(empty_repo, good=True)
    add_accounts(phasekit)
    r = auto(phasekit, PK_CLAUDE_AUTH_ACCOUNTS=".claude")
    assert r.code != 0
    assert calls(phasekit) == ["run sonnet medium"]
    assert "/login" in r.output
    assert not merged(empty_repo)


# --- a subscription that cannot be used ------------------------------------------------------


@pytest.mark.area("streams", "runs", "sequence")
def test_a_refused_subscription_moves_to_another_account(empty_repo, phasekit, state):
    """
    2026-12-23: an account whose payment was past due read as a network error (a timing of 502 ms
    beside it) and was retried on the same account while another one was usable.
    """
    add_plan(empty_repo, {"switchAccounts": True}, good=True)
    add_accounts(phasekit)
    r = auto(phasekit, PK_CLAUDE_BILLING_ACCOUNTS=".claude")
    assert r.code == 0, r.output
    assert merged(empty_repo)
    assert calls(phasekit) == ["run sonnet medium", "resume sonnet medium"]
    assert accounts_used(phasekit) == [".claude", ".claude-b"]
    assert "network error" not in r.output
    assert "The subscription of account main cannot be used" in r.output
    assert "main" in state.account_limits()


@pytest.mark.area("streams", "runs", "sequence")
def test_a_refused_subscription_with_nowhere_to_go_stops_at_once(empty_repo, phasekit, state):
    add_plan(empty_repo, {"switchAccounts": True}, good=True)
    add_accounts(phasekit)
    r = auto(phasekit, PK_CLAUDE_BILLING_ACCOUNTS=".claude,.claude-b")
    assert r.code == 1, r.output
    # b is refused when it is read before the switch: no run is spent on it.
    assert calls(phasekit) == ["run sonnet medium"]
    assert not merged(empty_repo)
    assert "network error" not in r.output
    note = state.stopped()
    assert "Why: account main: its subscription cannot be used" in note, note
    assert "https://claude.ai/settings/billing" in note, note
    assert "Nothing of A.1 is lost: its branch and its conversation are kept." in note
    assert any("account b is skipped" in line for line in state.journal()), state.journal()


@pytest.mark.area("streams", "runs", "sequence")
def test_a_refused_subscription_hands_the_target_to_the_fallback(empty_repo, phasekit, state):
    add_plan(empty_repo, {"limitFallback": [FALLBACK]}, good=True)
    add_accounts(phasekit)
    r = auto(phasekit, PK_CLAUDE_BILLING_ACCOUNTS=".claude")
    assert r.code == 0, r.output
    assert calls(phasekit) == ["run sonnet medium", "agy-fresh claude-opus-fake "]
    assert any("account refused (billing) on sonnet" in line for line in state.journal()), state.journal()


def test_a_live_reading_says_an_account_is_refused(empty_repo, phasekit):
    add_accounts(phasekit)
    r = phasekit("account", "-Live", env={"PK_PROBE": ".claude=0.25/0.5", "PK_CLAUDE_BILLING_ACCOUNTS": ".claude-b"})
    assert r.code == 0, r.output
    assert any(line.strip().startswith("refused (billing)") for line in r.lines), r.output


@pytest.mark.area("streams", "runs", "sequence")
def test_a_lost_agy_login_skips_agy_and_the_run_goes_on(empty_repo, phasekit, state):
    """
    PLAN.md 1.14: agy's Google login is gone (an OAuth URL, a wait for a code, "authentication
    failed or timed out", as agy 1.5.12 said on 2026-11-20). Every agy model is skipped for the
    rest of the run, said once in the journal with how to log in, and the next fallback carries
    on. agy found its standard input closed, so it could not wait on it for a code.
    """
    add_plan(empty_repo, {"limitFallback": [FALLBACK, "agy:gemini-fake", "haiku"]}, good=True)
    r = auto(phasekit, PK_CLAUDE_LIMIT_MODELS="sonnet", PK_AGY_AUTH=1, PK_AGY_AUTH_SECONDS=1)
    assert r.code == 0, r.output
    assert merged(empty_repo)
    assert calls(phasekit) == ["run sonnet medium", "agy-fresh claude-opus-fake ", "run haiku medium"]
    journal = state.journal()
    assert sum("the Antigravity (agy) login is gone" in line for line in journal) == 1, journal
    assert any("To log in again: run  agy  in a terminal, then log in" in line for line in journal), journal
    assert any("skipping agy:gemini-fake in limitFallback - its login is gone" in line for line in journal), journal
    assert any(f"login gone on {FALLBACK} - handing over to haiku" in line for line in journal), journal
    assert "that CLI's login is gone" in phasekit.fake_file("prompts.txt").split("=== run\n")[-1]
    assert (phasekit.fake_file("stdin.txt") or "").strip() == "eof"


def journal_has(state, text: str) -> bool:
    return any(text in line for line in (state.journal() or []))


@pytest.mark.area("streams", "runs", "sequence")
def test_an_agy_quota_with_a_reset_time_waits_until_that_time(empty_repo, phasekit, state):
    """
    PLAN.md 1.14: agy's "Individual quota reached ... Resets in 4h34m50s" sets the wait, as
    Claude's reset time does; the fixed waitMinutes is for a refusal that names no time. The
    wait is in the journal with its end. Four and a half hours are not waited out: the runner
    is stopped once its wait is written down. Mirrors legacy/pwsh/tests/models-agy-login.tests.ps1.
    """
    add_plan(empty_repo, {"limitFallback": [FALLBACK]}, good=True)
    env = phasekit.environment({"PK_CLAUDE_LIMIT": "1", "PK_AGY_LIMIT": "1", "PK_AGY_RESET": "4h34m50s"})
    guard_fakes(env)
    proc = subprocess.Popen(phasekit.command + ["auto"], cwd=str(empty_repo), env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=(os.name != "nt"))
    try:
        deadline = time.monotonic() + 300
        while proc.poll() is None and time.monotonic() < deadline and not journal_has(state, "Usage limit reached. Waiting"):
            time.sleep(0.5)
        waiting = proc.poll() is None
        # While it waits, the dashboard says what for and until when, from the run's marker.
        dashboard = phasekit("dashboard")
    finally:
        kill_tree(proc)
        proc.wait(timeout=60)
    assert waiting, "the runner ended instead of waiting"
    assert calls(phasekit)[:2] == ["run sonnet medium", "agy-fresh claude-opus-fake "], calls(phasekit)
    assert any(re.search(r"A\.1 : Usage limit reached\. Waiting 277 min \(until the announced reset\), resuming at ~(?:\d\d/\d\d/\d{4} )?\d\d:\d\d",
                         line) for line in state.journal()), state.journal()
    assert "[phasekit] Usage limit reached. Waiting 277 min (until the announced reset)" in phase_logs(state)
    if dashboard is not None:
        assert dashboard.code == 0, dashboard.output
        now = [line for line in dashboard.lines if line.startswith("  now ")]
        assert len(now) == 1, dashboard.output
        assert now[0].startswith("  now       A.1") and now[0].endswith("waiting for a reset"), dashboard.output
        # The date is shown when the reset falls on another day.
        assert re.search(r"usage limit on Antigravity \(agy\): resumes ~(\d\d/\d\d/\d{4} )?\d\d:\d\d \(in 4h 3\dm\)", dashboard.output), \
            dashboard.output
        # Killed mid-wait, the runner left its marker behind: nothing waits any more.
        after = phasekit("dashboard")
        assert after.code == 0 and "waiting for a reset" not in after.output, after.output


@pytest.mark.area("streams", "runs", "sequence")
def test_a_spent_week_is_waited_out_until_its_reset_not_retried_on_the_fixed_interval(empty_repo, phasekit, state):
    """
    Claude's weekly message ("resets Mon 12:00am") names a day, which the words of the
    message do not read; the rate_limit_event in the stream gives the reset in unix seconds.
    The run waits until then (three days here, two minutes of margin), where it used to spend
    its retries on waitMinutes and stop two hours later. The runner is stopped once its wait
    is written down.
    """
    add_plan(empty_repo, {"usageLimit": {"waitMinutes": 20}}, good=True)
    env = phasekit.environment({"PK_CLAUDE_LIMIT": "1", "PK_CLAUDE_LIMIT_WEEK": "1"})
    guard_fakes(env)
    proc = subprocess.Popen(phasekit.command + ["auto"], cwd=str(empty_repo), env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=(os.name != "nt"))
    try:
        deadline = time.monotonic() + 300
        while proc.poll() is None and time.monotonic() < deadline and not journal_has(state, "Usage limit reached. Waiting"):
            time.sleep(0.5)
        waiting = proc.poll() is None
    finally:
        kill_tree(proc)
        proc.wait(timeout=60)
    assert waiting, "the runner ended instead of waiting"
    assert calls(phasekit) == ["run sonnet medium"], calls(phasekit)
    m = re.search(r"\[phasekit\] Usage limit reached\. Waiting (\d+) min \(until the announced reset\)", phase_logs(state))
    assert m is not None, phase_logs(state)
    # Three days and two minutes, less the seconds between the fake's clock and the runner's.
    assert 3 * 1440 <= int(m.group(1)) <= 3 * 1440 + 2, m.group(0)


@pytest.mark.area("streams", "runs", "sequence")
def test_a_wait_with_every_account_spent_says_which_comes_back_first(empty_repo, phasekit, state):
    """
    Measured on 2026-12-19: b spent until 18:52, every other account until 15:30. The run said
    "resuming at ~18:52" and carried on at 15:30 under d: the dashboard read as three hours
    lost. The wait now names the account back first and when, and the dashboard shows that.
    Python version only.
    """
    add_plan(empty_repo, {"switchAccounts": True}, good=True)
    add_accounts(phasekit)
    assert phasekit("account", "main").code == 0
    back = datetime.now(timezone.utc) + timedelta(seconds=90)
    write(phasekit.home / "account-limits.json", json.dumps({"b": {"until": back.isoformat(), "login": None}}))
    marker = state.log_dir / "auto-limit-wait.json"
    result = {}
    runner = threading.Thread(target=lambda: result.update(r=auto(phasekit, PK_CLAUDE_LIMIT_ACCOUNTS=".claude",
                                                                  **SHORT_POLLS)))
    runner.start()
    deadline = time.monotonic() + 300
    seen: dict = {}
    while runner.is_alive() and time.monotonic() < deadline and not seen:
        with contextlib.suppress(OSError, ValueError):
            seen = json.loads(marker.read_text(encoding="utf-8"))
        time.sleep(0.2)
    assert seen.get("switchTo") == "b", seen
    at = datetime.fromisoformat(seen["switchAt"])
    assert abs((at.astimezone(timezone.utc) - back).total_seconds()) < 2, seen
    assert journal_has(state, "The allowance spent is account main's. Every other account is spent too; "
                              "account b is back first: the run carries on under it at"), state.journal()
    runner.join(timeout=600)
    assert not runner.is_alive()
    r = result["r"]
    assert r.code == 0, r.output
    assert merged(empty_repo)
    assert accounts_used(phasekit) == [".claude", ".claude-b"], accounts_used(phasekit)


@pytest.mark.area("streams", "runs", "sequence")
def test_a_wait_on_a_spent_account_ends_when_another_account_gets_a_login_of_its_own(empty_repo, phasekit, state):
    """
    PLAN.md 1.14, measured on 2026-11-21: both account directories held the same login, so both
    were spent, and the runner waited on one of them. When main's directory is logged into a
    subscription of its own, the wait sees it within a minute, without anyone typing `phasekit
    account`, switches to it and says so in the journal. Mirrors legacy/pwsh/tests/models-account-wait.tests.ps1.
    The Python version knows b holds main's login, so it never moves to b: it waits on main, and
    main's new login ends that wait.
    """
    add_plan(empty_repo, {"switchAccounts": True}, good=True)
    home = add_accounts(phasekit)
    for d in (".claude", ".claude-b"):
        write(home / d / ".claude.json", '{ "oauthAccount": { "accountUuid": "shared-login" } }\n')
    # Chosen by name, so the run sets CLAUDE_CONFIG_DIR and the fake reads that directory's login.
    assert phasekit("account", "main").code == 0
    result = {}
    runner = threading.Thread(target=lambda: result.update(r=auto(phasekit, PK_CLAUDE_LIMIT_LOGINS="shared-login",
                                                                  **SHORT_POLLS)))
    runner.start()
    deadline = time.monotonic() + 300
    while runner.is_alive() and time.monotonic() < deadline and not journal_has(state, "Usage limit reached. Waiting"):
        time.sleep(0.5)
    assert journal_has(state, "Usage limit reached. Waiting"), state.journal()
    time.sleep(2)
    write(home / ".claude" / ".claude.json", '{ "oauthAccount": { "accountUuid": "main-own-login" } }\n')
    relogged = time.monotonic()
    runner.join(timeout=600)
    assert not runner.is_alive()
    assert "r" in result, "the runner never ended: the wait went on after main got a login of its own"
    r = result["r"]
    assert r.code == 0, r.output
    assert merged(empty_repo)
    assert accounts_used(phasekit)[-1] == ".claude", accounts_used(phasekit)
    assert ".claude-b" not in accounts_used(phasekit), accounts_used(phasekit)
    assert journal_has(state, "account main holds another login - the wait ends"), state.journal()
    # The wait looks every 60 s; a loaded machine gets a margin, never the 10 hours to "resets 9pm".
    assert time.monotonic() - relogged < 180


@pytest.mark.area("runs")
def test_ping_pong_account_switch_preserves_the_newest_session_transcript(empty_repo, phasekit, state):
    add_plan(empty_repo, good=True)
    home = add_accounts(phasekit)
    session_id = "11111111-2222-3333-4444-555555555555"
    git(empty_repo, "checkout", "-b", "plan/phase-A.1")
    write(state.log_dir / "phase-A.1.session", session_id + "\n")

    stale_file = home / ".claude" / "projects" / "repo" / f"{session_id}.jsonl"
    newer_file = home / ".claude-b" / "projects" / "repo" / f"{session_id}.jsonl"
    subagent_file = home / ".claude-b" / "projects" / "repo" / session_id / "subagents" / "b-sub.jsonl"
    write(stale_file, '{"turns": 10}\n')
    write(newer_file, '{"turns": 25, "from": "b"}\n')
    write(subagent_file, '{"sub": "b"}\n')
    now = time.time()
    os.utime(stale_file, (now - 600, now - 600))
    os.utime(newer_file, (now - 60, now - 60))

    assert phasekit("account", "main").code == 0
    r = phasekit("reply", "A.1", "-Text", "carry on")
    assert r.code == 0, r.output
    assert stale_file.read_text(encoding="utf-8") == '{"turns": 25, "from": "b"}\n'
    copied_sub = home / ".claude" / "projects" / "repo" / session_id / "subagents" / "b-sub.jsonl"
    assert copied_sub.exists() and copied_sub.read_text(encoding="utf-8") == '{"sub": "b"}\n'


# --- limitFallback ------------------------------------------------------------------------


@pytest.mark.area("streams", "runs", "sequence")
def test_limit_fallback_hands_the_target_over_with_a_prompt_that_says_why(empty_repo, phasekit, state):
    add_plan(empty_repo, {"limitFallback": [FALLBACK]}, good=True)
    r = auto(phasekit, PK_CLAUDE_LIMIT=1)
    assert r.code == 0, r.output
    assert merged(empty_repo)
    assert calls(phasekit) == ["run sonnet medium", "agy-fresh claude-opus-fake "]
    handover = phasekit.fake_file("prompts.txt").split("=== agy-fresh\n")[1]
    assert "Why you are taking over" in handover
    assert "allowance ran out" in handover
    assert any(f"handing over to {FALLBACK}" in line for line in state.journal()), state.journal()


def _fallback_wait_started(state, proc: subprocess.Popen, timeout: float) -> bool:
    """
    True once the runner waits out the fallback's quota: its auto-limit-wait.json names no
    Claude account, as agy's quota is not one. False if the runner ends first or time runs out.
    """
    marker = state.log_dir / "auto-limit-wait.json"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and proc.poll() is None:
        try:
            if json.loads(marker.read_text(encoding="utf-8")).get("account") == "":
                return True
        except (OSError, ValueError):
            pass  # not there yet, or caught half-written
        time.sleep(0.2)
    return False


@pytest.mark.area("streams", "runs", "sequence")
def test_a_fallback_wait_ends_when_a_claude_account_is_usable_again(empty_repo, phasekit, state):
    """
    Measured on 2026-12-03: main spent, b spent until 13:30, the fallback's quota spent until
    16:11. The runner waited for the fallback's reset, never looking at the Claude accounts,
    though b was usable from 13:30. Now the fallback's wait watches them: b's record runs out,
    the target goes back to Claude in its own conversation, under b. Python version only.
    """
    add_plan(empty_repo, {"switchAccounts": True, "limitFallback": [FALLBACK]}, good=True)
    add_accounts(phasekit)
    # b stays spent until the fallback's own wait is under way, however long the steps before
    # it take on a loaded machine; then its record runs out, as b's did at 13:30.
    limits_file = phasekit.home / "account-limits.json"
    until = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    write(limits_file, json.dumps({"b": {"until": until, "login": None}}))
    env = phasekit.environment({"PK_CLAUDE_LIMIT_ACCOUNTS": ".claude", "PK_AGY_LIMIT": "1",
                                "PK_AGY_RESET": "4h34m50s", **SHORT_POLLS})
    guard_fakes(env)
    proc = subprocess.Popen(phasekit.command + ["auto"], cwd=str(empty_repo), env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=(os.name != "nt"))
    quotas = state.log_dir / "auto-quota-spent.json"
    try:
        assert _fallback_wait_started(state, proc, timeout=300), state.journal()
        # What the forecast reads: the fallback is spent until the reset it announced.
        spent = json.loads(quotas.read_text(encoding="utf-8"))
        assert list(spent) == [FALLBACK], spent
        left = datetime.fromisoformat(spent[FALLBACK]) - datetime.now(timezone.utc)
        assert timedelta(hours=4) < left < timedelta(hours=5), spent
        # The wait says whose quota it is, and that a Claude account ends it hours sooner
        # (2026-12-31). Which one is back first depends on how far off main's "resets 9pm" is.
        waiting = json.loads((state.log_dir / "auto-limit-wait.json").read_text(encoding="utf-8"))
        assert waiting["quota"] == "Antigravity (agy)" and waiting["switchTo"] in ("main", "b"), waiting
        assert journal_has(state, "The quota spent is Antigravity (agy)'s. Every Claude account is spent too; "
                                  f"account {waiting['switchTo']} is back first: the run carries on under it at"), \
            state.journal()
        records = json.loads(limits_file.read_text(encoding="utf-8"))
        records["b"]["until"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        write(limits_file, json.dumps(records))
        code = proc.wait(timeout=300)
    finally:
        kill_tree(proc)
    assert code == 0, state.journal()
    assert merged(empty_repo)
    # The fallback's quota is met twice (handed over, then resumed to wait out its reset), as
    # without the watch; then back to Claude, resuming the conversation the target started in.
    assert calls(phasekit) == ["run sonnet medium", "agy-fresh claude-opus-fake ", "agy-resume claude-opus-fake ",
                               "resume sonnet medium"], calls(phasekit)
    assert accounts_used(phasekit)[-1] == ".claude-b", accounts_used(phasekit)
    assert journal_has(state, "A.1 : account b is usable again - back to sonnet"), state.journal()
    assert "Claude account b is usable again" in phase_logs(state)


@pytest.mark.area("streams", "runs", "sequence")
def test_an_account_whose_week_is_read_as_spent_is_not_switched_to(empty_repo, phasekit, state):
    """
    Measured on 2026-12-03: an account's record held its 5-hour reset, but its weekly window was
    read as full until Friday; switching to it at that reset only met the limit again. A window
    read as full keeps the account out until it resets. Python version only.
    """
    add_plan(empty_repo, {"switchAccounts": True, "limitFallback": [FALLBACK]}, good=True)
    add_accounts(phasekit)
    now = time.time()
    write(phasekit.home / "account-readings.json", json.dumps({"b": {"login": None, "windows": {
        "five_hour": {"used": 0.0, "resetsAt": now + 3600, "readAt": now},
        "seven_day": {"used": 1.0, "resetsAt": now + 3 * 86400, "readAt": now}}}}))
    # A record left by an earlier stop: the fallback works again, so the forecast may count on it.
    quotas = state.log_dir / "auto-quota-spent.json"
    quotas.parent.mkdir(parents=True, exist_ok=True)
    write(quotas, json.dumps({FALLBACK: (datetime.now(timezone.utc) + timedelta(hours=9)).isoformat()}))
    r = auto(phasekit, PK_CLAUDE_LIMIT_ACCOUNTS=".claude")
    assert r.code == 0, r.output
    assert json.loads(quotas.read_text(encoding="utf-8")) == {}
    assert merged(empty_repo)
    assert calls(phasekit) == ["run sonnet medium", "agy-fresh claude-opus-fake "], calls(phasekit)
    assert ".claude-b" not in accounts_used(phasekit), accounts_used(phasekit)


@pytest.mark.area("streams", "runs")
def test_a_stale_full_week_under_a_twin_does_not_keep_a_fresh_login_spent(empty_repo, phasekit):
    """
    Measured on 2026-12-08: directory b was logged in again to the subscription c holds, and b's
    old reading (its former login's week, full until Friday) went on counting for c: c's 5-hour
    reset passed with the run still waiting. Of one login's readings, the latest wins.
    Python version only.
    """
    home = add_accounts(phasekit, ".claude", ".claude-b", ".claude-c")
    for d in (".claude-b", ".claude-c"):
        write(home / d / ".claude.json", '{ "oauthAccount": { "accountUuid": "shared-login" } }\n')
    now = time.time()
    write(phasekit.home / "account-readings.json", json.dumps({
        "b": {"login": "shared-login", "windows": {
            "seven_day": {"used": 1.0, "resetsAt": now + 3 * 86400, "readAt": now - 2 * 86400}}},
        "c": {"login": "shared-login", "windows": {
            "five_hour": {"used": 0.0, "resetsAt": now + 3600, "readAt": now - 60},
            "seven_day": {"used": 0.12, "resetsAt": now + 7 * 86400, "readAt": now - 60}}}}))
    rows = listed(phasekit)
    assert "allowance spent" not in rows["c"], rows
    assert "allowance spent" not in rows["b"], rows
    # The same full week, read last, still keeps the login out.
    write(phasekit.home / "account-readings.json", json.dumps({
        "b": {"login": "shared-login", "windows": {
            "seven_day": {"used": 1.0, "resetsAt": now + 3 * 86400, "readAt": now}}},
        "c": {"login": "shared-login", "windows": {
            "seven_day": {"used": 0.12, "resetsAt": now + 7 * 86400, "readAt": now - 2 * 86400}}}}))
    rows = listed(phasekit)
    assert "allowance spent" in rows["c"], rows


@pytest.mark.area("streams", "review", "runs", "sequence")
def test_a_limit_in_a_fix_round_hands_over_what_the_reviewer_said(empty_repo, phasekit):
    add_plan(empty_repo, {"review": True, "fixRounds": ["same"], "limitFallback": [FALLBACK]}, good=True)
    r = auto(phasekit, PK_REVIEWS="FAIL,PASS", PK_CLAUDE_LIMIT_KINDS="resume")
    assert r.code == 0, r.output
    assert merged(empty_repo)
    assert calls(phasekit) == ["run sonnet medium", "review opus high", "resume sonnet medium",
                               "agy-fresh claude-opus-fake ", "review opus high"]
    assert re.search(r"(?s)=== agy-fresh.*It had just been told this.*the work is wrong",
                     phasekit.fake_file("prompts.txt"))
