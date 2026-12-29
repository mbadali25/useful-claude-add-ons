#!/usr/bin/env python3
"""Start pwsh on a private, throwaway startup-profile cache (T-0506, CLDDEV-361).

    python3 scripts/pwsh_isolated.py <pwsh arguments>

PowerShell keeps its startup profile under $XDG_CACHE_HOME/powershell on Linux
and macOS. Two pwsh processes writing it at once can corrupt it, and a corrupt
profile makes every later pwsh die ("Stack overflow.", SIGABRT) until the file
is removed (L-0557, CHANGELOG). Every pwsh this repo's own gate scripts start
goes through here, so none of them shares that file.

1. pwsh: $PWSH when set and non-empty, else pwsh, pwsh.exe, then the four known
   Windows install paths. None runnable: TOOL MISSING, exit 77.
2. XDG_CACHE_HOME is ASSIGNED a path inside a fresh temporary directory under
   $TMPDIR (an ambient value is the shared one). No directory: TOOL BROKEN,
   exit 1, pwsh is not started on the shared cache.
3. pwsh runs with the arguments exactly as given and stdin from the null device
   (callers loop over `while read`, whose input pwsh must not consume).
4. TERM, INT or HUP to this launcher ends the pwsh child too (with TERM: the
   child ignores INT): `timeout` signals only its direct child, which is this
   launcher. That death gets a TOOL BROKEN line, and the launcher then dies by
   the same signal.
5. The directory is removed on every exit path, and the exit status is pwsh's
   own. No retry, ever.
6. A status of 128 or more adds one `TOOL BROKEN: pwsh` line to stderr (the tool
   died; a .ps1 did not fail its check). The status is unchanged.

Windows: the variable is set and changes nothing there; Windows pwsh keeps the
profile under LOCALAPPDATA. Git Bash `timeout` and `kill` end a Windows process
without giving it a signal to handle, so a small watcher process ends pwsh and
removes the directory when the launcher is ended that way. A PWSH that is a
`#!` script is started through its interpreter, as a shell would.
"""

import os
import shutil
import signal
import subprocess
import sys
import tempfile

WINDOWS = os.name == "nt"

INSTALL_PATHS = (
    "/c/Program Files/PowerShell/7/pwsh",
    "/c/Program Files/PowerShell/7/pwsh.exe",
    "/mnt/c/Program Files/PowerShell/7/pwsh.exe",
    "/mnt/c/Program Files/PowerShell/7/pwsh",
)

# Runs beside the launcher on Windows only. argv: launcher pid, child pid, directory.
# A launcher that ends normally removes the directory first, so there is nothing to do.
WATCHER = r"""
import ctypes, os, shutil, sys
kernel = ctypes.windll.kernel32
kernel.OpenProcess.restype = ctypes.c_void_p
kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
kernel.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
launcher = kernel.OpenProcess(0x00100000, False, int(sys.argv[1]))
child = kernel.OpenProcess(0x00100001, False, int(sys.argv[2]))
if launcher:
    kernel.WaitForSingleObject(launcher, 0xFFFFFFFF)
if os.path.isdir(sys.argv[3]):
    # Git Bash may have ended an MSYS child itself; the line is owed either way.
    if child and kernel.WaitForSingleObject(child, 0) != 0:
        kernel.TerminateProcess(child, 143)
        kernel.WaitForSingleObject(child, 10000)
    sys.stderr.buffer.write(b"TOOL BROKEN: pwsh ended because this launcher was ended"
                            b" - no .ps1 check result\n")
    sys.stderr.flush()
    shutil.rmtree(sys.argv[3], ignore_errors=True)
"""


class Signalled(Exception):
    """TERM, INT or HUP reached the launcher."""


def say(line):
    # Bytes: a Windows text stream would write CRLF and fail on a path it cannot encode.
    sys.stderr.flush()
    sys.stderr.buffer.write(line.encode("utf-8", "surrogateescape") + b"\n")
    sys.stderr.buffer.flush()


def head(path):
    try:
        with open(path, "rb") as handle:
            return handle.read(256)
    except OSError:
        return b""


def runnable(path):
    """The path to start, or None. Windows has no execute bit: read the file."""
    if not WINDOWS:
        return path if os.path.isfile(path) and os.access(path, os.X_OK) else None
    for candidate in (path, path + ".exe"):
        # lexists, and the name before the content: a Store alias of pwsh.exe
        # can be started but neither followed nor read.
        if os.path.lexists(candidate) and not os.path.isdir(candidate) and (
                candidate.lower().endswith((".exe", ".bat", ".cmd"))
                or head(candidate)[:2] in (b"MZ", b"#!")):
            return candidate
    return None


def on_path(name):
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        found = runnable(os.path.join(entry or ".", name))
        if found:
            return found
    return None


def install_path(path):
    """A Git Bash `/c/...` path as Windows Python has to spell it."""
    if WINDOWS and path.startswith("/c/"):
        return "C:/" + path[3:]
    return path


def resolve_pwsh():
    wanted = os.environ.get("PWSH", "")
    if wanted:
        if "/" in wanted or (WINDOWS and "\\" in wanted):
            return runnable(wanted)
        return on_path(wanted)
    for name in ("pwsh", "pwsh.exe"):
        found = on_path(name)
        if found:
            return found
    for path in INSTALL_PATHS:
        found = runnable(install_path(path))
        if found:
            return found
    return None


def command(exe, args):
    """CreateProcess cannot start a `#!` script, so name its interpreter."""
    start = head(exe) if WINDOWS else b""
    if not start.startswith(b"#!"):
        return [exe, *args]
    words = start[2:].split(b"\n", 1)[0].decode("utf-8", "replace").split()
    if words and os.path.basename(words[0]) == "env":
        words = words[1:]
    name = os.path.basename(words[0]) if words else "sh"
    return [on_path(name) or name, *words[1:], exe.replace("\\", "/"), *args]


def make_directory():
    base = os.environ.get("TMPDIR") or (tempfile.gettempdir() if WINDOWS else "/tmp")
    try:
        return os.path.abspath(tempfile.mkdtemp(prefix="pwsh-isolated.", dir=base)), base
    except OSError:
        return None, base


def remove(directory):
    try:
        shutil.rmtree(directory)
    except OSError:
        for root, dirs, files in os.walk(directory):
            for name in dirs + files:
                try:
                    os.chmod(os.path.join(root, name), 0o700)
                except OSError:
                    pass
        shutil.rmtree(directory, ignore_errors=True)


def status(code):
    """A shell's exit status: 128+N for signal N; Windows codes keep the low byte."""
    if code < 0:
        return 128 - code
    if code > 255:
        # An MSYS process ended by signal N reports N<<8 to a Windows parent.
        if not code & 0xFF and code >> 8 < 32:
            return 128 + (code >> 8)
        return code & 0xFF or 127
    return code


def child_signals():
    """What `sh` gives a background child: INT and QUIT ignored."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGQUIT, signal.SIG_IGN)


def watch(child, directory):
    try:
        # Left running on purpose: it outlives the launcher to see how it ended.
        subprocess.Popen(  # pylint: disable=consider-using-with
            [sys.executable, "-I", "-c", WATCHER, str(os.getpid()), str(child.pid), directory],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=sys.stderr,
            creationflags=(getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                           | getattr(subprocess, "CREATE_NO_WINDOW", 0)))
    except OSError as error:
        say(f"pwsh_isolated: no watcher ({error}); ending this launcher may leave pwsh running")


def run(exe, args, directory):
    """pwsh's status. A trapped signal ends the child and then this process."""
    state = {"starting": True, "pending": None}

    def trap(number, _frame):
        if state["starting"]:
            state["pending"] = number
            return
        raise Signalled(number)

    names = ("SIGTERM", "SIGINT", "SIGHUP", "SIGBREAK")
    trapped = [getattr(signal, name) for name in names if hasattr(signal, name)]
    # A signal ignored on entry stays ignored, as in a non-interactive shell.
    trapped = [number for number in trapped if signal.getsignal(number) != signal.SIG_IGN]
    for number in trapped:
        signal.signal(number, trap)

    child = None
    try:
        options = {} if WINDOWS else {"preexec_fn": child_signals}
        try:
            child = subprocess.Popen(  # pylint: disable=consider-using-with
                command(exe, args), stdin=subprocess.DEVNULL, **options)
        except OSError as error:
            say(f"TOOL BROKEN: pwsh not started - {exe}: {error.strerror}")
            return 126
        if WINDOWS:
            watch(child, directory)
        state["starting"] = False
        if state["pending"] is not None:
            raise Signalled(state["pending"])
        return status(child.wait())
    except Signalled as caught:
        for number in trapped:
            signal.signal(number, signal.SIG_IGN)
        number = caught.args[0]
        if number == getattr(signal, "SIGBREAK", None):
            number = signal.SIGINT
        if child is not None:
            child.terminate()
            code = child.wait()
            # Windows terminate() reports 1, not the signal it stands for.
            code = 143 if WINDOWS else status(code)
            if code >= 128:
                say(f"TOOL BROKEN: pwsh exited {code} (signal {code - 128}) after this launcher"
                    f" got SIG{signal.Signals(number).name[3:]} and ended it"
                    " - no .ps1 check result")
        remove(directory)
        if not WINDOWS:
            signal.signal(number, signal.SIG_DFL)
            os.kill(os.getpid(), number)
        # Not a `return`: main() would add its own TOOL BROKEN line to this one.
        sys.exit(128 + number)


def main(args):
    exe = resolve_pwsh()
    if exe is None:
        wanted = os.environ.get("PWSH", "")
        given = f" - PWSH={wanted} is not runnable" if wanted else ""
        say(f"TOOL MISSING: pwsh (PowerShell 7) not found{given}; install it or set PWSH")
        return 77
    directory, base = make_directory()
    if directory is None:
        say("TOOL BROKEN: pwsh not started - could not create a private cache directory"
            f" under {base}")
        return 1
    cache = os.path.join(directory, "xdg-cache")
    os.environ["XDG_CACHE_HOME"] = cache.replace("\\", "/") if WINDOWS else cache
    try:
        code = run(exe, args, directory)
    finally:
        remove(directory)
    if code >= 128:
        say(f"TOOL BROKEN: pwsh exited {code} (signal {code - 128}) on a private empty"
            " startup-profile cache, so the shared profile is ruled out - the tool died;"
            " no .ps1 check result")
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
