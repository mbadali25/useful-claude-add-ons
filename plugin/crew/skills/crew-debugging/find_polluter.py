"""Bisects a test suite to find which test creates unwanted files or state.

Started by `find-polluter.sh`, which hands over the Windows pid to outlive by no
more than a moment (empty elsewhere), the LC_CTYPE it was given, the path of its
own bash, its own name and its arguments, each ended by a NUL, on stdin. They do
not come as arguments because MSYS rewrites a POSIX-looking argument on its way
to a native Windows python. Everything is bytes for the same reason a file name is.

`find`, `sort`, `ls` and `npm` still run through that bash: `npm` is a shell
script on Windows, `find` there is a different program outside bash, and `sort`
follows the caller's locale.

Modified from upstream superpowers 6.3.0 find-polluter.sh:
- A file name is one argument to `npm test`, whatever whitespace it contains.
- The runner gets an empty stdin of its own, so it cannot consume anything the
  bisection reads.
- A runner that could not even complete (exit 126 or 127 -- missing binary, bad
  interpreter) is told apart from an ordinary failing test (any other non-zero
  exit). Only the former aborts the investigation as "RUNNER FAILED"; a polluter
  is often a test that exits non-zero, so a blanket "any non-zero is a runner
  failure" would hide it. The pollution check itself runs FIRST, before any
  exit-code classification at all: a marker on disk is a polluter found
  whatever the exit code, including 126/127.
- An ordinary failure that produced no pollution is recorded and the bisection
  continues; the final verdict says "N test(s) failed without producing
  pollution" and is not reported as clean.
- If no test actually ran (the pattern matched nothing, or every candidate was
  skipped because the pollution already existed), the verdict is "NO TESTS RAN"
  and a non-zero exit instead of a false clean.
- A pattern with more than one '**' is refused up front ("UNSUPPORTED PATTERN").
  This is a crew-introduced limit, not an upstream one: the second `-o -path`
  alternative in FIND (which crew added, to also match a file directly under the
  base directory -- upstream's single form misses those) collapses '**/' to
  nothing, so with a SECOND '**' neither form matches a file nested under it,
  and it would silently never be discovered.
- `find`'s own exit status is read out of the `find | sort` pipeline (`sort`'s
  success otherwise masks a failing `find`, e.g. an unreadable subtree) and
  refused with "DISCOVERY FAILED" instead of going on with a partial list.
"""
import ctypes
import errno
import os
import signal
import subprocess
import sys
import threading

# Each reads its values from stdin, NUL-ended: a value on the command line of a
# bash started by a native Windows python has its brackets expanded as a glob.
READ = 'IFS= read -r -d "" _fp_a || exit 126; '
READ_TWO = READ + 'IFS= read -r -d "" _fp_b || exit 126; '
FIND = (READ_TWO + 'set -o pipefail; '
        r'find . \( -path "$_fp_a" -o -path "$_fp_b" \) | sort -u')
EXISTS = READ + '[ -e "$_fp_a" ]'
LIST = READ + 'ls -la "$_fp_a"'
# npm gets a second bash, which sources BASH_ENV (it may be what defines `npm`)
# only after the first has read the values: startup code may read stdin.
# `exit $?` keeps that bash from replacing itself with npm, so a runner killed by
# a signal is reported as 128+n here as it is in any script.
NPM_TEST = (READ_TWO + '[ -z "$_fp_b" ] || export BASH_ENV="${_fp_b#=}"; '
            """exec "$BASH" -c 'npm test "$1"; exit $?' "$0" "$_fp_a" < /dev/null""")

COULD_NOT_RUN = (126, 127)
CLOSED_STDOUT = 141  # 128 + SIGPIPE, as a shell reports it


def say(*lines):
    """One line each, as UTF-8 with no CRLF, and flushed: `ls` writes to the same
    stdout, and a long run is watched as it goes."""
    try:
        for line in lines:
            sys.stdout.buffer.write(
                (line.encode("utf-8") if isinstance(line, str) else line) + b"\n")
        sys.stdout.buffer.flush()
    except OSError as exc:
        # Windows has no SIGPIPE to end this when the reader of stdout has gone.
        if os.name == "nt" and exc.errno in (errno.EPIPE, errno.EINVAL):
            os._exit(CLOSED_STDOUT)  # pylint: disable=protected-access
        raise


class Shell:
    def __init__(self, bash):
        self.bash = bash
        # Every bash sources BASH_ENV, and the one that started this already has.
        # Again here, whatever it prints would be read as test files or land in
        # the middle of the report.
        # Taken out of this process rather than out of a copy: on Windows
        # os.environ upper-cases every name, and npm would get the copy's names.
        bash_env = os.environ.pop("BASH_ENV", None)
        self.bash_env = b"" if bash_env is None else b"=" + os.fsencode(bash_env)

    def run(self, script, *values, **options):
        return subprocess.run([self.bash, "-c", script], check=False,
                              input=b"".join(value + b"\0" for value in values), **options)

    def npm_test(self, test):
        """The exit code only; all output is dropped, BASH_ENV's included."""
        return self.run(NPM_TEST, test, self.bash_env, stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL).returncode

    def exists(self, path):
        code = self.run(EXISTS, path).returncode
        if code not in (0, 1):
            sys.exit(f"find-polluter: could not check whether the pollution exists (exit {code})")
        return code == 0


def bisect(shell, check, pattern):
    say("🔍 Searching for test that creates: ".encode() + check,
        b"Test pattern: " + pattern, "")

    # `find .` prints ./-prefixed paths, so accept the pattern with or without one.
    if pattern.startswith(b"./"):
        pattern = pattern[2:]
    if pattern.count(b"**") > 1:
        say("🚫 UNSUPPORTED PATTERN: more than one ** — split the search or use a single ** prefix",
            b"   Pattern: " + pattern)
        return 1

    # find -path can't match '**/' against zero directory levels, so a pattern
    # like src/**/*.test.ts would skip src/top.test.ts; also try the pattern
    # with '**/' collapsed.
    listing = shell.run(FIND, b"./" + pattern, b"./" + pattern.replace(b"**/", b""),
                        stdout=subprocess.PIPE)
    if listing.returncode != 0:
        say("", f"🚫 DISCOVERY FAILED (find exit {listing.returncode})"
                " — test list is incomplete, cannot conclude clean")
        return 1
    found = listing.stdout.rstrip(b"\n")
    files = found.split(b"\n") if found else []
    total = len(files)
    say(f"Found {total} test files", "")

    ran = 0
    failed = []
    for count, test in enumerate(filter(None, files), 1):
        if shell.exists(check):
            say(f"⚠️  Pollution already exists before test {count}/{total}",
                b"   Skipping: " + test)
            continue

        say(f"[{count}/{total}] Testing: ".encode() + test)
        code = shell.npm_test(test)
        ran += 1

        # Before any look at the exit code: a test that pollutes and then hits a
        # missing runner command still polluted.
        if shell.exists(check):
            say("", "🎯 FOUND POLLUTER!", b"   Test: " + test, b"   Created: " + check,
                "", "Pollution details:")
            listed = shell.run(LIST, check).returncode
            if listed != 0:
                return listed
            say("", "To investigate:",
                b"  npm test " + test + b"    # Run just this test",
                b"  cat " + test + b"         # Review test code")
            return 1

        if code in COULD_NOT_RUN:
            say("", f"💥 RUNNER FAILED (exit {code})", b"   Test: " + test,
                "   The runner did not complete, so pollution results for this and",
                "   any remaining files cannot be trusted. Fix the runner and rerun.")
            return 1

        if code != 0:
            say(f"   (exit {code}, no pollution -- continuing)")
            failed.append(test + f" (exit {code})".encode())

    if ran == 0:
        say("", "🚫 NO TESTS RAN — cannot conclude clean",
            f"   {total} file(s) matched but none were exercised: either the",
            "   pattern matched nothing, or every candidate was skipped because",
            "   the pollution check already existed before the first test.")
        return 1

    if failed:
        say("", f"⚠️  {len(failed)} test(s) failed without producing pollution"
                " — investigation inconclusive", *failed)
        return 1

    say("", "✅ No polluter found - all tests clean!")
    return 0


def stop_with(winpid):
    """Ends this process, wherever it is, once the Windows process `winpid` ends.
    The test then running is left to finish, as it was when a shell was killed."""
    synchronize, forever = 0x00100000, 0xFFFFFFFF
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(synchronize, False, winpid)
    if not handle:
        sys.exit("find-polluter: could not watch the script that started this "
                 f"(Windows error {ctypes.get_last_error()}) - no test was run")

    def wait():
        kernel32.WaitForSingleObject(ctypes.c_void_p(handle), forever)
        os._exit(1)  # pylint: disable=protected-access

    threading.Thread(target=wait, daemon=True).start()


def main():
    # Ctrl-C and a closed stdout end this quietly, as they end a shell script. A
    # SIGINT the caller ignores (a background job) stays ignored.
    if signal.getsignal(signal.SIGINT) is signal.default_int_handler:
        signal.signal(signal.SIGINT, signal.SIG_DFL)
    if hasattr(signal, "SIGPIPE"):
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)

    winpid, lc_ctype, bash, script, *args = sys.stdin.buffer.read().split(b"\0")[:-1]
    # In a C locale python sets LC_CTYPE to C.UTF-8 for itself and its children,
    # where `find` would match `?` against a character instead of a byte.
    os.environ.pop("LC_CTYPE", None)
    if lc_ctype:
        os.environ["LC_CTYPE"] = os.fsdecode(lc_ctype[1:])
    if winpid:
        stop_with(int(winpid))
    if len(args) != 2:
        say(b"Usage: " + script + b" <file_to_check> <test_pattern>",
            b"Example: " + script + b" '.git' 'src/**/*.test.ts'")
        return 1
    return bisect(Shell(os.fsdecode(bash)), *args)


if __name__ == "__main__":
    sys.exit(main())
