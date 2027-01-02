#!/usr/bin/env python3
"""Render Mermaid sources in a temporary directory, never beside the sources.

Always pass --no-sandbox because headless Chromium refuses to start as root in CI.
This case calls nothing in the plugin and accepts but ignores --env. Exit 0 when all
sources render, 1 on failure or no sources, and 77 to skip when mmdc is absent.
"""
# readonly: yes
from contextlib import ExitStack, suppress
import ctypes
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time


WIN = os.name == "nt"
STOP = []


def remember(number, _frame):
    if not STOP:
        STOP.append(130 if number == getattr(signal, "SIGBREAK", None) else 128 + number)


def listen():
    for name in ("SIGINT", "SIGTERM", "SIGBREAK" if WIN else "SIGHUP"):
        number = getattr(signal, name)
        if signal.getsignal(number) != signal.SIG_IGN:
            signal.signal(number, remember)


def encode(text):
    return text.encode("utf-8", "surrogatepass") if WIN else os.fsencode(text)


def say(line, stream=sys.stdout):
    data = line if isinstance(line, bytes) else encode(line)
    try:
        stream.buffer.write(data + b"\n")
        stream.buffer.flush()
    except OSError:
        # Keep the interpreter's final flush from changing the exit status.
        with open(os.devnull, "wb") as sink:
            os.dup2(sink.fileno(), stream.fileno())
        raise SystemExit(141) from None


def bash_path():
    if not WIN:
        return "bash"
    # Windows also searches the current directory and ships a WSL launcher.
    system = Path(os.environ.get("SystemRoot", r"C:\Windows")).resolve()
    folders = []
    for entry in os.get_exec_path():
        path = Path(entry)
        if path.is_absolute():
            path = path.resolve()
            if system not in (path, *path.parents) and "windowsapps" not in path.as_posix().lower().split("/"):
                folders.append(path)
    roots = []
    fallback = None
    for path in folders:
        if (path / "bash.exe").is_file():
            fallback = fallback or path / "bash.exe"
        elif not (path / "git.exe").is_file():
            continue
        if path.name.lower() in ("bin", "cmd"):
            root = path.parent
            if root.name.lower() in ("usr", "mingw64", "ucrt64", "clangarm64"):
                root = root.parent
            roots.append(root)
    program = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    if program.is_absolute():
        roots.append(program / "Git")
    for root in roots:
        launcher = root / "bin/bash.exe"
        raw = root / "usr/bin/bash.exe"
        if launcher.is_file():
            # The launcher prepends its own tools. Keep Git Bash's PATH intact.
            return str(raw if raw.parent in folders and raw.is_file() else launcher)
    if fallback:
        return str(fallback)
    raise FileNotFoundError("bash")


def shell(argv):
    bash = bash_path()
    words = [bash, "-p", "-c", '"$@"', "_verify/cases/diagrams-render.py", *argv]
    if not WIN:
        return {"args": words}
    # MSYS parses quotes and backslashes differently from the Windows CRT.
    command = " ".join('"' + p.replace("\\", "\\\\").replace('"', '\\"') + '"' for p in words)
    # Nested bash and /usr/bin/env look up commands on PATH again.
    path = os.pathsep.join(p for p in os.get_exec_path() if p not in ("", "."))
    return {"args": command, "executable": bash, "env": dict(os.environ, PATH=path)}


def trimmed(data):
    data = data.replace(b"\0", b"")
    return re.sub(rb"(?:\r?\n)+\Z", b"", data) if WIN else data.rstrip(b"\n")


def stop_group(child):
    # POSIX only. A browser can outlive mmdc.
    # pylint: disable=no-member
    try:
        os.killpg(child.pid, signal.SIGTERM)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            child.poll()
            os.killpg(child.pid, 0)
            time.sleep(0.05)
        os.killpg(child.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def track_tree(stack, child):
    # MSYS env.exe can exit between Bash and mmdc, breaking taskkill's parent
    # chain. Job membership survives that handoff. Some hosts forbid nesting.
    kernel = ctypes.WinDLL("kernel32")
    kernel.CreateJobObjectW.restype = ctypes.c_void_p
    handle = ctypes.c_void_p(kernel.CreateJobObjectW(None, None))
    if handle:
        stack.callback(kernel.CloseHandle, handle)
        process = ctypes.c_void_p(int(child._handle))  # pylint: disable=protected-access
        if kernel.AssignProcessToJobObject(handle, process):
            return lambda: kernel.TerminateJobObject(handle, 1)
    return None


def stop_windows(child, terminate_tree):
    # BREAK also reaches MSYS. Let it finish any exec handoff before forcing exit.
    try:
        child.wait(timeout=5)
    except subprocess.TimeoutExpired:
        taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/taskkill.exe"
        if taskkill.is_absolute():
            with suppress(OSError, subprocess.TimeoutExpired):
                subprocess.run([str(taskkill), "/T", "/F", "/PID", str(child.pid)], timeout=5,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    # Even a prompt exit can leave an MSYS successor holding the log.
    if terminate_tree:
        terminate_tree()
    if child.poll() is None:
        with suppress(OSError):
            child.kill()


def capture(stack, folder):
    if folder is None:
        return subprocess.DEVNULL, None
    # Independent offsets, even if a descendant keeps writing after Bash exits.
    # ExitStack owns both handles.
    # pylint: disable-next=consider-using-with
    writer = stack.enter_context(tempfile.NamedTemporaryFile(dir=folder, delete=WIN))
    try:
        flags = os.O_TEMPORARY | os.O_BINARY | os.O_NOINHERIT if WIN else 0
        reader = stack.enter_context(os.fdopen(os.open(writer.name, os.O_RDONLY | flags), "rb"))
    finally:
        if not WIN:
            os.unlink(writer.name)
    return writer, reader


def invoke(*args, folder=None):
    if STOP:
        raise SystemExit(STOP[0])
    with ExitStack() as stack:
        try:
            writer, reader = capture(stack, folder)
        except OSError:
            say("FAIL cannot create a temp directory")
            raise SystemExit(1) from None
        # Popen.__exit__ would wait without a bound if termination failed.
        try:
            # pylint: disable=consider-using-with
            child = subprocess.Popen(**shell(args), stdout=writer, stderr=subprocess.STDOUT,
                                     start_new_session=not WIN)
        except OSError:
            say("FAIL diagrams-render: bash not found - install bash to run mmdc")
            raise SystemExit(1) from None
        terminate_tree = track_tree(stack, child) if WIN else None
        while not STOP:
            try:
                code = child.wait(timeout=0.2)
            except subprocess.TimeoutExpired:
                continue
            if WIN and code == signal.SIGINT << 8:
                remember(signal.SIGINT, None)
            if WIN and STOP:
                break
            return (128 - code if code < 0 else code), trimmed(reader.read()) if reader else b""
        if WIN:
            stop_windows(child, terminate_tree)
        else:
            stop_group(child)
        with suppress(subprocess.TimeoutExpired):
            child.wait(timeout=2 if WIN else 5)
        raise SystemExit(STOP[0])


def render(folder, sources, work):
    config = work / "puppeteer.json"
    config.write_bytes(b'{"args":["--no-sandbox","--disable-dev-shm-usage"]}')
    failures = []
    for source in sources:
        name = source.name[:-4]
        output = work / (name + ".svg")
        status, log = invoke("mmdc", "-i", str(source), "-o", str(output), "-p", str(config), folder=work.parent)
        if not status and output.exists() and output.stat().st_size:
            say("PASS " + name)
            continue
        why = f"exit {status}" if status else "exited 0 and wrote nothing"
        failures.append((f"FAIL {name} (mmdc {why})", log))
    failed = len(failures)
    say(f"diagrams-render: {len(sources) - failed} passed, {failed} failed in {folder}")
    # Keep causes at the end so the runner's five lines include them.
    for message, log in failures:
        say(message)
        if log:
            for line in log.split(b"\n")[-5:]:
                say(b"    " + line)
    return int(bool(failed))


def main(args):
    for arg in args:
        if arg == "--env" and next(args, None) is None:
            say("FAIL --env needs a value")
            return 1
    folder = os.getenv("DIAGRAMS_DIR") or "docs/diagrams"
    sources = sorted((p for p in Path(folder).glob("*") if not p.name.startswith(".") and p.name.endswith(".mmd")),
                     key=lambda p: encode(p.name))
    if not sources:
        say(f"FAIL no .mmd files in {folder}")
        return 1
    if invoke("command", "-v", "mmdc")[0]:
        say("SKIP diagrams-render: mmdc not found - install it with: npm install -g @mermaid-js/mermaid-cli",
            sys.stderr)
        return 77
    try:
        work = tempfile.mkdtemp(dir=os.getenv("TMPDIR") or None)
    except OSError:
        say("FAIL cannot create a temp directory")
        return 1
    try:
        return render(folder, sources, Path(work))
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    listen()
    result = main(iter(sys.argv[1:]))
    sys.exit(STOP[0] if STOP else result)
