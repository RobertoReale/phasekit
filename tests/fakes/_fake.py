"""
What the Python fakes (claude.py, agy.py) share: their arguments, and writing files the way
the pwsh fakes' Add-Content and Set-Content do (UTF-8 without a BOM, the platform's line
ending after each value). Standard library only.
"""
import os
import re
import subprocess
import sys
import time


def process_start(pid):
    """
    When process `pid` started, or 0 when it cannot be read (0: unknown). Windows: its creation
    time, a FILETIME. Linux: field 22 of /proc/<pid>/stat (starttime, in clock ticks since
    boot). macOS and other POSIX: `ps -o lstart=` in whole epoch seconds. Written next to a pid
    in pids.txt: a pid can be handed on to another process (Windows does it within seconds),
    and the contract tests compare the two before they call a pid alive or kill it
    (tests/contract/conftest.py, process_start and Proc, which give the same number).
    """
    if sys.platform == "linux":
        try:
            with open("/proc/%d/stat" % pid, "rb") as f:
                return int(f.read().rsplit(b")", 1)[1].split()[19])  # field 22, starttime
        except (OSError, IndexError, ValueError):
            return 0
    if os.name != "nt":
        return _lstart(pid) or 0
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32")
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return 0
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not k.GetProcessTimes(h, *(ctypes.byref(t) for t in times)):
            return 0
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    finally:
        k.CloseHandle(h)


def _lstart(pid):
    """When process `pid` started by `ps -o lstart=`, in whole epoch seconds, or None."""
    try:
        done = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], stdin=subprocess.DEVNULL,
                              capture_output=True, env=dict(os.environ, LC_ALL="C"), timeout=30)
        text = " ".join(done.stdout.decode("ascii", "replace").split())
        return int(time.mktime(time.strptime(text, "%a %b %d %H:%M:%S %Y")))
    except (OSError, subprocess.SubprocessError, ValueError, OverflowError):
        return None


def own_start():
    """This process's start, as process_start gives it."""
    return process_start(os.getpid())


def setup_output():
    """UTF-8 and bare LF on stdout and stderr, as the real CLIs write and the runner reads."""
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", newline="\n")


def arguments():
    """
    The arguments this fake was called with.

    Through the sh shim or the .ps1 launcher, sys.argv is exact. Through claude.cmd/agy.cmd it
    cannot be: cmd.exe cuts %* at the first newline (and every prompt has one), so those shims
    pass nothing and set PK_FAKE_VIA_CMD, and the arguments are read back from the command
    line of the cmd.exe that ran the shim.
    """
    if os.name == "nt" and os.environ.get("PK_FAKE_VIA_CMD") == "1" and len(sys.argv) == 1:
        return _arguments_from_cmd()
    return sys.argv[1:]


def _arguments_from_cmd():
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ntdll = ctypes.WinDLL("ntdll")
    shell32 = ctypes.WinDLL("shell32")
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    ntdll.NtQueryInformationProcess.restype = ctypes.c_long
    ntdll.NtQueryInformationProcess.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)]
    shell32.CommandLineToArgvW.restype = ctypes.POINTER(wintypes.LPWSTR)
    shell32.CommandLineToArgvW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_int)]

    class UnicodeString(ctypes.Structure):
        _fields_ = [("Length", wintypes.USHORT), ("MaximumLength", wintypes.USHORT), ("Buffer", ctypes.c_void_p)]

    class BasicInformation(ctypes.Structure):
        _fields_ = [("ExitStatus", ctypes.c_long), ("PebBaseAddress", ctypes.c_void_p),
                    ("AffinityMask", ctypes.c_size_t), ("BasePriority", ctypes.c_long),
                    ("UniqueProcessId", ctypes.c_size_t), ("InheritedFromUniqueProcessId", ctypes.c_size_t)]

    def query(pid):
        """(command line, parent pid) of a process."""
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            raise OSError("cannot open process %d: error %d" % (pid, ctypes.get_last_error()))
        try:
            needed = wintypes.ULONG(0)
            buf = ctypes.create_string_buffer(70000)  # a command line is at most 32767 UTF-16 units
            if ntdll.NtQueryInformationProcess(handle, 60, buf, len(buf), ctypes.byref(needed)) != 0:
                raise OSError("cannot read the command line of process %d" % pid)
            text = UnicodeString.from_buffer(buf)
            line = ctypes.wstring_at(text.Buffer, text.Length // 2) if text.Length else ""
            info = BasicInformation()
            ntdll.NtQueryInformationProcess(handle, 0, ctypes.byref(info), ctypes.sizeof(info), ctypes.byref(needed))
            return line, int(info.InheritedFromUniqueProcessId)
        finally:
            kernel32.CloseHandle(handle)

    # The nearest cmd.exe up the tree: python's parent, or its grandparent when `python` is a
    # launcher (a venv's, or py.exe) that runs the real interpreter as a child.
    pid = os.getppid()
    line = None
    for _ in range(4):
        candidate, parent = query(pid)
        exe = re.match(r'\s*(?:"([^"]*)"|(\S+))', candidate)
        name = os.path.basename((exe.group(1) or exe.group(2)) if exe else "").lower()
        if name in ("cmd.exe", "cmd"):
            line = candidate
            break
        pid = parent
    if line is None:
        raise OSError("the .cmd shim's cmd.exe was not found among the parent processes")

    # "cmd.exe [/d] [/s] /c <command>": the command is the shim and its arguments. A caller
    # that quoted the shim's path gets the whole command wrapped in one more pair of quotes,
    # which cmd.exe strips; strip them too.
    switch = re.search(r"(?i)\s/c\s*", line)
    if not switch:
        raise OSError("not a cmd.exe /c command line: %r" % line)
    command = line[switch.end():]
    if command.startswith('""') and command.endswith('"'):
        command = command[1:-1]
    count = ctypes.c_int(0)
    argv = shell32.CommandLineToArgvW(command, ctypes.byref(count))
    if not argv:
        raise OSError("cannot split the command line %r" % command)
    try:
        return [argv[i] for i in range(1, count.value)]
    finally:
        kernel32.LocalFree(ctypes.cast(argv, ctypes.c_void_p))


def get_arg(args, name):
    """The value after the first `name` (case-sensitive, as [array]::IndexOf is), or ''."""
    try:
        i = args.index(name)
    except ValueError:
        return ""
    return args[i + 1] if i + 1 < len(args) else ""


def read_prompt(args, fake):
    """The prompt (-p). One too long for the command line comes as a short one naming a file
    ("Prompt file: <path>"): read it, as the real agent is told to. The file and the length of
    what came on the command line go to promptfiles.txt."""
    prompt = get_arg(args, "-p")
    m = re.search(r"(?m)^Prompt file: (.+?)\s*$", prompt)
    if m and os.path.isfile(m.group(1)):
        path = m.group(1)
        add_content(os.path.join(fake, "promptfiles.txt"), "%d %s" % (len(prompt), path))
        with open(path, encoding="utf-8", newline="") as f:
            prompt = f.read()
    return prompt


def has_arg(args, name):
    """`$a -contains name`: case-insensitive."""
    return any(a.lower() == name.lower() for a in args)


def env(name):
    return os.environ.get(name, "")


def add_content(path, value):
    """Add-Content: the value and a line ending, appended."""
    with open(path, "a", encoding="utf-8", newline="") as f:
        f.write(value + os.linesep)


def set_content(path, value):
    """Set-Content: the value and a line ending, replacing the file."""
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(value + os.linesep)


def count_calls(path, prefix):
    """How many lines of calls.txt are `-like "<prefix> *"`, this call included."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        lines = f.read().splitlines()
    want = (prefix + " ").lower()
    return sum(1 for line in lines if line.lower().startswith(want))


def list_env(name):
    """`$env:NAME -split ','`, empty items dropped."""
    return [x for x in env(name).split(",") if x]


def tick_a1():
    """Tick A.1 in PLAN.md, leaving the rest of the file byte for byte."""
    try:
        with open("PLAN.md", encoding="utf-8-sig", newline="") as f:
            plan = f.read()
    except FileNotFoundError:
        plan = ""
    plan = re.sub(r"- \[ \] A\.1", "- [x] A.1", plan, flags=re.IGNORECASE)
    with open("PLAN.md", "w", encoding="utf-8", newline="") as f:
        f.write(plan)


def tick_target(target):
    """Tick `target` in PLAN.md, leaving the rest of the file byte for byte."""
    with open("PLAN.md", encoding="utf-8-sig", newline="") as f:
        plan = f.read()
    plan = re.sub(r"- \[ \] " + re.escape(target) + r"\b", "- [x] " + target, plan, flags=re.IGNORECASE)
    with open("PLAN.md", "w", encoding="utf-8", newline="") as f:
        f.write(plan)


def branch_target():
    """The target of the plan/phase-<target> branch the agent runs on, or '' on any other."""
    head = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True,
                          check=False).stdout.strip()
    m = re.match(r"^plan/phase-(.+)$", head)
    return m.group(1) if m else ""


def git(*args):
    """git, its output discarded (`git ... 2>&1 | Out-Null`)."""
    subprocess.run(["git"] + list(args), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
