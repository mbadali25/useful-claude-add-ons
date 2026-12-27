"""The one test that actually proves the verify-gate lock works.

Every other lock case pre-seeds a lock and asserts what one script does with
it. That is necessary but it is not the claim: the claim is that when two Stop
gates run at the same time, the expensive part runs ONCE.

WHAT CHANGED, and why this file was rewritten rather than deleted. The race it
used to model was `hooks.json` firing verify-gate.sh AND verify-gate.ps1 for
the same Stop event. L-0727 slice 2 ended that: the dispatcher picks ONE
flavour per row, and on Windows it runs the `.sh` through a strictly resolved
Git Bash. So from slice 2 until L-0869 this file could not fail - the second
process it launched was a flavour nothing fires any more, and
`test_only_one_flavour_runs_the_expensive_part` had been passing vacuously for
two slices. L-0869 deleted verify-gate.ps1 and this file now launches the race
that CAN still happen: two concurrent Stop events against the same repo.

That race is real. A Stop fires per turn, sessions overlap, and two checkouts
of one repo share `.crew/`. The lock is what stops the full rule set running
twice over the same tree, and - the failure the original header called worse
than the double-run - what must NOT leave a holder behind, because a leaked
lock means the next Stop is silently ungated.

Seeded-lock tests cannot catch this. The first version of the lock stored a
PID; each side's liveness check read the other's live holder as dead,
reclaimed the lock, and ran the gate anyway, while both scripts passed their
own seeded-lock suites the whole time because each seeded a lock in the shape
its own shell writes. So this runs two real gates, at the same time, against a
smoke script that appends one line per execution, and counts the lines.
Sabotaging the lock, or reintroducing a PID-based holder check, turns it red.

It is also no longer Windows-only: one flavour means one shell, so the race is
reachable on every host, and the Linux CI runner now exercises it too.
"""
import json
import os
import subprocess
import sys
import time

import pytest

import crew_fixtures

import context  # noqa: F401  pylint: disable=unused-import

_ROOT = context._ROOT  # pylint: disable=protected-access
_VERIFY_SH = os.path.join(_ROOT, "hooks", "scripts", "verify-gate.sh")

_BASH = crew_fixtures.resolve_bash()

# A stub first on PATH is only reached through a bash that prepends nothing: see
# `crew_fixtures.resolve_bash_no_prepend`. Off Windows every bash qualifies.
_STUB_BASH = (crew_fixtures.resolve_bash_no_prepend() if os.name == "nt"
              else _BASH)

pytestmark = pytest.mark.skipif(_BASH is None, reason="needs bash")


def _git(root, *args):
    subprocess.run(("git",) + args, cwd=root, check=True,
                   capture_output=True, text=True, stdin=subprocess.DEVNULL,
                   timeout=crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S)


def _repo(tmp_path):
    """No verify.json, so the gate takes the smoke path -- which sits after
    the lock. The smoke script appends one line per run and then holds for
    long enough that a loser cannot simply arrive late and find the work
    already finished and the lock already cleaned up."""
    root = tmp_path / "repo"
    (root / ".crew").mkdir(parents=True)
    (root / "_verify").mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "t")
    (root / "README.md").write_text("committed\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "fixture")
    (root / "unverified.py").write_text("x = 1\n", encoding="utf-8")
    # newline="\n" is load-bearing, not tidiness: write_text is TEXT mode, so
    # on Windows every \n would become \r\n and bash would read `sleep 3\r` as
    # a command that does not exist. The overlap this test depends on would
    # vanish and the failure would look like a lock bug.
    (root / "_verify" / "smoke.sh").write_text(
        'echo "ran" >> "$(dirname "$0")/../runs.txt"\n'
        "sleep 3\n"
        "echo 'SMOKE: ok'\n",
        encoding="utf-8", newline="\n")
    return root


def _two_concurrent_stops(root, bash=_BASH, env=None):
    """Two Stop gates launched together against one repo.

    stdin is left open for the caller to feed, because the two ways of
    collecting a result are mutually exclusive: `communicate(input=...)` owns
    stdin itself and raises ValueError on a pipe the caller already closed.
    The previous version of this file closed stdin here and then called
    `communicate()`, which cannot work -- nothing noticed, because the whole
    module was skipped off a Windows host with both shells.
    """
    env = env or dict(os.environ, CLAUDE_PROJECT_DIR=str(root))
    return [
        crew_fixtures.popen_gate(
            [bash, _VERIFY_SH], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            cwd=str(root), env=env)
        for _ in range(2)
    ]


def test_only_one_of_two_concurrent_stops_runs_the_expensive_part(tmp_path):
    """Two Stop gates, launched together, must produce exactly one smoke run
    between them -- and neither may leave the lock behind."""
    root = _repo(tmp_path)

    procs = _two_concurrent_stops(root)
    for proc in procs:
        proc.stdin.write(json.dumps({}))
        proc.stdin.close()
    for proc in procs:
        try:
            proc.wait(timeout=120)
        except subprocess.TimeoutExpired:
            crew_fixtures.kill_process_group(proc)
            raise

    runs = root / "runs.txt"
    lines = (runs.read_text(encoding="utf-8").split()
             if runs.exists() else [])
    assert len(lines) == 1, (
        f"the smoke ran {len(lines)} time(s); both Stops got past the lock. "
        f"exit codes: {[p.returncode for p in procs]}")
    assert not (root / ".crew" / ".verify-gate.lock").exists(), \
        "the winner leaked its lock"


def test_the_loser_backs_off_silently_and_does_not_fail_the_turn(tmp_path):
    """The winner's exit code governs the turn. A loser that exited non-zero,
    or wrote FAIL to stderr, would turn a passing gate into a blocked turn
    whenever two Stops happened to overlap."""
    root = _repo(tmp_path)

    procs = _two_concurrent_stops(root)
    # Both payloads go in BEFORE either result is collected. Feeding one gate
    # and waiting for it would leave the other blocked on its own stdin, and
    # the overlap this test depends on would never happen -- the two gates
    # would simply run one after the other and both would win.
    for proc in procs:
        proc.stdin.write(json.dumps({}))
        proc.stdin.close()
    results = []
    for proc in procs:
        try:
            proc.wait(timeout=120)
        except subprocess.TimeoutExpired:
            crew_fixtures.kill_process_group(proc)
            raise
        results.append((proc.stdout.read(), proc.stderr.read()))

    for proc, (out, err) in zip(procs, results):
        assert proc.returncode == 0, f"stdout: {out} stderr: {err}"
        assert "FAIL" not in err


def test_a_second_pair_on_the_next_turn_still_runs(tmp_path):
    """The lock is per-turn, not per-session. Once the first pair is done the
    lock is gone, so the next Stop event gets a real gate run rather than a
    silent skip -- the failure mode the header calls worse than the
    double-run."""
    root = _repo(tmp_path)
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root))

    for _ in range(2):
        proc = crew_fixtures.run_gate(
            [_BASH, _VERIFY_SH], input=json.dumps({}), cwd=str(root),
            env=env, capture_output=True, text=True, check=False, timeout=crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S)
        assert proc.returncode == 0, f"stderr: {proc.stderr}"
        time.sleep(0.2)

    runs = (root / "runs.txt").read_text(encoding="utf-8").split()
    assert len(runs) == 2, f"the second turn was silently skipped: {runs}"


# CLDDEV-348. `mkdir` failing on an existing directory is not something every
# host provides: uutils coreutils 0.8.0 to 0.10.0 (Ubuntu 26.04) exits 0 when
# another process creates the directory between its own check and its create.
# Each stub below stands in for `mkdir` on the lock path only, and makes the
# moment that is microseconds wide in the field happen every time.
_STUB_HEAD = (
    "#!/bin/sh\n"
    "real=/usr/bin/mkdir; [ -x \"$real\" ] || real=/bin/mkdir\n"
    "case \"$*\" in *.verify-gate.lock) ;; *) exec \"$real\" \"$@\" ;; esac\n"
    "echo call >> \"$MKDIR_CALLS\"\n"
    "n=$(wc -l < \"$MKDIR_CALLS\")\n")
# The directory is there, so report success whoever made it.
_LIES = "\"$real\" \"$1\" 2>/dev/null\n[ -d \"$1\" ]\n"
# Another gate makes and claims the lock during call number N, and this
# mkdir still reports success.
_RIVAL = ("[ \"$n\" -eq %d ] || exec \"$real\" \"$1\"\n"
          "\"$real\" \"$1\" && : > \"$1/claim\" && echo rival > \"$1/token\"\n"
          "exit 0\n")

_needs_stub = pytest.mark.skipif(
    _STUB_BASH is None, reason="needs a bash that keeps a stub first on PATH")


def _stub_env(tmp_path, root, body):
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    stub = stubs / "mkdir"
    stub.write_text(_STUB_HEAD + body, encoding="utf-8", newline="\n")
    stub.chmod(0o755)
    calls = tmp_path / "mkdir-calls"
    sep = os.pathsep
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root),
               MKDIR_CALLS=calls.as_posix(),
               PATH=str(stubs) + sep + os.environ.get("PATH", ""))
    return env, calls


def _calls(calls):
    assert calls.exists(), "the mkdir stub was never reached: nothing was tested"
    return len(calls.read_text(encoding="utf-8").split())


def _runs(root):
    runs = root / "runs.txt"
    return len(runs.read_text(encoding="utf-8").split()) if runs.exists() else 0


def _one_stop(root, env, launcher=()):
    return crew_fixtures.run_gate(
        [*launcher, _STUB_BASH,_VERIFY_SH], input=json.dumps({}), cwd=str(root), env=env,
        capture_output=True, text=True, check=False,
        timeout=crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S)


@_needs_stub
def test_two_stops_whose_mkdir_both_report_success_still_run_once(tmp_path):
    root = _repo(tmp_path)
    env, calls = _stub_env(tmp_path, root, _LIES)

    procs = _two_concurrent_stops(root, _STUB_BASH, env)
    for proc in procs:
        proc.stdin.write(json.dumps({}))
        proc.stdin.close()
    errs = []
    for proc in procs:
        try:
            proc.wait(timeout=120)
        except subprocess.TimeoutExpired:
            crew_fixtures.kill_process_group(proc)
            raise
        errs.append(proc.stderr.read())

    assert _calls(calls) >= 2, "only one gate reached the lock"
    assert _runs(root) == 1, f"the smoke ran {_runs(root)} time(s): {errs}"
    assert [p.returncode for p in procs] == [0, 0], errs
    assert sum("NOTHING WAS VERIFIED" in err for err in errs) == 1, errs
    assert not (root / ".crew" / ".verify-gate.lock").exists(), \
        "the winner leaked its lock"


@_needs_stub
@pytest.mark.parametrize("stale", [False, True], ids=["first-take", "reclaim"])
def test_a_rival_that_claimed_the_lock_keeps_it(tmp_path, stale):
    "Both places that take the lock, and the loser leaves the rival lock alone."
    root = _repo(tmp_path)
    lock = root / ".crew" / ".verify-gate.lock"
    if stale:
        lock.mkdir()
        old = time.time() - 3600
        os.utime(lock, (old, old))
    env, calls = _stub_env(tmp_path, root, _RIVAL % (2 if stale else 1))

    result = _one_stop(root, env)

    assert _calls(calls) == (2 if stale else 1)
    assert _runs(root) == 0, f"ran beside the lock holder: {result.stderr}"
    assert result.returncode == 0, result.stderr
    assert (lock / "token").read_text(encoding="utf-8").strip() == "rival"


# A lock directory that is made but cannot be written to. Windows has no mode
# bits that do this, so there it is an access rule for Everyone.
_READ_ONLY = "\"$real\" \"$1\" && " + (
    "MSYS_NO_PATHCONV=1 icacls \"$1\" /deny \"*S-1-1-0:(WD,AD)\" > /dev/null\n"
    if os.name == "nt" else "chmod 555 \"$1\"\n")

# An elevated Git Bash (a CI runner is one) turns on the backup and restore
# privileges, and those ignore access rules. This launcher gives them up for
# good (SE_PRIVILEGE_REMOVED) and then runs its arguments, so the rule above
# binds the gate as it would bind an ordinary user.
_WITHOUT_PRIVILEGES = """
import ctypes, subprocess, sys
from ctypes import wintypes as w
class Priv(ctypes.Structure):
    _fields_ = [("n", w.DWORD), ("low", w.DWORD), ("high", w.LONG), ("attr", w.DWORD)]
adv = ctypes.WinDLL("advapi32", use_last_error=True)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.GetCurrentProcess.restype = w.HANDLE
adv.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
adv.LookupPrivilegeValueW.argtypes = [w.LPCWSTR, w.LPCWSTR, ctypes.c_void_p]
adv.AdjustTokenPrivileges.argtypes = [
    w.HANDLE, w.BOOL, ctypes.c_void_p, w.DWORD, ctypes.c_void_p, ctypes.c_void_p]
token = w.HANDLE()
if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0x28, ctypes.byref(token)):
    raise ctypes.WinError(ctypes.get_last_error())
for name in ("SeBackupPrivilege", "SeRestorePrivilege"):
    luid = (w.DWORD * 2)()
    if not adv.LookupPrivilegeValueW(None, name, luid):
        raise ctypes.WinError(ctypes.get_last_error())
    priv = Priv(1, luid[0], ctypes.c_long(luid[1]).value, 4)
    if not adv.AdjustTokenPrivileges(token, False, ctypes.byref(priv), 0, None, None):
        raise ctypes.WinError(ctypes.get_last_error())
sys.exit(subprocess.run(sys.argv[1:], check=False).returncode)
"""


@_needs_stub
@pytest.mark.parametrize("stale", [False, True], ids=["first-take", "reclaim"])
@pytest.mark.parametrize("body", [
    # Says it made one, and did not. Still fails on a directory that is there.
    pytest.param("[ ! -d \"$1\" ]\n", id="no-directory"),
    pytest.param(_READ_ONLY, id="read-only", marks=pytest.mark.skipif(
        getattr(os, "geteuid", lambda: 1)() == 0,
        reason="root ignores directory modes")),
])
def test_a_lock_nobody_claimed_does_not_stand_the_gate_down(tmp_path, body, stale):
    "No holder was seen, so this Stop runs the checks and so does the next one."
    root = _repo(tmp_path)
    lock = root / ".crew" / ".verify-gate.lock"
    if stale:
        lock.mkdir()
        old = time.time() - 3600
        os.utime(lock, (old, old))
    env, calls = _stub_env(tmp_path, root, body)
    launcher = ([sys.executable, "-I", "-c", _WITHOUT_PRIVILEGES]
                if os.name == "nt" else [])

    for turn in (1, 2):
        # A new edit each turn, so the second Stop has something to check.
        (root / "unverified.py").write_text(f"x = {turn}\n", encoding="utf-8")
        result = _one_stop(root, env, launcher)

        assert _calls(calls) >= turn
        assert _runs(root) == turn, (
            f"stop {turn} verified nothing: {result.stderr}")
        assert "WITHOUT the lock" in result.stderr, result.stderr
        assert not lock.exists(), "an unclaimed lock was left for the next Stop"


@_needs_stub
@pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0,
                    reason="root ignores directory modes")
@pytest.mark.parametrize("stale", [False, True], ids=["first-take", "reclaim"])
def test_an_unclaimed_lock_that_cannot_be_removed_still_runs_the_checks(tmp_path, stale):
    "A file inside makes `rmdir` fail as well, so this Stop's own directory stays."
    root = _repo(tmp_path)
    lock = root / ".crew" / ".verify-gate.lock"
    if stale:
        lock.mkdir()
        old = time.time() - 3600
        os.utime(lock, (old, old))
    body = _READ_ONLY.replace("\"$1\" && ", "\"$1\" && : > \"$1/left\" && ", 1)
    env, calls = _stub_env(tmp_path, root, body)
    launcher = ([sys.executable, "-I", "-c", _WITHOUT_PRIVILEGES]
                if os.name == "nt" else [])

    result = _one_stop(root, env, launcher)

    assert _calls(calls) >= 1
    assert (lock / "left").exists(), "the directory was removable: nothing was tested"
    assert _runs(root) == 1, f"nothing was verified: {result.stderr}"
    assert "WITHOUT the lock" in result.stderr, result.stderr
