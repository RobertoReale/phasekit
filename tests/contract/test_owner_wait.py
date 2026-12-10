"""
The contract of waiting for the owner and of reaching them (the Python version only):

- "escalationTimeoutHours": a question the arbiter leaves to the owner (ESCALATE) waits, with
  the runner alive, instead of ending the sequence. An answer given meanwhile with
  `phasekit reply` is handed to the waiting runner; with none by the deadline the arbiter's
  recommendation is applied and recorded in decisions.md as a default. A DECISION GATE task
  is never decided by default.
- "notifyUrl": every notice is also POSTed to a push service (ntfy's headers), so it reaches
  a phone.

The fake claude asks on its first run (PK_ASK=1) and the arbiter decides as PK_ARBITER says.
The pwsh version has neither setting, so these run under --impl python alone.
"""

from __future__ import annotations

import http.server
import json
import socket
import threading
import time
from pathlib import Path
from typing import ClassVar

import pytest

from conftest import add_plan, contains_in_order, git

pytestmark = pytest.mark.area("review", "sequence")

GATE_SECTION = ("### A.1 - DECISION GATE: the owner's export\n\n**Problem.** Only the owner has the file.\n\n"
                "**Done when.** the file is parsed.")


def python_only(phasekit) -> None:
    if phasekit.impl != "python":
        pytest.skip("waiting for the owner and notifyUrl are the Python version's")


def auto(phasekit, **env):
    return phasekit("auto", env={k: str(v) for k, v in env.items()})


def calls(phasekit) -> list[str]:
    text = phasekit.fake_file("calls.txt")
    return [] if text is None else text.splitlines()


def merged(repo: Path) -> bool:
    return "Merge branch" in git(repo, "log", "main", "--oneline")


def last_prompt(phasekit) -> str:
    return phasekit.fake_file("prompts.txt").split("\n=== ")[-1]


def no_waiting_files(state) -> bool:
    return not any((state.log_dir / f).exists() for f in ("auto-waiting.json", "auto-waiting.txt", "auto-answer.txt"))


# --- the deadline passes -----------------------------------------------------------------

def test_with_no_answer_by_the_deadline_the_recommendation_is_applied(empty_repo, phasekit, state):
    python_only(phasekit)
    add_plan(empty_repo, {"arbiter": True, "escalationTimeoutHours": 0.001}, good=True)
    r = auto(phasekit, PK_ASK=1, PK_ARBITER="ESCALATE")
    assert r.code == 0, r.output
    assert calls(phasekit) == ["run sonnet medium", "arbiter opus high", "resume sonnet medium"]
    assert merged(empty_repo)
    assert state.stopped() is None
    decisions = state.decisions()
    assert "Applied by default: the owner did not answer within 0.001 h" in decisions, decisions
    assert "Recommend (b)." in decisions
    assert "Nobody answered your question within 0.001 h." in last_prompt(phasekit)
    assert contains_in_order(state.journal(), [
        "A.1 : the arbiter leaves it to the owner",
        "A.1 : waiting for the owner until",
        "A.1 : nobody answered in 0.001 h - the arbiter's recommendation is applied (decisions.md)",
    ]), state.journal()
    assert no_waiting_files(state)


def test_a_decision_gate_is_never_decided_by_default(empty_repo, phasekit, state):
    python_only(phasekit)
    add_plan(empty_repo, {"arbiter": True, "escalationTimeoutHours": 0.001}, section=GATE_SECTION, good=True)
    r = auto(phasekit, PK_ASK=1, PK_ARBITER="ESCALATE")
    assert r.code == 1, r.output
    assert calls(phasekit) == ["run sonnet medium", "arbiter opus high"]
    assert not merged(empty_repo)
    assert "--- the arbiter, for the owner ---" in state.stopped()
    assert state.decisions() is None
    assert contains_in_order(state.journal(), [
        "A.1 : waiting for the owner until",
        "A.1 : nobody answered in 0.001 h - a decision gate waits for a person",
    ]), state.journal()
    assert no_waiting_files(state)


def test_without_the_setting_an_escalation_stops_at_once(empty_repo, phasekit, state):
    python_only(phasekit)
    add_plan(empty_repo, {"arbiter": True}, good=True)
    r = auto(phasekit, PK_ASK=1, PK_ARBITER="ESCALATE")
    assert r.code == 1, r.output
    assert not any("waiting for the owner" in line for line in state.journal())


# --- the owner answers while it waits ------------------------------------------------------

# What this checks is that an answer reaches the waiting runner, not how soon it looks: the
# runner looks every 2 s instead of every 30 s (PHASEKIT_TEST_POLL_SECONDS, tests/README.md).
SHORT_POLLS = {"PHASEKIT_TEST_POLL_SECONDS": 2}


def test_an_answer_given_while_it_waits_is_handed_to_the_runner(empty_repo, phasekit, state):
    python_only(phasekit)
    add_plan(empty_repo, {"arbiter": True, "escalationTimeoutHours": 1}, good=True)
    result: dict[str, object] = {}
    runner = threading.Thread(target=lambda: result.update(r=auto(phasekit, PK_ASK=1, PK_ARBITER="ESCALATE",
                                                                  **SHORT_POLLS)))
    runner.start()
    try:
        waiting = state.log_dir / "auto-waiting.json"
        deadline = time.monotonic() + 240
        while not waiting.exists() and runner.is_alive() and time.monotonic() < deadline:
            time.sleep(0.5)
        assert waiting.exists(), "the sequence never started waiting"
        waiting_info = json.loads(waiting.read_text(encoding="utf-8"))
        assert waiting_info["target"] == "A.1"
        assert waiting_info["machine"] == socket.gethostname()
        note = (state.log_dir / "auto-waiting.txt").read_text(encoding="utf-8")
        assert "Recommend (b)." in note and 'phasekit reply A.1 -Text "your answer"' in note, note
        r = phasekit("reply", "A.1", "-Text", "Take option (a); the owner says so.")
        assert r.code == 0, r.output
        assert "  The sequence was waiting for this answer" in r.output, r.output
    finally:
        runner.join(timeout=300)
    done = result["r"]
    assert done.code == 0, done.output
    assert merged(empty_repo)
    assert calls(phasekit) == ["run sonnet medium", "arbiter opus high", "resume sonnet medium"]
    assert "from the owner:\n\nTake option (a); the owner says so." in last_prompt(phasekit)
    decisions = state.decisions()
    assert "**The owner answered:**\n\nTake option (a); the owner says so." in decisions, decisions
    assert no_waiting_files(state)


def test_a_reply_with_nobody_waiting_is_an_ordinary_reply(empty_repo, phasekit, state):
    python_only(phasekit)
    add_plan(empty_repo, {"arbiter": True, "escalationTimeoutHours": 1}, good=True)
    r = phasekit("reply", "A.1", "-Text", "carry on", "-DryRun")
    assert "The sequence was waiting for this answer" not in r.output, r.output


# --- the settings ---------------------------------------------------------------------------

@pytest.mark.parametrize("key, value, message", [
    ("escalationTimeoutHours", "soon",
     "phasekit.json: \"escalationTimeoutHours\" is 'soon'. It must be a number of hours, 0 to stop for a person "
     "at once."),
    ("escalationTimeoutHours", -1,
     "phasekit.json: \"escalationTimeoutHours\" is '-1'. It must be a number of hours, 0 to stop for a person "
     "at once."),
    ("notifyUrl", "ntfy.sh/topic",
     "phasekit.json: \"notifyUrl\" is 'ntfy.sh/topic'. It must be an http:// or https:// address, such as "
     "https://ntfy.sh/<your-topic>."),
])
def test_a_bad_setting_is_refused(empty_repo, phasekit, key, value, message):
    python_only(phasekit)
    add_plan(empty_repo, {key: value})
    r = phasekit("gates")
    assert r.code != 0
    assert message in r.output, r.output


# --- notifyUrl --------------------------------------------------------------------------------

class _Inbox(http.server.BaseHTTPRequestHandler):
    received: ClassVar[list[dict[str, str]]] = []

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("utf-8")
        type(self).received.append({"path": self.path, "title": self.headers.get("Title", ""),
                                    "priority": self.headers.get("Priority", ""), "body": body})
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args) -> None:
        pass


@pytest.fixture
def inbox():
    _Inbox.received = []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Inbox)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/phasekit-test", _Inbox.received
    finally:
        server.shutdown()


def test_a_stop_is_pushed_to_notify_url(empty_repo, phasekit, inbox):
    python_only(phasekit)
    url, received = inbox
    add_plan(empty_repo, {"notifyUrl": url})  # the gate fails: the sequence stops for a person
    r = auto(phasekit)
    assert r.code == 1, r.output
    assert len(received) == 1, received
    assert received[0]["path"] == "/phasekit-test"
    assert received[0]["title"] == "phasekit stopped at A.1"
    assert received[0]["priority"] == "high"
    assert received[0]["body"], received


def test_the_end_of_a_sequence_is_pushed_to_notify_url(empty_repo, phasekit, inbox):
    python_only(phasekit)
    url, received = inbox
    add_plan(empty_repo, {"notifyUrl": url}, good=True)
    r = auto(phasekit)
    assert r.code == 0, r.output
    assert [m["title"] for m in received] == ["phasekit: sequence complete"], received
    assert received[0]["priority"] == "default"


def test_an_unreachable_notify_url_does_not_stop_the_run(empty_repo, phasekit):
    python_only(phasekit)
    add_plan(empty_repo, {"notifyUrl": "http://127.0.0.1:9/nobody-listens"}, good=True)
    r = auto(phasekit)
    assert r.code == 0, r.output
    assert "The notice could not be sent to notifyUrl" in r.output, r.output
