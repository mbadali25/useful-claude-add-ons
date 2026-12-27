#!/usr/bin/env python3
"""Render every .mmd under a directory to PNG + SVG. Skips unchanged sources.

    render.sh [dir] [--force] [--png-only|--svg-only]      dir: docs/diagrams

`render.sh`, beside this file, finds a python and hands over; this also runs on
its own. Beside each SVG it writes out/<name>.svg.src: the sha256 of the .mmd
that SVG was rendered from, so diagram_doc.py can prove a render belongs to the
current source instead of trusting file times.

Exit 0: every render is ok or unchanged. Exit 1: a render failed, there is no
mmdc, or there is nothing to render. Exit 2: the arguments are wrong.

What render.sh alone can know reaches this file in CREW_RENDER_* variables,
which are taken out of the environment before mmdc sees it (`Host`).
"""
import functools
import hashlib
import locale
import os
import shutil
import signal
import subprocess
import sys
import tempfile

USAGE = "usage: render.sh [dir] [--force] [--png-only|--svg-only]"
NO_MMDC = "mmdc not found. Install with: npm install -g @mermaid-js/mermaid-cli"
# How long a stopped mmdc gets to close its browser before it is killed.
STOP_LIMIT_S = 5
# Headless Chromium needs --no-sandbox in containers and most CI runners.
PUPPETEER = b'{"args":["--no-sandbox","--disable-dev-shm-usage"]}'


class Stop(Exception):
    """End the run with this exit code, after these lines on stderr."""

    def __init__(self, code, *lines):
        super().__init__(code)
        self.code = code
        self.lines = lines


class Killed(Exception):
    """A signal that ends this process once its temporary file is gone."""


def say(line, stream=None):
    """One line, as bytes: text mode would write CRLF on Windows and could refuse a name."""
    stream = stream or sys.stdout
    try:
        stream.buffer.write(os.fsencode(line) + b"\n")
        stream.buffer.flush()
    except OSError:
        if stream is not sys.stdout:
            return
        # The reader went away: stop, as a shell script would. The exit flush must not fail too.
        os.dup2(os.open(os.devnull, os.O_WRONLY), stream.fileno())
        raise Stop(141) from None


def warn(line):
    say(line, sys.stderr)


def parse(args):
    """(dir, force, extensions). Flags may stand on either side of the dir, "--" ends
    them, and anything else with a leading dash is an error, never the directory."""
    where, force, png, svg, flags = "", False, True, True, True
    for arg in args:
        if flags and arg == "--":
            flags = False
        elif flags and arg == "--force":
            force = True
        elif flags and arg == "--png-only":
            svg = False
        elif flags and arg == "--svg-only":
            png = False
        elif flags and arg.startswith("-"):
            raise Stop(2, USAGE, "unknown flag: " + arg)
        elif where:
            raise Stop(2, USAGE, "unexpected extra argument: " + arg)
        else:
            where = arg
    if not png and not svg:
        raise Stop(2, USAGE, "--png-only and --svg-only are mutually exclusive")
    where = where or "docs/diagrams"
    # "./" also makes a name with a leading dash safe to hand to mmdc.
    if not where.startswith(("/", "./")):
        where = "./" + where
    return where, force, [ext for ext, want in (("svg", svg), ("png", png)) if want]


class Host:
    """How to start mmdc here, and where an absolute Git Bash directory really is."""

    def __init__(self, env):
        self.env = dict(env)
        given = {name: self.env.pop("CREW_RENDER_" + name, None)
                 for name in ("MMDC", "BASH", "DIR", "NO_PATHCONV", "ARG_CONV_EXCL")}
        self.mmdc = shutil.which("mmdc") if given["MMDC"] is None else given["MMDC"]
        self.bash = given["BASH"]
        self.native = given["DIR"]
        if self.bash:
            # render.sh turned MSYS's path rewriting off to start this file. mmdc gets
            # back what the caller had.
            for name, value in (("MSYS_NO_PATHCONV", given["NO_PATHCONV"]),
                                ("MSYS2_ARG_CONV_EXCL", given["ARG_CONV_EXCL"])):
                self.env.pop(name, None)
                if value is not None:
                    self.env[name] = value

    def folder(self, where):
        """`where` as this python can open it; "" when Git Bash found no such directory."""
        return self.native if where.startswith("/") and self.native is not None else where

    def run(self, args, **streams):
        """mmdc's CompletedProcess. A mmdc that does not start is exit 126, as in a shell."""
        command = [self.mmdc, *args]
        if self.bash:
            # npm's `mmdc` is a shell script, which Windows cannot start itself. -p: no
            # BASH_ENV. Everything is quoted: MSYS expands a bare * or [ in an argument.
            command = " ".join('"' + part.replace('"', '\\"') + '"' for part in
                               [self.bash, "-p", "-c", 'exec "$0" "$@"', *command])
        try:
            # pylint: disable-next=consider-using-with
            child = subprocess.Popen(command, env=self.env, **streams)
        except OSError as exc:
            return subprocess.CompletedProcess(command, 126, os.fsencode(f"mmdc: {exc}\n"))
        try:
            output = child.communicate()[0]
        except BaseException:
            end(child)
            raise
        return subprocess.CompletedProcess(command, child.returncode, output)


def end(child):
    """Stop mmdc when this run is stopped. Not left to subprocess.run: that kills it at
    once, and a killed mmdc leaves its headless browser running."""
    if os.name != "nt":  # Windows has no polite signal, and a Ctrl-C there reached mmdc too
        child.terminate()
    try:
        child.wait(timeout=STOP_LIMIT_S)
    except (subprocess.TimeoutExpired, Killed, KeyboardInterrupt):
        child.kill()
        child.wait()


def sources(folder):
    """The .mmd names in `folder`, in the order the shell's own glob gives them."""
    try:
        names = [n for n in os.listdir(folder) if n.endswith(".mmd") and not n.startswith(".")]
    except OSError:
        return []
    wanted = ""
    if os.name == "nt":  # setlocale("") there reads the Windows user's locale, not LC_ALL
        wanted = next((os.environ[k] for k in ("LC_ALL", "LC_COLLATE", "LANG") if os.environ.get(k)), "C")
        wanted = "C" if wanted.split(".")[0] in ("C", "POSIX") else wanted
    try:
        locale.setlocale(locale.LC_COLLATE, wanted)
    except locale.Error:
        pass
    return sorted(sorted(names), key=functools.cmp_to_key(locale.strcoll))


def source_hash(path):
    """sha256 of a file's bytes, or "" when it cannot be read."""
    try:
        with open(path, "rb") as handle:
            return hashlib.sha256(handle.read()).hexdigest()
    except OSError:
        return ""


def newer(path, than):
    try:
        ours = os.stat(path).st_mtime_ns
    except OSError:
        return False
    try:
        return ours > os.stat(than).st_mtime_ns
    except OSError:
        return True


def unchanged(src, dst, digest):
    """With a recorded hash, "unchanged" means the hashes match; without one, file times."""
    if not os.path.isfile(dst):
        return False
    if digest and os.path.isfile(dst + ".src"):
        try:
            with open(dst + ".src", "rb") as handle:
                return handle.read().rstrip(b"\n") == digest.encode("ascii")
        except OSError:
            return False
    return newer(dst, src)


def remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def has_content(path):
    try:
        return os.stat(path).st_size > 0
    except OSError:
        return False


def keep(tmp, dst, digest):
    """Move a finished render onto its real name and record the source it came from."""
    # A hash left from an older render would vouch for this one: drop it first, and
    # write the new one only when it could be computed.
    remove(dst + ".src")
    os.replace(tmp, dst)
    if digest:
        with open(dst + ".src.tmp", "wb") as handle:
            handle.write(digest.encode("ascii") + b"\n")
        os.replace(dst + ".src.tmp", dst + ".src")


def render_one(host, config, src, out, ext, force):
    """ok, skipped or failed for one source and one format."""
    name = os.path.basename(src)[:-len(".mmd")] + "." + ext
    dst = out + "/" + name
    # mmdc validates its -o extension, so ".tmp" goes in the middle.
    tmp = dst[:-len(ext)] + "tmp." + ext
    # Taken before mmdc reads the file.
    digest = source_hash(src) if ext == "svg" else ""
    if not force and unchanged(src, dst, digest):
        say("skip  " + name + " (unchanged)")
        return "skipped"
    paths = ["-i", src, "-o", tmp, "-b", "transparent" if ext == "svg" else "white"]
    # mmdc's exit code alone is not proof of a fresh render, so the file is checked too,
    # and it replaces the last good one only when both hold.
    remove(tmp)
    done = host.run(paths + ["-s", "2", "-p", config],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    why = None
    if done.returncode == 0 and has_content(tmp):
        try:
            keep(tmp, dst, digest)
            say("ok    " + name)
            return "ok"
        except OSError as exc:
            why = os.fsencode(f"{exc}\n")
    warn("FAIL  " + name)
    if why is None:
        again = host.run(paths + ["-p", config], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        why = b"".join((again.stdout or b"").splitlines(True)[-5:])
    sys.stderr.buffer.write(why)
    sys.stderr.buffer.flush()
    remove(tmp)
    return "failed"


def render_all(host, args):
    where, force, formats = parse(args)
    if not host.mmdc:
        raise Stop(1, NO_MMDC)
    folder = host.folder(where)
    names = sources(folder) if folder else []
    if not names:
        # Far more likely a wrong path than a deliberate no-op, so it fails, and it
        # leaves no out/ behind to be mistaken for a render.
        raise Stop(1, "no .mmd files in " + where)
    try:
        os.makedirs(folder + "/out", exist_ok=True)
    except OSError as exc:
        warn(f"render.sh: {exc}")
    count = {"ok": 0, "skipped": 0, "failed": 0}
    handle, config = tempfile.mkstemp(prefix="puppeteer-", suffix=".json")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(PUPPETEER)
        for name in names:
            for ext in formats:
                count[render_one(host, config, folder + "/" + name, folder + "/out", ext, force)] += 1
    finally:
        remove(config)
    say("output: " + where + "/out")
    say("done: {ok} ok, {skipped} skipped, {failed} failed".format(**count))
    return 1 if count["failed"] else 0


def _killed(number, _frame):
    raise Killed(number)


def main(args):
    for name in ("SIGTERM", "SIGHUP"):  # nohup's ignored SIGHUP stays ignored
        number = getattr(signal, name, None)
        if number is not None and signal.getsignal(number) == signal.SIG_DFL:
            signal.signal(number, _killed)
    try:
        return render_all(Host(os.environ), args)
    except Stop as stop:
        for line in stop.lines:
            warn(line)
        return stop.code
    except (Killed, KeyboardInterrupt) as exc:
        number = exc.args[0] if isinstance(exc, Killed) else signal.SIGINT
        if os.name != "nt":  # end by the signal itself, so the caller sees which one
            signal.signal(number, signal.SIG_DFL)
            os.kill(os.getpid(), number)
        return 128 + number


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
