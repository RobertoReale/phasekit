"""
The OS scheduler plumbing the watchdog and resume-at-logon register through: Task Scheduler
(schtasks and its XML definition) on Windows, launchd on macOS and systemd user units on Linux.
What each tool registers, and when, stays in resilience.py.
"""

from __future__ import annotations

import contextlib
import getpass
import os
import re
import socket
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from xml.sax.saxutils import escape as xml_escape

from phasekit.gates import write_host


def _run_quiet(argv: list[str]) -> subprocess.CompletedProcess[bytes] | None:
    """A native command, its output captured, no window; None when it cannot start."""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        return subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=120, check=False,
                              creationflags=flags)
    except (OSError, subprocess.SubprocessError):
        return None


def _decode(raw: bytes) -> str:
    """What schtasks, launchctl or systemctl printed: UTF-16 with its BOM, UTF-8, else the console's code page."""
    if raw.startswith(b"\xff\xfe"):
        return raw.decode("utf-16", errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("mbcs" if sys.platform == "win32" else "latin-1", errors="replace")


def _schtasks_xml(name: str) -> str | None:
    """`schtasks /Query /TN <name> /XML`: the task's definition, None when there is no such task."""
    done = _run_quiet(["schtasks", "/Query", "/TN", name, "/XML"])
    if done is None or done.returncode != 0:
        return None
    return _decode(done.stdout)


def _schtasks_row(name: str) -> list[str] | None:
    """
    The first row of `schtasks /Query /TN <name> /V /FO CSV /NH`. Its headers are in the
    system's language, so the columns are taken by position: 2 next run, 3 status, 5 last run,
    6 last result, 8 task to run.
    """
    import csv

    done = _run_quiet(["schtasks", "/Query", "/TN", name, "/V", "/FO", "CSV", "/NH"])
    if done is None or done.returncode != 0:
        return None
    rows = [r for r in csv.reader(_decode(done.stdout).splitlines()) if r]
    return rows[0] if rows and len(rows[0]) > 8 else None


def _user() -> str:
    """$env:USERNAME, else the login name."""
    return os.environ.get("USERNAME") or os.environ.get("USER") or getpass.getuser()


def _xml_text(value: str) -> str:
    return xml_escape(value, {'"': "&quot;"})


def task_xml(*, description: str, trigger: str, command: str, arguments: str, working_dir: str,
             execution_limit: str) -> str:
    """
    The Task Scheduler definition Register-ScheduledTask makes of the scripts' action, trigger
    and settings: the current user, only while logged on, no elevation and no stored password;
    on batteries too, started late when the moment was missed, one instance at a time.
    """
    user = f"{os.environ.get('USERDOMAIN', socket.gethostname())}\\{_user()}"
    lines = [
        '<?xml version="1.0" encoding="UTF-16"?>',
        '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">',
        "  <RegistrationInfo>",
        f"    <Description>{_xml_text(description)}</Description>",
        "  </RegistrationInfo>",
        "  <Triggers>",
        *[f"    {line}" for line in trigger.replace("{user}", _xml_text(user)).splitlines()],
        "  </Triggers>",
        "  <Principals>",
        '    <Principal id="Author">',
        f"      <UserId>{_xml_text(user)}</UserId>",
        "      <LogonType>InteractiveToken</LogonType>",
        "      <RunLevel>LeastPrivilege</RunLevel>",
        "    </Principal>",
        "  </Principals>",
        "  <Settings>",
        "    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>",
        "    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>",
        "    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>",
        "    <StartWhenAvailable>true</StartWhenAvailable>",
        f"    <ExecutionTimeLimit>{execution_limit}</ExecutionTimeLimit>",
        "  </Settings>",
        '  <Actions Context="Author">',
        "    <Exec>",
        f"      <Command>{_xml_text(command)}</Command>",
        f"      <Arguments>{_xml_text(arguments)}</Arguments>",
        f"      <WorkingDirectory>{_xml_text(working_dir)}</WorkingDirectory>",
        "    </Exec>",
        "  </Actions>",
        "</Task>",
    ]
    return "\r\n".join(lines) + "\r\n"


def _systemd_quote(arg: str) -> str:
    """One word of a systemd command line or assignment: quoted when it must be, % and $ doubled."""
    arg = arg.replace("%", "%%").replace("$", "$$")
    if arg and not re.search(r"[\s\"'\\;]", arg):
        return arg
    return '"' + arg.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _launch_agents_dir() -> str:
    return os.path.join(os.path.expanduser("~"), "Library", "LaunchAgents")


def _systemd_user_dir() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "systemd", "user")


def _tool_python() -> str:
    """
    The interpreter a scheduled task starts. On Windows pythonw.exe, beside python.exe, so the
    task opens no console window; elsewhere this one.
    """
    exe = sys.executable
    if sys.platform == "win32":
        windowless = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.exists(windowless):
            return windowless
    return exe


def _platform_name() -> str:
    if sys.platform == "win32":
        return "windows"
    return "macos" if sys.platform == "darwin" else "linux"


@dataclass
class Registration:
    """What -Install registers: the files written and the commands run, in order."""

    files: list[tuple[str, str]]  # path, content
    commands: list[list[str]]
    xml: str | None = None  # the Task Scheduler definition, handed to schtasks through a temporary file


def _print_registration(reg: Registration, what: str) -> None:
    write_host("")
    write_host(f"  Dry run: nothing is registered. {what} would:")
    for path, content in reg.files:
        write_host("")
        write_host(f"  write {path}:")
        write_host("")
        for line in content.splitlines():
            write_host(f"    {line}")
    if reg.xml is not None:
        write_host("")
        write_host("  hand Task Scheduler this definition:")
        write_host("")
        for line in reg.xml.splitlines():
            write_host(f"    {line}")
    for argv in reg.commands:
        write_host("")
        write_host(f"  run   {subprocess.list2cmdline(argv)}")
    write_host("")


def _apply_registration(reg: Registration) -> None:
    """Writes the files and runs the commands; the first command that fails is the error."""
    for path, content in reg.files:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
    xml_file = None
    try:
        if reg.xml is not None:
            fd, xml_file = tempfile.mkstemp(prefix="phasekit-task-", suffix=".xml")
            with os.fdopen(fd, "wb") as f:
                f.write(b"\xff\xfe" + reg.xml.encode("utf-16-le"))
        for argv in reg.commands:
            argv = [xml_file if a == "{xml}" and xml_file else a for a in argv]
            done = _run_quiet(argv)
            if done is None:
                raise RuntimeError(f"{argv[0]} could not be started")
            if done.returncode != 0:
                said = (_decode(done.stdout) + _decode(done.stderr)).strip()
                raise RuntimeError(f"{subprocess.list2cmdline(argv)} failed (exit {done.returncode}): {said}")
    finally:
        if xml_file:
            with contextlib.suppress(OSError):
                os.remove(xml_file)
