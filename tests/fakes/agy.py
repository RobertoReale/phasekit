"""
A stand-in for the Antigravity CLI (agy), in the stream-json shape measured against agy
1.5.9: {"event":"init"|"step_update"|"result", ...} with a conversation_id. The Python port
of tests/fake-agy/agy.ps1: same environment variables, same kinds of call, same recorded
files, same stdout (tests/README.md). It does, in the current directory, what each kind of
call would:

  run      (no --conversation, no --mode plan)  commits the target's work, ticks the box
  resume   (--conversation <id>)                creates good.txt and commits it
  review   (--mode plan)                        answers PK_REVIEWS' next verdict
  arbiter  (--mode plan, and the prompt says    answers PK_ARBITER: ANSWER (the default),
            "You are the ARBITER" or asks for   ESCALATE or NONE
            a DECISION)
  fresh    (no --conversation, and the prompt   a hand-over (a fix round on another CLI, a
            says "Why you are taking over")     spent allowance): does the task, commits

PK_AGY_REVIEWS, when set, gives the agy reviewer its own verdicts (else PK_REVIEWS).

PK_AGY_DENY=<n> refuses the first n review (or arbiter) calls the way agy 1.5.11 refuses
a command outside the allow rule: a failed run_command step, a stderr line, and a result
that says SUCCESS with an empty response and a denied_actions entry. A refused call uses
up no verdict.

PK_AGY_LIMIT=1 makes every call fail with a quota error, the way a spent plan would.
Calls go to $PK_FAKE_DIR/calls.txt as "agy-<kind> <model> <mode>", prompts to
prompts.txt, and the --settings JSON to settings.txt.
"""
import json
import os
import re
import sys
import uuid

sys.dont_write_bytecode = True  # no __pycache__ left in tests/fakes
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _fake import (add_content, arguments, count_calls, env, get_arg, git, list_env,  # noqa: E402
                   read_prompt, set_content, setup_output, tick_a1)


def out_event(event):
    print(json.dumps(event, ensure_ascii=False, separators=(",", ":")))


def main():
    setup_output()
    a = arguments()

    # `agy models` (phasekit doctor), in agy 1.5.11's shape: a "Fetching" line, then
    # "<id><tab><label>". PK_AGY_MODELS=a,b replaces the list. Not a call: nothing is recorded.
    if a[:1] == ["models"]:
        ids = list_env("PK_AGY_MODELS") or [
            "gemini-fake", "gemini-flash-fake", "claude-opus-fake", "gemini-4-hydrogen-high", "gemini-4-hydrogen-xhigh",
            "gemini-4-argon-high", "gemini-3.8-flash-medium", "claude-opus-5-5-high"]
        print("Fetching available models...")
        for model_id in ids:
            print("%s\t%s" % (model_id, model_id))
        return 0

    fake = env("PK_FAKE_DIR")
    calls = os.path.join(fake, "calls.txt")
    prompt = read_prompt(a, fake)
    conv = get_arg(a, "--conversation")
    mode = get_arg(a, "--mode")
    model = get_arg(a, "--model")
    if mode.lower() == "plan":
        arbiter = re.search(r"You are the ARBITER|DECISION: ANSWER", prompt, re.IGNORECASE)
        kind = "arbiter" if arbiter else "review"
    elif conv:
        kind = "resume"
    elif re.search(r"Why you are taking over", prompt, re.IGNORECASE):
        kind = "fresh"
    else:
        kind = "run"
    add_content(calls, "agy-%s %s %s" % (kind, model, mode))
    add_content(os.path.join(fake, "prompts.txt"), "=== agy-%s\n%s" % (kind, prompt))
    add_content(os.path.join(fake, "settings.txt"), get_arg(a, "--settings"))
    count = count_calls(calls, "agy-" + kind)

    cid = conv if conv else str(uuid.uuid4())

    if env("PK_AGY_LIMIT") == "1":
        out_event({"event": "result", "result": {
            "conversation_id": cid, "status": "ERROR", "response": "",
            "error": "RESOURCE_EXHAUSTED: weekly quota for Gemini models reached"}})
        sys.stderr.write("error: RESOURCE_EXHAUSTED: weekly quota for Gemini models reached\n")
        return 1

    out_event({"event": "init", "conversation_id": cid, "init": {"model": model, "cwd": os.getcwd()}})
    out_event({"event": "step_update", "step_update": {
        "conversation_id": cid, "step_index": 0, "state": "DONE", "step_type": "user_input"}})

    deny = int(env("PK_AGY_DENY")) if env("PK_AGY_DENY").strip().isdigit() else 0
    if kind in ("review", "arbiter") and count <= deny:
        line = 'Select-String -Path PLAN.md -Pattern "A.1" | Select-Object -First 5'
        why = ('permission check failed for unsandboxed "%s": user denied permission to run command:\n%s'
               % (line, line))
        out_event({"event": "step_update", "step_update": {
            "conversation_id": cid, "step_index": 1, "state": "ERROR", "step_type": "tool",
            "tool_name": "run_command", "tool_info": {
                "name": "run_command", "parameters": {"CommandLine": line},
                "error": {"type": "TOOL_ERROR", "message": why}}}})
        sys.stderr.write('jetski: no output produced - a tool required the "command" permission that '
                         'headless mode cannot prompt for, so it was auto-denied.\n')
        out_event({"event": "result", "result": {
            "conversation_id": cid, "status": "SUCCESS", "response": "", "num_turns": 1,
            "denied_actions": [{"action": "command", "display_name": "Bash"}]}})
        return 0
    count -= deny

    text = ""
    if kind == "run":
        set_content("work.txt", "work")
        tick_a1()
        git("add", "-A")
        git("commit", "-q", "-m", "feat: A.1")
        out_event({"event": "step_update", "step_update": {
            "conversation_id": cid, "step_index": 1, "state": "DONE", "step_type": "tool",
            "tool_name": "run_command", "tool_info": {
                "name": "run_command", "parameters": {"CommandLine": 'git commit -m "feat: A.1"'},
                "output": "Command exited with code 0."}}})
        text = "Done on Antigravity.\n\nLESSONS\nNONE"
    elif kind in ("resume", "fresh"):
        # Taking over may find the task's own work missing (a session cut off by its
        # allowance before it committed): do that part too.
        set_content("work.txt", "work")
        tick_a1()
        set_content("good.txt", "fixed")
        git("add", "-A")
        git("commit", "-q", "-m", "fix: A.1")
        text = "Fixed it on Antigravity."
    elif kind == "review":
        verdicts = list_env("PK_AGY_REVIEWS") if env("PK_AGY_REVIEWS") else list_env("PK_REVIEWS")
        v = verdicts[count - 1] if count <= len(verdicts) else "PASS"
        text = "Read the diff.\n\nVERDICT: %s\n1. work.txt:1 - wrong - the task says so" % v
    elif kind == "arbiter":
        decision = env("PK_ARBITER")
        if decision == "ESCALATE":
            text = ("Read the plan.\n\nDECISION: ESCALATE\nThis removes a feature users see; "
                    "the owner must choose. Recommend (b).")
        elif decision == "NONE":
            text = "I have thoughts but no decision."
        else:
            text = ("Read the plan and the code.\n\nDECISION: ANSWER\nTake option (a): the plan supports "
                    "it and nothing visible changes. Finish the task, run the gates, commit.")

    out_event({"event": "step_update", "step_update": {
        "conversation_id": cid, "step_index": 2, "state": "DONE", "step_type": "agent_response",
        "text_delta": text}})
    out_event({"event": "result", "result": {
        "conversation_id": cid, "status": "SUCCESS", "response": text, "num_turns": 1}})
    return 0


if __name__ == "__main__":
    sys.exit(main())
