#!/usr/bin/env python3
"""Run from the repo root with python3 _verify/run-all.py --env dev [--read-only].

smoke.sh checks whether a deploy landed. This separate suite checks for regressions
across the repo. --read-only uses an allowlist because guessing wrong writes to production.
Exit 77 skips a check and makes the suite exit 77 if nothing failed. Each of the last
five output lines starts with FAIL <name> | so the gate relays the cause.
"""
from contextlib import contextmanager
import os
from pathlib import Path
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import time


def checks():
    # The language's own runner belongs here, not replaced by it. One string per argument.
    # run("unit", "npm", "test")
    # run("unit", "pytest", "-q")
    # run("unit", "dotnet", "test", "--nologo")
    cases()


def cleanup():
    """Runs on success, failure and Ctrl+C. On Windows, `kill` or `timeout` ends this process
    at once and this does NOT run."""
    # Put vital teardown in the case's own trap. Remove leftovers before setup
    # (for example `docker compose down -v` before `up`).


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
    words = [bash, "-p", "-c", '"$@"', "_verify/run-all.py", *argv]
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


@contextmanager
def capture():
    # A background child can keep a pipe open. Separate offsets let us read
    # the log without moving that child's write position.
    folder = os.getenv("TMPDIR") or tempfile.gettempdir()
    path = os.path.join(folder, secrets.token_hex(16))
    flags = os.O_TEMPORARY | os.O_NOINHERIT | os.O_BINARY if WIN else 0
    with os.fdopen(os.open(path, flags | os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as writer:
        try:
            reader = os.open(path, flags | os.O_RDONLY)
        finally:
            if not WIN:
                os.unlink(path)
        with os.fdopen(reader, "rb") as source:
            yield writer, source


def tail(source):
    end = source.seek(0, os.SEEK_END)
    blocks = []
    count = 0
    while end and count < 6:
        size = min(8192, end)
        end -= size
        source.seek(end)
        block = source.read(size)
        blocks.append(block)
        count += block.count(b"\n")
    data = b"".join(reversed(blocks))
    lines = data.split(b"\n")
    if data.endswith(b"\n"):
        lines.pop()
    return trimmed(b"\n".join(lines[-5:]) + (b"\n" if data.endswith(b"\n") else b""))


ENV = os.getenv("ENV") or "dev"
READONLY = False
COUNTS = {"passed": 0, "failed": 0, "skipped": 0, "absent": 0}


def checkpoint():
    if STOP:
        raise SystemExit(STOP[0])


def skip(name, why):
    checkpoint()
    say(f"SKIP {name} ({why})")
    COUNTS["skipped"] += 1


def run(name, *argv):
    check(name, argv, False)


def check(name, argv, python):
    checkpoint()
    try:
        with capture() as (writer, source):
            try:
                cmd = {"args": [sys.executable, *argv[1:]]} if python else shell(argv)
                status = subprocess.call(**cmd, stdout=writer, stderr=subprocess.STDOUT)
                # Git Bash can receive Ctrl+C without this runner seeing it.
                if WIN and status == (130 if python else signal.SIGINT << 8):
                    remember(signal.SIGINT, None)
                if WIN and not python and status == signal.SIGTERM << 8:
                    # Git Bash kill -TERM stops the case first (3840). Give it time
                    # to terminate this runner before reporting a spurious failure.
                    time.sleep(2)
            except OSError as exc:
                status = 127
                writer.write(encode(str(exc) if python else "bash not found"))
                writer.flush()
            checkpoint()
            log = tail(source) if status not in (0, 77) else b""
    except OSError:
        checkpoint()
        say(f"FAIL {name}: cannot create a temp file")
        COUNTS["failed"] += 1
        return
    if status < 0:
        status = 128 - status
    if status == 0:
        say(f"PASS {name}")
        COUNTS["passed"] += 1
    elif status == 77:
        skip(name, "exit 77: tool or environment absent")
        COUNTS["absent"] += 1
    else:
        say(f"FAIL {name}: {' '.join(argv)}")
        if log:
            for line in log.split(b"\n"):
                say(encode(f"FAIL {name} | ") + line)
        COUNTS["failed"] += 1


def declared(path):
    try:
        with path.open("rb") as source:
            return any(line.startswith(b"# readonly: yes") for line in source)
    except OSError:
        return False


def cases():
    for path in sorted(Path("_verify/cases").glob("*"), key=lambda p: encode(p.name)):
        checkpoint()
        python = path.name.endswith(".py")
        if path.name.startswith(".") or not path.is_file():
            continue
        if path.name.startswith("_") if python else not path.name.endswith(".sh"):
            continue
        if READONLY and not declared(path):
            skip(path.stem, "not declared '# readonly: yes'")
        elif python:
            check(path.stem, ("python3", path.as_posix(), "--env", ENV), True)
        else:
            run(path.stem, "bash", path.as_posix(), "--env", ENV)


def main(args):
    global ENV, READONLY  # pylint: disable=global-statement
    for arg in args:
        if arg == "--env":
            ENV = next(args, None)
            if ENV is None:
                say("FAIL --env needs a value", sys.stderr)
                return 1
        elif arg.startswith("--env="):
            ENV = arg[6:]
        elif arg == "--read-only":
            READONLY = True
    for key, value in (("ENV", ENV), ("READONLY", str(int(READONLY)))):
        if key in os.environ:
            os.environ[key] = value
    say(f"REGRESSION target: {ENV} (read-only)")
    if ENV in ("prod", "production") and not READONLY:
        say("FAIL refusing to run write checks against production. Pass --read-only.", sys.stderr)
        return 1
    checkpoint()
    try:
        checks()
    finally:
        cleanup()
    checkpoint()
    say("REGRESSION: {passed} passed, {failed} failed, {skipped} skipped against ".format(**COUNTS) + ENV)
    return 1 if COUNTS["failed"] else 77 if COUNTS["absent"] else 0


if __name__ == "__main__":
    listen()
    result = main(iter(sys.argv[1:]))
    sys.exit(STOP[0] if STOP else result)
