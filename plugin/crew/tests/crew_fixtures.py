"""Builds synthetic crew repositories for tests.

A fixture is a real git repository with a real commit, because the code under
test asks git for HEAD and comparing against a mocked sha would test the mock.
"""
import contextlib
import ctypes
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading

import pytest

import repo_template

# Sentinel exit code for the bash probe. Any value a failing-to-launch bash
# would not produce on its own: 127 is "command not found", 126 is "found but
# not executable", 1 and 2 are ordinary script failures.
_PROBE_EXIT = 37


def python_gate_argv(scripts, path=None):
    """The gate for a PowerShell call as the dispatcher runs it (CLDDEV-334):
    `_promote_gate.py --language powershell`. `path`, a case's own PATH, picks the interpreter as the
    wrapper would, so a shim on it is what starts."""
    python = shutil.which("python3", path=path) if path and os.name != "nt" else None
    return [python or sys.executable, str(pathlib.Path(scripts) / "_promote_gate.py"),
            "--language", "powershell"]
_BASH = "unprobed"

# Bounds every gate spawn across the verify-gate suite: a hung sh/pwsh child
# (a stuck interpreter probe, a lock holder that never releases, a shell
# association dialog under -NonInteractive) turns into a red test with a
# name attached, instead of a suite that never returns. 120s is comfortably
# above the longest sleep any fixture here uses (10s) with headroom for a
# slow CI host, never a value a passing run is expected to approach.
GATE_SUBPROCESS_TIMEOUT_S = 120

# Set only while a `gate_processes` fixture instance is active (see below);
# `None` outside one, which is also the default state a test file that never
# requests it -- or drives the fixture's raw generator by hand, as
# test_gate_processes_kills_a_still_running_child_at_teardown does -- runs
# under, and `popen_gate` treats `None` as "nothing to auto-register with".
_AMBIENT_GATE_TRACKER = None

# Whether /proc exists on this host at all (Linux; not macOS/BSD). Read
# once at import time and treated as a constant everywhere below: a host
# that has no /proc can never verify a pgid by start time, so the
# verification in `kill_process_group` is skipped there and the old
# best-effort signal-by-number behaviour is unchanged. On a host that DOES
# have it, a `None` result from `_proc_start_ticks` always means "this
# specific read failed" (pid gone, or gone-and-reused), never "no /proc".
_PROC_SUPPORTED = os.path.isdir("/proc")

# The git config every test process pins, whatever the developer's global
# file says (see conftest's `_no_real_global_config`):
#   * no signing -- a fixture commit must not run the developer's signer;
#   * no background maintenance -- `git commit` launches `git maintenance run
#     --auto`, which newer git DETACHES, so it can still be writing under
#     `.git/` (measured: `.git/objects/maintenance.lock`) while a test
#     snapshots the tree. test_refresh_check.py's "writes nothing" case read
#     that lock vanishing as the tool under test writing, on crew 1.0.63's CI.
FIXTURE_GIT_PINS = (("commit.gpgsign", "false"), ("tag.gpgsign", "false"),
                    ("maintenance.auto", "false"), ("gc.auto", "0"))


def isolated_home_env(home, base=None):
    """A copy of `base` (default `os.environ`) whose home directory is `home`,
    created empty, for a crew script run as a SUBPROCESS.

    conftest's `_no_real_global_config` patches `GLOBAL_CONFIG_PATH` in this
    process only. A spawned script recomputes it from `~`, so without this it
    reads the machine's real `~/.claude/crew/config.json`: an owner with
    `autopilot.mode=plan` there turned `mode: off` into `mode: plan` (L-0704).
    `expanduser` reads HOME on POSIX and USERPROFILE on Windows; both are set."""
    os.makedirs(str(home), exist_ok=True)
    env = dict(os.environ if base is None else base)
    env["HOME"] = env["USERPROFILE"] = str(home)
    return env


def fixture_git_env(environ):
    """The GIT_CONFIG_COUNT/KEY/VALUE variables that pin FIXTURE_GIT_PINS on
    top of `environ`, APPENDED after any entries it already carries -- never
    written from slot 0. A runner that exports its own entries (a cloud
    container here carries three: URL rewrites and credential.interactive)
    keeps every one of them. An unparseable or negative count is read as 0
    and replaced: git refuses to run under one at all (`error: bogus count in
    GIT_CONFIG_COUNT`), so there is nothing in it to preserve."""
    try:
        base = max(int(environ.get("GIT_CONFIG_COUNT", "0")), 0)
    except ValueError:
        base = 0
    env = {}
    for i, (key, value) in enumerate(FIXTURE_GIT_PINS, start=base):
        env[f"GIT_CONFIG_KEY_{i}"] = key
        env[f"GIT_CONFIG_VALUE_{i}"] = value
    env["GIT_CONFIG_COUNT"] = str(base + len(FIXTURE_GIT_PINS))
    return env


def _proc_start_ticks(pid):
    """The kernel's process-start-time field for `pid`, as a string, or
    `None` if it cannot be read (no /proc, pid does not exist, or the stat
    line does not parse).

    This is `/proc/<pid>/stat` field 22 (starttime, in clock ticks since
    boot) -- monotonic, assigned once at fork, and never reused for a
    DIFFERENT process while THIS pid is: a fresh process reusing a
    recycled pid always gets a fresh, later starttime. Comparing it is how
    `kill_process_group` tells "the process I recorded at spawn" from "some
    unrelated process that now happens to hold the same numeric pid",
    which a bare pid alone cannot do once the original has been reaped.

    `comm` (field 2) is parenthesised and may itself contain spaces or a
    literal `)`, so this splits on the LAST `)` rather than by field
    position, matching how `ps`/`procps` parse the same file.
    """
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii") as handle:
            raw = handle.read()
    except OSError:
        return None
    try:
        after_comm = raw.rsplit(")", 1)[1].split()
        return after_comm[19]  # field 22; state (field 3) is after_comm[0]
    except (IndexError, ValueError):
        return None


def pid_alive(pid):
    """Is `pid` still alive, in the sense every caller here actually means
    -- "would a fresh signal still land", not "does the kernel still have
    a task struct for it".

    A killed child that has not yet been WAITed on is a ZOMBIE: it cannot
    be signalled again and holds no real resources, but its pid is not
    freed until something reaps it, so a bare `os.kill(pid, 0)` keeps
    succeeding for it exactly as it would for a genuinely running process.
    On a host whose PID 1 is not a real init (common in containers,
    nothing reaps orphans), a killed and reparented grandchild can sit in
    that state forever -- a liveness loop built on `os.kill(pid, 0)` alone
    never converges even though the kill already landed. Checking
    `/proc/<pid>/stat`'s state field first (Linux-only) catches this: state
    `Z` reads as dead here.

    Falls back to a bare `os.kill(pid, 0)` when /proc is unavailable (any
    non-Linux POSIX host) or the read fails for some other reason -- the
    zombie-forever case this exists for is Linux/container-specific, not
    general, and a bare kill(0) is still correct everywhere else.
    """
    if os.name == "nt":
        done = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}"], capture_output=True,
            text=True, check=False, timeout=30)
        return str(pid) in done.stdout
    if _PROC_SUPPORTED:
        try:
            with open(f"/proc/{pid}/stat", encoding="ascii") as handle:
                state = handle.read().rsplit(")", 1)[1].split()[0]
            if state == "Z":
                return False
        except (OSError, IndexError):
            pass
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


if os.name == "nt":
    from ctypes import wintypes  # pylint: disable=ungrouped-imports

    # kernel32, bound once with explicit argtypes/restype: ctypes defaults
    # every function's restype to c_int (32 bits), which silently truncates
    # a HANDLE on 64-bit Windows -- a wrong handle from a truncated
    # CreateJobObjectW/OpenProcess return is worse than a loud failure, so
    # every signature used below is pinned rather than left to the default.
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.OpenProcess.argtypes = (
        wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _kernel32.SetInformationJobObject.restype = wintypes.BOOL
    _kernel32.SetInformationJobObject.argtypes = (
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD)
    _kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    _kernel32.AssignProcessToJobObject.argtypes = (
        wintypes.HANDLE, wintypes.HANDLE)
    _kernel32.TerminateJobObject.restype = wintypes.BOOL
    _kernel32.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    _kernel32.QueryInformationJobObject.restype = wintypes.BOOL
    _kernel32.QueryInformationJobObject.argtypes = (
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD))

    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
    _JOBOBJECTINFOCLASS_EXTENDED_LIMIT = 9  # JobObjectExtendedLimitInformation
    _JOBOBJECTINFOCLASS_BASIC_PROCESS_ID_LIST = 3
    _PROCESS_TERMINATE = 0x0001
    _PROCESS_SET_QUOTA = 0x0100
    _JOB_PID_LIST_MAX = 1024

    class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    class _JOBOBJECT_BASIC_PROCESS_ID_LIST(ctypes.Structure):
        # Variable-length in the real Win32 struct (`ProcessIdList[1]`,
        # meant to be over-allocated); fixed at `_JOB_PID_LIST_MAX` here
        # and `NumberOfProcessIdsInList` says how many of that fixed
        # buffer are actually populated.
        _fields_ = [
            ("NumberOfAssignedProcesses", wintypes.DWORD),
            ("NumberOfProcessIdsInList", wintypes.DWORD),
            ("ProcessIdList", ctypes.c_size_t * _JOB_PID_LIST_MAX),
        ]


def _win_job_for(pid):
    """A Windows Job Object with `pid` assigned to it, or `None` if creation
    or assignment failed. `stdlib ctypes` only -- no pywin32. This repo does
    not declare pywin32 as a test dependency anywhere (grep confirms), and
    it is only present on a developer machine as a side effect of unrelated
    tools (docker/mcp/portalocker/semgrep); `pytest-crew.yml`'s Windows job
    installs exactly `pytest`, `pytest-xdist`, `pyyaml` and nothing else, so
    importing `win32job` there would collect-error the whole file.

    Chosen over "record descendants while the parent is alive" (the other
    option the ticket offered): a live scan can only enumerate what has
    already been spawned by the time it runs, so it still loses a
    grandchild that appears in the gap between scans, and gets more likely
    to miss one the longer the parent lives before dying. A Job Object has
    no such gap -- once a process is assigned to a job, Windows itself adds
    every process THAT process (or anything IT spawns) creates to the same
    job automatically, at creation time, with no polling and no window to
    miss through. That is also exactly what fixes the bug: `taskkill /T`
    finds descendants by walking the LIVE tree from the parent pid, so once
    the parent has exited there is nothing left to walk from. Measured on
    native Windows by the lane that wrote this (throwaway repro scripts,
    not kept): a parent that backgrounds a grandchild and exits, then
    `taskkill /T /F /PID <parent>` errors "process not found" and the
    grandchild survives, while `TerminateJobObject` on a job the grandchild
    was auto-added to (via its already-job-member parent) kills it even
    though the parent that spawned it is long gone. The tracked, re-runnable
    form of that evidence is
    `test_crew_fixtures.py::test_kill_process_group_reaches_a_grandchild_after_the_direct_child_has_exited`
    (Windows-only).

    Assignment happens here, immediately after `Popen` returns in
    `popen_gate` -- before anything waits on or communicates with the
    child -- which is as early as a caller of the public `subprocess`
    module can act on a freshly spawned pid. A process that spawns and
    orphans a grandchild inside the few milliseconds between `CreateProcess`
    returning and this call running would still be missed; nothing observed
    in this suite does that, and closing the gap entirely needs
    `CREATE_SUSPENDED` plus manually resuming the primary thread, which
    `subprocess.Popen` does not expose a handle for.
    """
    # pylint: disable=possibly-used-before-assignment
    # The names below are defined only inside the module-level
    # `if os.name == "nt":` block above -- pylint cannot see that this
    # function is itself only ever CALLED from `popen_gate`'s own
    # `if os.name == "nt":` branch, so it cannot prove that block already
    # ran. It always has, by the time this function can be reached.
    job = _kernel32.CreateJobObjectW(None, None)
    if not job:
        return None
    info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not _kernel32.SetInformationJobObject(
            job, _JOBOBJECTINFOCLASS_EXTENDED_LIMIT, ctypes.byref(info),
            ctypes.sizeof(info)):
        _kernel32.CloseHandle(job)
        return None
    proc_handle = _kernel32.OpenProcess(
        _PROCESS_TERMINATE | _PROCESS_SET_QUOTA, False, pid)
    if not proc_handle:
        _kernel32.CloseHandle(job)
        return None
    try:
        if not _kernel32.AssignProcessToJobObject(job, proc_handle):
            _kernel32.CloseHandle(job)
            return None
    finally:
        _kernel32.CloseHandle(proc_handle)
    return job


def job_pids(proc):
    """Every pid CURRENTLY assigned to `proc`'s Windows Job Object (see
    `_win_job_for`), or `[]` on POSIX / when `proc` carries no job.

    For a test that needs to prove WHICH pids `kill_process_group` is
    about to reach, rather than re-derive that set some other way: a
    `tasklist`/`ParentProcessId` walk built AFTER the fact is fragile on a
    machine running unrelated suites concurrently (a pid that merely
    appeared between two snapshots is not evidence of descent -- measured
    directly, that shape attributed five pids from an entirely unrelated
    session to a test that never touched them) and unreliable even for
    genuine descendants once a short-lived INTERMEDIATE hop in the chain
    has already exited by query time, breaking the parent-pid walk at the
    gap even though the surviving leaf's own recorded `ParentProcessId`
    is correct. Querying the job directly has neither problem: only pids
    this fixture itself assigned or that Windows cascaded into the same
    job are ever members, and membership does not depend on any
    intermediate hop still being alive to be walked through.
    """
    # pylint: disable=possibly-used-before-assignment
    # Same reasoning as `_win_job_for`'s: `job` truthy implies `proc.job`
    # was set, which only ever happens inside `popen_gate`'s own
    # `if os.name == "nt":` branch -- pylint cannot see that correlation.
    job = getattr(proc, "job", None)
    if not job:
        return []
    info = _JOBOBJECT_BASIC_PROCESS_ID_LIST()
    returned = wintypes.DWORD(0)
    ok = _kernel32.QueryInformationJobObject(
        job, _JOBOBJECTINFOCLASS_BASIC_PROCESS_ID_LIST, ctypes.byref(info),
        ctypes.sizeof(info), ctypes.byref(returned))
    if not ok:
        return []
    count = min(info.NumberOfProcessIdsInList, _JOB_PID_LIST_MAX)
    return [int(info.ProcessIdList[i]) for i in range(count)]


def popen_gate(cmd, **kwargs):
    """`subprocess.Popen`, but the child is made killable as a whole GROUP.

    A gate spawn (verify-gate.sh/.ps1, running commands read out of
    `.crew/verify.json`) can leave a GRANDCHILD alive after the direct child
    exits or is killed -- a rule that backgrounds something, or a Git Bash /
    MSYS helper process the platform's own fork emulation leaves behind. If
    that grandchild still holds the direct child's stdout/stderr pipe open,
    `communicate()` blocks forever reading it, because a pipe's read side
    only ever sees EOF once every process holding its write side has exited.
    Killing only the direct child (what a plain `subprocess.Popen`/`.kill()`
    does) does nothing about that grandchild.

    POSIX: `start_new_session=True` makes the child its own session leader,
    so `os.killpg` (`kill_process_group`, below) reaches everything it forked
    or backgrounded, not just itself. Windows: `CREATE_NEW_PROCESS_GROUP`
    is the flag `taskkill /T` needs to walk the same tree -- Windows has no
    signal-based `killpg` to mirror.

    Use `run_gate` for the ordinary spawn-wait-collect-output case; use this
    directly only when a test drives more than one gate concurrently by hand
    (see test_verify_gate_lock_concurrent.py) and pair it with
    `kill_process_group` on any timeout from a hand-rolled `wait`/
    `communicate`.
    """
    if os.name == "nt":
        kwargs.setdefault("creationflags", subprocess.CREATE_NEW_PROCESS_GROUP)
    else:
        kwargs.setdefault("start_new_session", True)
    # L-0796: the Stop gate is quiet by default. The suites that assert the
    # per-rule text (priced at, PASSED on this exact tree, env pinned, ...) ask
    # for the full output once, here; a test of the quiet path sets
    # CREW_VERIFY_VERBOSE itself (to "0"), and setdefault leaves that alone.
    gate_env = dict(os.environ if kwargs.get("env") is None else kwargs["env"])
    gate_env.setdefault("CREW_VERIFY_VERBOSE", "1")
    kwargs["env"] = gate_env
    proc = subprocess.Popen(cmd, **kwargs)  # pylint: disable=consider-using-with
    if os.name == "nt":
        # See `_win_job_for`'s docstring for why this replaces a `taskkill
        # /T` walk at kill time: it has to be captured NOW, at spawn, for
        # the same reason `proc.pgid` below is -- the tree/group this
        # fixture will need to reach has to be recorded while there is
        # still something to record it from. `None` means creation or
        # assignment failed (job objects unsupported or denied, or `proc`
        # already exited before `OpenProcess` could open it); `kill_
        # process_group` falls back to the old best-effort tree walk in
        # that case, unchanged from before this fix.
        proc.job = _win_job_for(proc.pid)
    if os.name != "nt":
        # Recorded HERE, once, from a pid that has not had a chance to be
        # reaped yet -- never re-derived later via `os.getpgid(proc.pid)`
        # at kill time. `start_new_session=True` runs `setsid()` in the
        # child before exec, which POSIX guarantees makes the new process
        # GROUP's id equal the child's own pid -- so this is not a
        # measurement that could race, it is the id `Popen` already fixed
        # the moment it forked. `kill_process_group` used to call
        # `os.getpgid(proc.pid)` at the point of killing instead: if the
        # leader had ALREADY exited and been reaped by then (a `.poll()`/
        # `.wait()` elsewhere between spawn and cleanup), the OS is free to
        # hand that exact pid to a brand new, unrelated process, and
        # `getpgid` on THAT pid returns THAT process' group -- `killpg`
        # would then signal something this test never started. Storing the
        # id at spawn removes the reuse window entirely: it is correct for
        # as long as `proc` exists, reaped or not.
        proc.pgid = proc.pid
        # Recorded in the same breath, for the same reason: a `None` here
        # (process already gone, or no /proc) means kill-time verification
        # is not possible either, and `kill_process_group` falls back to
        # the old unverified signal rather than refusing to clean up at
        # all.
        proc.pgid_start_ticks = (
            _proc_start_ticks(proc.pid) if _PROC_SUPPORTED else None)
    # Auto-tracked by whichever test's `gate_processes` fixture is
    # currently active (autouse, see below) -- a caller that ALSO does its
    # own explicit `gate_processes(proc)` registration (the pre-existing
    # usage this repo's tests already wrote) just double-registers into the
    # same list, which `gate_processes`'s teardown already tolerates (a
    # `poll()` check before each kill, not an assumption every entry is
    # still alive and untouched). This is what closes the gap the previous
    # design left: a test that drives `popen_gate` directly and then fails
    # an assertion before reaching its own manual `finally:` cleanup used to
    # leak that child past the test's own end; now it does not, whether or
    # not that test remembers to register anything itself.
    if _AMBIENT_GATE_TRACKER is not None:
        _AMBIENT_GATE_TRACKER(proc)
    return proc


def kill_process_group(proc):
    """Kill `proc` and everything it started (see `popen_gate`). Best-effort:
    a process that already exited, or one this user cannot signal, is not an
    error here -- the caller is about to give up on it either way.

    Uses `proc.pgid` -- recorded by `popen_gate` at spawn time -- in
    preference to a fresh `os.getpgid(proc.pid)` here. A caller that built
    `proc` some other way (bypassing `popen_gate`) has no such attribute, so
    the live lookup remains as a fallback for that case only; see
    `popen_gate`'s comment on `proc.pgid` for why the fresh lookup is the
    one with the reuse race and should not be reached for anything spawned
    through here.

    A recorded `proc.pgid` is not itself immune to reuse: once the whole
    group this pgid names has exited (the ordinary case for a short-lived
    gate command -- `run_gate` reaps the direct child via `communicate()`
    on every non-timeout call, and a command with no lingering grandchild
    takes the rest of the group with it), the kernel is free to hand that
    exact number to a brand new, unrelated `setsid` leader, and this
    function can be called on the stale `proc` well after that -- teardown
    iterates every tracked proc regardless of whether it already exited.
    So when `proc.pgid_start_ticks` was recorded (non-`None`, meaning
    `_PROC_SUPPORTED` and the read succeeded at spawn), this re-reads the
    SAME field for the pgid now and refuses to signal on a mismatch --
    that pgid no longer names the process this call is trying to clean up,
    and guessing would kill whatever unrelated thing holds it now. No
    recorded start time (no /proc, or the `getpgid` fallback path, which
    never had one to record) falls back to the old, unverified signal --
    the only thing possible there, and no worse than before this check
    existed.

    A REAPED leader (`_proc_start_ticks(pgid)` reads `None` -- its `/proc`
    entry is gone entirely, not merely stale) is deliberately treated as
    "cannot signal", not distinguished from a genuinely reused pgid by any
    further heuristic. A start-time LOWER BOUND was tried here once (scan
    `/proc` for any live process in this pgid whose own start ticks are at
    or after the leader's recorded start, on the theory that a genuine
    surviving grandchild can only have started after its leader made the
    group) and reverted: the bound cannot actually tell the two cases
    apart. Once a pgid IS fully reused by an unrelated `setsid` leader,
    every member of that brand-new group necessarily started AFTER our own
    leader did too -- reuse cannot happen before our leader existed to be
    reaped in the first place -- so the same lower bound that is supposed
    to prove "this is our surviving grandchild" is satisfied by "this is
    someone else's group that happens to reuse our old number" just as
    reliably. A heuristic that cannot discriminate the case it exists to
    rule out is not a heuristic, it is a guess wearing one, and this
    function `killpg`s a group other code may not own -- so the guess costs
    an unrelated process, not merely a wrong test assertion. The safe
    property this file keeps instead: the leader stays UN-REAPED (nothing
    here calls `wait`/`communicate`/`poll` on it) for as long as it is this
    function's job to signal it, so `pgid` cannot have been recycled out
    from under a call that has not yet reaped it -- `killpg` happens first,
    the reap (in `gate_processes`'s teardown, or `run_gate`'s post-timeout
    `communicate()`) always happens after. If the leader was ALREADY reaped
    by the time this runs -- some other code called `communicate()`/`wait()`
    on it first, the one contract this function depends on and cannot
    itself enforce -- the pgid is no longer provably ours, and this skips
    `killpg` entirely rather than guess: a grandchild left behind by that
    one caller may leak, which is a smaller cost than signalling a process
    group this call can no longer prove it started.
    """
    if os.name == "nt":
        job = getattr(proc, "job", None)
        if job:
            # Reaches every descendant regardless of whether the direct
            # child (`proc.pid`) is still alive -- see `_win_job_for`'s
            # docstring. `TerminateJobObject` kills every process currently
            # assigned to the job in one call; `KILL_ON_JOB_CLOSE` (set at
            # job creation) would do the same on `CloseHandle` alone, but
            # calling `TerminateJobObject` explicitly first makes the kill
            # happen HERE rather than whenever the handle happens to be
            # collected. `proc.job = None` makes this idempotent: a proc
            # double-registered into `gate_processes` (see `popen_gate`'s
            # docstring) reaches this twice, and the second call must not
            # re-terminate an already-closed handle.
            _kernel32.TerminateJobObject(job, 1)
            _kernel32.CloseHandle(job)
            proc.job = None
        else:
            # No job to fall back on (creation/assignment failed at spawn,
            # or `proc` was built some other way than `popen_gate`) -- the
            # old tree walk, unchanged. Still correct for the ordinary case
            # (direct child still alive); still loses an already-orphaned
            # descendant, which is the exact gap a job object closes.
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                            capture_output=True, timeout=30, check=False)
    else:
        pgid = getattr(proc, "pgid", None)
        start_ticks = getattr(proc, "pgid_start_ticks", None)
        try:
            if pgid is None:
                pgid = os.getpgid(proc.pid)
            elif _PROC_SUPPORTED and start_ticks is not None:
                current = _proc_start_ticks(pgid)
                if current is None:
                    print(
                        f"crew_fixtures: skipping killpg({pgid}) - its "
                        "leader has already been reaped, so this pgid "
                        "cannot be proven to still be ours; a surviving "
                        "grandchild in this group may leak rather than "
                        "risk signalling a group we do not own",
                        file=sys.stderr)
                    pgid = None
                elif current != start_ticks:
                    print(
                        f"crew_fixtures: skipping killpg({pgid}) - its "
                        "process start time no longer matches what was "
                        "recorded at spawn, so this pgid may have been "
                        "reused by an unrelated process", file=sys.stderr)
                    pgid = None
            if pgid is not None:
                os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
    try:
        proc.kill()
    except OSError:
        pass


def bash_command(argv):
    """A Git Bash start with every argument quoted. Python quotes only for a
    space, and Git Bash then reads an apostrophe or a brace itself."""
    if os.name != "nt":
        return argv
    return " ".join(f'"{arg}"' for arg in argv)


def run_gate(cmd, *, timeout=GATE_SUBPROCESS_TIMEOUT_S, input=None,  # pylint: disable=redefined-builtin
             check=False, capture_output=False, text=None, stdin=None,
             stdout=None, stderr=None, cwd=None, env=None):
    """`subprocess.run`, but a timeout kills the child's whole process GROUP
    before the retry-drain, not just the one pid `subprocess.run` started.

    `subprocess.run`'s own `timeout` handling -- see cpython's `subprocess.py`
    -- kills only the direct child, then calls `communicate()` a SECOND time,
    with no timeout at all, to collect whatever output is left. That second
    call is the hang: see `popen_gate`'s docstring for why a grandchild can
    keep the pipe open past the direct child's own death. Every verify-gate
    spawn in this suite must go through here (or `popen_gate` for the one
    hand-rolled concurrent case) instead of raw `subprocess.run`/`Popen`, so a
    hung gate fails as a named `TimeoutExpired` within `timeout` seconds
    instead of wedging the whole session -- see
    test_verify_gate_stop_gate_record.py's account of test_34 for the run
    that first exposed this.
    """
    if input is not None:
        if stdin is not None:
            raise ValueError("input and stdin are mutually exclusive")
        stdin = subprocess.PIPE
    if capture_output:
        if stdout is not None or stderr is not None:
            raise ValueError(
                "capture_output and stdout/stderr are mutually exclusive")
        stdout = subprocess.PIPE
        stderr = subprocess.PIPE

    popen_kwargs = {"cwd": cwd, "env": env, "stdin": stdin, "stdout": stdout,
                    "stderr": stderr}
    if text is not None:
        popen_kwargs["text"] = text

    proc = popen_gate(cmd, **popen_kwargs)
    try:
        out, err = proc.communicate(input=input, timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_process_group(proc)
        # Bounded drain: every holder of the pipe is now dead, so this
        # returns fast -- but "fast" is not trusted blindly, hence the bound.
        try:
            out, err = proc.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            out, err = None, None
        raise subprocess.TimeoutExpired(
            cmd, timeout, output=out, stderr=err) from None
    result = subprocess.CompletedProcess(cmd, proc.returncode, out, err)
    if check and proc.returncode:
        raise subprocess.CalledProcessError(proc.returncode, cmd, out, err)
    return result


def guard_command(scripts, guard, route, *args, env=None, path=None):
    """(argv, env) for one guard, started either way (CLDDEV-338): `route` "wrapper" runs `<guard>.sh`,
    "module" runs the python file that holds its decision, with the flags, arguments and environment the
    dispatcher's own table gives a direct run. promote-gate's module needs `--as-wrapper` to answer for
    its wrapper's shell checks too. `path`, a case's own PATH, picks the module's interpreter, so a
    `python3` shim on it is what starts."""
    import crew_hook  # pylint: disable=import-outside-toplevel
    scripts = pathlib.Path(scripts)
    env = dict(env or os.environ)
    if route == "wrapper":
        bash = resolve_bash()
        if bash is None:
            raise RuntimeError("no usable bash: the wrapper route cannot run here")
        return [bash, (scripts / f"{guard}.sh").as_posix(), *args], env
    if route != "module":
        raise ValueError(f"route is 'wrapper' or 'module', not {route!r}")
    spec = crew_hook.DIRECT[f"{guard}.sh"]
    extra = ("--as-wrapper",) if guard == "promote-gate" else ()
    python = shutil.which("python3", path=path) if path and os.name != "nt" else None
    env.update(spec.env)
    return [python or sys.executable, *spec.flags, str(scripts / spec.module), *spec.args, *extra, *args], env


# A promote suite's flavours for a Bash call: "sh" is the gate's module, as the dispatcher starts it, and
# "wrapper" is promote-gate.sh, for what only the shell does (no python, its own deadline and messages).
BASH_GATES = ("sh", "wrapper")


def bash_gate(flavour, scripts, env, path=None):
    """(argv, env) of the promote gate for one of BASH_GATES."""
    if flavour == "wrapper" and resolve_bash() is None:
        pytest.skip("no MSYS/POSIX bash")
    return guard_command(scripts, "promote-gate", "wrapper" if flavour == "wrapper" else "module",
                         env=env, path=path)


def run_guard(scripts, guard, route, *args, **kwargs):
    """`guard_command`, run. `kwargs` are `run_gate`'s; output is captured as text by default."""
    command, env = guard_command(scripts, guard, route, *args, env=kwargs.pop("env", None))
    kwargs.setdefault("capture_output", True)
    kwargs.setdefault("text", True)
    return run_gate(command, env=env, **kwargs)


@pytest.fixture(autouse=True)
def gate_processes():
    """Hygiene, not a check: kills every tracked gate's whole process GROUP
    at test teardown, regardless of whether the test passed, failed, or
    raised partway through -- and makes no assertion of its own about what
    it finds still running.

    `run_gate` already cleans up its OWN spawn on a `TimeoutExpired`, but a
    test that drives `popen_gate` directly (concurrent-lock tests, the
    stdin-bound tests that hold a pipe open on purpose) owns its process for
    the whole test body, and an assertion failing partway through skips
    whatever manual `finally:` cleanup that test wrote. A gate left running
    past its own test can still be holding `.crew/.verify-gate.lock`, which
    then fails the NEXT test to spawn one for a reason that has nothing to
    do with what that next test is actually checking.

    AUTOUSE, and every `popen_gate` call registers itself here automatically
    (see `_AMBIENT_GATE_TRACKER`) -- this used to require a test to request
    the fixture BY NAME and then call it explicitly on every `Popen`, and
    nothing in the verify-gate test modules actually did, which made the
    whole mechanism dead weight everywhere it mattered. Explicit
    `gate_processes(proc)` registration (still exported, still exercised by
    test_crew_fixtures.py's own meta-test of this fixture) is now redundant
    with the automatic path rather than required by it -- calling it anyway
    just double-registers into the same list, which the teardown loop below
    already tolerates via its `poll()` check. Cheap where it does nothing:
    a test file that never calls `popen_gate` leaves `procs` empty and this
    loop a no-op, so making it autouse suite-wide costs nothing there.
    """
    # pylint: disable=global-statement  # save/restore of the ambient
    # tracker for the duration of this fixture's yield, not a persistent
    # mutation - see the previous_tracker restore in the finally below.
    global _AMBIENT_GATE_TRACKER
    procs = []
    previous_tracker = _AMBIENT_GATE_TRACKER
    _AMBIENT_GATE_TRACKER = procs.append
    try:
        yield procs.append
    finally:
        _AMBIENT_GATE_TRACKER = previous_tracker
    for proc in procs:
        if os.name == "nt":
            # Unchanged: Windows' equivalent of the POSIX gap below is a
            # separate question (taskkill against an already-exited PID
            # behaves differently again) and is win-repo's call per the
            # OWNER RULE, not decided here - see TODO.md.
            if proc.poll() is None:
                kill_process_group(proc)
            else:
                continue
        else:
            # POSIX: killpg REGARDLESS of whether the direct child (the
            # process GROUP LEADER) has already exited. Gating on
            # `proc.poll() is None` skipped exactly the case this fixture
            # exists for - a rule that backgrounds a grandchild and returns
            # immediately leaves the leader's own poll() non-None almost
            # instantly, while the grandchild it forked keeps running in
            # the SAME process group for as long as it likes (test_34b's
            # leaked `sleep 20`, before that test grew its own explicit
            # pid-based cleanup). A process group survives its leader's
            # exit as long as any member is still alive, so `os.killpg` via
            # `kill_process_group` still reaches it; `kill_process_group`
            # already treats a `ProcessLookupError` (the group is gone too,
            # or the leader's now-reused pid resolves to an unrelated
            # process' group) as nothing left to do, which is the
            # unavoidable, accepted cost of signalling by a possibly-
            # recycled pid in a best-effort test-teardown path, not
            # production code.
            kill_process_group(proc)
        # SIGKILL/taskkill only ends execution -- the pid stays a zombie,
        # still answering `os.kill(pid, 0)`, until something reaps it.
        # `kill_process_group`'s OWN callers (`run_gate`'s timeout path)
        # get that for free from the `communicate()` retry right after
        # it; this fixture has no such second call, so it does the
        # `wait()` itself.
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass


def _usable(candidate):
    """Does this bash actually run a script living at a Windows path?

    This is the whole point of the module-level probe. `shutil.which("bash")`
    answers "is there a file called bash", which is not the question. Under
    PowerShell on Windows it returns `C:\\WINDOWS\\system32\\bash.EXE` -- WSL's
    -- which cannot open a Windows path at all: handed one it exits 127 with
    "No such file or directory" for a file that demonstrably exists.
    """
    tmp = tempfile.mkdtemp()
    try:
        script = os.path.join(tmp, "probe.sh")
        # newline="\n": a CRLF script dies on its shebang as `bad interpreter`.
        with open(script, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(f"exit {_PROBE_EXIT}\n")
        try:
            done = subprocess.run(
                [candidate, script.replace("\\", "/")],
                capture_output=True, text=True, timeout=30,
                stdin=subprocess.DEVNULL, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        return done.returncode == _PROBE_EXIT
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def resolve_bash():
    """A bash that can run a script at a Windows path, or None.

    Returns None rather than a path that will not work, so a caller can SKIP the
    `sh` flavour instead of parametrizing it in and collecting failures. The
    previous version of this logic lived copied in six test modules and treated
    "a bash was found" as "a working bash was found"; under PowerShell that made
    `_HAS_BASH` True against WSL's bash and 52 tests failed with `assert 127 ==
    2`. Two agents independently reported that as pre-existing breakage on main
    -- a harness assumption wearing the label of a regression.

    Every candidate is PROVED by running one, because the failure mode here is
    precisely that a plausible-looking path does not work.
    """
    global _BASH  # pylint: disable=global-statement
    if _BASH != "unprobed":
        return _BASH

    candidates = []
    found = shutil.which("bash")
    if found:
        parts = pathlib.Path(found).parts
        lower = [p.lower() for p in parts]
        # Git for Windows ships two bashes. usr/bin/bash.exe is the raw MSYS
        # binary and cannot resolve its own mount table when launched from
        # python.exe; bin/bash.exe is the shim that bootstraps MSYS first.
        if "usr" in lower and "bin" in lower:
            shim = pathlib.Path(*parts[:lower.index("usr")]) / "bin" / "bash.exe"
            if shim.exists():
                candidates.append(str(shim))
        candidates.append(found)
    # Named last, never by editing PATH. Prepending Git's bin/ to PATH is what
    # makes `check-marketplace.py` hang -- it moves `git` to a build that never
    # returns for that script -- so the two gates would want opposite
    # environments. Resolving the interpreter here leaves PATH alone.
    for guess in (r"C:\Program Files\Git\bin\bash.exe",
                  r"C:\Program Files (x86)\Git\bin\bash.exe"):
        if guess not in candidates and os.path.isfile(guess):
            candidates.append(guess)

    for candidate in candidates:
        if _usable(candidate):
            _BASH = candidate
            return _BASH

    print(
        "crew tests: no usable bash - the 'sh' flavour is SKIPPED, not failed. "
        + (f"Found {found!r} but it cannot run a script at a Windows path."
           if found else "No bash on PATH.")
        + " Install Git for Windows, or run the suite from Git Bash.",
        file=sys.stderr,
    )
    _BASH = None
    return _BASH


# What the `msys_tmp_pinned` holder runs: announce itself, then wait on stdin
# so it exits when the block ends. A module constant so a test can swap in a
# holder that starts but never announces.
_PIN_HOLDER_SCRIPT = "echo pinned; read -r _"

# How long `msys_tmp_pinned` waits for the holder's "pinned" line. A sane
# bash prints it in well under a second; a stalled one must not sit in
# readline() until the CI job's own limit (T-0110 review round 1).
PIN_STARTUP_TIMEOUT_S = 30

# After killing a holder that never announced, how long to let its stdout
# reader drain before raising anyway (the reader is a daemon thread).
PIN_READER_GRACE_S = 5


def first_line_within(proc, bound_s, who, consequence=""):
    """`proc`'s first stdout line, read within `bound_s` seconds, or a
    RuntimeError naming `who` once `proc` has been stopped.

    A reader thread with a bounded join, because select() does not work on
    Windows pipes. On timeout it closes `proc`'s stdin, kills it, waits with
    a bound, and gives the reader `PIN_READER_GRACE_S` to drain. Closing
    stdin first matters: Git's bin/bash.exe is a shim whose usr/bin/bash.exe
    child also holds stdout, and killing the shim leaves that child running
    until its `read` sees EOF. `proc` needs stdin and stdout pipes."""
    lines = []
    reader = threading.Thread(
        target=lambda: lines.append(proc.stdout.readline()), daemon=True)
    reader.start()
    reader.join(bound_s)
    if not reader.is_alive():
        return lines[0] if lines else ""
    proc.stdin.close()
    proc.kill()
    proc.wait(timeout=GATE_SUBPROCESS_TIMEOUT_S)
    reader.join(PIN_READER_GRACE_S)
    raise RuntimeError(
        f"{who} did not announce itself within {bound_s}s; killed it "
        f"(exit {proc.poll()})" + (f" {consequence}" if consequence else "")
        + ("" if not reader.is_alive() else
           f"; its stdout reader was still blocked {PIN_READER_GRACE_S}s "
           "later, so a grandchild still holds the pipe"))


@contextlib.contextmanager
def msys_tmp_pinned(bash, poisoned_env):
    """Run a block that starts MSYS processes under `poisoned_env` (TMP/TEMP
    pointing somewhere that is not a directory) without turning `/tmp` into
    that path for every other Git-Bash process on the host.

    Git for Windows mounts `/tmp` as `usertemp` (its etc/fstab), resolved
    from the TMP/TEMP of the process that CREATES the MSYS runtime's
    per-user, per-installation shared mount table - and every MSYS process
    started while that region lives shares it. A child handed TMP=<a file>
    that happens to be the first MSYS process on an idle host therefore
    breaks every bash any other pytest-xdist worker starts meanwhile:
    `bash.exe: warning: /tmp must be a valid directory name`, then `VERIFY
    GATE: cannot create temp file` in an unrelated test (T-0110; CI jobs
    109709668000 and 109307433677).

    This holds one MSYS process, started with THIS process' environment,
    open for the whole block, so the region already exists - created sane -
    when the block's own children start, and they join it instead. The
    holder waits on its stdin rather than sleeping, so it exits as soon as
    the block ends or this process dies. Before yielding it proves the pin
    took: a probe of `bash` under `poisoned_env` must see `/tmp` as a
    directory, or this raises instead of running a test that would poison
    the host. The region is per installation, so `bash` must belong to the
    same MSYS install the block's children use: for the deleted verify-gate.ps1
    (L-0869), that was `gate_bash(...)`, which asked the gate's own resolver.

    `test_msys_tmp_pin.py` checks both halves: the hazard, on a private copy
    of the runtime, and that every crew test overriding TMP/TEMP runs here.
    A no-op off Windows and when `bash` is None (such callers skip anyway).
    """
    if bash is None or not sys.platform.startswith("win"):
        yield
        return
    holder = subprocess.Popen(
        [bash, "-c", _PIN_HOLDER_SCRIPT], env=dict(os.environ),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
    try:
        # The bound is read at call time so a test can shorten it.
        ready = first_line_within(
            holder, PIN_STARTUP_TIMEOUT_S,
            f"msys_tmp_pinned: holder {bash!r}",
            "rather than run the block unpinned").strip()
        if ready != "pinned":
            raise RuntimeError(
                f"msys_tmp_pinned: holder {bash!r} did not start "
                f"(read {ready!r}, exit {holder.poll()})")
        probe = subprocess.run(
            [bash, "-c", "if [ -d /tmp ]; then echo tmp-is-dir; fi"],
            env=poisoned_env, capture_output=True, text=True, encoding="utf-8",
            check=False,
            timeout=GATE_SUBPROCESS_TIMEOUT_S)
        if probe.stdout.strip() != "tmp-is-dir":
            raise RuntimeError(
                "msys_tmp_pinned: a process under the poisoned env still "
                f"does not see /tmp as a directory (stdout={probe.stdout!r} "
                f"stderr={probe.stderr!r}) - the pin did not take, so the "
                "block would poison /tmp for the whole host")
        yield
    finally:
        try:
            holder.stdin.close()
        except OSError:
            pass
        try:
            holder.wait(timeout=GATE_SUBPROCESS_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            holder.kill()
            # Bounded too: a TimeoutExpired here names the stuck holder
            # instead of hanging the run.
            holder.wait(timeout=GATE_SUBPROCESS_TIMEOUT_S)


_BASH_NO_PREPEND = "unprobed"


def resolve_bash_no_prepend():
    """A bash that does NOT silently prepend `/mingw64/bin:/usr/bin` ahead
    of whatever PATH a caller hands the subprocess -- for tests that
    shadow a real tool (mktemp, cygpath, ...) with a stub placed first on
    PATH, where `resolve_bash()`'s ordinary pick (Git for Windows' `bin/
    bash.exe` launcher shim) always finds the REAL tool first regardless
    of what PATH the test built.

    Proven directly: `bin/bash.exe` handed a PATH with a stub dir first
    still reports `${PATH%%:*}` as `/mingw64/bin` and `command -v mktemp`
    as `/usr/bin/mktemp` -- the stub is never reached, so a test relying
    on it (counting invocations, or failing on demand) silently exercises
    nothing.

    On Windows this returns Git for Windows' OTHER bash, `usr/bin/
    bash.exe` (confirmed empirically: PATH survives through it
    unchanged). This is narrower than it sounds and does not contradict
    `test_the_cygpath_branch_is_taken_when_cygpath_is_present`'s finding
    that usr/bin/bash.exe "cannot exec any native Windows executable at
    all": that test scopes PATH down to ONLY a symlink-only directory
    (`_scoped_tools_dir`/`_NEEDED_TOOLS`), which is exactly the case usr/
    bin/bash.exe cannot resolve, because nothing bootstraps its POSIX-to-
    Windows mount table for a tool reachable ONLY via a symlink placed
    outside its own install tree. A caller here instead PREPENDS a stub
    dir onto this process's own INHERITED PATH (via `shell_path`), so
    every real external tool the gate needs (git, sed, mktemp, ...) stays
    reachable exactly where usr/bin/bash.exe's own fstab already mounts
    it -- verified directly for this repo's gate: `git --version` and a
    real `mktemp` both resolve and exec fine under usr/bin/bash.exe with
    an inherited-plus-prepended PATH, and a full verify-gate.sh run
    completes and reaches a stubbed `mktemp` (counter advances) instead
    of silently using the real one. Use this ONLY for a PATH built by
    prepending onto the inherited PATH, never for one scoped to symlinks
    only -- that case stays on `resolve_bash()`'s shim (or a `skipif`
    naming this file's docstring, per the cygpath test above) instead.

    Returns None -- skip the test, not fail it -- when this machine has
    no Git for Windows `usr/bin/bash.exe`, or it fails the same
    executability probe `resolve_bash()` uses (`_usable`).

    Windows only. Off Windows it returns None without probing anything:
    there is no prepending launcher to route around, so a caller uses
    `resolve_bash()` there and never calls this at all. None, rather than
    a quiet alias of `resolve_bash()`, so a caller that forgets the
    `os.name` branch skips visibly instead of silently testing the wrong
    bash.
    """
    global _BASH_NO_PREPEND  # pylint: disable=global-statement
    if _BASH_NO_PREPEND != "unprobed":
        return _BASH_NO_PREPEND

    if os.name != "nt":
        _BASH_NO_PREPEND = None
        return _BASH_NO_PREPEND

    for guess in (r"C:\Program Files\Git\usr\bin\bash.exe",
                  r"C:\Program Files (x86)\Git\usr\bin\bash.exe"):
        if os.path.isfile(guess) and _usable(guess):
            _BASH_NO_PREPEND = guess
            return _BASH_NO_PREPEND

    print(
        "crew tests: no usable non-prepending bash (Git for Windows' "
        "usr/bin/bash.exe) - a PATH-shadowing 'sh' test is SKIPPED, not "
        "failed.", file=sys.stderr,
    )
    _BASH_NO_PREPEND = None
    return _BASH_NO_PREPEND


_PWSH = "unprobed"


def resolve_pwsh():
    """PowerShell 7, or None when this machine has none.

    `shutil.which("pwsh")` alone is not enough here, and the reason is the
    mirror image of `resolve_bash`'s: pwsh is NOT on Git Bash's PATH on this
    repo's own development machine, so a suite launched from Git Bash skipped
    every `.ps1` case while reporting a pass. The install location is named as
    a fallback rather than assumed, so a machine that really has no pwsh still
    SKIPS instead of failing -- `which` first, because a pwsh somewhere else on
    PATH is the one the user means.

    Deliberately not `powershell.exe`: the `.ps1` hooks are registered for
    PowerShell 7 (`shell: "powershell"` -> pwsh) and Windows PowerShell 5.1
    differs in ways these scripts rely on, `ConvertFrom-Json` included.
    """
    global _PWSH  # pylint: disable=global-statement
    if _PWSH != "unprobed":
        return _PWSH

    found = shutil.which("pwsh")
    candidates = [found] if found else []
    for guess in (r"C:\Program Files\PowerShell\7\pwsh.exe",
                  r"C:\Program Files (x86)\PowerShell\7\pwsh.exe"):
        if guess not in candidates and os.path.isfile(guess):
            candidates.append(guess)
    _PWSH = candidates[0] if candidates else None
    if _PWSH is None:
        print("crew tests: no pwsh - the '.ps1' flavour is SKIPPED, not "
              "failed.", file=sys.stderr)
    return _PWSH


def resolve_windows_powershell():
    """Windows PowerShell 5.1, or None off Windows. Only for a suite that compares
    a `.ps1` on both PowerShells; everything else asks `resolve_pwsh`."""
    if os.name != "nt":
        return None
    path = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32",
                        "WindowsPowerShell", "v1.0", "powershell.exe")
    return path if os.path.isfile(path) else None


# --- per-test pwsh startup-profile isolation (L-0557) -------------------------
#
# pwsh reads `$XDG_CACHE_HOME/powershell/StartupProfileData-NonInteractive` at
# start-up and rewrites it at exit. Concurrent pwsh sharing one file race on
# it, and a reader that catches it half-written dies before running anything:
# "Stack overflow." (-6) or SIGSEGV (-11). conftest gives every test its own
# XDG_CACHE_HOME and installs `pwsh_cache_audit` so a pwsh spawned without one
# is refused. No retry and no crash-signature matching, by owner decision.
# On Windows pwsh keeps the profile under LOCALAPPDATA, so the variable is a
# no-op there and the check still passes.

# The directory a pwsh spawn's XDG_CACHE_HOME must sit under right now: the
# current test's own cache dir during a test, the session dir outside one, None
# before conftest's configure and after its unconfigure (the check is off).
_PWSH_CACHE_ROOT = None
_PWSH_CACHE_SESSION = None
_PWSH_AUDIT_INSTALLED = False
_PWSH_NAMES = ("pwsh", "powershell")


def pwsh_cache_session_dir():
    """The session-wide XDG_CACHE_HOME conftest set at configure, or None."""
    return _PWSH_CACHE_SESSION


def _argv0(executable, args):
    """argv[0] as text: `executable` when given, else the first element of a
    list, else the first token of a command-line string (quoted or not)."""
    if executable is not None:
        return os.fsdecode(executable)
    if isinstance(args, (str, bytes, os.PathLike)):
        line = os.fsdecode(args).lstrip()
        if line.startswith('"'):
            return line[1:].split('"', 1)[0]
        return line.split(None, 1)[0] if line else ""
    try:
        first = list(args)[0]
    except (TypeError, IndexError):
        return ""
    return os.fsdecode(first)


def _is_pwsh(argv0):
    base = re.split(r"[\\/]", argv0)[-1].lower()
    if base.endswith(".exe"):
        base = base[:-4]
    return base in _PWSH_NAMES


def _env_get(env, key):
    if env is None:
        env = os.environ
    for name, value in env.items():
        name = os.fsdecode(name)
        if name == key or (os.name == "nt" and name.upper() == key):
            return os.fsdecode(value)
    return None


def _norm(path):
    return os.path.normcase(os.path.realpath(path))


def pwsh_cache_violation(executable, args, env, allowed_root):
    """None when the spawn is not pwsh, or its XDG_CACHE_HOME sits under
    `allowed_root`; else a one-line reason. `env is None` means os.environ,
    as for subprocess. Pure: the audit hook supplies the arguments."""
    if not _is_pwsh(_argv0(executable, args)):
        return None
    value = _env_get(env, "XDG_CACHE_HOME")
    if value is None:
        return "XDG_CACHE_HOME is unset, so pwsh would use the user default ~/.cache"
    if not value:
        return "XDG_CACHE_HOME is empty, so pwsh would use the user default ~/.cache"
    if _norm(value) == _norm(os.path.join(os.path.expanduser("~"), ".cache")):
        return f"XDG_CACHE_HOME={value} is the user default, shared by every pwsh"
    root = _norm(allowed_root)
    here = _norm(value)
    if here != root and not here.startswith(root.rstrip(os.sep) + os.sep):
        return f"XDG_CACHE_HOME={value} is outside this test's directory {allowed_root}"
    return None


def pwsh_cache_audit(event, payload):
    """`sys.addaudithook` callback: refuse a pwsh spawn whose cache is not
    this test's own. Raising aborts the spawn before the process exists."""
    if event != "subprocess.Popen" or _PWSH_CACHE_ROOT is None:
        return
    executable, args, _cwd, env = payload
    reason = pwsh_cache_violation(executable, args, env, _PWSH_CACHE_ROOT)
    if reason:
        raise RuntimeError("pwsh spawned without its own XDG_CACHE_HOME (L-0557): " + reason)


def install_pwsh_cache_audit():
    """Install the audit hook once per process; hooks cannot be removed."""
    global _PWSH_AUDIT_INSTALLED  # pylint: disable=global-statement
    if not _PWSH_AUDIT_INSTALLED:
        sys.addaudithook(pwsh_cache_audit)
        _PWSH_AUDIT_INSTALLED = True


def set_pwsh_cache_session(path):
    """Record the session dir (or None) and make it the current root."""
    global _PWSH_CACHE_SESSION, _PWSH_CACHE_ROOT  # pylint: disable=global-statement
    _PWSH_CACHE_SESSION = path
    _PWSH_CACHE_ROOT = path


# --- per-test home isolation (L-0709) -----------------------------------------
#
# conftest points HOME (and USERPROFILE, XDG_CONFIG/DATA/STATE_HOME) at a
# directory of each test's own, so a spawned crew script that recomputes
# `~/.claude/crew/config.json` reads an empty home, not the operator's. Patching
# `crew_config.GLOBAL_CONFIG_PATH` reaches this process only: crew-context.sh
# printed the operator's inert `autopilot.*` keys into a test that expects
# silence (L-0729), and `crew_autopilot.py status` read `mode: plan` (L-0704).
#
# `home_audit` is the runtime check behind it. While a test runs it refuses,
# and records, an in-process open under a real home and a spawn whose HOME or
# USERPROFILE is a real home; conftest's teardown fails the test with every
# recorded path. Not the whole home is refused: a CI checkout, the
# interpreter, its user site and the temp directory can live under it, so
# those prefixes (`home_allowed_prefixes`) are allowed.

# Carries the real homes, os.pathsep-joined, from the first pytest process to
# every process it starts: an xdist worker inherits the controller's ALREADY
# isolated HOME, so it cannot read the real one back from HOME itself.
REAL_HOME_VAR = "CREW_TEST_REAL_HOME"
HOME_VARS = ("HOME", "USERPROFILE")
XDG_HOME_DIRS = (("XDG_CONFIG_HOME", ".config"), ("XDG_DATA_HOME", ".local/share"),
                 ("XDG_STATE_HOME", ".local/state"))

_HOME_GUARD = None        # normalised real homes while a test runs, else None
_HOME_ALLOWED = ()        # normalised prefixes under a real home that may be opened
_HOME_AUDIT_INSTALLED = False
HOME_VIOLATIONS = []
_SPAWN_ENV_EVENTS = ("os.posix_spawn", "os.spawn", "os.exec")
# The operator's Claude directory under each real home: never allowed through
# an import-path prefix (`home_allowed_prefixes`).
CLAUDE_DIR_NAME = ".claude"


def _home_norm(path):
    return os.path.normcase(os.path.abspath(os.fsdecode(path)))


def _home_spellings(path):
    """`path` as written and as resolved: a symlink outside the home that
    points into it must not get past a check on the spelling alone."""
    norm = _home_norm(path)
    real = os.path.normcase(os.path.realpath(norm))
    return (norm,) if real == norm else (norm, real)


def _under(path, roots):
    for root in roots:
        if path == root or path.startswith(root.rstrip(os.sep) + os.sep):
            return True
    return False


def real_homes(environ=None):
    """The operator's real home directories: `REAL_HOME_VAR` when a parent
    pytest already recorded them, else HOME, USERPROFILE and the password
    database's entry -- a child given no HOME at all falls back to that one."""
    environ = os.environ if environ is None else environ
    recorded = environ.get(REAL_HOME_VAR)
    if recorded:
        return tuple(p for p in recorded.split(os.pathsep) if p)
    found = [environ.get(name) for name in HOME_VARS]
    try:
        import pwd  # pylint: disable=import-outside-toplevel
        found.append(pwd.getpwuid(os.getuid()).pw_dir)
    except (ImportError, KeyError, AttributeError):
        pass
    homes = []
    for path in found:
        if path and os.path.isabs(path) and path not in homes:
            homes.append(path)
    return tuple(homes)


def home_allowed_prefixes(repo_root, homes=()):
    """What a test may open even under a real home: the checkout, the
    interpreter and its import path (user site included), and the system temp
    directory pytest's basetemp sits in (USERPROFILE\\AppData\\Local\\Temp on
    Windows). A prefix that is a real home, or holds one (`PYTHONPATH=$HOME`),
    is dropped: allowing it would allow the whole home. So is any prefix at,
    inside or above a real home's `.claude`, except the checkout and the
    running interpreter's own prefix (a venv at `~/.claude/venv`)."""
    import site  # pylint: disable=import-outside-toplevel
    paths = [repo_root, sys.prefix, sys.base_prefix, sys.exec_prefix, tempfile.gettempdir()]
    paths.extend(p for p in sys.path if p)
    try:
        paths.append(site.getusersitepackages())
    except AttributeError:
        pass
    home_roots = [s for h in homes for s in _home_spellings(h)]
    claude_dirs = [s for h in homes for s in _home_spellings(os.path.join(h, CLAUDE_DIR_NAME))]
    # The running interpreter's own prefixes, unless one is at or above a
    # `.claude`: a venv at ~/.claude/venv must still import its stdlib and
    # site-packages, and holds no crew config.
    interpreter = [v for p in (sys.prefix, sys.base_prefix, sys.exec_prefix)
                   for v in _home_spellings(p)
                   if not any(_under(c, (v,)) for c in claude_dirs)]
    seen = []
    for index, path in enumerate(paths):
        for variant in _home_spellings(path):
            if variant in seen or any(_under(h, (variant,)) for h in home_roots):
                continue
            # An import path at, inside or above `<home>/.claude` (an ordinary
            # `PYTHONPATH=~/.claude`) would exempt the operator's crew config,
            # the file this audit exists for. The checkout (index 0) stays
            # allowed wherever it sits (a plugin cache is under `.claude`), and
            # so does anything under the interpreter's own prefix.
            if index and not _under(variant, interpreter) \
                    and any(_under(variant, (c,)) or _under(c, (variant,)) for c in claude_dirs):
                continue
            seen.append(variant)
    return tuple(seen)


def home_open_violation(path, homes, allowed):
    """None, or a reason when opening `path` reads or writes under a real home
    outside `allowed`. `homes` and `allowed` are normalised already (as
    `set_home_guard` and `home_allowed_prefixes` leave them). `path` may be relative (to the cwd), bytes, PathLike or
    an int file descriptor (never a violation). Pure."""
    if isinstance(path, int) or path is None:
        return None
    for spelling in _home_spellings(path):
        if _under(spelling, homes) and not _under(spelling, allowed):
            return f"opened {os.fsdecode(path)} under the real home"
    return None


def home_spawn_violation(env, homes, allowed=()):
    """None, or a reason when a spawn with environment `env` (None means
    os.environ, as for subprocess) gets a real home, or a directory inside one
    outside `allowed`, as its HOME or USERPROFILE. Pure."""
    for name in HOME_VARS:
        value = _env_get(env, name)
        if not value:
            continue
        for spelling in _home_spellings(value):
            if _under(spelling, homes) and not _under(spelling, allowed):
                return f"spawned with {name}={value}, the real home or inside it"
    return None


def home_audit(event, payload):
    """`sys.addaudithook` callback: refuse and record an open or a spawn that
    reaches a real home while a test runs. Raising aborts the call; the record
    survives code that swallows the exception."""
    if _HOME_GUARD is None:
        return
    reason = None
    if event == "open":
        reason = home_open_violation(payload[0], _HOME_GUARD, _HOME_ALLOWED)
    elif event == "subprocess.Popen":
        reason = home_spawn_violation(payload[3], _HOME_GUARD, _HOME_ALLOWED)
    elif event in _SPAWN_ENV_EVENTS:
        # os.posix_spawn(path, argv, env), os.spawn*(mode, path, args, env),
        # os.exec*(path, args, env): the environment is the last argument.
        reason = home_spawn_violation(payload[-1], _HOME_GUARD, _HOME_ALLOWED)
    if reason:
        HOME_VIOLATIONS.append(reason)
        raise RuntimeError("test reached the operator's real home (L-0709): " + reason)


def install_home_audit():
    """Install the audit hook once per process; hooks cannot be removed.

    KNOWN LIMIT (owner decision 2026-10-10, follow-up L-0761): the guard is
    PRE-OPEN only. Python raises the `open` audit event before the call, with
    the path as given, so three cases are not covered: a symlink swapped into
    the home between this check and the open, an `os.open(..., dir_fd=)`
    resolved relative to a directory descriptor (the path is checked against
    the cwd), and an open through an alias captured before this ran. The
    audit guards a test reaching the real home by accident, not one written
    to defeat it."""
    global _HOME_AUDIT_INSTALLED  # pylint: disable=global-statement
    if not _HOME_AUDIT_INSTALLED:
        sys.addaudithook(home_audit)
        _HOME_AUDIT_INSTALLED = True


def set_home_guard(homes, allowed=()):
    """Turn the audit on (`homes` a tuple of real homes) or off (None)."""
    global _HOME_GUARD, _HOME_ALLOWED  # pylint: disable=global-statement
    _HOME_GUARD = None if homes is None else tuple(
        s for h in homes for s in _home_spellings(h))
    _HOME_ALLOWED = tuple(allowed)


def guarded_homes():
    """The real homes the audit is guarding right now (empty when it is off)."""
    return _HOME_GUARD or ()


def home_env(home):
    """The variables that make `home` this process's home: HOME and USERPROFILE
    (`expanduser` reads the first on POSIX, the second on Windows) and the XDG
    base directories that would otherwise still name the real one."""
    env = {name: str(home) for name in HOME_VARS}
    for name, rel in XDG_HOME_DIRS:
        env[name] = os.path.join(str(home), *rel.split("/"))
    return env


# The full per-shell matrix. `conftest.py` registers the marker and deselects
# it from a default run; `pytest -m slow` or `--run-slow` runs it. Only the
# bash and pwsh drivers of a decision case carry it: the python driver runs
# every case by default, and the wrappers only pass stdin, the exit code and
# stdout through to that same module. On Windows each shell case costs one
# process creation plus a python start inside it (0.8-1.4 s a case measured
# by docs/review/06-windows-burn-in.md), which is what made the default run
# unfinishable there.
SLOW = pytest.mark.slow


def parity_sample(cases, ids, keep, marks=()):
    """`cases` as pytest params for a bash or pwsh driver: the ids in `keep`
    run by default -- the parity sample -- and every other case is `slow`.

    `keep` naming an id the table lacks raises at collection, so renaming a
    case cannot quietly empty the sample."""
    missing = set(keep) - set(ids)
    assert not missing, f"parity sample names unknown case(s): {sorted(missing)}"
    return [pytest.param(case, id=case_id,
                         marks=tuple(marks) + (() if case_id in keep else (SLOW,)))
            for case, case_id in zip(cases, ids)]


def sample_params(params, keep):
    """`parity_sample` for a list that is already `pytest.param`s: those
    whose id is in `keep` keep their marks, every other one gains `slow`."""
    missing = set(keep) - {p.id for p in params}
    assert not missing, f"parity sample names unknown case(s): {sorted(missing)}"
    return [pytest.param(*p.values, id=p.id,
                         marks=tuple(p.marks) + (() if p.id in keep else (SLOW,)))
            for p in params]


# --- PATH shims, per flavour -------------------------------------------------
#
# A fake tool on PATH has to be findable by THREE different searchers, and on
# Windows they disagree about what "findable" means:
#
#   * bash (`command -v`) runs an extensionless file with a shebang, and wants
#     a `:`-separated POSIX PATH (`/c/...`);
#   * pwsh wants a `;`-separated native PATH;
#   * the native-Windows python a hook script starts (`crew_autocycle.py`)
#     asks `shutil.which`, which with the default X_OK mode only ever matches
#     `name + <a PATHEXT extension>` -- an extensionless shim is invisible to
#     it however PATH is joined. That, more than the separator, is what the
#     Windows burn-in's "method xdotool but xdotool is not on PATH" points at.
#
# So a shim is written twice on Windows (extensionless for bash, `.cmd` for
# everything native), and PATH is built for the flavour that will read it.
# chmod is a no-op on NTFS and is skipped there; on POSIX it is load-bearing.

_DRIVE_RE = re.compile(r"^([A-Za-z]):(?:[\\/]+(.*))?$")


def windows_to_posix(path):
    """`C:\\x\\y` -> `/c/x/y`, the shape `cygpath -u` gives. Pure, so the
    Windows conversion is covered on a Linux runner. A path with no drive
    letter keeps its shape, with backslashes turned into slashes."""
    text = str(path)
    match = _DRIVE_RE.match(text)
    if not match:
        return text.replace("\\", "/")
    rest = (match.group(2) or "").replace("\\", "/").strip("/")
    drive = "/" + match.group(1).lower()
    return f"{drive}/{rest}" if rest else drive


def _cygpath_list(entries, cygpath):
    """`cygpath -u -p` over the whole list in one process, or None."""
    try:
        done = subprocess.run([cygpath, "-u", "-p", ";".join(entries)],
                              capture_output=True, text=True, timeout=30,
                              stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    out = done.stdout.strip()
    return out.split(":") if done.returncode == 0 and out else None


def _is_git_launcher(bash):
    """True for Git for Windows' `bin\\bash.exe`, never its `usr\\bin` one."""
    parts = [p.lower() for p in pathlib.PureWindowsPath(bash or "").parts]
    return parts[-2:] == ["bin", "bash.exe"] and "usr" not in parts


def link_path_dirs(dest, sources=("/usr/bin", "/bin"), skip=lambda name: False):
    """Symlink every entry of each `sources` dir into `dest`, skipping names
    for which `skip(name)` is true. The first dir holding a name wins, as in
    PATH lookup (L-0529).

    Two dedupes, both needed. A source dir whose realpath was already linked
    is skipped: with `/bin -> usr/bin` the second pass is the first again. A
    name already in `dest` is skipped by `lexists`, not `exists`: `exists`
    follows the link, so an entry whose own target is missing (Ubuntu
    26.04's `/usr/bin/grub-ntldr-img -> ../lib/grub/...`, dangling when only
    `grub-pc` is installed) read as absent and was linked a second time,
    raising FileExistsError on the self-hosted runners."""
    seen = set()
    for source in sources:
        if not os.path.isdir(source):
            continue
        real = os.path.realpath(source)
        if real in seen:
            continue
        seen.add(real)
        for name in os.listdir(source):
            target = os.path.join(dest, name)
            if skip(name) or os.path.lexists(target):
                continue
            os.symlink(os.path.join(source, name), target)
    return dest


def shell_path(flavor, dirs, base=None, windows=None, cygpath=None):
    """The PATH value `flavor` ("sh" or "ps1") should be handed, with `dirs`
    first and `base` (default: this process's PATH) behind them.

    `windows` and `cygpath` exist so a Linux test can drive the Windows
    branch: `windows=True` treats `base` as a `;`-list of native paths, and
    `cygpath=False` forces the manual `C:\\x` -> `/c/x` conversion.

    On a real Windows host whose bash is Git's `bin\\bash.exe` launcher, "sh"
    gets the native `;` form too: the launcher converts PATH itself, and a
    `:`-joined one reaches the native python it runs as a handful of mangled
    entries, so `shutil.which` there misses every stub (T-0076)."""
    if windows is None and os.name == "nt" and flavor == "sh" and _is_git_launcher(resolve_bash()):
        flavor = "ps1"
    windows = os.name == "nt" if windows is None else windows
    base = os.environ.get("PATH", "") if base is None else base
    native_sep = ";" if windows else ":"
    entries = [str(d) for d in dirs] + [e for e in base.split(native_sep) if e]
    if not (windows and flavor == "sh"):
        return native_sep.join(entries)
    if cygpath is None:
        cygpath = shutil.which("cygpath") if os.name == "nt" else None
    converted = _cygpath_list(entries, cygpath) if cygpath else None
    if converted is None or len(converted) != len(entries):
        converted = [windows_to_posix(e) for e in entries]
    return ":".join(converted)


def write_shim(directory, name, sh_body="#!/bin/sh\nexit 0\n",
               cmd_body="@echo off\r\nexit /b 0\r\n", windows=None):
    """A fake executable called `name` in `directory`; returns its path.

    POSIX: one extensionless file, chmod 755. Windows: the extensionless file
    (bash runs it by its shebang) plus `name.cmd`, the only form a native
    `shutil.which` or pwsh will find. No chmod there -- NTFS ignores it."""
    windows = os.name == "nt" if windows is None else windows
    os.makedirs(str(directory), exist_ok=True)
    path = os.path.join(str(directory), name)
    with open(path, "w", encoding="ascii", newline="\n") as handle:
        handle.write(sh_body)
    if windows:
        with open(path + ".cmd", "w", encoding="ascii", newline="") as handle:
            handle.write(cmd_body)
    else:
        os.chmod(path, 0o755)
    return path


def shim_env(flavor, bindir, **extra):
    """`{"PATH": ...}` with `bindir` first, built for `flavor`, plus `extra`."""
    env = {"PATH": shell_path(flavor, [bindir])}
    # Built from scratch, so the per-test pwsh cache (L-0557) and the
    # per-test temp directory (T-0065, conftest `_isolated_tmpdir`) are
    # copied in: without them a hook's mktemp lands in the real /tmp.
    for name in ("XDG_CACHE_HOME", "TMPDIR", "TEMP", "TMP"):
        if name in os.environ:
            env[name] = os.environ[name]
    env.update(extra)
    return env


# --- T-0016: a Claude Code session record and a stubbed process table -------
#
# auto-clear binds a session to its own process through the record Claude Code
# writes at `${CLAUDE_CONFIG_DIR:-~/.claude}/sessions/<pid>.json`, and reads
# every process fact (parent, tty_nr, start time, comm) through
# CREW_AUTOCLEAR_PROC_STUB when it is set -- the stub is then the WHOLE process
# table, so no case depends on the real process tree and the same fixture runs
# on Linux, macOS and native Windows, in both flavours. The pids are above
# Linux's pid_max (4194304) so none can be a real process.

PROC_STUB_ENV = "CREW_AUTOCLEAR_PROC_STUB"
HOOK_PID = 5_000_001        # the walk starts here ("self"): the hook
OWNER_PID = 5_000_002       # the Claude Code process that IS the session
TERMINAL_PID = 5_000_100    # the terminal above it: owns the pane / window
TERMINAL_TTY = 34816        # tty_nr of /dev/pts/0, as measured
OWNER_START = 215501        # /proc/<pid>/stat field 22, as measured

# The keys of a record Claude Code 2.1.289 wrote, measured on Linux 2026-10-04
# (plugin/crew/docs/session-record-spike.md). The fixture writes all of them
# so it never tests a shape the real one does not have (GEN-10).
MEASURED_RECORD_KEYS = (
    "pid", "sessionId", "cwd", "startedAt", "procStart", "version", "peerProtocol",
    "peerFeatures", "kind", "entrypoint", "pidDomain", "messagingSocketPath", "name",
    "nameSource", "nameSince", "status", "updatedAt", "statusUpdatedAt")


def write_session_record(config_dir, session_id, pid, *, kind="interactive", entrypoint="cli",
                         proc_start=OWNER_START, name=None):
    """`<config_dir>/sessions/<pid>.json` in the measured shape. Returns the path."""
    sessions = os.path.join(str(config_dir), "sessions")
    os.makedirs(sessions, exist_ok=True)
    record = {"pid": pid, "sessionId": session_id, "cwd": "/tmp/fixture", "startedAt": 1791114023546,
              "procStart": None if proc_start is None else str(proc_start), "version": "2.1.289",
              "peerProtocol": 1, "peerFeatures": [], "kind": kind, "entrypoint": entrypoint,
              "pidDomain": "linux:fixture", "messagingSocketPath": f"/tmp/cc-socks/{pid}.sock",
              "name": name or f"fixture-{pid}", "nameSource": "derived", "nameSince": 1791114023546,
              "status": "idle", "updatedAt": 1791114023682, "statusUpdatedAt": 1791114023682}
    path = os.path.join(sessions, f"{pid}.json")
    text = json.dumps(record)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return path


def proc_entry(ppid, tty=0, start=None, comm="bash"):
    return {"ppid": ppid, "tty": tty, "start": start, "comm": comm}


def proc_stub(directory, table, *, start=HOOK_PID, scan_fails=False):
    """Write a process-table stub and return `{PROC_STUB_ENV: path}`. `table`
    maps pid -> `proc_entry(...)` (or None: a pid whose parent cannot be read);
    `start` is the pid the walk begins at, standing in for the hook."""
    data = {str(pid): entry for pid, entry in table.items()}
    data["self"] = start
    if scan_fails:
        data["scanFails"] = True
    os.makedirs(str(directory), exist_ok=True)
    path = os.path.join(str(directory), "proc-stub.json")
    text = json.dumps(data)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return {PROC_STUB_ENV: path}


def session_table(*, tty=TERMINAL_TTY, owner=OWNER_PID, terminal=TERMINAL_PID, start=OWNER_START):
    """hook -> owner (claude) -> terminal -> init: one session in its own terminal."""
    return {HOOK_PID: proc_entry(owner, tty, 1, "bash"),
            owner: proc_entry(terminal, tty, start, "claude"),
            terminal: proc_entry(1, 0, 1, "terminal")}


def bind_session(home, session_id, *, tty=TERMINAL_TTY, kind="interactive", entrypoint="cli",
                 config_dir=None, table=None, scan_fails=False):
    """Bind `session_id` to OWNER_PID: a session record under `config_dir`
    (default `<home>/.claude`, the path Claude Code uses when
    CLAUDE_CONFIG_DIR is unset) plus a process table in which the hook runs
    under that process, inside TERMINAL_PID. Returns the env to merge:
    the stub, and CLAUDE_CONFIG_DIR -- always set, to the fixture, so no case
    can read the developer's real records."""
    config = str(config_dir) if config_dir is not None else os.path.join(str(home), ".claude")
    write_session_record(config, session_id, OWNER_PID, kind=kind, entrypoint=entrypoint)
    env = proc_stub(home, table if table is not None else session_table(tty=tty), scan_fails=scan_fails)
    env["CLAUDE_CONFIG_DIR"] = config
    return env


def _git(root, *args):
    subprocess.run(
        ("git",) + args, cwd=root, check=True,
        capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30,
    )


def _build_repo(root):
    """The committed part of `make_repo`; copied per test by `repo_template`."""
    root.mkdir(parents=True, exist_ok=True)
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "test@example.invalid")
    _git(root, "config", "user.name", "Test")
    (root / "README.md").write_text("fixture\n", encoding="utf-8")
    _git(root, "add", "README.md")
    _git(root, "commit", "-q", "-m", "fixture")


def no_working_python(directory):
    """Env that leaves a hook no python it can run, on Linux and on Windows: a
    `python3` that only exits 1, named as CREW_PYTHON, which `_common.sh`'s
    resolvers take without walking PATH."""
    directory.mkdir(parents=True, exist_ok=True)
    stub = directory / "python3"
    stub.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8", newline="\n")
    stub.chmod(0o755)
    return {"CREW_PYTHON": str(stub)}


def make_repo(tmp_path, config=None, metrics=None, codemap=None,
              work_ticket=None, handoff=False, graph=False, git=True,
              graph_sha="head"):
    """Write a synthetic crew repo under tmp_path and return its root."""
    root = tmp_path / "repo"
    if git:
        repo_template.make("crew", _build_repo, root)
    (root / ".crew").mkdir(parents=True)
    (root / ".work").mkdir(parents=True)

    if config is not None:
        (root / ".crew" / "config.json").write_text(
            json.dumps(config), encoding="utf-8"
        )

    if metrics is not None:
        lines = ["date | ticket | reviewer | BLOCK | FIX",
                 "--- | --- | --- | --- | ---"]
        for ticket, block, fix in metrics:
            lines.append(f"2026-08-01 | {ticket} | codex | {block} | {fix}")
        (root / ".crew" / "metrics.md").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )

    if codemap is not None:
        mapdir = root / ".crew" / "codemap"
        mapdir.mkdir()
        for name, body in codemap.items():
            (mapdir / f"{name}.md").write_text(body, encoding="utf-8")

    if work_ticket:
        (root / ".work" / "INDEX.md").write_text(
            f"# Work\n\n- {work_ticket} — in progress\n", encoding="utf-8"
        )

    if handoff:
        (root / ".work" / "HANDOFF.md").write_text(
            "# Handoff\n\n## Next action\nSomething.\n", encoding="utf-8"
        )

    if graph:
        out = root / "graphify-out"
        out.mkdir()
        # graph_sha: "head" stamps built_at_commit with the real, full HEAD
        # sha (a fresh graph) -- graphify records the full sha, not a short
        # one. A literal sha stamps that verbatim (a stale graph). None omits
        # the field entirely (a graph built outside crew, unknown provenance).
        body = {"nodes": [], "links": []}
        if graph_sha == "head" and git:
            body["built_at_commit"] = head_sha(root, length=40)
        elif graph_sha and graph_sha != "head":
            body["built_at_commit"] = graph_sha
        (out / "graph.json").write_text(json.dumps(body), encoding="utf-8")

    return root


def head_sha(root, length=7):
    """Short HEAD sha of a fixture repo."""
    done = subprocess.run(
        ("git", "rev-parse", f"--short={length}", "HEAD"),
        cwd=root, check=True, capture_output=True, text=True,
        stdin=subprocess.DEVNULL, timeout=30,
    )
    return done.stdout.strip()


def commit_file(root, path, message=None):
    """Stage and commit one path at the current time. The ordinary case.

    commit_with_date() exists for the backdated-pull regression; this is the
    plain one, used by the tests that ask which PATHS a commit touched rather
    than when it happened.
    """
    _git(root, "add", path)
    _git(root, "commit", "-q", "-m", message or ("add " + path))


def commit_with_date(root, path, iso_date):
    """Commit one file with both dates forced, simulating a pulled commit.

    A pull lands commits authored earlier than now, which is what breaks any
    freshness check based on timestamps rather than a recorded sha.
    """
    env = dict(os.environ,
               GIT_AUTHOR_DATE=iso_date, GIT_COMMITTER_DATE=iso_date)
    subprocess.run(("git", "add", path), cwd=root, check=True,
                   capture_output=True, text=True,
                   stdin=subprocess.DEVNULL, timeout=30)
    subprocess.run(("git", "commit", "-q", "-m", f"backdated {path}"),
                   cwd=root, check=True, capture_output=True, text=True,
                   env=env, stdin=subprocess.DEVNULL, timeout=30)


def bookkeeping_samples():
    """One concrete repo-relative path per `crew_ticket.CREW_BOOKKEEPING_PATHS`
    entry (each `*`/`**` made a name), plus the gate's real record names --
    what a TSS-shaped repository, whose `.gitignore` does not ignore
    `.crew/`, collects untracked after a gate run and a review (T-0068)."""
    import crew_ticket  # pylint: disable=import-outside-toplevel
    out = [entry.replace("**", "x").replace("*", "x")
           for entry in crew_ticket.CREW_BOOKKEEPING_PATHS]
    out += [".crew/.verify-gate.record.json", ".crew/.verify-gate.timings.json"]
    return sorted(set(out))


def write_bookkeeping(root, text="written by crew\n"):
    """Write every `bookkeeping_samples()` path under `root` that does not
    exist yet (a real scope base stays the record it is); return them all."""
    paths = bookkeeping_samples()
    for rel in paths:
        target = pathlib.Path(root, *rel.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            target.write_text(text, encoding="utf-8")
    return paths


def seam_alias_python3(bindir):
    """Give a Windows seam venv a `python3.exe` beside its `python.exe`.

    A Windows venv ships `python.exe` only, and the gate's resolver
    (`crew_py_strict`: `type -ap python3 python py`) takes ANY `python3` on PATH
    before any `python`, so without this copy the seam venv is never the
    interpreter the gate runs and every fixture repo reads UNTRUSTED. First
    shipped in 01ebec33e and reverted in 7d4375146 because the copy exposed a
    venv without the runner's packages (`python3 -m pytest` failed); the venv is
    now made with `system_site_packages=True`, which is what makes the copy safe.
    A no-op where `python.exe` is absent (POSIX) or `python3.exe` already exists."""
    src, dst = pathlib.Path(bindir) / "python.exe", pathlib.Path(bindir) / "python3.exe"
    if src.is_file() and not dst.exists():
        shutil.copyfile(src, dst)
    return dst


def see_outer_venv(site_dir, prefix, base_prefix, purelib):
    """Make a venv's packages importable from the seam venv, when run from one.
    A bare path line only appends to sys.path: that venv's own `.pth` files are
    not read, so none of its startup code runs before the trust seam."""
    if prefix != base_prefix:
        (site_dir / "_crew_outer_venv.pth").write_text(
            f"{purelib}\n", encoding="utf-8", newline="\n")
