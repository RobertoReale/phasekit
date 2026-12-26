"""
A stand-in for the claude CLI, for tests that drive `phasekit auto` end to end without
spending anything. The Python port of legacy/pwsh/tests/fake-claude/claude.ps1: same environment
variables, same kinds of call, same recorded files, same stdout (tests/README.md).

It speaks the stream-json the runner reads and does, in the current directory, what each
kind of call would do:

  run      (no --resume)       commits the target's work and ticks its ledger box
                               (A.1's in work.txt; on the plan/phase-<target> branch of any
                               other target, that target's in work-<target>.txt)
  resume   (--resume)          a fix round: on the call PK_FIX_AT names (1 = first),
                               creates good.txt and commits it
  review   (--allowedTools)    answers with the next verdict from PK_REVIEWS
                               (PASS, FAIL or NONE); PK_TAMPER=1 makes it write a file
  arbiter  (--allowedTools, and the prompt says "You are the ARBITER")
                               answers as PK_ARBITER says (ANSWER, ESCALATE, NONE, TAMPER)

Every call is appended to $PK_FAKE_DIR/calls.txt as "<kind> <model> <effort>", every
prompt to prompts.txt, and every call's account to accounts.txt, so a test can say what was
asked of whom.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

sys.dont_write_bytecode = True  # no __pycache__ left in tests/fakes
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _fake import (add_content, arguments, branch_target, count_calls, env, get_arg, git,  # noqa: E402
                   has_arg, list_env, own_start, read_prompt, set_content, setup_output, tick_a1, tick_target)


# Every pid in pids.txt comes with its process's start (_fake.process_start): "<kind> <pid> <start>".
ORPHAN = r"""
import subprocess, sys
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[3])
from _fake import process_start
flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)", sys.argv[1]],
                     creationflags=flags, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True)
with open(sys.argv[2], "a", encoding="utf-8") as f:
    f.write("orphan %d %d\n" % (p.pid, process_start(p.pid)))
"""


def account_login(config_dir):
    """The accountUuid Claude Code keeps in <config dir>/.claude.json, or '' (Get-AccountLogin)."""
    try:
        with open(os.path.join(config_dir, ".claude.json"), encoding="utf-8-sig") as f:
            m = re.search(r'"accountUuid"\s*:\s*"([^"]+)"', f.read())
    except OSError:
        return ""
    return m.group(1) if m else ""


def start_orphan(fake):
    """
    A sleeper naming the project on its command line, started by a process that exits at
    once: its parent is gone, so stopping the runner's tree does not reach it (Windows only).
    """
    pids = os.path.join(fake, "pids.txt")
    add_content(pids, "agent %d %d" % (os.getpid(), own_start()))
    subprocess.run([sys.executable, "-c", ORPHAN, os.getcwd(), pids, os.path.dirname(os.path.abspath(__file__))],
                   stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


HOSTS = r"""
$r = Get-CimInstance Win32_Process -Filter "ProcessId=$($env:PK_KH_RUNNER)"
if (-not $r -or -not $r.CommandLine -or
    $r.CommandLine.IndexOf($env:PK_KH_REPO, [StringComparison]::OrdinalIgnoreCase) -lt 0) { 'refused'; exit }
Get-CimInstance Win32_Process -Filter "ParentProcessId=$($env:PK_KH_RUNNER)" |
    Where-Object { $_.Name -in @('conhost.exe', 'OpenConsole.exe') -and $_.CreationDate -ge $r.CreationDate } |
    ForEach-Object { $_.ProcessId }
"""


def kill_runner_hosts(fake):
    """
    Stops the console hosts of the runner working on this repository (Windows only), as
    legacy/pwsh/tests/stall.tests.ps1's killhost mode does, and with its care: the repository must be a
    temporary one, the runner is the pid in its own mark, and only once that process's
    command line names the repository. A runner found any other way can be the one running
    the tests, and stopping its console host kills it. What it did goes to hosts.txt.
    """
    hosts = os.path.join(fake, "hosts.txt")
    repo = os.path.realpath(os.getcwd())
    temp = os.path.realpath(tempfile.gettempdir())
    if not repo.lower().startswith(temp.lower() + os.sep) or not os.path.exists("phasekit.json"):
        add_content(hosts, "refused repo %s" % repo)
        return
    with open("phasekit.json", encoding="utf-8-sig") as f:
        log_dir = json.load(f).get("logDir") or ".phasekit/logs"
    try:
        with open(os.path.join(repo, log_dir, "auto-running.json"), encoding="utf-8-sig") as f:
            runner = int(json.load(f)["pid"])
    except (OSError, ValueError, KeyError, TypeError):
        add_content(hosts, "refused runner: no mark")
        return
    out = subprocess.run([shutil.which("pwsh") or "pwsh", "-NoProfile", "-NonInteractive", "-Command", HOSTS],
                         env=dict(os.environ, PK_KH_RUNNER=str(runner), PK_KH_REPO=repo),
                         stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120, check=False).stdout
    if "refused" in out:
        add_content(hosts, "refused runner %d" % runner)
        return
    add_content(hosts, "runner %d" % runner)
    for pid in [int(x) for x in out.split() if x.isdigit()]:
        add_content(hosts, "killed %d" % pid)
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], stdin=subprocess.DEVNULL,
                       capture_output=True, timeout=60, check=False)


# The line PK_STREAM_FAULT prints: a runner with PHASEKIT_TEST_STREAM_FAULT set to it fails to
# read it, as it failed on "Stream was not readable" (PLAN.md 1.16).
STREAM_FAULT = '{"type":"system","subtype":"stream_fault"}'


def hold_newest_log():
    """
    The runner's newest agent log in this repository, opened for reading and sharing only
    writing (Windows only): the holder that made pwsh's Add-Content throw "Stream was not
    readable" (PLAN.md 1.16). A binary file on that handle, or None: it is the only way left to
    read the log, since the hold shares no reading.
    """
    if os.name != "nt":
        return None
    import ctypes
    import msvcrt
    from ctypes import wintypes
    try:
        with open("phasekit.json", encoding="utf-8-sig") as f:
            log_dir = json.load(f).get("logDir") or ".phasekit/logs"
        logs = [os.path.join(log_dir, n) for n in os.listdir(log_dir) if n.startswith("phase-") and n.endswith(".log")]
    except (OSError, ValueError):
        return None
    if not logs:
        return None
    newest = max(logs, key=os.path.getmtime)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    # GENERIC_READ, FILE_SHARE_WRITE, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL
    handle = k32.CreateFileW(os.path.abspath(newest), 0x80000000, 0x2, None, 3, 0x80, None)
    if handle is None or handle == wintypes.HANDLE(-1).value:
        return None
    return os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY), "rb")


def wait_for_held_count(held, text, count, seconds=60.0):
    """wait_for_log_count, read through the hold itself."""
    until = time.time() + seconds
    while time.time() < until:
        held.seek(0)
        if held.read().count(text.encode("utf-8")) >= count:
            return
        time.sleep(0.1)


def log_count(text):
    """How many times `text` appears in the runner's agent logs of this repository so far."""
    try:
        with open("phasekit.json", encoding="utf-8-sig") as f:
            log_dir = json.load(f).get("logDir") or ".phasekit/logs"
        names = [n for n in os.listdir(log_dir) if n.endswith(".log")]
    except (OSError, ValueError):
        return 0
    count = 0
    for name in names:
        try:
            with open(os.path.join(log_dir, name), encoding="utf-8", errors="replace") as f:
                count += f.read().count(text)
        except OSError:
            pass
    return count


def wait_for_log_count(text, count, seconds=60.0):
    """Waits until the runner has logged `text` `count` times, or `seconds` have gone by."""
    until = time.time() + seconds
    while log_count(text) < count and time.time() < until:
        time.sleep(0.1)


def billing_refusal(sid):
    """
    A subscription Claude Code cannot use, as it said so on 2026-12-23: its words in the result,
    beside a timing block whose 502 is milliseconds, not an HTTP status.
    """
    print('{"timings":{"resume_live_check_ms":502,"x":1},"session_id":"' + sid + '"}')
    print(json.dumps({"type": "result", "subtype": "success", "is_error": True, "session_id": sid, "result":
                      "Claude Code can't use your Claude subscription, usually because a payment is past due · "
                      "Pay or renew at https://claude.ai/settings/billing (if you just paid, try again shortly), "
                      "or use an Anthropic API key instead"}, ensure_ascii=False, separators=(",", ":")))
    return 1


DRAFT_MARKER = "You are turning a verified report into tasks of a phasekit plan."
DRAFT_FIX_MARKER = "phasekit checked the plan you wrote and found these problems."


def _insert_before_ledger(text):
    """Into PLAN.md, before add_plan's "## 2. Ledger" chapter."""
    with open("PLAN.md", encoding="utf-8") as f:
        plan = f.read()
    with open("PLAN.md", "w", encoding="utf-8", newline="\n") as f:
        f.write(plan.replace("## 2. Ledger", text + "## 2. Ledger", 1))


def fake_draft(kind, prompt, fake):
    """
    `phasekit draft -File <report>` (src/phasekit/report_draft.py): the session that turns a
    report's issues into tasks. It covers every ID the prompt lists in a new task B.1 (ledger row
    and autoSequence entry included), unless PK_DRAFT, a comma-separated list, says otherwise:
      miss    the first session leaves the last ID out; the fix round puts it in "Not planned"
      touch   every session also writes notes.txt, a file it may not change
      commit  the first session commits; the fix round undoes the commit, keeping the changes
    """
    flags = list_env("PK_DRAFT")
    ids_file = os.path.join(fake, "draft-ids.txt")
    if kind == "draft":
        ids = re.findall(r"^- `([^`]+)`", prompt, re.MULTILINE)
        set_content(ids_file, "\n".join(ids))
        covered = ids[:-1] if "miss" in flags else ids
        _insert_before_ledger("## 1b. PHASE B - From the report\n\n### B.1 - Fix the report's issues\n\n"
                              "**Problem.** %s.\n\n**Done when.** they are fixed.\n\n" % ", ".join(covered))
        add_content("PLAN.md", "- [ ] B.1 fix the report's issues")
        with open("phasekit.json", encoding="utf-8") as f:
            cfg = json.load(f)
        cfg["autoSequence"].append("B.1")
        with open("phasekit.json", "w", encoding="utf-8", newline="\n") as f:
            json.dump(cfg, f, indent=2)
        if "commit" in flags:
            git("add", "-A")
            git("commit", "-q", "-m", "docs(plan): from the report")
    else:
        with open(ids_file, encoding="utf-8") as f:
            ids = f.read().split()
        if "miss" in flags and ids:
            _insert_before_ledger("Not planned:\n\n- %s: out of scope.\n\n" % ids[-1])
        if "commit" in flags:
            git("reset", "-q", "--soft", "HEAD~1")
    if "touch" in flags:
        add_content("notes.txt", "a note")
    return "Planned %d issue(s)." % len(ids)


def main():
    setup_output()
    a = arguments()

    # `claude auth status` (phasekit doctor): exit 0 if logged in, 1 if not, as the CLI does.
    # PK_CLAUDE_LOGGED_OUT=.claude-b: those accounts (CLAUDE_CONFIG_DIR's last segment) are
    # logged out. Not a call: nothing is recorded.
    if a[:2] == ["auth", "status"]:
        config = env("CLAUDE_CONFIG_DIR")
        who = os.path.basename(config.rstrip("\\/")) if config else ".claude"
        if who.lower() in [x.lower() for x in list_env("PK_CLAUDE_LOGGED_OUT")]:
            print('{"loggedIn": false}')
            return 1
        print('{"loggedIn": true, "authMethod": "claude.ai"}')
        return 0

    # `claude` with no argument is the interactive session `phasekit account add` opens for a
    # person to log in. PK_FAKE_LOGIN=<email>[/<uuid>] is that person: the login is written into
    # CLAUDE_CONFIG_DIR as Claude Code keeps it. Unset, they leave without logging in. Not a call.
    if not a:
        who = env("PK_FAKE_LOGIN")
        config = env("CLAUDE_CONFIG_DIR")
        if who and config:
            email, _, uuid_ = who.partition("/")
            os.makedirs(config, exist_ok=True)
            with open(os.path.join(config, ".claude.json"), "w", encoding="utf-8") as f:
                json.dump({"oauthAccount": {"accountUuid": uuid_ or "u-" + email, "emailAddress": email}}, f)
            with open(os.path.join(config, ".credentials.json"), "w", encoding="utf-8") as f:
                f.write("{}")
        return 0

    fake = env("PK_FAKE_DIR")
    calls = os.path.join(fake, "calls.txt")
    prompt = read_prompt(a, fake)

    # `phasekit account -Live` (--no-session-persistence): one tiny call for the reading Claude
    # sends first. PK_PROBE=.claude=0.25/0.5,.claude-b=1/1: an account's five-hour and weekly
    # share; 1 is spent (rejected, and the limit message). An account not named sends none.
    if has_arg(a, "--no-session-persistence"):
        config = env("CLAUDE_CONFIG_DIR")
        acct = os.path.basename(config.rstrip("\\/")) if config else ".claude"
        add_content(os.path.join(fake, "probes.txt"), "%s %s" % (acct, get_arg(a, "--model")))
        sid = str(uuid.uuid4())
        print('{"type":"system","subtype":"init","session_id":"' + sid + '","cwd":"."}')
        if acct.lower() in [x.lower() for x in list_env("PK_CLAUDE_BILLING_ACCOUNTS")]:
            return billing_refusal(sid)
        shares = dict(x.split("=", 1) for x in list_env("PK_PROBE") if "=" in x)
        if acct.lower() not in {k.lower() for k in shares}:
            print('{"type":"result","subtype":"success","is_error":false,"result":"ok","session_id":"' + sid + '"}')
            return 0
        five, week = (float(x) for x in next(v for k, v in shares.items() if k.lower() == acct.lower()).split("/"))
        now = int(time.time())
        windows = {"five_hour": (five, now + 3 * 3600), "seven_day": (week, now + 3 * 86400)}
        unified = {k: {"utilization": u, "resetsAt": at, "status": "rejected" if u >= 1 else "allowed"}
                   for k, (u, at) in windows.items()}
        spent = any(u >= 1 for u, _ in windows.values())
        print(json.dumps({"type": "rate_limit_event", "rate_limit_info": {
            "status": "rejected" if spent else "allowed", "resetsAt": windows["five_hour"][1],
            "rateLimitType": "five_hour", "unifiedWindows": unified}, "session_id": sid}, separators=(",", ":")))
        if spent:
            print("You've hit your usage limit · resets 9pm (Europe/Rome)")
            return 1
        print('{"type":"result","subtype":"success","is_error":false,"result":"ok","session_id":"' + sid + '"}')
        return 0

    if has_arg(a, "--allowedTools"):
        kind = "arbiter" if re.search(r"You are the ARBITER", prompt, re.IGNORECASE) else "review"
    elif DRAFT_MARKER in prompt:
        kind = "draft"
    elif DRAFT_FIX_MARKER in prompt:
        kind = "draft-fix"
    elif has_arg(a, "--resume"):
        kind = "resume"
    else:
        kind = "run"
    add_content(calls, "%s %s %s" % (kind, get_arg(a, "--model"), get_arg(a, "--effort")))
    # How long a print-mode run waits for its background work, as each call was started with.
    add_content(os.path.join(fake, "bgwait.txt"), os.environ.get("CLAUDE_CODE_PRINT_BG_WAIT_CEILING_MS", "unset"))
    # And the permission mode each call ran in ("default" when none was given).
    add_content(os.path.join(fake, "permission.txt"), "%s %s" % (kind, get_arg(a, "--permission-mode") or "default"))
    add_content(os.path.join(fake, "prompts.txt"), "=== %s\n%s" % (kind, prompt))
    count = count_calls(calls, kind)

    # PK_SESSION_ID=<id>: a new conversation gets this id instead of a random one.
    sid = get_arg(a, "--resume") if kind == "resume" else (env("PK_SESSION_ID") or str(uuid.uuid4()))
    init = '{"type":"system","subtype":"init","session_id":"' + sid + '","cwd":"."}'

    # PK_CLAUDE_LIMIT=1: the account's allowance is spent, the way the CLI reports it.
    # PK_CLAUDE_LIMIT_ACCOUNTS=.claude,.claude-b: only those accounts' (CLAUDE_CONFIG_DIR's
    # last segment). Every call's account goes to accounts.txt.
    config = env("CLAUDE_CONFIG_DIR")
    acct = os.path.basename(config.rstrip("\\/")) if config else ".claude"
    add_content(os.path.join(fake, "accounts.txt"), acct)
    lowered = acct.lower()
    spent_here = lowered in [x.lower() for x in list_env("PK_CLAUDE_LIMIT_ACCOUNTS")]
    # PK_CLAUDE_AUTH_ACCOUNTS: those accounts' login has expired, as the CLI reports it.
    if lowered in [x.lower() for x in list_env("PK_CLAUDE_AUTH_ACCOUNTS")] and kind != "review":
        print(init)
        print('{"is_error":true,"terminal_reason":"api_error","result":"Failed to authenticate: '
              'OAuth session expired and could not be refreshed","type":"result","session_id":"' + sid + '"}')
        return 1
    # PK_CLAUDE_BILLING_ACCOUNTS: those accounts are logged in, but their subscription is refused.
    if lowered in [x.lower() for x in list_env("PK_CLAUDE_BILLING_ACCOUNTS")] and kind != "review":
        print(init)
        return billing_refusal(sid)
    # PK_CLAUDE_LIMIT_KINDS=resume: only those kinds of call meet the limit (a fix round, say).
    spent_kind = kind in [x.lower() for x in list_env("PK_CLAUDE_LIMIT_KINDS")]
    # PK_CLAUDE_LIMIT_MODELS=sonnet: only calls on those models meet it.
    spent_model = get_arg(a, "--model").lower() in [x.lower() for x in list_env("PK_CLAUDE_LIMIT_MODELS")]
    # PK_CLAUDE_LIMIT_LOGINS=<accountUuid>: the subscription logged into CLAUDE_CONFIG_DIR is
    # spent, whichever directory holds it. Another login in the same directory is not.
    spent_login = bool(config) and account_login(config).lower() in [x.lower() for x in list_env("PK_CLAUDE_LIMIT_LOGINS")]
    if ((env("PK_CLAUDE_LIMIT") == "1" or spent_here or spent_kind or spent_model or spent_login)
            and kind not in ("review", "arbiter")):
        print(init)
        # PK_CLAUDE_LIMIT_WEEK=1: the weekly window is the spent one, as the CLI reports it -
        # a rejecting rate_limit_event with the reset in unix seconds (three days out), and
        # a message whose reset names a day.
        if env("PK_CLAUDE_LIMIT_WEEK") == "1":
            now = int(time.time())
            week = {"status": "rejected", "resetsAt": now + 3 * 86400, "utilization": 1.0}
            print(json.dumps({"type": "rate_limit_event", "rate_limit_info": {
                "status": "rejected", "resetsAt": week["resetsAt"], "rateLimitType": "seven_day",
                "unifiedWindows": {"five_hour": {"status": "allowed", "resetsAt": now + 3600, "utilization": 0.2},
                                   "seven_day": week}}, "session_id": sid}, separators=(",", ":")))
            print("You've hit your weekly limit · resets Mon 12:00am")
            return 1
        # The real CLI prints this on stderr, which the runner's 2>&1 captures; the pwsh fake
        # writes it to its output, and so does this one.
        print("You've hit your usage limit · resets 9pm (Europe/Rome)")
        return 1

    # The ways a run ends badly that the runner recovers from (tests/contract/test_resilience.py).
    # Each one acts on the first run only (no --resume), unless it says otherwise.
    first_run = kind == "run" and count == 1 and not has_arg(a, "--resume")
    # PK_DEAD_SESSION=1: every resume finds its conversation gone, as the CLI says it.
    if kind == "resume" and env("PK_DEAD_SESSION") == "1":
        print("No conversation found with session ID: %s" % sid)
        return 1
    if env("PK_BUSY_WRITE") == "1" and kind in ("run", "resume"):
        # Editing from the start: the runner's first look at the tree, at the line below, sees it
        # even when this process was slow to start.
        add_content("draft.txt", "start")
    print(init)
    sys.stdout.flush()
    # PK_CRASH=1: the first run dies with nothing done and nothing said; =dirty: after
    # writing its work, uncommitted.
    if first_run and env("PK_CRASH"):
        if env("PK_CRASH") == "dirty":
            set_content("work.txt", "work")
        return 1
    # PK_TRANSIENT=<text>: the first run ends on that API error.
    if first_run and env("PK_TRANSIENT"):
        print(json.dumps({"type": "result", "subtype": "error_during_execution", "is_error": True,
                          "result": env("PK_TRANSIENT"), "session_id": sid},
                         ensure_ascii=False, separators=(",", ":")))
        return 1
    # PK_ORPHAN=1: the first run leaves a command running in the background, from a shell
    # that has already exited; its pid and the fake's go to pids.txt.
    if first_run and env("PK_ORPHAN") == "1":
        start_orphan(fake)
    # PK_STALL: the first run goes quiet - hang (nothing), idle (Antigravity's idle line,
    # then nothing), each for PK_STALL_SECONDS (default 300) - or talk (a status line a
    # second, for PK_STALL_SECONDS or 6); then it does its work. killhost: stops the
    # detached runner's console hosts first, then hangs. Every call's start goes to times.txt.
    stall = env("PK_STALL")
    if stall:
        add_content(os.path.join(fake, "times.txt"), "%s %.3f" % (kind, time.time()))
    if first_run and stall in ("hang", "idle", "killhost"):
        # PK_STALL_INIT=1: the conversation starts (its id is announced) before the silence, as a
        # real agent's does while it works on files the branch does not track.
        if env("PK_STALL_INIT") == "1":
            print(init)
            sys.stdout.flush()
        if stall == "killhost":
            kill_runner_hosts(fake)
        if stall == "idle":
            print("root agent idle; waiting for 2 background task(s) to finish")
            sys.stdout.flush()
        time.sleep(float(env("PK_STALL_SECONDS") or 300))
    elif first_run and stall == "talk":
        for _ in range(int(float(env("PK_STALL_SECONDS") or 6))):
            time.sleep(1)
            print('{"type":"system","subtype":"status","status":"working"}')
            sys.stdout.flush()

    # The loop guard (PLAN.md 1.15). Every call's --autocompact and --settings go to flags.txt.
    # PK_COMPACT=2,2,0: the n-th run or resume call (1 = first) is compacted that many times
    # with no change to the tree, and goes on reading: it hangs for PK_LOOP_SECONDS (default 90)
    # and ends with nothing done - only the guard stops it sooner. PK_COMPACT_WRITE: it writes
    # after each compaction instead, and goes on to do its work: 1 a new file each time, same one
    # untracked file growing, dir new files in one new untracked directory, tracked one tracked
    # file growing (.gitignore). The last three leave the porcelain status as it was after the
    # first write: only the files' content changes. PK_BUSY=60: the n-th run or resume call
    # talks for that many seconds, changes nothing, and ends with nothing done. PK_BUSY_WRITE=1:
    # it adds a line to one file each half second instead, and goes on to do its work.
    def write_piece(piece):
        mode = env("PK_COMPACT_WRITE")
        if mode == "1":
            set_content("draft-%d-%d.txt" % (nth, piece), "a piece")
        elif mode == "same":
            add_content("draft.txt", "piece %d-%d" % (nth, piece))
        elif mode == "dir":
            os.makedirs("drafts", exist_ok=True)
            set_content(os.path.join("drafts", "%d-%d.txt" % (nth, piece)), "a piece")
        elif mode == "tracked":
            add_content(".gitignore", "# piece %d-%d" % (nth, piece))

    flags = get_arg(a, "--settings") if has_arg(a, "--settings") else "-"
    add_content(os.path.join(fake, "flags.txt"), "%s autocompact=%s settings=%s" % (kind, get_arg(a, "--autocompact"), flags))
    with open(calls, encoding="utf-8") as f:
        nth = sum(1 for line in f if re.match(r"(run|resume) ", line))

    def pick(name):
        values = [v.strip() for v in env(name).split(",")] if env(name) else []
        if kind in ("run", "resume") and nth <= len(values) and values[nth - 1]:
            return float(values[nth - 1])
        return 0.0

    # PK_STREAM_FAULT=1,1: the n-th run or resume call (1 = first) prints some output, then
    # STREAM_FAULT, and goes on working, silent, for PK_LOOP_SECONDS (default 90); only a call
    # nobody stopped writes outlasted.txt, and ends with nothing done. Its pid goes to pids.txt
    # as "fault <pid>". PK_LOG_HOLD=1: the n-th call holds the runner's newest log, sharing
    # only writing, while it prints 200 lines (Windows), then does its work (PLAN.md 1.16).
    def say(text):
        return ('{"type":"assistant","message":{"content":[{"type":"text","text":"' + text + '"}]},'
                '"session_id":"' + sid + '"}')

    if pick("PK_STREAM_FAULT") > 0:
        add_content(os.path.join(fake, "pids.txt"), "fault %d %d" % (os.getpid(), own_start()))
        for part in range(1, 21):
            print(say("Reading part %d of the sources." % part))
        print(STREAM_FAULT)
        sys.stdout.flush()
        time.sleep(float(env("PK_LOOP_SECONDS") or 90))
        add_content(os.path.join(fake, "outlasted.txt"), "%s %d" % (kind, nth))
        return 1
    if pick("PK_LOG_HOLD") > 0:
        held = hold_newest_log()
        add_content(os.path.join(fake, "held.txt"), "%s %d %s" % (kind, nth, "held" if held is not None else "none"))
        for line in range(1, 201):
            print(say("Held line %d." % line))
        sys.stdout.flush()
        if held is not None:
            # Held until the runner has written them all, however far behind it is.
            try:
                wait_for_held_count(held, "Held line 200.", 1)
            finally:
                held.close()

    compactions = int(pick("PK_COMPACT"))
    busy = pick("PK_BUSY")
    if compactions > 0:
        writes = bool(env("PK_COMPACT_WRITE"))
        logged = log_count('"Reading the sources again."') if writes else 0
        for c in range(1, compactions + 1):
            print('{"type":"system","subtype":"compact_boundary","uuid":"' + str(uuid.uuid4()) +
                  '","compact_metadata":{"trigger":"auto","pre_tokens":400123,"post_tokens":21000},'
                  '"session_id":"' + sid + '"}')
            print('{"type":"assistant","message":{"content":[{"type":"text","text":"Reading the sources again."}]},'
                  '"session_id":"' + sid + '"}')
            sys.stdout.flush()
            if writes:
                # After the runner has looked at the tree for this compaction, not before: a
                # process of its own writes faster than the runner reads its lines. The runner
                # logs a line only once it has handled the one before, so the c-th "Reading"
                # line in its log means the c-th compaction has been checked. A fixed sleep was
                # not enough on a loaded machine.
                wait_for_log_count('"Reading the sources again."', logged + c)
                write_piece(c)
        if not writes:
            time.sleep(float(env("PK_LOOP_SECONDS") or 90))
            # Only a call the guard did not stop gets here: tests check this, not the clock.
            add_content(os.path.join(fake, "outlasted.txt"), "%s %d" % (kind, nth))
            print(json.dumps({"type": "result", "subtype": "success", "result": "Still reading.", "session_id": sid},
                             ensure_ascii=False, separators=(",", ":")))
            return 0
    if busy > 0:
        until = time.time() + busy
        writing = env("PK_BUSY_WRITE") == "1"
        reading = '"text":"Reading."'
        logged = log_count(reading)
        printed = tick = 0
        # Writing, it goes on editing past `busy`, with no more lines, until the runner has
        # handled every line it printed: a runner far behind on a loaded machine would otherwise
        # read the last of them with a tree that no longer changes, and count its own delay as
        # the agent's idle time.
        while time.time() < until or (writing and log_count(reading) < logged + printed
                                       and time.time() < until + 120):
            time.sleep(0.5)
            if writing:
                tick += 1
                add_content("draft.txt", "line %d-%d" % (nth, tick))
            if time.time() < until:
                print('{"type":"assistant","message":{"content":[{"type":"text","text":"Reading."}]},"session_id":"' + sid + '"}')
                sys.stdout.flush()
                printed += 1
        if not writing:
            add_content(os.path.join(fake, "outlasted.txt"), "%s %d" % (kind, nth))
            print(json.dumps({"type": "result", "subtype": "success", "result": "Still reading.", "session_id": sid},
                             ensure_ascii=False, separators=(",", ":")))
            return 0

    text = ""
    # A resume of a run that never got to work (its first call met a usage limit) does the
    # run's work: that is what the real conversation would carry on with.
    if kind == "resume" and not os.path.exists("work.txt"):
        kind = "run"
    # PK_ASK=1: the first run stops to ask, with nothing done; whatever answers it carries on.
    if kind == "run" and env("PK_ASK") == "1" and count == 1 and not has_arg(a, "--resume"):
        kind = "ask"

    if kind in ("draft", "draft-fix"):
        text = fake_draft(kind, prompt, fake)
    elif kind == "ask":
        text = ("I stopped before changing anything.\n\n**Question for the owner.** The task's budget and "
                "section 10 contradict each other. Option (a) or option (b)?")
    elif kind == "arbiter":
        decision = env("PK_ARBITER").upper()
        if decision == "ESCALATE":
            text = ("Read the plan.\n\nDECISION: ESCALATE\nThis removes a feature users see; "
                    "the owner must choose. Recommend (b).")
        elif decision == "NONE":
            text = "I have thoughts but no decision."
        elif decision == "TAMPER":
            set_content("arbiter-was-here.txt", "x")
            text = "DECISION: ANSWER\nTake option (a), it is purely internal. Finish, run the gates, commit."
        else:
            text = ("Read the plan and the code.\n\nDECISION: ANSWER\nTake option (a): the plan supports it "
                    "and nothing visible changes. Finish the task, run the gates, commit.")
    elif kind == "run":
        # A sequence of several targets (PLAN.md 4.7): each target other than A.1, on its own
        # branch, gets a work file and a ledger box of its own, so it has something to commit.
        other = branch_target()
        if other and other.lower() != "a.1":
            set_content("work-%s.txt" % other, "work")
            tick_target(other)
            git("add", "-A")
            git("commit", "-q", "-m", "feat: %s" % other)
        else:
            set_content("work.txt", "work")
            tick_a1()
            git("add", "-A")
            git("commit", "-q", "-m", "feat: A.1")
        # PK_FINAL: the final message in place of the usual one, so a test can end it with
        # the LESSONS block it needs (tests/contract/test_lessons.py).
        text = env("PK_FINAL") or "Done.\n\nLESSONS\nNONE"
    elif kind == "resume":
        at = int(env("PK_FIX_AT")) if env("PK_FIX_AT") else 1
        # PK_ASK_ON_FIX=1: the first fix round undoes its commit and stops to ask, as a real
        # one did (M7.2); the next resume, carrying the answer, commits the work again.
        if env("PK_ASK_ON_FIX") == "1":
            if count == 1:
                git("reset", "-q", "--soft", "HEAD~1")
                text = ("I undid my commit.\n\n**Question for the owner.** Fixing finding 1 breaks "
                        "section 10. Option (a) or (b)?")
            else:
                set_content("good.txt", "fixed")
                git("add", "-A")
                git("commit", "-q", "-m", "feat: A.1 with the answer")
                text = "Done with option (a)."
        elif count == at:
            set_content("good.txt", "fixed")
            git("add", "-A")
            git("commit", "-q", "-m", "fix: A.1")
            text = "Fixed it. Finding 1 was real."
        else:
            text = "Tried, could not fix it."
    elif kind == "review":
        if env("PK_TAMPER") == "1":
            set_content("tampered.txt", "x")
        verdicts = list_env("PK_REVIEWS")
        v = verdicts[count - 1] if count <= len(verdicts) else "PASS"
        if v.upper() == "NONE":
            text = "I looked around and have opinions."
        elif v.upper() == "UNMET":
            text = ("Looked at the diff.\n\nDONE WHEN: MET - the setting is stored - work.txt:1\n"
                    "DONE WHEN: NOT MET - the last review is PASS - work.txt:1 says FAIL\n\nVERDICT: PASS")
        else:
            text = "Looked at the diff.\n\nVERDICT: %s\n1. work.txt:1 - the work is wrong - the task says so" % v

    print(json.dumps({"type": "result", "subtype": "success", "result": text, "session_id": sid},
                     ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
