"""
Work a runner left running (`Get-OrphanedWork`): the process trees an agent sent to the
background that outlived the runner which started them. Windows only; elsewhere none is found.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from datetime import datetime

from phasekit import agent as agent_module

# What an agent's background command can hang from ($script:OrphanRootNames). An orphan whose
# root is anything else - an editor, a browser - is somebody's application.
ORPHAN_ROOT_NAMES = ("bash.exe", "sh.exe", "cmd.exe", "pwsh.exe", "powershell.exe",
                     "node.exe", "npm.exe", "npx.exe", "python.exe", "py.exe", "git.exe")


@dataclass
class ProcessInfo:
    """One row of Win32_Process as Get-OrphanedWork reads it."""

    pid: int
    ppid: int
    name: str
    created: datetime | None  # CreationDate, local
    command_line: str | None


def _before(a: datetime | None, b: datetime | None) -> bool:
    """`$a -le $b` of two dates, where $null is less than any date."""
    if a is None:
        return True
    return b is not None and a <= b


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    # An ntdll of its own: the prototype set here must not change ctypes.windll's.
    _NTDLL = ctypes.WinDLL("ntdll")
    _NTDLL.NtQueryInformationProcess.restype = ctypes.c_long
    _NTDLL.NtQueryInformationProcess.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG,
                                                 ctypes.POINTER(wintypes.ULONG)]
    _PROCESS_COMMAND_LINE_INFORMATION = 60

    class _UnicodeString(ctypes.Structure):
        _fields_ = [("Length", wintypes.USHORT), ("MaximumLength", wintypes.USHORT), ("Buffer", ctypes.c_void_p)]

    def _command_line(pid: int) -> str | None:
        """Win32_Process.CommandLine: None for a process this user cannot open, as CIM gives."""
        kernel32 = agent_module._KERNEL32
        handle = kernel32.OpenProcess(agent_module._PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        try:
            size = wintypes.ULONG(0)
            _NTDLL.NtQueryInformationProcess(handle, _PROCESS_COMMAND_LINE_INFORMATION, None, 0, ctypes.byref(size))
            if not size.value:
                return None
            buffer = ctypes.create_string_buffer(size.value)
            if _NTDLL.NtQueryInformationProcess(handle, _PROCESS_COMMAND_LINE_INFORMATION, buffer, size,
                                                ctypes.byref(size)) != 0:
                return None
            text = _UnicodeString.from_buffer(buffer)
            return ctypes.wstring_at(text.Buffer, text.Length // 2) if text.Buffer else ""
        finally:
            kernel32.CloseHandle(handle)

    def _process_table() -> list[ProcessInfo]:
        """`Get-CimInstance Win32_Process`: the id, parent, name, creation and command line of each."""
        table: list[ProcessInfo] = []
        for row in agent_module._processes():
            start = agent_module._start_of(row)
            table.append(ProcessInfo(row.pid, row.ppid, row.name,
                                     datetime.fromtimestamp(start) if start is not None else None,
                                     _command_line(row.pid)))
        return table

else:
    def _process_table() -> list[ProcessInfo]:
        return []


def names_dir(command_line: str, directory: str) -> bool:
    """
    Whether a command line names `directory` or a path inside it: C:\\work\\app is in
    `cd C:\\work\\app && npm test` and `C:/work/app/run.cmd`, never in `C:\\work\\app-old\\...`,
    whose processes belong to another project. Case and slash direction do not count.
    """
    d = directory.replace("/", "\\").rstrip("\\")
    if not d:
        return False
    pattern = re.escape(d) + r"(?=$|[\\\s\"';,&|)])"
    return re.search(pattern, command_line.replace("/", "\\"), re.IGNORECASE) is not None


def orphaned_work(since: datetime, dirs: list[str], processes: list[ProcessInfo] | None = None) -> list[ProcessInfo]:
    """
    Get-OrphanedWork: process trees a runner started and no longer holds. A root counts when its
    parent is gone (or its pid was reused by a younger process), it started at or after `since`,
    it is a shell or a command-line tool, and something in its tree names one of `dirs` on its
    command line. Windows only; `processes` takes the table directly, for tests.
    """
    if not processes:
        if sys.platform != "win32":
            return []
        processes = _process_table()

    by_id: dict[int, ProcessInfo] = {}
    children: dict[int, list[ProcessInfo]] = {}
    for p in processes:
        by_id[p.pid] = p
        children.setdefault(p.ppid, []).append(p)

    found: list[ProcessInfo] = []
    for p in processes:
        if p.created is None or p.created < since:
            continue
        if p.name.lower() not in ORPHAN_ROOT_NAMES:
            continue
        parent = by_id.get(p.ppid)
        # A parent younger than its child is a reused pid - someone else entirely.
        if parent is not None and _before(parent.created, p.created):
            continue

        names_project = False
        pending = [p]
        while pending and not names_project:
            n = pending.pop()
            if n.command_line and any(names_dir(n.command_line, d) for d in dirs):
                names_project = True
            for c in children.get(n.pid, []):
                if c.created is not None and n.created is not None and c.created >= n.created:
                    pending.append(c)
        if names_project:
            found.append(p)
    return found
