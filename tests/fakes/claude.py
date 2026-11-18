"""
A stand-in for the claude CLI, for tests that drive `phasekit auto` end to end without
spending anything. The Python port of tests/fake-claude/claude.ps1: same environment
variables, same kinds of call, same recorded files, same stdout (tests/README.md).

It speaks the stream-json the runner reads and does, in the current directory, what each
kind of call would do:

  run      (no --resume)       commits the target's work and ticks its ledger box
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
import sys
import uuid

sys.dont_write_bytecode = True  # no __pycache__ left in tests/fakes
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _fake import (add_content, arguments, count_calls, env, get_arg, git, has_arg,  # noqa: E402
                   list_env, read_prompt, set_content, setup_output, tick_a1)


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

    fake = env("PK_FAKE_DIR")
    calls = os.path.join(fake, "calls.txt")
    prompt = read_prompt(a, fake)

    if has_arg(a, "--allowedTools"):
        kind = "arbiter" if re.search(r"You are the ARBITER", prompt, re.IGNORECASE) else "review"
    elif has_arg(a, "--resume"):
        kind = "resume"
    else:
        kind = "run"
    add_content(calls, "%s %s %s" % (kind, get_arg(a, "--model"), get_arg(a, "--effort")))
    add_content(os.path.join(fake, "prompts.txt"), "=== %s\n%s" % (kind, prompt))
    count = count_calls(calls, kind)

    sid = get_arg(a, "--resume") if kind == "resume" else str(uuid.uuid4())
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
    # PK_CLAUDE_LIMIT_KINDS=resume: only those kinds of call meet the limit (a fix round, say).
    spent_kind = kind in [x.lower() for x in list_env("PK_CLAUDE_LIMIT_KINDS")]
    if (env("PK_CLAUDE_LIMIT") == "1" or spent_here or spent_kind) and kind not in ("review", "arbiter"):
        print(init)
        # The real CLI prints this on stderr, which the runner's 2>&1 captures; the pwsh fake
        # writes it to its output, and so does this one.
        print("You've hit your usage limit · resets 9pm (Europe/Rome)")
        return 1
    print(init)

    text = ""
    # A resume of a run that never got to work (its first call met a usage limit) does the
    # run's work: that is what the real conversation would carry on with.
    if kind == "resume" and not os.path.exists("work.txt"):
        kind = "run"
    # PK_ASK=1: the first run stops to ask, with nothing done; whatever answers it carries on.
    if kind == "run" and env("PK_ASK") == "1" and count == 1 and not has_arg(a, "--resume"):
        kind = "ask"

    if kind == "ask":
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
        set_content("work.txt", "work")
        tick_a1()
        git("add", "-A")
        git("commit", "-q", "-m", "feat: A.1")
        text = "Done.\n\nLESSONS\nNONE"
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
        else:
            text = "Looked at the diff.\n\nVERDICT: %s\n1. work.txt:1 - the work is wrong - the task says so" % v

    print(json.dumps({"type": "result", "subtype": "success", "result": text, "session_id": sid},
                     ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
