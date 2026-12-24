"""T-0080: every sabotage entry runs under a memory cap and a wall-clock limit.

Two cloud guard mutations turn a bounded read into an unbounded one. Before
this, `sabotage.py` ran each entry's pytest as a bare `subprocess.run`, so an
uncapped full run grew one python3 past 19 GB and the host's OOM killer took
the orchestrating session with it. `sabotage_bound.run` is the harness's own
bound: the child starts in its own process group under `RLIMIT_DATA` (Linux),
and a timeout stops the whole group and returns 124.

Every case here runs a throwaway python child, never a crew test, so the
suite stays seconds long and cannot be the thing that grows.
"""
import os
import sys
import time

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import sabotage_bound

_LINUX = sys.platform.startswith("linux")
_CAP_MIB = 256
_OVER = f"bytearray({2 * _CAP_MIB} << 20)"


def _py(code):
    return [sys.executable, "-c", code]


def _run(argv, mem_mib=_CAP_MIB, timeout_s=60, cwd=None):
    return sabotage_bound.run(argv, cwd or os.getcwd(), dict(os.environ),
                              mem_mib, timeout_s)


# CLDDEV-218: a killed grandchild outlived a 10 s wait on a loaded CI runner
# (3.12, main 855539efc). The property is that the group is stopped, not how
# fast the kernel finishes the exit, so each wait is 60 s against children
# that sleep 300 s: one nobody killed still fails.
_GONE_WAIT_S = 60


def _gone(pid, marker):
    """True when `pid` no longer runs as the process whose command line names
    `marker` (a reused pid is some other process, so it counts as gone). A
    zombie counts as gone: in a container whose PID 1 does not reap, a killed
    orphan stays a zombie forever, and its command line reads empty."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as handle:
            if handle.read().rsplit(")", 1)[1].split()[0] == "Z":
                return True
        with open(f"/proc/{pid}/cmdline", "rb") as handle:
            return os.fsencode(str(marker)) not in handle.read()
    except OSError:
        return True


def _wait_gone(pid, marker):
    deadline = time.monotonic() + _GONE_WAIT_S
    while not _gone(pid, marker) and time.monotonic() < deadline:
        time.sleep(0.1)
    return _gone(pid, marker)


# --- must block --------------------------------------------------------------

@pytest.mark.skipif(not _LINUX, reason="RLIMIT_DATA is enforced on Linux only")
def test_a_child_over_the_memory_cap_fails_instead_of_growing():
    code, output = _run(_py(_OVER))

    assert code != 0, output
    assert "MemoryError" in output


@pytest.mark.skipif(not _LINUX, reason="RLIMIT_DATA is enforced on Linux only")
def test_the_memory_cap_reaches_a_grandchild():
    """The guard a crew test drives is a subprocess of the test, so the cap has
    to be inherited by everything the child starts, not set on pytest alone."""
    grandchild = (
        "import resource, sys; print('AS', resource.getrlimit(resource.RLIMIT_DATA)[0]); "
        + _OVER)
    child = ("import subprocess, sys; "
             f"sys.exit(subprocess.call([sys.executable, '-c', {grandchild!r}]))")

    code, output = _run(_py(child))

    assert code != 0, output
    assert f"AS {_CAP_MIB << 20}" in output
    assert "MemoryError" in output


def test_a_timeout_stops_the_whole_group_and_returns_124(tmp_path):
    """The grandchild is a `sleep` that ignores nothing and outlives its
    parent; stopping only the leader would leave it running."""
    pidfile = tmp_path / "grandchild.pid"
    child = ("import subprocess, sys, time; "
             "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(300)', "
             f"{str(pidfile)!r}]); "
             f"open({str(pidfile) + '.tmp'!r}, 'w').write(str(p.pid)); "
             f"import os; os.replace({str(pidfile) + '.tmp'!r}, {str(pidfile)!r}); "
             "time.sleep(300)")

    # CLDDEV-225: Retry if the timeout killed the child before it wrote the pidfile.
    for timeout_s in (3, 30):
        started = time.monotonic()
        code, _ = _run(_py(child), timeout_s=timeout_s)

        assert code == sabotage_bound.TIMED_OUT == 124
        assert time.monotonic() - started < 60
        if os.name != "posix":
            return  # the grandchild check below reads POSIX process state
        if pidfile.exists():
            break
    else:
        raise AssertionError("Grandchild pidfile still missing after the 30 s retry")
    grandchild = int(pidfile.read_text(encoding="utf-8"))
    assert _wait_gone(grandchild, pidfile), f"grandchild {grandchild} outlived the timeout"


@pytest.mark.parametrize("name, value", [
    ("CREW_SABOTAGE_MEM_MB", "abc"),
    ("CREW_SABOTAGE_MEM_MB", "-1"),
    ("CREW_SABOTAGE_MEM_MB", ""),
    ("CREW_SABOTAGE_MEM_MB", "1.5"),
    ("CREW_SABOTAGE_MEM_MB", " 4096"),
    ("CREW_SABOTAGE_TIMEOUT_S", "0"),
    ("CREW_SABOTAGE_TIMEOUT_S", "abc"),
    ("CREW_SABOTAGE_TIMEOUT_S", ""),
])
def test_an_unreadable_limit_refuses_and_never_means_no_cap(name, value):
    with pytest.raises(ValueError) as caught:
        sabotage_bound.limits({name: value})

    assert name in str(caught.value)


# --- must allow --------------------------------------------------------------

def test_a_child_under_the_cap_is_unaffected():
    code, output = _run(_py("b = bytearray(16 << 20); print('fine', len(b))"))

    assert code == 0, output
    assert "fine 16777216" in output


def test_the_defaults_and_a_readable_override():
    assert sabotage_bound.limits({}) == (4096, 600)
    assert sabotage_bound.limits({"CREW_SABOTAGE_MEM_MB": "8192",
                                  "CREW_SABOTAGE_TIMEOUT_S": "30"}) == (8192, 30)


@pytest.mark.skipif(os.name != "posix", reason="POSIX signals")
def test_a_child_that_dies_of_a_signal_returns_the_negative_code():
    code, _ = _run(_py("import os, signal; os.kill(os.getpid(), signal.SIGTERM)"))

    assert code == -15


def test_zero_memory_is_no_cap_and_the_line_says_absent():
    assert sabotage_bound.limits({"CREW_SABOTAGE_MEM_MB": "0"}) == (0, 600)
    line = sabotage_bound.describe(0, 600)

    assert line.startswith("bound: memory cap absent (")
    assert "CREW_SABOTAGE_MEM_MB=0" in line
    assert line.endswith("600 s per entry")
    if _LINUX:
        code, output = _run(_py(
            "import resource; print('AS', resource.getrlimit(resource.RLIMIT_DATA)[0])"),
            mem_mib=0)
        assert code == 0, output
        assert f"AS {_CAP_MIB << 20}" not in output


def test_the_bound_line_says_absent_where_no_cap_is_enforced(monkeypatch):
    if _LINUX:
        assert sabotage_bound.describe(4096, 600) == (
            "bound: memory 4096 MiB per process (RLIMIT_DATA), 600 s per entry")
    monkeypatch.setattr(sabotage_bound.sys, "platform", "win32")

    line = sabotage_bound.describe(4096, 600)

    assert line.startswith("bound: memory cap absent (")
    assert "win32" in line
    assert "4096 MiB per process" not in line


def test_the_harness_dying_stops_a_running_child(tmp_path, monkeypatch):
    """No test process outlives the harness: a SystemExit raised inside the
    wait (what sabotage.py's signal handler does) stops the group first."""
    pidfile = tmp_path / "child.pid"
    # The pid is written to a temp file and renamed into place, so the file exists only once
    # it holds the pid: a kill between open() and write() can't leave an empty one (C-0063).
    child = (f"import os, time; open({str(pidfile) + '.tmp'!r}, 'w').write(str(os.getpid())); "
             f"os.replace({str(pidfile) + '.tmp'!r}, {str(pidfile)!r}); "
             "time.sleep(300)")

    def _interrupted(self, *args, **kwargs):
        deadline = time.monotonic() + 30
        while not pidfile.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        raise SystemExit(143)

    monkeypatch.setattr(sabotage_bound.subprocess.Popen, "communicate", _interrupted)
    with pytest.raises(SystemExit):
        _run(_py(child))

    pid = int(pidfile.read_text(encoding="utf-8"))
    # The child's own -c code names pidfile, so its command line carries it.
    assert _wait_gone(pid, pidfile), f"child {pid} outlived the harness"


@pytest.mark.skipif(os.name != "posix", reason="POSIX process groups")
def test_a_same_group_child_left_behind_is_stopped_after_a_normal_exit(tmp_path):
    """F5: the entry's group is KILLed on every path, not only on a timeout or
    an exception - a test that backgrounds a process and exits 0 leaves
    nothing running. (A child that calls setsid leaves the group and is out
    of reach: the documented limit.)"""
    pidfile = tmp_path / "left.pid"
    child = ("import subprocess, sys; "
             "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(300)', "
             f"{str(pidfile)!r}], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); "
             f"open({str(pidfile)!r}, 'w').write(str(p.pid))")

    code, output = _run(_py(child))

    assert code == 0, output
    left = int(pidfile.read_text(encoding="utf-8"))
    assert _wait_gone(left, pidfile), f"same-group child {left} outlived its entry"


@pytest.mark.parametrize("release, enforced", [
    ("6.8.0-45-generic", True), ("4.7.0", True), ("4.19.112", True),
    ("4.6.7", False), ("3.10.0-1160.el7", False), ("not-a-version", False), ("", False),
])
def test_the_cap_is_absent_below_linux_4_7(monkeypatch, release, enforced):
    """F6: RLIMIT_DATA covers mmap'd anonymous memory only from Linux 4.7; an
    older or unreadable kernel version says absent, never enforced."""
    monkeypatch.setattr(sabotage_bound.sys, "platform", "linux")
    monkeypatch.setattr(sabotage_bound.platform, "release", lambda: release)
    if sabotage_bound.resource is None:  # Windows: only the kernel check is under test
        monkeypatch.setattr(sabotage_bound, "resource", object())

    line = sabotage_bound.describe(4096, 600)

    if enforced:
        assert line == "bound: memory 4096 MiB per process (RLIMIT_DATA), 600 s per entry"
    else:
        assert line.startswith("bound: memory cap absent ("), line
        assert "kernel" in line
