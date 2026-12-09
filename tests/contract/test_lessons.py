"""
The contract of the lessons store and of `phasekit draft` (PLAN.md 2.8).

Mirrors tests/lessons.tests.ps1, which checks the same rules in process: reading the LESSONS
block, the scoring rules, the store on disk, collecting from a log, what the next agent is
told, the settings, and two writers at once. Here every case goes through the command line:

- `phasekit lessons`, `lessons add` and `lessons drop`, and the store they leave
  (.phasekit/logs/lessons.json);
- the LESSONS block an agent ends its final message with, applied after `run`: the Python
  fake ends its final message with PK_FINAL (tests/README.md);
- the limits: `lessonsMax` (the cap on kept lessons) and `lessonsMaxChars` (the budget of the
  prompt's lesson list);
- writers at once, serialised by the lock file lessons.json.lock;
- `phasekit draft -DryRun`: the prompt the interactive session would start with. No pwsh test
  runs draft; the session itself (`claude <prompt>`, interactive) is out of reach.

A lesson's `added` and a retired lesson's `retired` are the real clock's minute, so the store's
seeded lessons carry dates far in the past and the tests never compare a fresh one exactly.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import pytest

from conftest import PhaseKit, add_plan, decode_stdout, guard_fakes, run_bounded, write

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
MINUTE = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d$")

LESSONS = ("lessons", "config")
FROM_A_RUN = ("lessons", "runs", "git", "plan")


def lesson(id: str, score: int, frm: str, added: str, when: str, text: str, evidence: str,
           confirmed: tuple[str, ...] = ()) -> dict:
    return {"id": id, "when": when, "lesson": text, "evidence": evidence, "from": frm,
            "added": added, "score": score, "confirmedBy": list(confirmed), "history": []}


def seed(repo: Path, lessons: list[dict], next_id: int, retired: list[dict] | None = None) -> Path:
    """A lessons.json as phasekit writes it, in the default log directory."""
    path = repo / ".phasekit" / "logs" / "lessons.json"
    store = {"version": 1, "nextId": next_id, "lessons": lessons, "retired": retired or [], "applied": []}
    write(path, json.dumps(store, indent=2) + "\n")
    return path


def by_id(items: list[dict]) -> dict[str, dict]:
    return {x["id"]: x for x in items}


def lesson_lines(output: str) -> list[str]:
    """What a run printed about lessons, in order."""
    return [line for line in output.splitlines() if line.startswith("  lesson")]


# --- lessons, lessons add, lessons drop ------------------------------------------------


@pytest.mark.area(*LESSONS)
def test_lessons_lists_nothing_yet_and_says_lessons_are_off(repo, phasekit, state):
    r = phasekit("lessons")
    assert r.code == 0, r.output
    lines = r.stdout.splitlines()
    assert lines[:3] == ["", '  Lessons are off ("lessons": false in phasekit.json): agents are not told them.',
                         "  No lessons yet."]
    assert lines[3] == ""
    assert lines[4].startswith("  0 kept (cap 30), 0 retired.  ")
    assert Path(lines[4].split("  ")[-1]).resolve() == (state.log_dir / "lessons.json").resolve()
    assert lines[5:] == [""]
    assert state.lessons() is None


@pytest.mark.area(*LESSONS)
def test_lessons_lists_best_first_with_who_confirmed(empty_repo, phasekit, state):
    add_plan(empty_repo, {"lessons": True})
    seed(empty_repo, [
        lesson("L1", 3, "owner", "2026-01-01 09:00", "w1", "l1", "e1", confirmed=("A.2",)),
        lesson("L2", 5, "A.1", "2026-01-02 10:00", "w2", "l2", "e2"),
        lesson("L3", 3, "B.1", "2026-01-03 11:00", "w3", "l3", "e3"),
    ], next_id=5, retired=[dict(lesson("L4", 0, "A.1", "2026-01-01 08:00", "w4", "l4", "e4"),
                                retired="2026-01-05 12:00", why="dropped by hand")])
    r = phasekit("lessons")
    assert r.code == 0, r.output
    lines = r.stdout.splitlines()
    assert lines[:-2] == [
        "",
        "  L2   score 5  from A.1      added 2026-01-02 10:00",
        "       when w2",
        "       l2",
        "       evidence: e2",
        # Equal scores: the newer first.
        "  L3   score 3  from B.1      added 2026-01-03 11:00",
        "       when w3",
        "       l3",
        "       evidence: e3",
        "  L1   score 3  from owner    added 2026-01-01 09:00",
        "       when w1",
        "       l1",
        "       evidence: e1",
        "       confirmed by: A.2",
        "",
    ]
    assert lines[-2].startswith("  3 kept (cap 30), 1 retired.  ")
    assert lines[-1] == ""


@pytest.mark.area(*LESSONS)
def test_lessons_add_starts_a_lesson_from_the_owner_at_score_2(repo, phasekit, state):
    r = phasekit("lessons", "add", "-Text", "  When the suite is slow | run it in the background | Evidence: 218 s  ")
    assert r.code == 0, r.output
    assert r.lines == ["  L1 added"]
    store = state.lessons()
    assert store["version"] == 1 and store["nextId"] == 2 and store["retired"] == []
    assert len(store["applied"]) == 1
    [l1] = store["lessons"]
    assert MINUTE.match(l1.pop("added"))
    assert l1 == {"id": "L1", "when": "the suite is slow", "lesson": "run it in the background",
                  "evidence": "218 s", "from": "owner", "score": 2, "confirmedBy": [], "history": []}

    # The same operation from the same source is applied once: the second add says nothing.
    again = phasekit("lessons", "add", "-Text", "When the suite is slow | run it in the background | Evidence: 218 s")
    assert again.code == 0, again.output
    assert again.stdout.strip() == ""
    assert len(state.lessons()["lessons"]) == 1

    # The same lesson worded alike (case, punctuation) is the one already kept.
    alike = phasekit("lessons", "add", "-Text", "when it is slow | Run it, in the background! | evidence: 300 s")
    assert alike.code == 0, alike.output
    assert alike.lines == ["  L1 already known"]
    assert [x["id"] for x in state.lessons()["lessons"]] == ["L1"]


@pytest.mark.area(*LESSONS)
def test_lessons_add_reads_a_file(repo, phasekit, sandbox, state):
    write(sandbox / "lesson.txt", "when a gate is red | read its log first | evidence: gate.log\n")
    r = phasekit("lessons", "add", "-File", str(sandbox / "lesson.txt"))
    assert r.code == 0, r.output
    assert r.lines == ["  L1 added"]
    assert state.lessons()["lessons"][0]["lesson"] == "read its log first"


@pytest.mark.area(*LESSONS)
@pytest.mark.parametrize("text, why", [
    ("no parts at all", "needs three parts: when <condition> | <lesson> | evidence: <evidence>"),
    ("when a | b", "needs three parts: when <condition> | <lesson> | evidence: <evidence>"),
    ("when  | b | evidence: c", "empty: when"),
    ("when a |  | evidence: ", "empty: lesson, evidence"),
    ("when " + "w" * 201 + " | b | evidence: c", "when over 200 characters"),
    ("when a | " + "l" * 401 + " | evidence: " + "e" * 301, "lesson over 400 characters, evidence over 300 characters"),
])
def test_lessons_add_refuses_a_malformed_lesson(repo, phasekit, state, text, why):
    r = phasekit("lessons", "add", "-Text", text)
    assert r.code == 1, r.output
    assert r.lines == [f"  Not added: {why}"]
    assert state.lessons() is None


@pytest.mark.area(*LESSONS)
def test_the_limits_are_inclusive(repo, phasekit, state):
    r = phasekit("lessons", "add", "-Text", f"when {'w' * 200} | {'l' * 400} | evidence: {'e' * 300}")
    assert r.code == 0, r.output
    assert r.lines == ["  L1 added"]


@pytest.mark.area(*LESSONS)
def test_lessons_add_and_drop_need_their_argument(repo, phasekit, state):
    r = phasekit("lessons", "add")
    assert r.code == 1
    assert 'What lesson? phasekit lessons add -Text "when <condition> | <lesson> | evidence: <what shows it>"' \
        in ANSI.sub("", r.output)
    r = phasekit("lessons", "drop")
    assert r.code == 1
    assert "Which lesson? e.g.  phasekit lessons drop L3" in ANSI.sub("", r.output)
    assert state.lessons() is None


@pytest.mark.area(*LESSONS)
def test_lessons_drop_retires_a_lesson_with_the_reason(repo, phasekit, state):
    seed(repo, [lesson("L1", 2, "owner", "2026-01-01 09:00", "w1", "l1", "e1"),
                lesson("L2", 4, "A.1", "2026-01-02 09:00", "w2", "l2", "e2")], next_id=3)
    r = phasekit("lessons", "drop", "l2", "-Text", "out of date")
    assert r.code == 0, r.output
    assert r.lines == ["  L2 retired."]
    r = phasekit("lessons", "drop", "L1")
    assert r.code == 0, r.output
    assert r.lines == ["  L1 retired."]
    store = state.lessons()
    assert store["lessons"] == [] and store["nextId"] == 3
    l2, l1 = store["retired"]
    assert (l2["id"], l2["why"], l2["score"]) == ("L2", "dropped by hand: out of date", 4)
    assert (l1["id"], l1["why"]) == ("L1", "dropped by hand")
    assert MINUTE.match(l2["retired"]) and MINUTE.match(l1["retired"])

    r = phasekit("lessons", "drop", "l9")
    assert r.code == 1
    assert r.lines == ["  No lesson L9."]


@pytest.mark.area(*LESSONS)
def test_a_store_that_cannot_be_read_is_reported_and_left_untouched(repo, phasekit, state):
    path = state.log_dir / "lessons.json"
    write(path, '{"lessons": [ half a file')
    before = path.read_bytes()

    r = phasekit("lessons")
    assert r.code == 1
    text = ANSI.sub("", r.output)
    assert "lessons.json could not be read (" in text and "); it was left untouched" in text

    r = phasekit("lessons", "add", "-Text", "when a | b | evidence: c")
    assert r.code == 1
    assert "it was left untouched" in ANSI.sub("", r.output)
    r = phasekit("lessons", "drop", "L1")
    assert r.code == 1
    assert "it was left untouched" in ANSI.sub("", r.output)
    assert path.read_bytes() == before


# --- the cap: lessonsMax ---------------------------------------------------------------


@pytest.mark.area(*LESSONS)
def test_over_the_cap_the_lowest_score_and_then_the_oldest_is_retired(empty_repo, phasekit, state):
    add_plan(empty_repo, {"lessonsMax": 2})
    seed(empty_repo, [lesson("L1", 3, "owner", "2026-01-01 09:00", "w1", "l1", "e1"),
                      lesson("L2", 2, "A.1", "2026-01-02 09:00", "w2", "l2", "e2")], next_id=3)
    r = phasekit("lessons", "add", "-Text", "when w3 | l3 | evidence: e3")
    assert r.code == 0, r.output
    assert r.lines == ["  L3 added", "  L2 retired (over the cap)"]
    store = state.lessons()
    assert [x["id"] for x in store["lessons"]] == ["L1", "L3"]
    [l2] = store["retired"]
    assert (l2["id"], l2["why"]) == ("L2", "over the cap of 2")

    listed = phasekit("lessons")
    assert listed.stdout.splitlines()[-2].startswith("  2 kept (cap 2), 1 retired.  ")


# --- a LESSONS block at the end of a run -----------------------------------------------


@pytest.mark.area(*FROM_A_RUN)
def test_a_run_applies_the_lessons_block_of_its_final_message(empty_repo, phasekit, state):
    add_plan(empty_repo, {"lessons": True})
    seed(empty_repo, [
        lesson("L1", 2, "owner", "2026-01-01 09:00", "w1", "l1", "e1"),
        lesson("L2", 2, "owner", "2026-01-01 09:00", "w2", "l2", "e2"),
        lesson("L3", 2, "owner", "2026-01-01 09:00", "w3", "l3", "e3"),
        lesson("L4", 2, "A.0", "2026-01-01 09:00", "w4", "keep the cache warm", "e4"),
    ], next_id=5)
    long = "ADD: when long | " + "x" * 401 + " | evidence: e"
    final = "\n".join([
        "Done.",
        "",
        "LESSONS",
        "- ADD: when the fake runs | it writes work.txt | evidence: tests/fakes/claude.py",
        "- ADD: when another target | Keep the cache warm. | evidence: its log",
        "- CONFIRM L1: it applied",
        "- CONFIRM L1: it applied again",
        "- WRONG L2: the gate says otherwise",
        "- EDIT L3: when x changed | do y now | evidence: z.log",
        "- CONFIRM L5: my own",
        "- CONFIRM L9: gone",
        "- WRONG L3:",
        "- the work went well",
        "- ADD L6: when a | b | evidence: c",
        "- FIX L1: x",
        "- CONFIRM: x",
        "- ADD: only two | parts",
        "- ADD: when | b | evidence: c",
        f"- {long}",
    ])
    r = phasekit("run", "A.1", env={"PK_FINAL": final})
    assert r.code == 0, r.output
    assert lesson_lines(r.stdout) == [
        "  lesson  L5 added",
        "  lesson  L4 added again by A.1 - counted as a confirmation",
        "  lesson  L1 confirmed (score 3)",
        "  lesson  L2 retired as wrong",
        "  lesson  L3 edited",
        "  lesson refused  CONFIRM L5: a target cannot confirm its own lesson",
        "  lesson refused  CONFIRM L9: no such lesson",
        "  lesson refused  'WRONG L3:': WRONG needs the evidence that the lesson is wrong",
        "  lesson refused  'the work went well': not an operation (ADD, CONFIRM, WRONG, EDIT)",
        "  lesson refused  'ADD L6: when a | b | evidence: c': ADD takes no id; phasekit assigns one",
        "  lesson refused  'FIX L1: x': unknown operation 'FIX'",
        "  lesson refused  'CONFIRM: x': CONFIRM needs a lesson id, such as CONFIRM L3",
        "  lesson refused  'ADD: only two | parts': needs three parts: when <condition> | <lesson> | evidence: <evidence>",
        "  lesson refused  'ADD: when | b | evidence: c': empty: when",
        f"  lesson refused  '{long}': lesson over 400 characters",
    ]

    store = state.lessons()
    assert store["nextId"] == 6
    kept = by_id(store["lessons"])
    assert sorted(kept) == ["L1", "L3", "L4", "L5"]
    assert (kept["L1"]["score"], kept["L1"]["confirmedBy"]) == (3, ["A.1"])
    assert (kept["L4"]["score"], kept["L4"]["confirmedBy"], kept["L4"]["lesson"]) == (3, ["A.1"], "keep the cache warm")
    l3 = kept["L3"]
    assert (l3["when"], l3["lesson"], l3["evidence"], l3["score"], l3["from"]) == ("x changed", "do y now", "z.log", 2, "owner")
    [edit] = l3["history"]
    assert edit.endswith(" A.1 EDIT, was: when w3 | l3")
    l5 = kept["L5"]
    assert (l5["from"], l5["score"], l5["when"], l5["lesson"], l5["evidence"]) == \
        ("A.1", 2, "the fake runs", "it writes work.txt", "tests/fakes/claude.py")
    [l2] = store["retired"]
    assert (l2["id"], l2["score"], l2["why"]) == ("L2", 0, "contradicted by A.1: the gate says otherwise")
    assert l2["history"][0].endswith(" A.1 WRONG: the gate says otherwise")


@pytest.mark.area(*FROM_A_RUN)
def test_an_id_after_the_colon_or_several_ids_are_read_as_meant(empty_repo, phasekit, state):
    # Lines a real agent wrote in a fix round, each refused (and the confirmation lost) by the
    # strict format. The Python version reads them as meant; a line with no id is still refused.
    if phasekit.impl != "python":
        pytest.skip("the legacy pwsh version keeps the strict format")
    add_plan(empty_repo, {"lessons": True})
    seed(empty_repo, [lesson(f"L{n}", 2, "owner", "2026-01-01 09:00", f"w{n}", f"l{n}", f"e{n}") for n in range(1, 6)],
         next_id=6)
    final = "\n".join([
        "Done.",
        "",
        "LESSONS",
        "- CONFIRM: L1 (it applied to the fix round too)",
        "- CONFIRM: L2, L3",
        "- CONFIRM L4 and L4",
        "- WRONG: L5 - the gate says otherwise",
        "- CONFIRM: x",
    ])
    r = phasekit("run", "A.1", env={"PK_FINAL": final})
    assert r.code == 0, r.output
    assert lesson_lines(r.stdout) == [
        "  lesson  L1 confirmed (score 3)",
        "  lesson  L2 confirmed (score 3)",
        "  lesson  L3 confirmed (score 3)",
        "  lesson  L4 confirmed (score 3)",
        "  lesson  L5 retired as wrong",
        "  lesson refused  'CONFIRM: x': CONFIRM needs a lesson id, such as CONFIRM L3",
    ], r.output
    kept = by_id(state.lessons()["lessons"])
    assert [kept[i]["confirmedBy"] for i in ("L1", "L2", "L3", "L4")] == [["A.1"]] * 4


@pytest.mark.area(*FROM_A_RUN)
def test_only_the_last_lessons_block_counts(empty_repo, phasekit, state):
    add_plan(empty_repo, {"lessons": True})
    final = "\n".join([
        "The format I was given:",
        "",
        "**LESSONS**",
        "ADD: when quoted | not to be added | evidence: the prompt",
        "",
        "Done.",
        "",
        "## LESSONS",
        "```text",
        "* ADD: when the real block | is the last one | evidence: this test",
        "`CONFIRM L1: it applied`",
        "- NONE",
        "```",
    ])
    r = phasekit("run", "A.1", env={"PK_FINAL": final})
    assert r.code == 0, r.output
    assert lesson_lines(r.stdout) == [
        "  lesson  L1 added",
        "  lesson refused  CONFIRM L1: a target cannot confirm its own lesson",
    ]
    [l1] = state.lessons()["lessons"]
    assert (l1["when"], l1["lesson"], l1["from"]) == ("the real block", "is the last one", "A.1")


@pytest.mark.area(*FROM_A_RUN)
def test_a_lessons_block_of_none_writes_an_empty_store(empty_repo, phasekit, state):
    # The fake's default final message ends with "LESSONS / NONE". The block is found, has no
    # operation, and the store is saved all the same: an empty one, where there was none.
    add_plan(empty_repo, {"lessons": True})
    assert state.lessons() is None
    r = phasekit("run", "A.1")
    assert r.code == 0, r.output
    assert lesson_lines(r.stdout) == []
    store = state.lessons()
    assert store is not None, "a NONE block leaves the store written, empty"
    assert (store["nextId"], store["lessons"], store["retired"], store["applied"]) == (1, [], [], [])


@pytest.mark.area(*FROM_A_RUN)
def test_with_lessons_off_a_run_collects_nothing(repo, phasekit, state):
    r = phasekit("run", "A.1", env={"PK_FINAL": "Done.\n\nLESSONS\nADD: when a | b | evidence: c"})
    assert r.code == 0, r.output
    assert lesson_lines(r.stdout) == []
    assert state.lessons() is None


# --- the prompt's budget: lessonsMaxChars ----------------------------------------------


def told(phasekit) -> list[str]:
    """The lessons the agent of A.1 would be told, as listed in its prompt."""
    r = phasekit("run", "A.1", "-DryRun")
    assert r.code == 0, r.output
    lines = r.stdout.splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith("LESSONS FROM EARLIER TARGETS: "))
    end = next(i for i, l in enumerate(lines) if l.startswith("At the very end of your final message"))
    return lines[start + 1:end]


BEST = "  L1 [score 3, from owner] when the suite is slow: run it in the background (evidence: 218 s)"
NEXT = "  L2 [score 2, from A.1] when w: l (evidence: e)"


def budget_repo(repo: Path, budget: int | None) -> None:
    add_plan(repo, {"lessons": True} if budget is None else {"lessons": True, "lessonsMaxChars": budget})
    seed(repo, [lesson("L2", 2, "A.1", "2026-01-02 09:00", "w", "l", "e"),
                lesson("L1", 3, "owner", "2026-01-01 09:00", "the suite is slow", "run it in the background", "218 s")],
         next_id=3)


@pytest.mark.area("lessons", "prompt", "config")
def test_the_prompt_lists_the_lessons_best_first(empty_repo, phasekit):
    budget_repo(empty_repo, None)
    assert told(phasekit) == [BEST, NEXT]


@pytest.mark.area("lessons", "prompt", "config")
def test_the_prompt_says_none_yet_with_no_lessons(empty_repo, phasekit):
    add_plan(empty_repo, {"lessons": True})
    assert told(phasekit) == ["  (none yet)"]


@pytest.mark.area("lessons", "prompt", "config")
@pytest.mark.parametrize("budget, listed", [
    # Each line counts its length and one newline; the last one needs no newline.
    (len(BEST) + 1 + len(NEXT), [BEST, NEXT]),
    (len(BEST) + len(NEXT), [BEST]),
    (len(BEST), [BEST]),
    # The list stops at the first lesson that does not fit: a shorter one after it is not tried.
    (len(BEST) - 1, ["  (none yet)"]),
])
def test_lessons_max_chars_is_the_budget_of_the_list(empty_repo, phasekit, budget, listed):
    assert len(NEXT) < len(BEST) - 1
    budget_repo(empty_repo, budget)
    assert told(phasekit) == listed


# --- writers at once -------------------------------------------------------------------


@pytest.mark.area(*LESSONS)
def test_writers_at_once_lose_no_lesson(repo, phasekit, state):
    def add(n: int):
        return phasekit("lessons", "add", "-Text", f"when writer {n} runs | it adds lesson {n} | evidence: writer {n}")

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(add, range(4)))
    for r in results:
        assert r.code == 0, r.output
        assert re.fullmatch(r"  L[1-4] added", r.stdout.strip("\n")), r.output
    store = state.lessons()
    assert store["nextId"] == 5
    assert sorted(x["id"] for x in store["lessons"]) == ["L1", "L2", "L3", "L4"]
    assert sorted(x["lesson"] for x in store["lessons"]) == [f"it adds lesson {n}" for n in range(4)]
    assert len(store["applied"]) == 4


@pytest.mark.area(*LESSONS)
def test_a_pwsh_and_a_python_writer_at_once_lose_no_lesson(repo, phasekit, sandbox, state):
    """
    The store is shared by both implementations, so their lock must be one lock: writers of
    both kinds at once leave every lesson, numbered without a gap. Run under either --impl,
    the other implementation is the second writer.
    """
    other = PhaseKit("python" if phasekit.impl == "pwsh" else "pwsh", phasekit.cwd, sandbox)

    def add(n: int):
        writer = phasekit if n % 2 else other
        return writer("lessons", "add", "-Text", f"when writer {n} runs | it adds lesson {n} | evidence: writer {n}")

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(add, range(6)))
    for r in results:
        assert r.code == 0, r.output
        assert re.fullmatch(r"  L[1-6] added", r.stdout.strip("\n")), r.output
    store = state.lessons()
    assert store["nextId"] == 7
    assert sorted(x["id"] for x in store["lessons"]) == [f"L{n}" for n in range(1, 7)]
    assert sorted(x["lesson"] for x in store["lessons"]) == [f"it adds lesson {n}" for n in range(6)]
    assert len(store["applied"]) == 6


@pytest.mark.area(*LESSONS)
def test_a_writer_waits_for_the_lock_pwsh_holds(repo, phasekit, sandbox, state):
    """lessons.json.lock as pwsh holds it ([IO.File]::Open, FileShare.None) also stops a writer."""
    lock = state.log_dir / "lessons.json.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    ready = sandbox / "held.txt"
    script = (f"$s = [IO.File]::Open('{lock}', 'OpenOrCreate', 'ReadWrite', 'None'); "
              f"Set-Content -LiteralPath '{ready}' -Value held; Start-Sleep -Seconds 3; $s.Dispose()")
    holder = subprocess.Popen([shutil.which("pwsh") or "pwsh", "-NoProfile", "-Command", script])
    try:
        deadline = time.monotonic() + 60
        while not ready.exists():
            assert holder.poll() is None and time.monotonic() < deadline, "pwsh did not take the lock"
            time.sleep(0.05)
        started = time.monotonic()
        r = phasekit("lessons", "add", "-Text", "when a | b | evidence: c")
        waited = time.monotonic() - started
    finally:
        holder.wait(timeout=60)
    assert r.code == 0, r.output
    assert r.lines == ["  L1 added"]
    assert waited >= 1.5
    assert [x["id"] for x in state.lessons()["lessons"]] == ["L1"]


class HeldLock:
    """
    lessons.json.lock held by another process, as phasekit holds it: open with no sharing on
    Windows (a byte locked too), an exclusive flock elsewhere (.NET's FileShare.None).
    """

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.file = open(path, "a+b")
        if sys.platform == "win32":
            import msvcrt
            self.file.seek(0)
            msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(self.file.fileno(), fcntl.LOCK_EX)

    def release(self) -> None:
        if self.file.closed:
            return
        if sys.platform == "win32":
            import msvcrt
            self.file.seek(0)
            msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
        self.file.close()


@pytest.mark.area(*LESSONS)
def test_a_writer_waits_for_the_lock(repo, phasekit, state):
    held = HeldLock(state.log_dir / "lessons.json.lock")
    timer = threading.Timer(3, held.release)
    timer.start()
    try:
        started = time.monotonic()
        r = phasekit("lessons", "add", "-Text", "when a | b | evidence: c")
        waited = time.monotonic() - started
    finally:
        timer.cancel()
        held.release()
    assert r.code == 0, r.output
    assert r.lines == ["  L1 added"]
    assert waited >= 2.5
    assert [x["id"] for x in state.lessons()["lessons"]] == ["L1"]


@pytest.mark.area(*LESSONS)
def test_a_lock_held_too_long_fails_the_writer_and_keeps_the_store(repo, phasekit, state):
    path = seed(repo, [lesson("L1", 2, "owner", "2026-01-01 09:00", "w1", "l1", "e1")], next_id=2)
    before = path.read_bytes()
    held = HeldLock(state.log_dir / "lessons.json.lock")
    try:
        started = time.monotonic()
        r = phasekit("lessons", "add", "-Text", "when a | b | evidence: c")
        waited = time.monotonic() - started
    finally:
        held.release()
    assert r.code == 1, r.output
    assert "the lessons file is locked by another process (" in ANSI.sub("", r.output)
    assert waited >= 9
    assert path.read_bytes() == before


# --- draft -DryRun ---------------------------------------------------------------------


def fold(text: str) -> str:
    """LF line endings, dashes as "-": pwsh writes an em dash as "-" in an OEM code page."""
    return text.replace("\r\n", "\n").replace("—", "-").replace("–", "-")


def draft(phasekit, cwd: Path, *args: str) -> tuple[int, str]:
    full_env = phasekit.environment()
    guard_fakes(full_env)
    code, out, _ = run_bounded(phasekit.command + ["draft", "-DryRun", *args], cwd=cwd, env=full_env, timeout=120)
    return code, fold(decode_stdout(phasekit.impl, out))


def expected_draft(text: str, project: Path, seed_text: str, before: date, after: date, impl: str = "python") -> str:
    """
    The prompt as the template makes it: DRAFT.md of the installation the prompt names, its
    placeholders filled, the date the one of the day the command ran.
    """
    installed = re.search(r"^phasekit is installed at: (.+)$", text, re.MULTILINE)
    assert installed, text
    root = installed.group(1)
    template = Path(root, "templates", "DRAFT.md")
    assert template.is_file(), root
    stated = re.search(r"^Project directory: (.+)$", text, re.MULTILINE)
    assert stated and Path(stated.group(1)).resolve() == project.resolve(), text
    today = re.search(r"^Today: (.+)$", text, re.MULTILINE)
    assert today and today.group(1) in {before.isoformat(), after.isoformat()}, text
    cmd = "phasekit" if impl == "python" else f'pwsh -NoProfile -File "{root}/bin/phasekit.ps1"'
    prompt = (fold(template.read_bytes().decode("utf-8"))
              .replace("{{PROJECT}}", stated.group(1)).replace("{{PHASEKIT_CMD}}", cmd)
              .replace("{{PHASEKIT}}", root)
              .replace("{{TODAY}}", today.group(1)).replace("{{SEED}}", seed_text))
    return "\n--- prompt ---\n" + prompt + "\n"


@pytest.mark.area("draft")
def test_draft_dry_run_shows_the_prompt_with_the_seed(phasekit, sandbox):
    project = sandbox / "blank"
    project.mkdir()
    before = date.today()
    code, text = draft(phasekit, project, "-Text", "  a todo app\nfor two people  ")
    after = date.today()
    assert code == 0, text
    seed_text = "\nWhat the person wants, in their own words, to start from:\na todo app\nfor two people\n"
    assert text == expected_draft(text, project, seed_text, before, after, impl=phasekit.impl)
    # Nothing started, nothing written: no plan, no repository, no phasekit.json needed.
    assert phasekit.fake_file("calls.txt") == ""
    assert list(project.iterdir()) == []


@pytest.mark.area("draft")
def test_draft_dry_run_without_text_has_no_seed(phasekit, sandbox):
    project = sandbox / "blank"
    project.mkdir()
    before = date.today()
    code, text = draft(phasekit, project)
    after = date.today()
    assert code == 0, text
    assert text == expected_draft(text, project, "", before, after, impl=phasekit.impl)
    assert "What the person wants" not in text
    assert "{{" not in text.replace("{{TASK}}", "").replace("{{SECTION}}", "")
    if phasekit.impl == "python":
        assert "bin/phasekit.ps1" not in text
        assert "Run `phasekit lint`" in text
    else:
        assert 'bin/phasekit.ps1" lint' in text
    assert phasekit.fake_file("calls.txt") == ""
    assert list(project.iterdir()) == []
