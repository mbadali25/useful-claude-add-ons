"""The one PowerShell python probe every crew .ps1 hook carries.

Windows burn-in FAIL 3 (docs/review/06-windows-burn-in.md, 2c): on a host
whose `python`, `python3` and `py` were all working WindowsApps App Execution
Aliases, the old `Resolve-CrewPython` rejected each by PATH before executing
it and took only the first match per name, so it never reached the real
python.exe further down PATH. completion-audit.ps1 (deleted in L-0869) then
blocked every Stop with "no usable python" while `_common.sh`'s `crew_py`
accepted the alias and its bash twin proceeded.

The carriers are crew-hook.ps1 and promote-gate.ps1 since L-0869. crew-hook.ps1
is the one with the `-PrintPython` seam and the only Stop/PreToolUse launcher,
so the hook-level cases (what a hook says when the probe times out or finds
nothing) drive it; they used to drive completion-audit.ps1, scope-guard.ps1,
approval-hook.ps1 and verify-gate.ps1.

The fixtures model that host on Linux: directories of stub executables on a
PATH built for the test, with a directory named WindowsApps. pwsh runs the
.ps1 with `OS=Windows_NT` so the flavour guard proceeds. The bash resolvers
run against the SAME PATH, so each case states what both flavours conclude.

**On a REAL Windows host (`os.name == "nt"`, not the faked `OS=Windows_NT`
env var above) an extensionless stub is invisible to this suite's own
target.** `Get-Command -CommandType Application` never matches a file with
no recognised extension, and `Resolve-CrewPython`'s own native-extension gate
would skip it even if it did -- CreateProcess cannot launch it either way,
by design (see the resolver's own comment). `_stub` therefore writes a
`.cmd` file with a `win_body` translation when actually running on Windows,
so a "working"/"broken" candidate is something the real resolver can find
and probe, exactly as a real WindowsApps alias or `python.exe` is. Left
untranslated on Windows (still POSIX-only): `_slow_fail`, `_hang_forever`
and `_spoofed_version` -- none of their tests assert that a candidate is
*found*, only that resolution ends in `""`, which an unrecognised `.cmd`
body still reaches, just by a different (fail-closed) path.
"""
import ctypes
import json
import os
import pathlib
import shutil
import subprocess
import sys
import time

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_fixtures
import crew_hook_harness

SCRIPTS = pathlib.Path(__file__).resolve().parent.parent / "hooks" / "scripts"
PWSH = crew_fixtures.resolve_pwsh()
BASH = crew_fixtures.resolve_bash()
REAL = os.path.realpath(sys.executable)

needs_pwsh = pytest.mark.skipif(PWSH is None, reason="pwsh not installed - the .ps1 probe was NOT run")
needs_bash = pytest.mark.skipif(BASH is None, reason="bash not installed - the parity half was NOT run")

# Every crew .ps1 that resolves python carries this function, in two groups
# until L-0690's follow-up rejoins them: the review/gate harness carrier shares
# the probe that reports a timeout and a trail (L-0690); promote-gate.ps1 keeps
# the older copy, unchanged, because a harness PR cannot carry it
# (scripts/check-tooling-pr.py). The harness group was five carriers until
# L-0867/L-0869 deleted the other four; the two groups' copies are not equal.
_HARNESS_CARRIERS = ("crew-hook",)
_OTHER_CARRIERS = ("promote-gate",)
_CARRIERS = _HARNESS_CARRIERS + _OTHER_CARRIERS
_NAMES = ("python3", "python", "py")


def _resolver(stem):
    src = (SCRIPTS / (stem + ".ps1")).read_text(encoding="utf-8")
    start = src.index("function Resolve-CrewPython {")
    return src[start:src.index("\n}\n", start) + 3]


def _stub(directory, name, body, win_body=None):
    """Windows burn-in, win-repo (2f7f71f7): every extensionless fixture in
    this module models a WindowsApps alias / real python.exe, but on a
    genuine Windows host neither `Get-Command` nor `Resolve-CrewPython`'s own
    native-extension gate ever sees an extensionless file -- so the fixture
    that is supposed to be FOUND (working or broken) silently vanishes
    instead, and every assertion expecting it to resolve to REAL fails. A
    `.cmd` file is the smallest native-launchable stand-in: `Get-Command`
    matches it, the gate passes it, and `Resolve-CrewPython` already routes
    `.cmd`/`.bat` through `cmd.exe` for exactly this shape (a pyenv-win
    shim). `win_body` is the batch translation of `body`; when the caller has
    none, the sh `body` is still written into a `.cmd` on Windows -- inert,
    not silently wrong, since every caller that omits `win_body` only asserts
    non-resolution, which an unrunnable batch file still produces."""
    directory.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        # Git Bash never matches `name.cmd` for a bare `name`, so bash's
        # resolvers get the extensionless sh stub beside it (T-0076).
        (directory / name).write_text("#!/bin/sh\n" + body + "\n", encoding="ascii", newline="\n")
        path = directory / (name + ".cmd")
        path.write_text("@echo off\r\n" + (win_body if win_body is not None else body) + "\r\n",
                        encoding="ascii", newline="\r\n")
        return path
    path = directory / name
    path.write_text("#!/bin/sh\n" + body + "\n", encoding="ascii", newline="\n")
    path.chmod(0o755)
    return path


def _working(directory, names=_NAMES):
    """An alias that forwards to a real interpreter, as a WindowsApps alias
    does when Python is installed."""
    for name in names:
        _stub(directory, name, f'exec "{REAL}" "$@"', win_body=f'"{REAL}" %*')


def _broken(directory, names=_NAMES):
    """An alias with nothing behind it: no output, exit 9009, as the Store
    placeholder does when run non-interactively."""
    for name in names:
        _stub(directory, name, "exit 9009", win_body="exit /b 9009")


def _hung(directory, names=("python3",)):
    for name in names:
        _stub(directory, name, f'exec "{REAL}" -c "import time; time.sleep(60)"',
              win_body=f'"{REAL}" -c "import time; time.sleep(60)"')


def _tools(tmp_path):
    """Everything in /usr/bin and /bin EXCEPT python, so bash's resolvers have
    `tr`/`cut` and no fixture can be rescued by the host's own interpreter.

    On Windows `/usr/bin` is not a path Python can open (it resolves to the
    current drive's root), so Git's own tools directory is used as it
    stands, once it is proven to hold no python (T-0076)."""
    found = shutil.which("tr") if os.name == "nt" else None
    if found:
        native = pathlib.Path(found).parent
        if not [n for n in os.listdir(native) if n.lower().startswith(("python", "py"))]:
            return native
    tools = tmp_path / "tools"
    tools.mkdir()
    crew_fixtures.link_path_dirs(tools, skip=lambda name: name.startswith(("python", "py")))
    return tools


def _print_python_run(path_entries, stem="crew-hook"):
    env = dict(os.environ, OS="Windows_NT", PATH=os.pathsep.join(map(str, path_entries)))
    done = subprocess.run([PWSH, "-NoProfile", "-NonInteractive", "-File",
                           str(SCRIPTS / (stem + ".ps1")), "-PrintPython"],
                          env=env, stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, check=False, timeout=60)
    assert done.returncode == 0, done.stderr
    return done


def _print_python(path_entries, stem="crew-hook"):
    return _print_python_run(path_entries, stem).stdout.strip()


def _bash_resolver(fn, path_entries):
    """`_common.sh`'s `crew_py` or `crew_py_strict`, sourced and run on the
    same PATH. Returns the path it printed, or "" when it found none."""
    env = dict(os.environ, PATH=os.pathsep.join(map(str, path_entries)))
    script = f'. "{SCRIPTS / "_common.sh"}"; {fn}'
    done = subprocess.run([BASH, "-c", script], env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, check=False, timeout=60)
    out = done.stdout.strip() if done.returncode == 0 else ""
    if os.name == "nt" and out.startswith("/"):
        # Compare the file, not the spelling (T-0076). Ask the same bash to
        # translate /c/... because pytest's PATH may lack Git's usr/bin.
        converted = subprocess.run([BASH, "-c", '/usr/bin/cygpath -w "$0"', out],
                                   env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                   text=True, check=False, timeout=30)
        if converted.returncode == 0:
            out = converted.stdout.strip() or out
    return out


def _runs(interpreter):
    """Whether `interpreter` runs, launched the way its callers launch it:
    `crew_py`'s callers are bash scripts, and on Windows the candidate it
    names can be an extensionless sh stub only bash can start (T-0076)."""
    argv = [interpreter, "-c", "print(1)"]
    if os.name == "nt" and BASH:
        argv = [BASH, "-c", '"$0" -c "print(1)"', interpreter]
    done = subprocess.run(argv, capture_output=True,
                          text=True, check=False, timeout=30)
    return done.returncode == 0 and done.stdout.strip() == "1"


# --- one probe, everywhere -----------------------------------------------------

@pytest.mark.parametrize("stem", _CARRIERS)
def test_no_ps1_rejects_a_candidate_by_its_path_or_takes_only_the_first_match(stem):
    body = _resolver(stem)
    code = [line for line in body.splitlines() if not line.lstrip().startswith("#")]

    assert [line for line in code if "WindowsApps" in line or "-First 1" in line] == []


@pytest.mark.parametrize("stem", _CARRIERS)
def test_an_extensionless_candidate_is_refused_before_process_start_on_real_windows(stem):
    """Windows burn-in FAIL, win-repo: a fixture put an extensionless
    `#!/bin/bash` `python3` stub first on PATH; the old resolver executed it
    anyway, and the parked pwsh process (1.94s CPU, no children, no record
    written) matches CreateProcess failing to launch a file with no
    recognised extension, not a hung candidate the 3s-per-candidate bound
    already covers.

    CreateProcess (what UseShellExecute=$false hands the candidate to) can
    only start a real PE executable or route a `.cmd`/`.bat` through
    cmd.exe -- never an extensionless file. This is a STRING-level test, not
    a behavioural one: it cannot execute the true-Windows branch on a Linux
    runner ($IsWindows is genuinely $false here, same as production), so it
    asserts the source directly -- the native-extension allow-list exists,
    is checked before ProcessStartInfo is ever built, and is gated on real
    OS detection rather than the flavour guard's $env:OS seam, which this
    whole test module also sets to 'Windows_NT' while running pwsh on Linux
    to exercise every extensionless WindowsApps-alias fixture above. Gating
    on that seam instead of $IsWindows would make every one of those cases
    fail here, since a real seam-based gate cannot distinguish "really
    Windows" from "faked for this test"."""
    body = _resolver(stem)
    assert "IsWindows" in body, "no real-Windows detection found"
    for ext in (".exe", ".com", ".cmd", ".bat"):
        assert ext in body, f"native extension {ext!r} missing from the allow-list"
    launch_pos = body.index("ProcessStartInfo")
    assign_line = next(
        line for line in body.splitlines()
        if "IsWindows" in line and "=" in line and not line.lstrip().startswith("#"))
    gate_pos = body.index(assign_line)
    assert gate_pos < launch_pos, (
        "the extension gate must be checked before ProcessStartInfo is "
        "constructed, or a candidate this gate should refuse still reaches "
        "Process.Start")
    # The seam every fixture above relies on must NOT be what gates this: the
    # ASSIGNMENT line itself (not nearby prose explaining the contrast) must
    # not read $env:OS -- $env:OS is set to 'Windows_NT' for every case in
    # this file, so gating the real check on it would reject the
    # extensionless stubs _working/_broken/_hung write, on this very host,
    # which the parametrized cases above prove is not what happens.
    assert "$env:OS" not in assign_line, (
        "the extensionless-file gate's real-Windows detection reads $env:OS "
        "instead of real OS detection ($IsWindows / OSVersion) -- it would "
        "misfire on every Linux-run fixture in this file, which all rely on "
        "$env:OS='Windows_NT' to get past the flavour guard while running "
        "real, valid extensionless shims: " + assign_line)


@needs_pwsh
def test_an_extensionless_candidate_still_resolves_on_the_real_linux_this_suite_runs_on(tmp_path):
    """The other half of the same contract, proven by EXECUTION rather than
    by reading source: on this host, which is genuinely not Windows, the
    gate above must never fire, so an extensionless shim ahead of nothing
    else on PATH is still found and run -- exactly what _working() already
    depends on throughout this module, pinned here directly against the one
    new code path this ticket adds. Not parametrized over every carrier:
    `-PrintPython` is only wired on crew-hook.ps1; the string-level checks
    above cover the extension gate in both carriers."""
    apps = tmp_path / "bin"
    _working(apps, ("python3",))
    assert _print_python([apps, _tools(tmp_path)]) == REAL


def test_no_crew_ps1_resolves_python_any_other_way():
    """A hook that finds python without the probe is the old bug in a new
    file. Every python lookup outside the shared function goes through it."""
    offenders = []
    for path in sorted(SCRIPTS.glob("*.ps1")):
        src = path.read_text(encoding="utf-8")
        if "function Resolve-CrewPython {" in src:
            start = src.index("function Resolve-CrewPython {")
            src = src[:start] + src[src.index("\n}\n", start) + 3:]
        for line in src.splitlines():
            if "Get-Command" in line and "python" in line and not line.lstrip().startswith("#"):
                offenders.append(f"{path.name}: {line.strip()}")

    assert offenders == []


# --- (a) a WindowsApps alias that works ---------------------------------------

@needs_pwsh
@needs_bash
def test_a_working_windowsapps_alias_is_accepted_like_bash_accepts_it(tmp_path):
    apps = tmp_path / "Microsoft" / "WindowsApps"
    _working(apps)
    path = [apps, _tools(tmp_path)]

    ps1 = _print_python(path)
    loose = _bash_resolver("crew_py", path)
    strict = _bash_resolver("crew_py_strict", path)

    assert (ps1, strict, bool(loose), _runs(loose)) == (REAL, REAL, True, True)


# --- (b) a broken alias first, a real interpreter later on PATH ----------------

@needs_pwsh
@needs_bash
def test_a_broken_alias_falls_through_to_a_real_python_of_another_name(tmp_path):
    apps = tmp_path / "Microsoft" / "WindowsApps"
    _broken(apps, ("python3",))
    real = tmp_path / "AppData" / "Local" / "Python" / "bin"
    _working(real, ("python",))
    path = [apps, real, _tools(tmp_path)]

    assert (_print_python(path), _bash_resolver("crew_py_strict", path)) == (REAL, REAL)


@needs_pwsh
def test_a_broken_alias_falls_through_to_a_real_python_of_the_same_name(tmp_path):
    """The burn-in host's shape with the aliases broken: every name resolves
    to WindowsApps first, the real python.exe sits further down PATH."""
    apps = tmp_path / "Microsoft" / "WindowsApps"
    _broken(apps)
    real = tmp_path / "AppData" / "Local" / "Python" / "bin"
    _working(real, ("python",))

    assert _print_python([apps, real, _tools(tmp_path)]) == REAL


@needs_pwsh
def test_a_silent_candidate_is_rejected_without_writing_to_stderr(tmp_path):
    """T-0097: a candidate that exits 0 and prints nothing leaves `$line` null,
    and `$null | ConvertFrom-Json` is a NON-terminating binding error the
    probe's `try` never catches, so every hook on such a host printed a red
    "Cannot bind argument to parameter 'InputObject'" block while resolving
    correctly. The silent candidate must be rejected quietly: the working
    interpreter behind it wins, and stderr stays empty."""
    silent = tmp_path / "silent"
    _stub(silent, "python3", "exit 0", win_body="exit /b 0")
    real = tmp_path / "real"
    _working(real, ("python",))

    done = _print_python_run([silent, real, _tools(tmp_path)])

    assert (done.stdout.strip(), done.stderr) == (REAL, "")


@needs_pwsh
@needs_bash
def test_bash_strict_agrees_on_a_same_named_python_behind_a_broken_alias(tmp_path):
    """Was a strict xfail: `command -v` took only the first match per name.
    crew_py_strict now walks every match (`type -ap`), as the .ps1 does."""
    apps = tmp_path / "Microsoft" / "WindowsApps"
    _broken(apps)
    real = tmp_path / "AppData" / "Local" / "Python" / "bin"
    _working(real, ("python",))
    path = [apps, real, _tools(tmp_path)]

    assert _bash_resolver("crew_py_strict", path) == _print_python(path)


# --- (c) no python at all ------------------------------------------------------

@needs_pwsh
@needs_bash
def test_no_python_anywhere_is_empty_in_every_resolver(tmp_path):
    apps = tmp_path / "Microsoft" / "WindowsApps"
    _broken(apps)
    path = [apps, _tools(tmp_path)]

    resolved = (_print_python(path), _bash_resolver("crew_py_strict", path))

    assert resolved == ("", "")


# --- (d) a proven Python 3.7 -- Codex r1 finding 3's own reproduction ---------

def _spoofed_version(directory, version_tuple, names=_NAMES):
    """A real interpreter whose sys.version_info is monkeypatched to
    `version_tuple` before it runs whatever -c code it is handed -- the only
    way to fake an old CPython on a host that has none installed. DOUBLE
    quotes on the release level: repr()'s default single quotes would close
    the shell's own single-quoted -c argument early."""
    major, minor, micro, level, serial = version_tuple
    tuple_text = f'({major}, {minor}, {micro}, "{level}", {serial})'
    body = ('[ "$1 $2" = "-I -c" ] && shift\n'
            'if [ "$1" = "-c" ]; then\n'
            f'  exec "{REAL}" -c \'import sys; sys.version_info={tuple_text}; '
            "exec(sys.argv[1])' \"$2\"\n"
            "fi\n"
            f'exec "{REAL}" "$@"\n')
    for name in names:
        _stub(directory, name, body)


@needs_pwsh
@needs_bash
def test_a_proven_python_37_is_rejected_by_both_flavours(tmp_path):
    """Before the fix: bash's crew_py_strict accepted this candidate (any
    real, executable sys.executable was enough) while the PowerShell probe's
    own floor rejected it -- exactly the review's reproduction, put only
    CPython 3.7 on PATH."""
    old = tmp_path / "py37"
    _spoofed_version(old, (3, 7, 9, "final", 0))
    path = [old, _tools(tmp_path)]

    assert (_print_python(path), _bash_resolver("crew_py_strict", path)) == ("", "")


def _stop_hook(tmp_path, armed):
    """crew-hook.ps1 on a Stop with no usable python: (exit, stdout, stderr).
    Armed means `.crew/` exists; unarmed is a bare directory with no `.crew`,
    no `.git` and a HOME that holds no `.claude/crew/config.json`."""
    root = tmp_path / "repo"
    root.mkdir(parents=True)
    if armed:
        (root / ".crew").mkdir()
    home = tmp_path / "home"
    home.mkdir()
    apps = tmp_path / "Microsoft" / "WindowsApps"
    _broken(apps)
    env = dict(os.environ, OS="Windows_NT", CLAUDE_PROJECT_DIR=str(root),
               USERPROFILE=str(home), HOME=str(home),
               PATH=os.pathsep.join([str(apps), str(_tools(tmp_path))]))
    payload = json.dumps({"hook_event_name": "Stop", "stop_hook_active": False,
                          "session_id": f"probe-{tmp_path.name}", "cwd": str(root)})
    done = subprocess.run([PWSH, "-NoProfile", "-File", str(SCRIPTS / "crew-hook.ps1"), "Stop"],
                          input=payload, cwd=str(root), env=env, capture_output=True,
                          text=True, check=False, timeout=60)
    return done.returncode, done.stdout, done.stderr


@needs_pwsh
@pytest.mark.parametrize("armed", [True, False], ids=["armed", "unarmed"])
def test_no_python_lets_the_stop_through_and_asks_for_python(tmp_path, armed):
    """Owner decision 2026-12-29 (CLDDEV-338): armed or not, crew does not run and says why."""
    crew_hook_harness.assert_python_asked_for("Stop", _stop_hook(tmp_path, armed=armed))


# --- L-0690: a timed-out probe says so, and a failed probe shows its trail -----

def _hook_run(tmp_path, stem, path_entries, payload, config=None, args=(), root=None):
    """`stem`.ps1 with only `path_entries` on PATH, in a repo whose
    `.crew/config.json` is `config` (none when None)."""
    root = root or tmp_path / "repo"
    (root / ".crew").mkdir(parents=True, exist_ok=True)
    if config is not None:
        (root / ".crew" / "config.json").write_text(json.dumps(config), encoding="utf-8")
    env = dict(os.environ, OS="Windows_NT", CLAUDE_PROJECT_DIR=str(root),
               PATH=os.pathsep.join(map(str, path_entries)))
    done = subprocess.run([PWSH, "-NoProfile", "-File", str(SCRIPTS / (stem + ".ps1")), *args],
                          input=payload, cwd=str(root), env=env, capture_output=True,
                          text=True, check=False, timeout=120)
    return done.returncode, done.stderr


def _stop(tmp_path, path_entries, config, session="l0690"):
    payload = json.dumps({"hook_event_name": "Stop", "stop_hook_active": False,
                          "session_id": f"{session}-{tmp_path.name}",
                          "cwd": str(tmp_path / "repo")})
    return _hook_run(tmp_path, "crew-hook", path_entries, payload, config, ("Stop",))


def _trail(err):
    return [line for line in err.splitlines() if line.startswith("python probe: ")]


def _ms(line):
    words = line.split()
    return int(words[words.index("ms") - 1])


@needs_pwsh
def test_a_timed_out_probe_says_so_and_never_no_python(tmp_path):
    hang = tmp_path / "hang"
    _hung(hang)

    code, err = _stop(tmp_path, [hang, _tools(tmp_path)], {"scope": {"mode": "block"}})

    assert code == 2, err
    assert "crew-hook: the python probe timed out, so python could not be found" in err
    assert "no usable python" not in err
    summary, *rows = _trail(err)
    assert "timed-out" in summary
    here = [r for r in rows if str(hang) in r]
    # On Windows `_stub` also writes the extensionless sh twin beside the
    # .cmd (for Git Bash); the probe lists it as skipped-extension, never
    # launched. Exactly one candidate here was launched, and it was killed.
    [row] = [r for r in here if "skipped-extension" not in r]
    assert "killed-at-bound" in row and _ms(row) >= 3000, here
    skipped = [r for r in here if "skipped-extension" in r]
    assert len(skipped) <= (1 if os.name == "nt" else 0), here


# --- CLDDEV-338: a working python is never taken for a missing one -------------------

_ARMED = {"scope": {"mode": "block"}}


def _write_call(tmp_path, path_entries):
    """One guarded call through the ps1 launcher in an armed repo."""
    payload = json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Write",
                          "session_id": "s-1", "cwd": str(tmp_path / "repo"),
                          "tool_input": {"file_path": str(tmp_path / "repo" / "x.py"), "content": "x"}})
    return _hook_run(tmp_path, "crew-hook", path_entries, payload, _ARMED, ("PreToolUse",))


@needs_pwsh
def test_a_python_that_prints_a_last_line_of_its_own_still_judges(tmp_path, monkeypatch):
    """The first probe reads the last line printed; the exit status decides before python is called missing."""
    chatty = tmp_path / "chatty"
    _stub(chatty, "python3", f'"{REAL}" "$@"\nstatus=$?\necho bye\nexit $status',
          win_body=f'"{REAL}" %*\nset status=%errorlevel%\necho bye\nexit /b %status%')

    trace = tmp_path / "trace.crew-trace"
    monkeypatch.setenv("CREW_HOOK_TRACE_FILE", str(trace))

    _, err = _write_call(tmp_path, [chatty, _tools(tmp_path)])

    assert "could not tell" not in err, err
    assert "scope" in trace.read_text(encoding="utf-8"), "the dispatcher never ran the guards"


@needs_pwsh
def test_a_python_that_cannot_be_started_is_a_fault_in_the_ps1_launcher_too(tmp_path):
    busy = tmp_path / "busy"
    _stub(busy, "python3", "exit 126", win_body="exit /b 126")

    code, err = _write_call(tmp_path, [busy, _tools(tmp_path)])

    assert code == 2 and "could not tell whether python works" in err, err


@needs_pwsh
@pytest.mark.skipif(os.name != "nt", reason="an exclusive open is a Windows lock")
@pytest.mark.parametrize("launcher", ["ps1", "sh"])
def test_a_locked_python_exe_is_a_fault_and_not_a_missing_python(launcher, tmp_path):
    locked = tmp_path / "locked"
    locked.mkdir()
    shutil.copyfile(REAL, locked / "python3.exe")
    root = tmp_path / "repo"
    (root / ".crew").mkdir(parents=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = ctypes.c_void_p
    handle = kernel.CreateFileW(str(locked / "python3.exe"), 0x80000000, 0, None, 3, 0, None)
    assert handle != ctypes.c_void_p(-1).value, ctypes.get_last_error()
    try:
        payload = json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "ls"}})
        got = crew_hook_harness.run_launcher(
            launcher, "PreToolUse", payload.encode(), str(root), str(tmp_path / "home"),
            path=os.pathsep.join([str(locked), crew_hook_harness.path_without_python(tmp_path)]))
    finally:
        kernel.CloseHandle(ctypes.c_void_p(handle))

    assert got[0] == 2 and "could not tell whether python works" in got[2], got


@needs_pwsh
def test_a_probe_fault_on_a_stop_that_is_a_continuation_does_not_refuse_again(tmp_path):
    hang = tmp_path / "hang"
    _hung(hang)
    payload = json.dumps({"hook_event_name": "Stop", "stop_hook_active": True, "session_id": "s-1"})

    code, err = _hook_run(tmp_path, "crew-hook", [hang, _tools(tmp_path)], payload, _ARMED, ("Stop",))

    assert code == 0 and "the python probe timed out" in err and "already a continuation" in err, err


@needs_pwsh
@pytest.mark.wallclock
def test_a_spent_budget_is_timed_out_and_names_the_untried_candidate(tmp_path):
    hangs = _many_hung(tmp_path, 4)
    real = tmp_path / "real"
    _working(real, ("python3",))

    done = _print_python_run([*hangs, real, _tools(tmp_path)])

    assert done.stdout.strip() == ""
    summary, *rows = _trail(done.stderr)
    assert "timed-out" in summary
    assert rows[-1].endswith("not-tried-budget-spent"), rows


@needs_pwsh
def test_a_refused_candidate_is_still_no_usable_python(tmp_path):
    apps = tmp_path / "Microsoft" / "WindowsApps"
    _broken(apps)

    code, err = _stop(tmp_path, [apps, _tools(tmp_path)], {"scope": {"mode": "block"}})

    assert code == 0, err
    assert "rejected" in _trail(err)[0]
    assert "timed out" not in err


@needs_pwsh
def test_no_python_on_path_is_not_found(tmp_path):
    code, err = _stop(tmp_path, [_tools(tmp_path)], {"scope": {"mode": "block"}})

    assert code == 0, err
    assert "not-found" in _trail(err)[0]
    assert len(_trail(err)) == 1, _trail(err)
    assert "not-found" in _trail(err)[0]


@needs_pwsh
@pytest.mark.parametrize("stem", _HARNESS_CARRIERS)
def test_a_found_python_prints_no_probe_line(tmp_path, stem):
    real = tmp_path / "real"
    _working(real)

    done = _print_python_run([real, _tools(tmp_path)], stem)

    assert (done.stdout.strip(), done.stderr) == (REAL, "")


@needs_pwsh
def test_an_armed_repo_blocks_and_an_unarmed_one_allows_on_a_timeout(tmp_path):
    """Was test_block_once_and_scope_off_keep_their_exit_codes_on_a_timeout,
    which drove completion-audit.ps1's block-once-per-session and scope.mode
    off. Those two behaviours died with that script; crew-hook.ps1's own
    exit codes on a timeout are armed -> 2 and not armed -> 0."""
    hang = tmp_path / "hang"
    _hung(hang)
    path = [hang, _tools(tmp_path)]
    stop = json.dumps({"hook_event_name": "Stop", "stop_hook_active": False,
                       "session_id": "l0690-off"})

    armed = _stop(tmp_path, path, {"scope": {"mode": "block"}})
    # A bare directory: no .crew, no .git, and a HOME with no crew config.
    bare = tmp_path / "off"
    bare.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    unarmed = subprocess.run(
        [PWSH, "-NoProfile", "-File", str(SCRIPTS / "crew-hook.ps1"), "Stop"],
        input=stop, cwd=str(bare), capture_output=True, text=True, check=False, timeout=120,
        env=dict(os.environ, OS="Windows_NT", CLAUDE_PROJECT_DIR=str(bare),
                 USERPROFILE=str(home), HOME=str(home),
                 PATH=os.pathsep.join(map(str, path))))

    assert armed[0] == 2, armed[1]
    assert "the python probe timed out" in armed[1]
    assert unarmed.returncode == 0, unarmed.stderr
    assert ("crew-hook: the python probe timed out, so python could not be found; the repo is not armed, or this "
            "event cannot block, so nothing is blocked.") in unarmed.stderr.splitlines()
    assert "Python 3.8 or later is required" not in unarmed.stdout + armed[1]


@needs_pwsh
@pytest.mark.parametrize("event,payload", [
    ("PreToolUse", json.dumps({"tool_name": "Write",
                               "tool_input": {"file_path": "src/a.py", "content": "x"}})),
    ("UserPromptSubmit", json.dumps({"prompt": "/crew:approve T-1"})),
], ids=["pre-tool-use", "user-prompt-submit"])
def test_each_blocking_event_names_a_timeout(tmp_path, event, payload):
    """Was test_each_harness_hook_names_a_timeout over scope-guard,
    approval-hook and verify-gate -Price; crew-hook.ps1 is the one launcher
    left, so the cases are its two other blocking events."""
    hang = tmp_path / "hang"
    _hung(hang)
    stem, args, code, text = "crew-hook", (event,), 2, "the python probe timed out"

    got, err = _hook_run(tmp_path, stem, [hang, _tools(tmp_path)], payload,
                         {"scope": {"mode": "block"}}, args)

    assert got == code, err
    assert text in err
    assert "timed-out" in _trail(err)[0]
    assert "no usable python" not in err and "no python available" not in err


# --- a hung candidate ----------------------------------------------------------

@needs_pwsh
def test_a_hung_candidate_is_killed_and_the_next_one_is_tried(tmp_path):
    hang = tmp_path / "Microsoft" / "WindowsApps"
    _hung(hang)
    real = tmp_path / "real"
    _working(real, ("python3",))
    began = time.monotonic()

    resolved = _print_python([hang, real, _tools(tmp_path)])

    assert (resolved, time.monotonic() - began < 30) == (REAL, True)


# --- an overall deadline bounds several hung candidates -----------------------

def _many_hung(tmp_path, count, name="python3"):
    """`count` separate directories, each with ONE hung candidate named
    `name`, so Get-Command -All / `type -ap` finds all of them as distinct
    PATH matches -- the shape an overall deadline exists to bound, as
    opposed to the single hung candidate above."""
    dirs = []
    for i in range(count):
        directory = tmp_path / f"hang{i}"
        _hung(directory, (name,))
        dirs.append(directory)
    return dirs


@needs_pwsh
@needs_bash
@pytest.mark.wallclock
def test_an_overall_deadline_bounds_several_hung_candidates(tmp_path):
    """Four candidates at the per-candidate 3s bound cost 12s+ before even
    reaching a real python further down PATH -- past the shortest hook
    timeout that resolves python this way (bridge-status.ps1's twin, 10s),
    even though each individual probe is bounded. An overall deadline must
    give up well inside that rather than pay the full per-candidate cost for
    every hung entry -- which can mean answering "no python" with a working
    one still further down PATH, the same honest-failure-over-budget-
    overrun tradeoff `event_claim.py` makes for a suppressed emission."""
    hangs = _many_hung(tmp_path, 4)
    real = tmp_path / "real"
    _working(real, ("python3",))
    path = [*hangs, real, _tools(tmp_path)]

    began = time.monotonic()
    ps1_resolved = _print_python(path)
    ps1_elapsed = time.monotonic() - began

    began = time.monotonic()
    bash_resolved = _bash_resolver("crew_py_strict", path)
    bash_elapsed = time.monotonic() - began

    assert (ps1_elapsed < 10, bash_elapsed < 10) == (True, True), (
        f"ps1={ps1_elapsed}s ({ps1_resolved!r}) bash={bash_elapsed}s "
        f"({bash_resolved!r}) -- an overall deadline should have given up "
        "well before paying the full per-candidate cost for every hung entry")


# --- FIX (Codex review of crew-1.0, item 2): the deadline was only checked
#     BEFORE launching a candidate; the wait itself was then a flat 3000ms
#     (ps1) / 3s (bash) regardless of how much budget was left. Several
#     candidates that each fail just under the per-candidate bound -- close
#     to, but under, the 8s deadline -- followed by one that hangs could
#     still overrun both the deadline and the 10s hook timeout that calls
#     this. Unlike the all-hung case above (each hung candidate is bounded
#     at its own 3s regardless, so four of them already sit close to the
#     10s ceiling on their own), this shape isolates the actual defect: the
#     slow candidates alone stay safely under 8s, so any elapsed time at or
#     past 10s can only come from the FINAL wait not being capped to what
#     remained.

def _slow_fail(directory, delay_seconds, names=("python3",)):
    """Ignores whatever it is asked and sleeps `delay_seconds` before
    exiting 1 -- a PATH entry that answers, eventually, but never as a
    usable interpreter."""
    for name in names:
        _stub(directory, name, f"sleep {delay_seconds}\nexit 1")


def _hang_forever(directory, names=("python3",)):
    for name in names:
        _stub(directory, name, "sleep 60")


# Red serially on main's run 37718549059 (ps1=10.43s against the 10s bound).
@pytest.mark.quarantine(owner="mbadali25", ticket="L-0737",
                        reason="timing flake: ps1 overruns the 10s hook bound on a loaded runner")
@needs_pwsh
@needs_bash
@pytest.mark.wallclock
def test_near_deadline_candidates_then_a_hang_stay_within_the_hook_timeout(tmp_path):
    """Four candidates that each fail after 1.8s (7.2s total, comfortably
    under the 8s deadline) followed by one that hangs. Before the fix the
    hung candidate's wait was a flat 3000ms/3s regardless of budget
    remaining, pushing the total past 10s. With the fix the wait is capped
    to whatever remains of the 8s budget. (Three candidates at 2.5s --
    closer to the boundary -- measured flakier: per-candidate overhead can
    tip the deadline check before the final candidate is even launched.)"""
    slow_dirs = []
    for i in range(4):
        d = tmp_path / f"slow{i}"
        _slow_fail(d, 1.8)
        slow_dirs.append(d)
    hang = tmp_path / "hang"
    _hang_forever(hang)
    path = [*slow_dirs, hang, _tools(tmp_path)]

    began = time.monotonic()
    ps1_resolved = _print_python(path)
    ps1_elapsed = time.monotonic() - began

    began = time.monotonic()
    bash_resolved = _bash_resolver("crew_py_strict", path)
    bash_elapsed = time.monotonic() - began

    assert (ps1_elapsed < 10, bash_elapsed < 10, ps1_resolved, bash_resolved) == (
        True, True, "", ""), (
        f"ps1={ps1_elapsed}s ({ps1_resolved!r}) bash={bash_elapsed}s "
        f"({bash_resolved!r}) -- the final candidate's wait must be capped "
        "to what remains of the 8s deadline, not a flat 3s/3000ms, or the "
        "total overruns the 10s hook timeout this bounds against")
