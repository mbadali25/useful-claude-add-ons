"""CLDDEV-289: the launcher's watchdog, including the bash 3.2 stop race.

Windows collects neither the bash 3 race test nor cases that hide /dev/fd or read /proc.
These cases were NOT run on Windows.
"""
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time

import pytest

import context  # noqa: F401  pylint: disable=unused-import
from crew_fixtures import run_gate
from crew_hook_harness import WINDOWS
from record_golden_hooks import env_for
from test_crew_hook_no_python import BASH, CASES, LS, ROOTLESS, SCRIPTS, World, _pre, _prompt, _put, _stub, launch
from test_python_probe_signals import _function_raw_source

SH = Path(SCRIPTS) / "crew-hook.sh"
STATES = ("17b",) if WINDOWS else ("17a", "17b", "17c")


def _function(name):
    return _function_raw_source(str(SH), name + "() {")


def test_bounded_hides_diagnostics_from_the_fork():
    # Only text: the child setpgid error on macOS bash 3.2 is intermittent and precedes the child's redirects.
    body = _function("_bounded")
    assert re.search(r"\{\s+set -m\s+\(.*?\) [^\n]*&\s+pid=\$!\s+set \+m\s+\} 2>/dev/null", body, re.S)


@pytest.fixture(name="world")
def _world(tmp_path):
    if not BASH:
        pytest.skip("no working bash - watchdog case was NOT run")
    return World(tmp_path)


def _drive(world, body, *extra, timeout=20):
    cwd, env = world.repo("folder")
    full = env_for(cwd, env["HOME"], path=world.path("plain"))
    source = "".join(_function(name) for name in ("_watchdog", "_unwatch", *extra))
    return subprocess.run([BASH, "-c", source + body], cwd=cwd, env=full, capture_output=True, timeout=timeout,
                          stdin=subprocess.DEVNULL, check=False)


if not WINDOWS:
    def test_a_thousand_immediate_stops_on_bash_3(world):
        version = _drive(world, 'echo "${BASH_VERSINFO[0]}"')
        assert version.returncode == 0 and version.stdout.strip().isdigit(), version
        if int(version.stdout) > 3:
            pytest.skip("the stop race occurs on bash 3.x - this proves nothing on newer bash and was NOT run")
        result = _drive(world, r"""
for ((i=1; i<=1000; i++)); do
  true &
  victim=$!
  wait "$victim" || exit 1
  start=$SECONDS
  _watchdog 5 "$victim"
  _unwatch
  if (( SECONDS - start >= 3 )); then
    echo "slow stop $i" >&2
    exit 1
  fi
done
""", timeout=120)
        assert result.returncode == 0, result.stderr


def test_unwatch_flushes_buffered_done_to_dev_null():
    assert """  trap '' PIPE
  echo done 2>/dev/null >&4
  echo >/dev/null 2>&1
  exec 4>&-
  trap - PIPE
""" in _function("_unwatch")


def test_unwatch_neither_signals_nor_waits(world):
    result = _drive(world, r"""
true &
victim=$!
wait "$victim" || exit 1
_watchdog 5 "$victim"
kill() { echo "kill $*" >> calls; builtin kill "$@"; }
wait() { echo "wait $*" >> calls; builtin wait "$@"; }
_unwatch
if [ -f calls ]; then cat calls; fi
""")
    assert result.returncode == 0 and not result.stdout, result


def test_bounded_ends_the_whole_group_at_the_limit(world):
    # The launcher's _answer translates the killed judgement into a refusal.
    result = _drive(world, r"""
TMP=. HARNESS=claude EVENT=PreToolUse FAULT=
_armed() { return 1; }
_pass() { exit 10; }
_refuse() { echo "$1"; }
_remaining_s() { echo 1; }
_judge_call() {
  sleep 12 &
  echo "$!" > child
  builtin wait "$!"
}
wait() {
  if [ "${FUNCNAME[1]}" = _bounded ]; then echo "$1" > group; fi
  builtin wait "$@"
}
start=$SECONDS
_answer
elapsed=$((SECONDS - start))
(( elapsed >= 3 && elapsed < 7 )) || exit 11
read -r group < group || exit 12
read -r child < child || exit 13
sleep 0.3
kill -0 -- "-$group" 2>/dev/null && exit 14
kill -0 "$child" 2>/dev/null && exit 15
exit 0
""", "_bounded", "_answer")
    assert result.returncode == 0, result
    assert result.stdout.strip() == b"the call could not be judged before the deadline"


def test_unwatch_after_the_watchdog_has_gone_is_silent(world):
    result = _drive(world, r"""
sleep 8 &
victim=$!
_watchdog 1 "$victim"
wait "$victim" 2>/dev/null
[ "$?" = 137 ] || exit 1
sleep 0.3
_unwatch
exit 42
""")
    assert (result.returncode, result.stdout, result.stderr) == (42, b"", b"")


def test_successive_watchdogs_close_fd_4_and_keep_separate_limits(world):
    result = _drive(world, r"""
true &
victim=$!
wait "$victim" || exit 10
_watchdog 1 "$victim"
_unwatch
if echo stray 2>/dev/null >&4 || : 2>/dev/null >&4; then exit 11; fi
sleep 8 &
victim=$!
start=$SECONDS
_watchdog 3 "$victim"
wait "$victim" 2>/dev/null
[ "$?" = 137 ] && (( SECONDS - start >= 3 )) || exit 12
_unwatch
if echo stray 2>/dev/null >&4 || : 2>/dev/null >&4; then exit 13; fi
exit 0
""")
    assert result.returncode == 0, result


def test_first_limit_cannot_kill_the_second_victim(world):
    # Reuse a live pid so a late kill from the first watch would hit the second victim.
    result = _drive(world, r"""
sleep 3 &
victim=$!
_watchdog 1 "$victim"
_unwatch
_watchdog 6 "$victim"
wait "$victim" 2>/dev/null || exit 12
_unwatch
""")
    assert result.returncode == 0, result


def test_watchdog_with_errexit(world):
    result = _drive(world, r"""
set -e
sleep 15 &
victim=$!
start=$SECONDS
_watchdog 2 "$victim"
status=0
wait "$victim" 2>/dev/null || status=$?
elapsed=$((SECONDS - start))
set +e  # The watchdog is gone, so writing "done" fails. The launcher never runs _unwatch with errexit on.
_unwatch
(( status == 137 && elapsed >= 2 && elapsed < 10 ))
""")
    assert result.returncode == 0, result


@pytest.mark.parametrize("state", ["normal"] if WINDOWS else ["normal", "17a"])
def test_killing_the_launcher_preserves_the_victims_limit(world, state, namespace):
    assert bool(namespace) == (state == "17a")
    cwd, env = world.repo("folder")
    stubs = Path(world.base) / "hang"
    _stub(stubs, "python3", 'echo "$$" > victim\nexec sleep 15')
    path = os.pathsep.join([str(stubs), world.path("plain")])
    full = env_for(cwd, env["HOME"], path=path)
    full["CREW_HOOK_DEADLINE"] = str(int(time.time() + 5) * 1000)
    # All pids stay in this bash. Git Bash and Windows number them differently.
    driver = r"""
"$BASH" "$1" PreToolUse >/dev/null 2>&1 &
launcher=$!
sleep 1
read -r victim < victim || exit 11
kill -KILL "$launcher" || exit 12
wait "$launcher" 2>/dev/null
[ "$?" = 137 ] || exit 13
sleep 2
kill -0 "$victim" || exit 14
sleep 6
if kill -0 "$victim" 2>/dev/null; then
  kill -KILL "$victim"
  exit 15
fi
"""
    result = subprocess.run([*namespace, BASH, "-c", driver, "driver", SH.as_posix()], cwd=cwd, env=full,
                            input=LS.encode("utf-8"), capture_output=True, check=False, timeout=20)
    if namespace:
        assert result.stdout.startswith(b"ready\n"), result
        result.stdout = result.stdout[6:]
    assert result.returncode == 0, result


# The private namespace must have no shared mounts before we cover /dev.
_HIDE = r"""
set -e
while read -r entry; do
  case "$entry" in *" shared:"*) exit 80 ;; esac
done < /proc/self/mountinfo
mount=$1
saved=$2
shift 2
"$mount" --bind /dev "$saved"
"$mount" -t tmpfs tmpfs /dev
for name in null zero urandom; do
  : > "/dev/$name"
  "$mount" --bind "$saved/$name" "/dev/$name"
  [ -c "/dev/$name" ] || exit 81
done
[ ! -e /dev/fd ] && [ ! -L /dev/fd ] || exit 82
echo ready
exec "$@"
"""


@pytest.fixture(scope="module", name="hidden")
def _hidden(tmp_path_factory):
    reason = "cannot hide /dev/fd in a private Linux mount namespace - case was NOT run"
    if sys.platform != "linux" or not BASH:
        pytest.skip(reason)
    unshare, mount = shutil.which("unshare"), shutil.which("mount")
    if not unshare or not mount:
        pytest.skip(reason + " (needs unshare and mount)")
    base = tmp_path_factory.mktemp("private-dev")
    saved = base / "saved"
    saved.mkdir()
    # BusyBox unshare takes the program directly after the flags.
    argv = [unshare, "-rm" if ROOTLESS else "-m", BASH, "-c", _HIDE, "hide", mount, str(saved)]
    probe = subprocess.run([*argv, BASH, "-c", "test ! -e /dev/fd && echo hidden"],
                           env=env_for(str(base), str(base)), cwd=base, capture_output=True, timeout=10, check=False)
    if probe.returncode or probe.stdout != b"ready\nhidden\n":
        pytest.skip(f"{reason} ({probe.returncode}, {probe.stderr!r})")
    return argv


@pytest.fixture(name="namespace")
def _namespace(request, state):
    return request.getfixturevalue("hidden") if state in ("17a", "17c") else []


def _run(world, state, namespace, data, tools="plain", *, armed=True, session_file=None, event="PreToolUse"):
    cwd, env = world.repo("committed" if tools == "real" else "folder")
    if armed:
        (Path(cwd) / ".crew").mkdir()
    env = dict(env)
    if state in ("17b", "17c"):
        env["POSIXLY_CORRECT"] = "1"
    bodies = {
        "real": f'exec {shlex.quote(sys.executable)} "$@"',
        "slow-zero": "cat >/dev/null\nsleep 1\nexit 0",
        "slow-two": "cat >/dev/null\nsleep 1\nexit 2",
        "hang": "exec sleep 20",
    }
    path = world.path("plain" if tools in bodies else tools)
    if tools in bodies:
        stubs = Path(world.base) / "custom"
        _stub(stubs, "python3", bodies[tools])
        path = os.pathsep.join([str(stubs), path])
    if session_file is None and not namespace and state not in ("SHELLOPTS", "BASH_ENV"):
        return launch(event, data, cwd, env, path, world.base)
    full = env_for(cwd, env["HOME"], path=path)
    full.update(env, TMPDIR=world.base)
    if state == "SHELLOPTS":
        full["SHELLOPTS"] = "errexit"
    elif state == "BASH_ENV":
        _put(cwd, "startup", "set -e\n")
        full["BASH_ENV"] = (Path(cwd) / "startup").as_posix()
    if tools == "hang":
        full["CREW_HOOK_DEADLINE"] = str(int((time.time() + 3) * 1000))
    argv = [*namespace, BASH, SH.as_posix(), event]
    if session_file is not None:
        # run_gate makes this shell the session leader. Job control changes only the group.
        argv = [BASH, "-c", 'echo "$$" > "$1"; shift; exec "$@"', "session", str(session_file), *argv]
    start = time.monotonic()
    proc = run_gate(argv, env=full, cwd=cwd, input=data.encode("utf-8"),
                    capture_output=True, timeout=35)
    if not namespace:
        return proc.returncode, proc.stdout, proc.stderr, time.monotonic() - start
    # A setup error with exit 2 must never count as a refusal.
    assert proc.stdout.startswith(b"ready\n"), proc.stderr
    return proc.returncode, proc.stdout[6:], proc.stderr, time.monotonic() - start


@pytest.mark.parametrize("state,answer", [(s, a) for s in STATES for a in (2, 0)])
def test_armed_python(world, state, answer, namespace):
    code, _, err, _ = _run(world, state, namespace, LS, "reads-2" if answer else "slow-zero")
    assert code == answer, err


@pytest.mark.parametrize("state,tools,answer", [
    ("SHELLOPTS", "reads-2", 2), ("SHELLOPTS", "hang", 2), ("SHELLOPTS", "plain", 2),
    ("SHELLOPTS", "reads-0", 0), ("BASH_ENV", "hang", 2),
])
def test_inherited_errexit(world, state, tools, answer):
    code, _, err, took = _run(world, state, [], LS, tools)
    assert code == answer, err
    if tools == "hang":
        assert 3 <= took < 15
    elif tools == "reads-2":
        assert took < 15


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("name", ["A7-over-the-limit", "U23d-no-head", "A1-own"])
def test_no_python(world, state, name, namespace):
    case = next(row for row in CASES if row.name == name)
    code, _, err, _ = _run(world, state, namespace, case.data, case.tools)
    assert code == case.after, err


if not WINDOWS:
    @pytest.mark.parametrize("event,data,answer", [
        ("PreToolUse", _pre("Bash", command="deploy-prod"), 2),
        ("UserPromptSubmit", _prompt("/crew:approve T-1"), 2),
        ("PreToolUse", LS, 0),
    ], ids=["deploy", "approve", "ls"])
    def test_real_dispatcher_without_dev_fd(world, hidden, event, data, answer):
        code, _, err, _ = _run(world, "17a", hidden, data, "real", armed=False, event=event)
        assert code == answer, err

    @pytest.mark.parametrize("state,answer", [(s, a) for s in ("17a", "17c") for a in (2, 0)])
    def test_unarmed_python(world, state, answer, namespace):
        # Give a watchdog that kills immediately time to overrule the answer.
        code, _, err, _ = _run(world, state, namespace, LS, "slow-two" if answer else "slow-zero", armed=False)
        assert code == answer, err

    def test_install_without_dev_fd(world, hidden):
        data = _pre("Bash", command="brew install python3")
        code, _, err, _ = _run(world, "17a", hidden, data, "exits-1")
        assert code == 0, err

    @pytest.mark.parametrize("armed,answer", [(True, 2), (False, 0)])
    def test_hang_without_dev_fd(world, hidden, armed, answer):
        code, _, err, took = _run(world, "17a", hidden, LS, "hang", armed=armed)
        assert code == answer, err
        assert 3 <= took < 15

    def test_unarmed_ls_without_python_or_dev_fd(world, hidden):
        code, _, err, _ = _run(world, "17a", hidden, LS, armed=False)
        assert code == 0, err

    @pytest.mark.skipif(sys.platform != "linux", reason="needs Linux /proc/*/stat - case was NOT run")
    @pytest.mark.parametrize("state", ["17a", "normal"])
    def test_no_watchdog_or_sleeper_remains(world, state, namespace):
        session_file = Path(world.base) / "session"
        code, _, err, took = _run(world, state, namespace, LS, "reads-2", session_file=session_file)
        assert code == 2 and took < 10, err
        assert session_file.is_file()
        session = int(session_file.read_bytes())
        assert session > 0 and session != os.getsid(0)
        time.sleep(2 if namespace else 0.3)  # The fallback checks once per second.
        left = []
        for proc in Path("/proc").iterdir():
            if not proc.name.isdigit():
                continue
            try:
                stat = (proc / "stat").read_bytes()
            except (FileNotFoundError, ProcessLookupError):
                continue
            # The command name can itself contain spaces and closing parentheses.
            command, fields = stat.rsplit(b")", 1)
            status, _, _, sid = fields.split()[:4]
            if status != b"Z" and int(sid) == session:
                left.append(command + b")")
        assert not left
