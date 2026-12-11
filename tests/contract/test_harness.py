"""
The harness itself: a process is told by its pid and its start, and the contract
(conftest.process_start) and the fakes (tests/fakes/_fake.py, process_start) give the same start
for the same process, on every platform. A test learns a pid from a fake's pids.txt and later
kills that pid only while it is still the process the fake wrote down.
"""

import subprocess
import sys

import pytest

from conftest import FAKES, process_start, seen

FAKE_START = (
    "import sys; sys.dont_write_bytecode = True; sys.path.insert(0, sys.argv[1]); "
    "from _fake import process_start; print(process_start(int(sys.argv[2])))"
)


@pytest.mark.area("resilience")
def test_a_process_is_told_by_its_pid_and_its_start_the_same_way_by_the_fakes_and_the_contract():
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        fake = subprocess.run([sys.executable, "-c", FAKE_START, str(FAKES), str(child.pid)],
                              capture_output=True, text=True, timeout=60, check=False)
        assert fake.returncode == 0, fake.stderr
        printed = int(fake.stdout)
        assert process_start(child.pid) == printed
        if sys.platform in ("win32", "linux", "darwin"):
            assert printed != 0

        proc = seen(child.pid)
        assert proc.alive
        child.kill()
        child.wait(timeout=60)
        assert not proc.alive
    finally:
        child.kill()
        child.wait(timeout=60)
