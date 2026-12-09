"""
Contract tests for what keeps a sequence alive (PLAN.md 2.6): pause and resume, the watchdog,
dead sessions, transient failures, orphaned work and its prompt, stale git locks, -Detach with
a follower that ends with the sequence, and the stall guard (stallMinutes), which stops the
silent agent while the runner keeps a working console and carries on.

They mirror tests/resilience.tests.ps1, tests/pause.tests.ps1 and tests/stall.tests.ps1; the
table in tests/README.md maps every scenario there to its test here or elsewhere.

The ways a run goes wrong come from the fake claude (tests/fakes/claude.py): PK_STALL,
PK_CRASH, PK_DEAD_SESSION, PK_TRANSIENT and PK_ORPHAN. Tests that start a detached runner
wait for it to end, and kill whatever is left of it when they fail.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from conftest import ROOT, add_plan, contains_in_order, git, run_bounded, write

pytestmark = pytest.mark.area("sequence", "resilience")

STAMP = r"\d{4}-\d\d-\d\d \d\d:\d\d"
FINISHED = "Every target ran, verified and merged"
WINDOWS = pytest.mark.skipif(os.name != "nt", reason="orphaned work is looked for on Windows only")
DEAD_START = "2020-01-01T00:00:00.0000000+00:00"


def auto(phasekit, *args, **env):
    return phasekit("auto", *args, env={k: str(v) for k, v in env.items()})


def calls(phasekit) -> list[str]:
    text = phasekit.fake_file("calls.txt")
    return [] if not text else text.splitlines()


def kinds(phasekit) -> list[str]:
    return [c.split(" ")[0] for c in calls(phasekit)]


def merged(repo: Path) -> bool:
    return "Merge branch" in git(repo, "log", "main", "--oneline")


def prompt_of(phasekit, kind: str, n: int = 1) -> str:
    return phasekit.fake_file("prompts.txt").split(f"=== {kind}\n")[n].split("\n=== ")[0]


def alive(pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False
    k = ctypes.windll.kernel32
    h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = ctypes.c_ulong()
    ok = k.GetExitCodeProcess(h, ctypes.byref(code))
    k.CloseHandle(h)
    return bool(ok) and code.value == 259  # STILL_ACTIVE


def wait_for(what: str, predicate, timeout: float = 300, step: float = 1) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            pytest.fail(f"waited {timeout:g} s for {what}", pytrace=False)
        time.sleep(step)


def kill(pids) -> None:
    for pid in pids:
        if pid and alive(pid):
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)] if os.name == "nt" else ["kill", "-9", str(pid)],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=False)


def undashed(lines: list[str]) -> list[str]:
    """
    The lines with each em dash as "-": captured on Windows, pwsh writes one either way,
    depending on the console's code page (test_inspect.py matches around it too).
    """
    return [line.replace("—", "-") for line in lines]


def detached_pid(output: str) -> int:
    m = re.search(r"Detached: pid (\d+)\.", output)
    assert m, output
    return int(m.group(1))


def fake_pids(phasekit) -> list[int]:
    return [int(line.split()[1]) for line in phasekit.fake_file("pids.txt").splitlines() if line.strip()]


def pwsh(*command: str) -> str:
    exe = shutil.which("pwsh") or "pwsh"
    return subprocess.run([exe, "-NoProfile", "-Command", *command], capture_output=True, text=True,
                          timeout=120, check=True).stdout.strip()


def set_mark(state, *, pid: int = 999999, pid_start: str = DEAD_START, target: str = "A.1",
             machine: str | None = None, started: str | None = None) -> None:
    """A runner mark as Set-RunnerMark writes it; by default one whose process is gone."""
    mark = {"pid": pid, "pidStart": pid_start,
            "started": started or datetime.now().astimezone().isoformat(),
            "target": target, "machine": machine or socket.gethostname(),
            "config": str(state.repo / "phasekit.json")}
    write(state.log_dir / "auto-running.json", json.dumps(mark, indent=2) + "\n")


def live_mark(state) -> None:
    """A mark naming this very process, which is alive: its start time and host as .NET says them."""
    start, host = pwsh(f"(Get-Process -Id {os.getpid()}).StartTime.ToString('o'); "
                       "[System.Net.Dns]::GetHostName()").splitlines()
    set_mark(state, pid=os.getpid(), pid_start=start, machine=host)


# ===========================================================================
# Pause and resume (pause.tests.ps1)
# ===========================================================================

def test_pause_with_nothing_running_holds_the_sequence(repo, phasekit, state):
    r = phasekit("pause")
    assert r.code == 0, r.output
    assert "  No sequence is running. It is paused anyway, so nothing starts it on its own." in r.lines, r.output
    assert "  Nothing is lost: the branch, the files on disk and the conversation stay as they are." in r.lines
    marker = state.pause()
    assert marker["target"] == "" and marker["command"] == "", marker
    # "since" is the moment, round-trip ISO.
    assert datetime.fromisoformat(re.sub(r"(\.\d{6})\d*", r"\1", marker["since"])) is not None

    r = phasekit("auto")
    assert r.code == 0, r.output
    assert any("This sequence is paused. Nothing starts it until:  phasekit resume" in line for line in r.lines), r.output
    assert calls(phasekit) == []

    r = phasekit("pause")
    assert r.code == 0, r.output
    assert "  Already paused. Nothing restarts it until:  phasekit resume" in r.lines, r.output


def test_resume_without_a_recorded_command_lifts_the_pause_and_says_how_to_start(repo, phasekit, state):
    assert phasekit("pause").code == 0
    r = phasekit("resume")
    assert r.code == 1, r.output
    assert ("  The pause is lifted, but nothing records how this sequence was started. Start it as usual:"
            in r.lines), r.output
    assert state.pause() is None
    assert calls(phasekit) == []


def test_pause_over_a_killed_runner_keeps_the_target_it_died_on(repo, phasekit, state):
    set_mark(state)
    r = phasekit("pause")
    assert r.code == 0, r.output
    assert state.pause()["target"] == "A.1", state.pause()
    assert state.runner() is None
    r = phasekit("pause")
    assert "  Already paused at A.1. Nothing restarts it until:  phasekit resume" in r.lines, r.output


def test_an_unreadable_marker_still_holds_the_sequence(repo, phasekit, state):
    write(state.log_dir / "auto-paused.json", "{ half a file")
    r = phasekit("auto")
    assert r.code == 0, r.output
    assert any("This sequence is paused. Nothing starts it until:  phasekit resume" in line for line in r.lines), r.output
    assert calls(phasekit) == []
    assert "  Already paused. Nothing restarts it until:  phasekit resume" in phasekit("pause").lines


def test_resume_leaves_a_live_runner_alone(repo, phasekit, state):
    live_mark(state)
    r = phasekit("resume")
    assert r.code == 0, r.output
    assert f"  The sequence is already running - process {os.getpid()}, on A.1." in r.lines, r.output
    assert state.runner()["pid"] == os.getpid()


@WINDOWS
def test_pause_stops_a_live_runner_and_its_orphans_and_resume_carries_on(empty_repo, phasekit, state):
    add_plan(empty_repo, {"stallMinutes": 0}, good=True)
    leftovers: list[int] = []
    try:
        r = auto(phasekit, "-Detach", "-NoFollow", PK_STALL="hang", PK_STALL_INIT=1, PK_ORPHAN=1)
        assert r.code == 0, r.output
        runner = detached_pid(r.output)
        leftovers.append(runner)
        wait_for("the orphan to start", lambda: "orphan " in phasekit.fake_file("pids.txt"), 120)
        wait_for("the conversation to be pinned", lambda: bool(list(state.log_dir.glob("phase-A.1.session"))), 60)
        leftovers += fake_pids(phasekit)
        wait_for("the runner's mark", lambda: (state.runner() or {}).get("pid") == runner, 60)

        r = phasekit("pause")
        assert r.code == 0, r.output
        assert f"  Paused at A.1. The runner (process {runner}) and everything it started are stopped." in r.lines, r.output
        assert any(re.fullmatch(r"  Also stopped [1-9]\d* process tree\(s\) it had left running in the background\.", line)
                   for line in r.lines), r.output
        wait_for("the runner, the agent and the orphan to end", lambda: not any(alive(p) for p in leftovers), 60)
        assert state.runner() is None
        assert re.fullmatch(r"\d\d:\d\d:\d\d  PAUSED at A\.1 - phasekit resume carries on", state.journal()[-1]), state.journal()
        marker = state.pause()
        assert marker["target"] == "A.1" and " auto" in marker["command"], marker
        assert not merged(empty_repo)

        r = phasekit("resume")
        assert state.pause() is None
        # Resume waits 40 s for the new runner's mark. On a loaded machine it may come later:
        # then resume says so and exits 1, and the runner carries on all the same.
        m = re.search(r"  Resumed through the command the paused runner was started with - process (\d+), "
                      r"on (A\.1|\(starting\))\.", r.output)
        if m:
            assert r.code == 0, r.output
            leftovers.append(int(m.group(1)))
        else:
            assert r.code == 1, r.output
            assert "  Started through the command the paused runner was started with, but no runner has " \
                   "announced itself yet." in r.lines, r.output

        def ended() -> bool:
            mark = state.runner()
            if mark:
                leftovers.append(int(mark["pid"]))
            return state.finished() is not None or state.stopped() is not None
        wait_for("the resumed sequence to end", ended)
        wait_for("the resumed runner to exit", lambda: not any(alive(p) for p in leftovers), 60)
        assert state.finished() is not None, state.stopped()
        assert merged(empty_repo)
        if phasekit.impl == "python":
            # Stopped before it committed or changed a tracked file, the target still carries on in
            # the conversation the pause stopped (2026-12-07), not in a fresh one.
            assert calls(phasekit)[0].startswith("run ") and calls(phasekit)[1].startswith("resume "), \
                calls(phasekit)
    finally:
        kill(leftovers + fake_pids(phasekit))


def git_runs() -> bool:
    if os.name != "nt":
        return subprocess.run(["pgrep", "-x", "git"], capture_output=True, check=False).returncode == 0
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq git.exe", "/NH"], capture_output=True,
                         text=True, timeout=60, check=False).stdout
    return "git.exe" in out


def test_resume_removes_a_git_lock_left_by_the_stopped_run(repo, phasekit, state):
    lock = repo / ".git" / "index.lock"
    if phasekit.impl == "python":
        # Python calls a lock older than a minute stale whatever git runs on the machine
        # (docs/port-notes.md, 2.6): git holds one for seconds at most.
        assert phasekit("pause").code == 0
        write(lock, "")
        old = time.time() - 5 * 60
        os.utime(lock, (old, old))
        r = phasekit("resume")
        assert "  Removed a .git/index.lock left by the stopped run." in r.lines, r.output
        assert not lock.exists()
        assert state.pause() is None
        return
    # pwsh: only when no git runs anywhere on the machine: Remove-StaleGitLock looks machine-wide
    # (docs/port-notes.md, 2.6). The tests running beside this one make such a moment luck,
    # so try until one lasts long enough; a machine where some git never ends (an editor's
    # hung `git status`) has none at all, and there the case cannot be shown.
    deadline = time.monotonic() + 300
    quiet = False
    while True:
        assert phasekit("pause").code == 0
        write(lock, "")
        while git_runs() and time.monotonic() < deadline:
            time.sleep(1)
        quiet = quiet or not git_runs()
        r = phasekit("resume")
        if "  Removed a .git/index.lock left by the stopped run." in r.lines:
            break
        if time.monotonic() >= deadline:
            if not quiet:
                pytest.skip("a git process ran on this machine throughout, so no lock can be called stale")
            pytest.fail("no resume removed the lock in 300 s, though git was not always running", pytrace=False)
    assert not lock.exists()
    assert state.pause() is None


def test_resume_leaves_a_git_lock_alone_while_a_git_runs(repo, phasekit, state):
    lock = repo / ".git" / "index.lock"
    holder = subprocess.Popen(["git", "hash-object", "--stdin"], cwd=repo, stdin=subprocess.PIPE,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        assert phasekit("pause").code == 0
        write(lock, "")  # a fresh lock: young enough that a running git may own it
        os.utime(lock, None)
        r = phasekit("resume")
        assert "  Removed a .git/index.lock left by the stopped run." not in r.lines, r.output
        assert lock.exists()
    finally:
        holder.communicate(b"", timeout=60)


# ===========================================================================
# The watchdog (resilience.tests.ps1)
# ===========================================================================

def watchdog(phasekit, repo: Path, *extra: str, **env: object):
    """
    One check of the implementation's watchdog: tools/watchdog.ps1 for pwsh, and for Python the
    same parameters through `python -m phasekit.resilience watchdog` (PLAN.md 3.15).
    """
    if phasekit.impl == "pwsh":
        argv = [shutil.which("pwsh") or "pwsh", "-NoProfile", "-File", str(ROOT / "tools" / "watchdog.ps1")]
    else:
        argv = [sys.executable, "-m", "phasekit.resilience", "watchdog"]
    argv += ["-Once", "-Config", str(repo / "phasekit.json"), *extra]
    extra_env = {k: str(v) for k, v in env.items()} if env else None
    code, out, err = run_bounded(argv, cwd=repo, env=phasekit.environment(extra_env), timeout=600)
    return code, (out + err).decode("utf-8", errors="replace").replace("\r\n", "\n")


def recent(*minutes_ago: int) -> list[str]:
    now = datetime.now().astimezone()
    return [(now - timedelta(minutes=m)).isoformat() for m in minutes_ago]


def test_the_watchdog_has_nothing_to_watch_when_no_sequence_runs(repo, phasekit, state):
    code, out = watchdog(phasekit, repo)
    assert code == 0, out
    assert re.search(rf"^{STAMP}  idle: no sequence is running here$", out, re.MULTILINE), out
    assert calls(phasekit) == []
    assert not (state.log_dir / "watchdog.log").exists()


def test_a_deliberate_stop_is_not_a_death_to_the_watchdog(empty_repo, phasekit, state):
    add_plan(empty_repo)  # the gate fails, the sequence stops on purpose and clears its mark
    assert auto(phasekit).code == 1
    assert state.stopped() is not None and state.runner() is None
    code, out = watchdog(phasekit, empty_repo)
    assert re.search(rf"^{STAMP}  idle: no sequence is running here$", out, re.MULTILINE), out
    assert calls(phasekit) == ["run sonnet medium"]


def test_the_watchdog_leaves_a_live_runner_alone(repo, phasekit, state):
    live_mark(state)
    code, out = watchdog(phasekit, repo)
    assert re.search(rf"^{STAMP}  running: process {os.getpid()} is on A\.1$", out, re.MULTILINE), out
    assert state.watchdog() is None


def test_the_watchdog_does_not_restart_another_machines_runner(repo, phasekit, state):
    set_mark(state, machine="other-host")
    code, out = watchdog(phasekit, repo)
    assert re.search(rf"^{STAMP}  elsewhere: the mark belongs to other-host$", out, re.MULTILINE), out
    assert calls(phasekit) == []
    assert state.watchdog() is None


@pytest.mark.parametrize("before, count", [
    ([], 1),                       # a killed runner is restarted
    ([200, 300, 400], 1),          # deaths outside the window are not a pattern
    ([30], 2),                     # a second death still earns a restart
    ([30, 60], 3),                 # and a third
])
def test_the_watchdog_restarts_a_killed_runner(empty_repo, phasekit, state, before, count):
    add_plan(empty_repo, good=True)
    set_mark(state)
    if before:
        write(state.log_dir / "auto-watchdog.json", json.dumps({"restarts": recent(*before)}) + "\n")
    runner = None
    try:
        code, out = watchdog(phasekit, empty_repo, **ALIVE_PAST_THE_START_CHECK)
        assert code == 0, out
        assert "Detached:" in out, out
        runner = detached_pid(out)
        assert re.search(rf"^{STAMP}  restarting: process 999999 was killed while on A\.1$", out, re.MULTILINE), out
        assert len(state.watchdog()["restarts"]) == count, state.watchdog()
        assert re.fullmatch(rf"{STAMP}  restart   process 999999 was killed while on A\.1\n",
                            (state.log_dir / "watchdog.log").read_text(encoding="utf-8-sig")), out
        wait_for("the relaunched runner to end", lambda: not alive(runner))
        assert state.finished() is not None, state.stopped()
        assert state.runner() is None
        assert merged(empty_repo)
    finally:
        mark = state.runner()
        mark_pid = int(mark["pid"]) if mark and isinstance(mark.get("pid"), int) and mark["pid"] != 999999 else None
        kill([runner, mark_pid])


def test_the_watchdog_forwards_saved_targets(empty_repo, phasekit, state):
    two = "\n\n".join(
        f"### A.{n} - Task {n}\n\n**Problem.** Problem {n}.\n\n**Done when.** done {n}."
        for n in (1, 2)
    )
    add_plan(empty_repo, {"autoSequence": ["A.1", "A.2"]}, section=two, good=True)
    plan = empty_repo / "PLAN.md"
    write(plan, plan.read_text(encoding="utf-8").replace(
        "- [ ] A.1 the only task", "- [ ] A.1 first\n- [ ] A.2 second"))
    git(empty_repo, "commit", "-q", "-am", "two targets")
    write(state.log_dir / "auto-targets.txt", "A.1\n")
    set_mark(state, target="A.1")
    runner = None
    try:
        code, out = watchdog(phasekit, empty_repo, **ALIVE_PAST_THE_START_CHECK)
        assert code == 0, out
        assert "Detached:" in out, out
        runner = detached_pid(out)
        wait_for("the targeted relaunch to end", lambda: not alive(runner))
        assert state.finished() is not None, state.stopped()
        assert state.ledger() == {"A.1": True, "A.2": False}, state.ledger()
        assert calls(phasekit) == ["run sonnet medium"]
    finally:
        mark = state.runner()
        mark_pid = int(mark["pid"]) if mark and isinstance(mark.get("pid"), int) and mark["pid"] != 999999 else None
        kill([runner, mark_pid])


def test_the_watchdog_honors_notify_false_when_giving_up(empty_repo, phasekit, state):
    add_plan(empty_repo, {"notify": False})
    set_mark(state)
    write(state.log_dir / "auto-watchdog.json", json.dumps({"restarts": recent(10, 40, 90)}) + "\n")
    code, out = watchdog(phasekit, empty_repo)
    assert code == 0, out
    assert re.search(rf"^{STAMP}  given up: restarted 3 times in the last 180 minutes and it keeps dying$",
                     out, re.MULTILINE), out
    note = state.log_dir / "watchdog-gave-up.txt"
    assert note.exists()
    assert "Last target: A.1" in note.read_text(encoding="utf-8")
    assert "\a" not in out


def test_the_watchdog_pushes_notify_url_when_giving_up_with_notify_false(empty_repo, phasekit, state):
    python_only(phasekit)
    import http.server
    import threading

    received: list[dict[str, str]] = []

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("utf-8")
            received.append({"title": self.headers.get("Title", ""), "priority": self.headers.get("Priority", ""),
                             "body": body})
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/watchdog"
        add_plan(empty_repo, {"notify": False, "notifyUrl": url})
        set_mark(state)
        write(state.log_dir / "auto-watchdog.json", json.dumps({"restarts": recent(10, 40, 90)}) + "\n")
        code, out = watchdog(phasekit, empty_repo)
        assert code == 0, out
        assert len(received) == 1, received
        assert received[0]["title"] == "phasekit: the watchdog gave up"
        assert received[0]["priority"] == "high"
        assert "watchdog-gave-up.txt" in received[0]["body"]
    finally:
        server.shutdown()


def test_the_watchdog_gives_up_on_a_run_that_keeps_dying(repo, phasekit, state):
    set_mark(state)
    write(state.log_dir / "auto-watchdog.json", json.dumps({"restarts": recent(10, 40, 90)}) + "\n")
    # Written once: an existing note is kept, and nobody is notified a second time.
    note = state.log_dir / "watchdog-gave-up.txt"
    write(note, "already given up\n")
    code, out = watchdog(phasekit, repo)
    assert code == 0, out
    assert re.search(rf"^{STAMP}  given up: restarted 3 times in the last 180 minutes and it keeps dying$",
                     out, re.MULTILINE), out
    assert note.read_text(encoding="utf-8") == "already given up\n"
    assert "given-up  restarted 3 times" in (state.log_dir / "watchdog.log").read_text(encoding="utf-8-sig")
    assert len(state.watchdog()["restarts"]) == 3
    assert state.runner()["pid"] == 999999  # kept, for whoever comes back
    assert calls(phasekit) == []


# ===========================================================================
# Registering the logon task and the watchdog: the Python port's dry run (PLAN.md 3.15)
# ===========================================================================
#
# Registration is tested through -DryRun only, which prints what would be registered: never by
# registering a real task. pwsh's scripts have no dry run (they register for real, on Windows
# only), so these run under --impl python alone. Each test names its own task, so not even a
# lookup can meet a real one.

def python_only(phasekit) -> None:
    if phasekit.impl != "python":
        pytest.skip("the dry run of a registration is the Python port's; pwsh's scripts register for real")


def resilience_tool(phasekit, *args: str, home: Path | None = None, timeout: float = 300):
    env = {"HOME": str(home), "XDG_CONFIG_HOME": str(home / ".config")} if home else None
    argv = [sys.executable, "-m", "phasekit.resilience", *args]
    code, out, err = run_bounded(argv, cwd=phasekit.cwd, env=phasekit.environment(env), timeout=timeout)
    return code, (out + err).decode("utf-8", errors="replace").replace("\r\n", "\n")


def task_name(tmp_path: Path) -> str:
    return "phasekit-contract-" + re.sub(r"[^\w-]", "", tmp_path.name)[-20:]


def no_such_task(name: str) -> bool:
    if os.name != "nt":
        return True
    return subprocess.run(["schtasks", "/Query", "/TN", name], capture_output=True, check=False).returncode != 0


def test_the_logon_task_on_windows_is_printed_not_registered(repo, phasekit, state, tmp_path):
    python_only(phasekit)
    name = task_name(tmp_path)
    config = str((repo / "phasekit.json").resolve())
    code, out = resilience_tool(phasekit, "resume-at-logon", "-Install", "-Push", "-Config", config,
                                "-TaskName", name, "-DryRun", "-Platform", "windows")
    assert code == 0, out
    assert f"Dry run: nothing is registered. Registering {name} (Windows Task Scheduler) would:" in out, out
    assert f"run   schtasks /Create /TN {name} /XML {{xml}} /F" in out, out
    block = out.split("hand Task Scheduler this definition:\n\n", 1)[1].split("\n\n  run ", 1)[0]
    import xml.etree.ElementTree as ET
    ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
    task = ET.fromstring("\n".join(line[4:] for line in block.splitlines()).replace(' encoding="UTF-16"', ""))
    assert task.find("t:Triggers/t:LogonTrigger/t:Delay", ns).text == "PT2M"
    assert task.find("t:Principals/t:Principal/t:LogonType", ns).text == "InteractiveToken"
    assert task.find("t:Settings/t:ExecutionTimeLimit", ns).text == "PT0S"
    assert task.find("t:Settings/t:MultipleInstancesPolicy", ns).text == "IgnoreNew"
    assert task.find("t:Settings/t:DisallowStartIfOnBatteries", ns).text == "false"
    arguments = task.find("t:Actions/t:Exec/t:Arguments", ns).text
    done = str(state.log_dir / "auto-finished.txt")
    assert arguments.startswith("-m phasekit.resilience resume-at-logon -Run -Done "), arguments
    assert subprocess.list2cmdline([done]) in arguments, arguments
    assert subprocess.list2cmdline([config]) in arguments, arguments
    assert arguments.endswith(" -Push"), arguments
    # The trigger waits the delay; the command must not wait it a second time.
    assert "-DelayMinutes" not in arguments, arguments
    assert "Registered" not in out
    assert no_such_task(name)


def test_the_logon_agent_on_macos_is_printed_not_written(repo, phasekit, tmp_path):
    python_only(phasekit)
    name = task_name(tmp_path)
    home = tmp_path / "home-mac"
    code, out = resilience_tool(phasekit, "resume-at-logon", "-Install", "-Config", str(repo / "phasekit.json"),
                                "-TaskName", name, "-DelayMinutes", "3", "-DryRun", "-Platform", "macos", home=home)
    assert code == 0, out
    assert f"Registering {name} (a launchd agent) would:" in out, out
    assert f"{name}.plist:" in out, out
    for text in (f"<string>{name}</string>", "<key>RunAtLoad</key>", "<key>AbandonProcessGroup</key>",
                 "<string>resume-at-logon</string>", "<string>-Run</string>", "<string>-DelayMinutes</string>",
                 "<string>3</string>", "<key>PATH</key>"):
        assert text in out, (text, out)
    assert "<string>-Push</string>" not in out
    assert "  run " not in out  # written for the next logon, not loaded now
    assert not home.exists()


def test_the_logon_unit_on_linux_is_printed_not_written(repo, phasekit, tmp_path):
    python_only(phasekit)
    name = task_name(tmp_path)
    home = tmp_path / "home-linux"
    code, out = resilience_tool(phasekit, "resume-at-logon", "-Install", "-Push", "-Config", str(repo / "phasekit.json"),
                                "-TaskName", name, "-DryRun", "-Platform", "linux", home=home)
    assert code == 0, out
    assert f"Registering {name} (a systemd user unit) would:" in out, out
    assert f"{name}.service:" in out, out
    for text in ("    Type=simple", "    KillMode=process", "    WantedBy=default.target", "    Environment=",
                 "-m phasekit.resilience resume-at-logon -Run -Done ", " -Push -DelayMinutes 2",
                 "run   systemctl --user daemon-reload", f"run   systemctl --user enable {name}.service"):
        assert text in out, (text, out)
    assert not home.exists()


def test_the_watchdog_task_is_printed_not_registered(repo, phasekit, tmp_path):
    python_only(phasekit)
    name = task_name(tmp_path)
    code, out = resilience_tool(phasekit, "watchdog", "-Install", "-Config", str(repo / "phasekit.json"),
                                "-TaskName", name, "-EveryMinutes", "20", "-DryRun", "-Platform", "windows")
    assert code == 0, out
    assert f"Registering {name} (Windows Task Scheduler) would:" in out, out
    for text in ("<Interval>PT20M</Interval>", "<Duration>P3650D</Duration>",
                 "<ExecutionTimeLimit>PT10M</ExecutionTimeLimit>",
                 "-m phasekit.resilience watchdog -Once -MaxRestarts 3 -WindowMinutes 180 -Config "):
        assert text in out, (text, out)
    assert no_such_task(name)


def test_the_watchdog_off_windows_points_at_cron_as_the_script_does(repo, phasekit, tmp_path):
    python_only(phasekit)
    code, out = resilience_tool(phasekit, "watchdog", "-Install", "-Config", str(repo / "phasekit.json"),
                                "-TaskName", task_name(tmp_path), "-DryRun", "-Platform", "linux")
    assert code == 1, out
    assert "Registering the check is Task Scheduler here, and this is not Windows." in out, out
    assert "*/15 * * * *" in out and "-m phasekit.resilience watchdog -Once -Config <config>" in out, out


def test_another_platform_is_for_a_dry_run_only(repo, phasekit, tmp_path):
    python_only(phasekit)
    other = "linux" if os.name == "nt" else "windows"
    code, out = resilience_tool(phasekit, "resume-at-logon", "-Install", "-Config", str(repo / "phasekit.json"),
                                "-TaskName", task_name(tmp_path), "-Platform", other)
    assert code == 1, out
    assert f"-Platform {other} is for a dry run only" in out, out
    assert no_such_task(task_name(tmp_path))


def test_the_logon_run_does_nothing_once_the_sequence_has_finished(repo, phasekit, state):
    python_only(phasekit)
    done = state.log_dir / "auto-finished.txt"
    write(done, "finished\n")
    # No -DelayMinutes, as the Windows task runs it: no wait at all. The bound is far below the
    # 2-minute default of -Install, which a wait here would sit out.
    code, out = resilience_tool(phasekit, "resume-at-logon", "-Run", "-Done", str(done), "-Config",
                                str(repo / "phasekit.json"), timeout=90)
    assert code == 0, out
    assert "Detached:" not in out
    assert calls(phasekit) == [] and state.runner() is None


def logon_dry_run(phasekit, repo: Path, state) -> str:
    code, out = resilience_tool(phasekit, "resume-at-logon", "-Run", "-Done", str(state.log_dir / "auto-finished.txt"),
                                "-Config", str(repo / "phasekit.json"), "-DryRun", timeout=90)
    assert code == 0, out
    assert "Detached:" not in out
    assert calls(phasekit) == [] and state.runner() is None
    return out


def test_the_logon_run_carries_on_the_targets_the_sequence_was_started_with(repo, phasekit, state):
    python_only(phasekit)
    write(state.log_dir / "auto-targets.txt", "A.1,A.2\n")
    out = logon_dry_run(phasekit, repo, state)
    assert "  Dry run: nothing starts. The logon task would run:" in out, out
    assert "    phasekit auto -Targets A.1,A.2 -Detach -NoFollow -Config " in out, out


def test_the_logon_run_walks_the_whole_sequence_when_no_list_was_given(repo, phasekit, state):
    python_only(phasekit)
    out = logon_dry_run(phasekit, repo, state)
    assert "    phasekit auto -Detach -NoFollow -Config " in out, out


def test_auto_remembers_its_targets_for_a_relaunch(empty_repo, phasekit, state):
    python_only(phasekit)
    add_plan(empty_repo, good=True)
    r = auto(phasekit, "-Targets", "A.1")
    assert r.code == 0, r.output
    assert (state.log_dir / "auto-targets.txt").read_text(encoding="utf-8") == "A.1\n"
    # The whole sequence next time: the list is gone, so a relaunch walks it all.
    r = auto(phasekit)
    assert r.code == 0, r.output
    assert not (state.log_dir / "auto-targets.txt").exists()


def test_resume_at_logon_has_auto_register_the_logon_task(empty_repo, phasekit, state):
    python_only(phasekit)
    add_plan(empty_repo, {"resumeAtLogon": True}, good=True)
    r = auto(phasekit, "-DryRun")
    assert "  Dry run: nothing is registered. resumeAtLogon: registering phasekit-resume" in r.output, r.output
    # The registration of this platform: one argument string on Windows and Linux, one
    # <string> per argument in macOS's plist, so the arguments are looked for one by one.
    registration = r.output.split("resumeAtLogon: registering phasekit-resume", 1)[1]
    for arg in ("resume-at-logon", "-Run", "-Done", "-Config"):
        assert arg in registration, r.output
    assert "resumeAtLogon: phasekit-resume registered" not in r.output, r.output
    # A dry run leaves the relaunch list alone.
    assert not (state.log_dir / "auto-targets.txt").exists()


def test_each_project_registers_its_own_logon_task(empty_repo, phasekit):
    python_only(phasekit)
    add_plan(empty_repo, {"resumeAtLogon": True}, good=True)
    r = auto(phasekit, "-DryRun")
    # Named after the project's folder and its config, so two projects keep a task each.
    folder = re.sub(r"[^a-z0-9]+", "-", empty_repo.name.lower()).strip("-")
    m = re.search(r"resumeAtLogon: registering (phasekit-resume-\S+)", r.output)
    assert m, r.output
    assert re.fullmatch(rf"phasekit-resume-{re.escape(folder)}-[0-9a-f]{{6}}", m.group(1).rstrip(" (:")), m.group(1)
    # The same project, the same name: registering again replaces its own task, nobody else's.
    again = re.search(r"resumeAtLogon: registering (phasekit-resume-\S+)", auto(phasekit, "-DryRun").output)
    assert again and again.group(1) == m.group(1)


def test_without_resume_at_logon_auto_registers_nothing(empty_repo, phasekit):
    python_only(phasekit)
    add_plan(empty_repo, good=True)
    r = auto(phasekit, "-DryRun")
    assert "resumeAtLogon" not in r.output, r.output


KEPT_AWAKE = "  keepAwake: the machine will not go to sleep on its own while this sequence runs."
NOT_KEPT_AWAKE = "  keepAwake: this machine could not be kept awake; the sequence runs, but a sleep pauses it."


def test_keep_awake_holds_off_idle_sleep_while_the_sequence_runs(empty_repo, phasekit):
    python_only(phasekit)
    add_plan(empty_repo, {"keepAwake": True}, good=True)
    r = auto(phasekit)
    assert r.code == 0, r.output
    # Held where the platform lets it (a CI machine without systemd-inhibit does not): one line
    # either way, and the sequence runs.
    assert KEPT_AWAKE in r.lines or NOT_KEPT_AWAKE in r.lines, r.output
    assert "Sequence complete." in r.output, r.output


def test_keep_awake_in_a_dry_run_leaves_the_machine_alone(empty_repo, phasekit):
    python_only(phasekit)
    add_plan(empty_repo, {"keepAwake": True}, good=True)
    r = auto(phasekit, "-DryRun")
    assert "  keepAwake: dry run, the machine is left as it is." in r.lines, r.output


def test_without_keep_awake_auto_leaves_sleep_alone(empty_repo, phasekit):
    python_only(phasekit)
    add_plan(empty_repo, good=True)
    r = auto(phasekit)
    assert "keepAwake" not in r.output, r.output


# ===========================================================================
# The stall guard (stall.tests.ps1)
# ===========================================================================

def test_a_silent_agent_is_stopped_and_its_conversation_resumed(empty_repo, phasekit, state):
    add_plan(empty_repo, {"stallMinutes": 0.25}, good=True)
    r = auto(phasekit, PK_STALL="hang")
    assert r.code == 0, r.output
    assert kinds(phasekit) == ["run", "resume"], calls(phasekit)
    # Stopped, not waited out: the resume starts long before the 300 s hang would have ended.
    times = [float(line.split()[1]) for line in phasekit.fake_file("times.txt").splitlines()]
    assert times[1] - times[0] < 120, times
    logs = "".join((state.log_dir / name).read_text(encoding="utf-8", errors="replace")
                   for name in state.logs("phase", "A.1"))
    assert "Resuming the same conversation after the stall" in r.output + logs, r.output
    assert merged(empty_repo)


def test_an_agent_that_keeps_talking_is_left_alone(empty_repo, phasekit, state):
    # 30 s of a line a second against a 15 s limit: silence never lasts long enough, even on
    # a loaded machine, and the talk outlasts the limit.
    add_plan(empty_repo, {"stallMinutes": 0.25}, good=True)
    r = auto(phasekit, PK_STALL="talk", PK_STALL_SECONDS=30)
    assert r.code == 0, r.output
    assert kinds(phasekit) == ["run"], r.output
    assert merged(empty_repo)


def test_an_idle_agent_waiting_on_background_tasks_is_caught_in_a_fifth_of_the_time(empty_repo, phasekit, state):
    add_plan(empty_repo, {"stallMinutes": 1}, good=True)  # 60 s, a fifth of it 12 s
    r = auto(phasekit, PK_STALL="idle")
    assert r.code == 0, r.output
    assert kinds(phasekit) == ["run", "resume"], calls(phasekit)
    times = [float(line.split()[1]) for line in phasekit.fake_file("times.txt").splitlines()]
    assert times[1] - times[0] < 40, times  # well short of the minute, on a loaded machine too
    assert merged(empty_repo)


def test_stall_minutes_0_waits_for_the_agent_as_before(empty_repo, phasekit, state):
    add_plan(empty_repo, {"stallMinutes": 0}, good=True)
    r = auto(phasekit, PK_STALL="hang", PK_STALL_SECONDS=8)
    assert r.code == 0, r.output
    assert kinds(phasekit) == ["run"], calls(phasekit)
    assert merged(empty_repo)


def test_a_detached_runner_survives_the_guard_and_carries_on(empty_repo, phasekit, state):
    # The guard stops the agent only: the runner keeps its console, so git and the gates
    # still start, the target merges and the sequence finishes (1.13).
    add_plan(empty_repo, {"stallMinutes": 0.25}, good=True)
    runner = None
    try:
        r = auto(phasekit, "-Detach", "-NoFollow", PK_STALL="hang")
        assert r.code == 0, r.output
        runner = detached_pid(r.output)
        wait_for("the detached runner to end", lambda: not alive(runner))
        assert kinds(phasekit) == ["run", "resume"], calls(phasekit)
        assert state.finished() is not None, state.stopped()
        assert state.stopped() is None
        assert state.runner() is None
        assert merged(empty_repo)
    finally:
        kill([runner])


@pytest.mark.skipif(os.name != "nt", reason="a console host is a Windows process")
def test_a_runner_that_lost_its_console_stops_and_keeps_its_mark(empty_repo, phasekit, state):
    # The fake stops the detached runner's console hosts, the way the guard used to, and
    # hangs: the guard stops it, and the runner, unable to start git, says so and leaves its
    # mark for the watchdog to restart it. -Config puts the repository on the runner's
    # command line, which the fake checks before it touches anything.
    add_plan(empty_repo, {"stallMinutes": 0.25}, good=True)
    runner = None
    try:
        r = auto(phasekit, "-Config", empty_repo / "phasekit.json", "-Detach", "-NoFollow",
                 PK_STALL="killhost", PK_STALL_SECONDS=90)
        assert r.code == 0, r.output
        runner = detached_pid(r.output)
        wait_for("the detached runner to end", lambda: not alive(runner))
        hosts = phasekit.fake_file("hosts.txt").splitlines()
        assert not [h for h in hosts if h.startswith("refused")], hosts
        assert f"runner {runner}" in hosts, hosts
        assert [h for h in hosts if h.startswith("killed ")], hosts
        assert state.stopped() is not None, state.finished()
        stop = " ".join(state.stopped().split())
        assert "can no longer start native commands" in stop, stop
        assert "could not start" not in stop, stop
        assert state.runner() is not None
        assert not merged(empty_repo)
    finally:
        kill([runner])


# ===========================================================================
# Crashes, dead sessions, dropped connections, orphaned work (resilience.tests.ps1)
# ===========================================================================

def test_a_crash_with_no_diagnosis_gets_one_resume(empty_repo, phasekit, state):
    add_plan(empty_repo, good=True)
    r = auto(phasekit, PK_CRASH=1)
    assert r.code == 0, r.output
    assert "  A.1 ended non-zero with no network error in the log - one resume, then I stop." in undashed(r.lines), r.output
    assert kinds(phasekit) == ["run", "resume"], calls(phasekit)
    assert merged(empty_repo)


def test_a_session_id_with_a_gateway_status_in_it_is_no_network_error(empty_repo, phasekit, state):
    # The id the log names ends up in its last lines: "4503" in it is not an HTTP 503.
    add_plan(empty_repo, good=True)
    r = auto(phasekit, PK_CRASH=1, PK_SESSION_ID="fed2c591-4503-4e00-bc21-41c01259a229")
    assert r.code == 0, r.output
    assert "  A.1 ended non-zero with no network error in the log - one resume, then I stop." in undashed(r.lines), r.output
    assert not any("hit a network error" in line for line in r.lines), r.output


def test_a_gateway_status_is_still_a_network_error(empty_repo, phasekit, state):
    # A 503 on its own is the network: waited out and resumed, never "no network error".
    add_plan(empty_repo, good=True)
    r = auto(phasekit, PK_TRANSIENT="upstream returned 503 Service Unavailable")
    assert r.code == 0, r.output
    assert not any("no network error in the log" in line for line in r.lines), r.output
    assert kinds(phasekit) == ["run", "resume"], calls(phasekit)
    assert merged(empty_repo)


def test_a_dead_session_drops_the_pin_and_a_fresh_session_finishes_the_work(empty_repo, phasekit, state):
    add_plan(empty_repo, good=True)
    r = auto(phasekit, PK_CRASH="dirty", PK_DEAD_SESSION=1)
    assert r.code == 0, r.output
    assert contains_in_order(r.lines, [
        "  A.1's pinned session no longer exists - retrying cannot bring it back.",
        "  Dropping the pin and judging the branch on what is committed to it.",
        "  A.1 ended without committing and its conversation is gone - a fresh session finishes it.",
    ]), r.output
    assert kinds(phasekit) == ["run", "resume", "run"], calls(phasekit)
    assert contains_in_order(state.journal(), [
        "A.1 : pinned session gone - judging the branch instead",
        "A.1 : ended without committing - finish",
        "A.1 : merged",
    ], lambda line, want: line.endswith("  " + want)), state.journal()
    assert merged(empty_repo)

    # The orphaned-work prompt: what the fresh session is told about the work it inherits.
    prompt = " ".join(prompt_of(phasekit, "run", 2).split())  # the prompt is wrapped
    for text in ("An earlier attempt at A.1 ended without committing, and its conversation is gone",
                 "Read the diff", "as a reviewer, not as its author", "you are not obliged to keep it",
                 "FOREGROUND", "tick the A.1 row in the", "CHECK FIRST step asks for a clean working tree"):
        assert text in prompt, (text, prompt)
    assert "PLAN.md" in prompt
    assert prompt.endswith(" ".join(prompt_of(phasekit, "run", 1).split())), prompt  # the task prompt, unchanged


def test_a_dropped_connection_is_waited_out_and_resumed(empty_repo, phasekit, state):
    add_plan(empty_repo, good=True)
    r = auto(phasekit, PK_TRANSIENT="API Error: Connection error.")
    assert r.code == 0, r.output
    assert any(re.search(r"Connection dropped\. Waiting 1 min, resuming at ~(?:\d\d/\d\d/\d{4} )?\d\d:\d\d \(attempt 1 of \d+\)\.", line)
               for line in r.lines), r.output
    assert kinds(phasekit) == ["run", "resume"], calls(phasekit)
    assert merged(empty_repo)


def test_a_network_error_the_run_gave_up_on_is_resumed_by_the_sequence(empty_repo, phasekit, state):
    add_plan(empty_repo, good=True)
    r = auto(phasekit, PK_TRANSIENT="API Error: stream stalled mid-stream")
    assert r.code == 0, r.output
    assert "  A.1 hit a network error - resuming in 2 min (attempt 1 of 5)." in undashed(r.lines), r.output
    assert kinds(phasekit) == ["run", "resume"], calls(phasekit)
    assert merged(empty_repo)


# ===========================================================================
# -Detach with a follower, and reading a log back (resilience.tests.ps1)
# ===========================================================================

# -Detach checks the runner 3 s after it starts and calls one that has already exited a failed
# start. A fake sequence can end inside those 3 s on an idle machine, so the first run talks for
# 6 s (a status line a second: no stall) and the runner is alive when the check comes.
ALIVE_PAST_THE_START_CHECK = {"PK_STALL": "talk", "PK_STALL_SECONDS": 6}


def test_detach_follows_the_run_and_ends_with_the_sequence(empty_repo, phasekit, state):
    add_plan(empty_repo, good=True)
    r = auto(phasekit, "-Detach", **ALIVE_PAST_THE_START_CHECK)
    assert r.code == 0, r.output
    assert contains_in_order(r.lines, [
        "Detached: pid",
        "  Following the run. Ctrl+C stops the following, not the run.",
        FINISHED,
    ], lambda line, want: want in line), r.output
    assert merged(empty_repo)
    assert state.runner() is None


def test_detach_follows_a_stop_to_its_note_and_exits_1(empty_repo, phasekit, state):
    add_plan(empty_repo)
    r = auto(phasekit, "-Detach", **ALIVE_PAST_THE_START_CHECK)
    assert r.code == 1, r.output
    assert "Following the run. Ctrl+C stops the following, not the run." in r.output
    assert "1 gate(s) failing on the branch: good (exit 1)" in r.output, r.output
    assert state.stopped() is not None


def test_logs_dates_a_finished_run_by_the_log_and_says_done(repo, phasekit, state):
    old = "2020-01-02T03:04:05.000Z"
    stamped = datetime.fromisoformat(old.replace("Z", "+00:00")).astimezone().strftime("%H:%M:%S")
    write(state.log_dir / "phase-A.1-20200102-030405.log",
          '{"type":"assistant","timestamp":"' + old + '","message":{"content":[{"type":"text","text":"working"}]}}\n'
          '{"type":"result","subtype":"success","is_error":false,"num_turns":7}\n')
    r = phasekit("logs")
    assert r.code == 0, r.output
    assert f"{stamped}  DONE" in r.output, r.output
    assert "turns=7" in r.output


def test_logs_shows_a_dead_session_as_failed_with_its_error(repo, phasekit, state):
    write(state.log_dir / "phase-A.1-20200102-030405.log",
          "No conversation found with session ID: cbb679d3\n"
          '{"type":"result","subtype":"error_during_execution","is_error":true,"num_turns":0,'
          '"errors":["No conversation found with session ID: cbb679d3"]}\n')
    r = phasekit("logs")
    assert r.code == 0, r.output
    assert "DONE" not in r.output, r.output
    assert "FAILED" in r.output
    assert "error_during_execution" in r.output
    assert "No conversation found" in r.output


def test_overlapping_auto_refuses_without_disturbing_live_runner_journal_or_mark(empty_repo, phasekit, state):
    python_only(phasekit)
    add_plan(empty_repo, {"stallMinutes": 0}, good=True)
    leftovers: list[int] = []
    try:
        first = auto(phasekit, "-Detach", "-NoFollow", PK_STALL="talk", PK_STALL_SECONDS=12)
        assert first.code == 0, first.output
        runner = detached_pid(first.output)
        leftovers.append(runner)
        wait_for(
            "the first runner's mark and journal",
            lambda: (state.runner() or {}).get("pid") == runner
            and (state.runner() or {}).get("target") == "A.1"
            and bool(state.journal()),
            60,
        )
        mark_before = (state.log_dir / "auto-running.json").read_text(encoding="utf-8")
        journal_before = state.journal()
        assert journal_before is not None

        second = auto(phasekit)
        assert second.code == 1, second.output
        assert f"A sequence is already running here - process {runner}" in second.output, second.output
        assert (state.log_dir / "auto-running.json").read_text(encoding="utf-8") == mark_before
        journal_after = state.journal()
        assert journal_after is not None
        assert journal_after[:len(journal_before)] == journal_before

        wait_for("the first runner to end", lambda: not alive(runner))
        assert state.finished() is not None, state.stopped()
        assert merged(empty_repo)
    finally:
        kill(leftovers + fake_pids(phasekit))


def test_force_detach_and_pause_resume_preserve_spaces_in_config_path(empty_repo, phasekit, state, sandbox):
    python_only(phasekit)
    add_plan(empty_repo, {"stallMinutes": 0}, good=True)
    spaced_dir = empty_repo / "sub dir with spaces"
    spaced_dir.mkdir()
    cfg = json.loads((empty_repo / "phasekit.json").read_text(encoding="utf-8"))
    cfg.update({"plan": "../PLAN.md", "prompts": "../PROMPTS.md", "workingDir": "..",
                "codeDir": "..", "logDir": "../.phasekit/logs"})
    for g in cfg.get("gates", []):
        g["cwd"] = ".."
    spaced_cfg = spaced_dir / "phasekit.json"
    write(spaced_cfg, json.dumps(cfg, indent=2) + "\n")
    git(empty_repo, "add", "-A")
    git(empty_repo, "commit", "-q", "-m", "spaced config")

    assert phasekit("pause", "-Config", str(spaced_cfg)).code == 0
    assert state.pause() is not None

    leftovers: list[int] = []
    try:
        r = auto(phasekit, "-Force", "-Detach", "-NoFollow", "-Config", str(spaced_cfg),
                 PK_STALL="hang", PK_BUSY_WRITE="1")
        assert r.code == 0, r.output
        runner = detached_pid(r.output)
        leftovers.append(runner)
        wait_for("the detached runner with spaced config",
                 lambda: (state.runner() or {}).get("pid") == runner and (empty_repo / "draft.txt").exists(), 60)
        mark = state.runner()
        assert mark is not None and isinstance(mark.get("argv"), list), mark
        assert str(spaced_cfg) in mark["argv"], mark

        p = phasekit("pause", "-Config", str(spaced_cfg))
        assert p.code == 0, p.output
        wait_for("the paused runner to stop", lambda: not alive(runner), 60)

        res = phasekit("resume", "-Config", str(spaced_cfg))
        assert state.pause() is None
        m = re.search(r"Resumed through .* - process (\d+),", res.output)
        if m:
            leftovers.append(int(m.group(1)))

        def ended() -> bool:
            cur = state.runner()
            if cur:
                leftovers.append(int(cur["pid"]))
            return state.finished() is not None or state.stopped() is not None
        wait_for("the resumed runner to finish", ended)
        wait_for("the resumed runner to exit", lambda: not any(alive(pid) for pid in leftovers), 60)
        assert state.finished() is not None, state.stopped()
        assert merged(empty_repo)
    finally:
        kill(leftovers + fake_pids(phasekit))
