#!/usr/bin/env python3
"""Runs the crew plugin's `claude plugin eval` suite under plugin/crew/evals/.

Started by run-plugin-evals.sh or run-plugin-evals.ps1, which find a python, say
which `claude` their shell would run, and pass on what a python cannot see for
itself. Run one of those, not this file.

The cases are DISCOVERED, not listed here (L-0713): every folder under
plugin/crew/evals/ holding a case.yaml, in name order. With no case at all it
says "no eval cases" and exits 0 without needing a claude CLI: nothing ran, and
it says so rather than reporting a pass.

One case at a time, not one combined invocation, because `--case <glob>` is a
single-value filter (no documented comma-list or brace-expansion, and no
"exclude" filter exists) - see https://code.claude.com/docs/en/plugin-evals.
Each case is granted Write and Edit (the point is that the role does not use a
tool it HAS), plus `--scaffold` when its case.yaml names a scaffold_script.

A case passes only with a scored result THIS invocation wrote: the result file
is deleted before every invocation, an exit-0 run with an empty or errored
"cases" array fails, and every non-zero exit fails.

Before the first case, `claude plugin --help` must list `eval`; a CLI that lacks
it exits 3 naming the binary and its version, before any billed call.

EVAL_PLUGIN_DIR points the runner at another plugin directory (its suite,
scripts/_test/plugin-evals-runner.py, uses it); EVAL_THRESHOLD, EVAL_MAX_COST_USD
and EVAL_OUTPUT_DIR override the other defaults.

The two shell scripts this replaced differed in small ways (wording, rounding of
the table, what counts as a hidden folder). `ShEntry` and `PowerShellEntry` hold
those differences, and nothing else depends on which script was run.
"""
import argparse
import ctypes
import decimal
import json
import locale
import os
import re
import signal
import stat
import subprocess
import sys
import threading
import time

WINDOWS = os.name == "nt"
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARMS = ("with", "without")
# Only a command-list line (a little indent, `eval` or `eval|alias`) counts; a
# wrapped description line is indented far deeper.
EVAL_COMMAND = re.compile(r" {1,4}eval(\|\S+)?(\s|$)")
ROW = "{:<38} {:>6} {:>6} {:>7}"


class ShEntry:
    """What run-plugin-evals.sh did its own way."""

    eol = b"\n"
    help_stderr = subprocess.STDOUT
    encoding, errors = "utf-8", "strict"
    skips_empty = False  # an empty result file ends the table, as unreadable
    scaffold = re.compile(rb"^[ \t\r\f\v]*scaffold_script:", re.M)

    def __init__(self, args):
        # On Git Bash a path has two spellings: the one the shell shows, and the
        # one a native Windows program can open. Elsewhere they are the same.
        self.plugin, self.shown_plugin = args.plugin_dir, args.shown_plugin_dir
        self.out_dir = args.out_dir
        self.evals = self.plugin + "/evals"
        self.shown_evals = self.shown_plugin + "/evals"
        self.none_under = self.shown_evals + "/"
        self.claude = args.shown_claude
        self.launch = self._launcher(args)

    @staticmethod
    def _launcher(args):
        if not WINDOWS:
            return ["claude"]
        try:
            with open(args.claude, "rb") as fh:
                if fh.read(2) == b"MZ":
                    return [args.claude]
        except OSError:
            return [args.claude + ".exe"]  # bash leaves the .exe off
        # A script, which only an MSYS program can start by its `#!` line.
        return [args.env, args.shown_claude]

    @staticmethod
    def join(folder, name):
        return folder + "/" + name

    def evals_problem(self):
        if os.path.lexists(self.evals) and not (os.path.isdir(self.evals)
                                                and can_list(self.evals)):
            return "exists but cannot be listed"
        return None

    @staticmethod
    def hidden(entry):
        return entry.name.startswith(".")

    @staticmethod
    def order(names):
        """The order of the glob `*/`, which follows the caller's locale and
        compares the names with their slash."""
        env = os.environ
        chosen = env.get("LC_ALL") or env.get("LC_COLLATE") or env.get("LANG") or "C"
        if chosen.split(".")[0] in ("C", "POSIX"):
            return sorted(names, key=lambda name: name + "/")
        try:
            locale.setlocale(locale.LC_COLLATE, "")
        except locale.Error:
            return sorted(names, key=lambda name: name + "/")
        return sorted(names, key=lambda name: (locale.strxfrm(name + "/"), name))

    @staticmethod
    def warn(text):
        say("   " + text, stream=sys.stderr)

    @staticmethod
    def help_lines(text):
        return text.rstrip("\n").split("\n")

    def names_scaffold(self, case_yaml):
        try:
            return names_scaffold(self.scaffold, case_yaml)
        except OSError as exc:  # `grep` said so and the case ran without it
            say(f"run-plugin-evals: {exc}", stream=sys.stderr)
            return False

    errored = staticmethod(bool)

    @staticmethod
    def listed(holder, key):
        return holder.get(key, [])

    @staticmethod
    def number(value):
        return f"{value:.2f}"

    @staticmethod
    def signed(value):
        return f"{value:+.2f}"


class PowerShellEntry:
    """What run-plugin-evals.ps1 did its own way."""

    eol = os.linesep.encode()
    help_stderr = None  # left on the caller's stderr, not read
    encoding, errors = "utf-8-sig", "replace"
    skips_empty = True
    scaffold = re.compile(rb"^\s*scaffold_script:", re.M | re.I)

    def __init__(self, args):
        env = os.environ
        self.plugin = self.shown_plugin = (
            env.get("EVAL_PLUGIN_DIR") or os.path.join(REPO_ROOT, "plugin", "crew"))
        self.out_dir = (env.get("EVAL_OUTPUT_DIR")
                        or os.path.join(REPO_ROOT, ".work", "plugin-evals"))
        self.evals = self.shown_evals = self.none_under = self.join(self.plugin, "evals")
        self.claude = args.claude
        self.launch = [args.claude]
        if args.claude.lower().endswith(".ps1"):
            self.launch = [args.powershell, "-NoProfile", "-File", args.claude]

    @staticmethod
    def join(folder, name):
        """Join-Path: one separator, and only this system's."""
        other = "/" if WINDOWS else "\\"
        return folder.replace(other, os.sep).rstrip(os.sep) + os.sep + name

    def evals_problem(self):
        if os.path.lexists(self.evals) and not os.path.isdir(self.evals):
            return "exists but is not a directory"
        return None

    @staticmethod
    def hidden(entry):
        if WINDOWS:
            return bool(entry.stat().st_file_attributes & stat.FILE_ATTRIBUTE_HIDDEN)
        return entry.name.startswith(".")

    @staticmethod
    def order(names):
        """Letters first, then lower case before upper."""
        return sorted(names, key=lambda name: (name.casefold(), name.swapcase()))

    @staticmethod
    def warn(text):
        say("WARNING: " + text)

    @staticmethod
    def help_lines(text):
        return (text if text.endswith("\n") else text + "\n").split("\n")

    def names_scaffold(self, case_yaml):
        return names_scaffold(self.scaffold, case_yaml)

    @classmethod
    def errored(cls, value):
        """PowerShell's truth: an object is true even when empty, and a list of
        one is as true as its item."""
        if isinstance(value, dict):
            return True
        if isinstance(value, list) and len(value) == 1:
            return cls.errored(value[0])
        return bool(value)

    @staticmethod
    def listed(holder, key):
        return holder.get(key) or []  # null is as good as nothing here

    @staticmethod
    def number(value):
        return f"{value:,.2f}"

    @staticmethod
    def signed(value):
        """.NET's "+0.00;-0.00" rounds a half away from zero, unlike its N2, and
        has no -0.00."""
        rounded = decimal.Decimal(value).quantize(decimal.Decimal("0.01"),
                                                  decimal.ROUND_HALF_UP)
        return f"{rounded + 0:+}"


ENTRY = ShEntry


def say(*lines, stream=None):
    """One line each, flushed: `claude` writes to the same stdout and stderr."""
    out = (stream or sys.stdout).buffer
    for line in lines:
        out.write(line.encode("utf-8", "replace" if WINDOWS else "surrogateescape")
                  + ENTRY.eol)
    out.flush()


def can_list(folder):
    try:
        os.listdir(folder)
    except OSError:
        return False
    return os.access(folder, os.R_OK | os.X_OK)


def names_scaffold(pattern, case_yaml):
    with open(case_yaml, "rb") as fh:
        return bool(pattern.search(fh.read()))


def find_cases(entry):
    """(case names, None), or (None, why the folders could not be read)."""
    # A plugin directory that is not there is a wrong EVAL_PLUGIN_DIR, not an
    # empty suite. An absent evals/ is (git keeps no empty folder once the last
    # case is deleted); one that is there but cannot be read is could-not-tell.
    if not os.path.isdir(entry.plugin):
        return None, f"plugin directory {entry.shown_plugin} does not exist"
    problem = entry.evals_problem()
    if problem:
        return None, (f"{entry.shown_evals} {problem} - "
                      "could not tell which cases it holds")
    if not os.path.isdir(entry.evals):
        return [], None
    with os.scandir(entry.evals) as entries:
        folders = entry.order([e.name for e in entries
                               if e.is_dir() and not entry.hidden(e)])
    # Every folder is listed before any is asked for its case.yaml: that question
    # is answered "no", not with an error, inside a folder that cannot be
    # searched, so an unreadable case would vanish and the run would say "no eval
    # cases" with exit 0.
    for name in folders:
        if not can_list(entry.join(entry.evals, name)):
            return None, (f"{entry.join(entry.shown_evals, name)} cannot be listed - "
                          "could not tell whether it holds a case")
    return [name for name in folders
            if os.path.isfile(os.path.join(entry.evals, name, "case.yaml"))], None


def run_claude(entry, *args, **options):
    """`claude` with these arguments, as the shell that started this would run it."""
    command = [*entry.launch, *args]
    if WINDOWS and len(entry.launch) == 2:
        # An MSYS program expands an unquoted [x] or * in its command line, and
        # reads ' as a quote. Inside double quotes it does neither.
        command = " ".join('"' + re.sub(r'(\\*)("|$)', r"\1\1\2", arg).replace('"', r'\"') + '"'
                           for arg in command)
    try:
        done = subprocess.run(command, check=False, **options)
    except OSError as exc:
        say(f"run-plugin-evals: could not start {entry.claude}: {exc}", stream=sys.stderr)
        return 126, b""
    code = done.returncode
    return (128 - code if code < 0 else code), done.stdout or b""


def ask_claude(entry, *args):
    code, output = run_claude(entry, *args, stdout=subprocess.PIPE,
                              stderr=entry.help_stderr)
    text = output.decode("utf-8", "replace" if WINDOWS else "surrogateescape")
    return code, text.replace("\r\n", "\n")


def eval_is_missing(entry):
    """Says so and returns True when this `claude` has no `plugin eval`: every
    case would fail with "unknown command 'eval'". Asked once, before any billed
    call."""
    code, text = ask_claude(entry, "plugin", "--help")
    if code == 0 and any(EVAL_COMMAND.match(line) for line in text.split("\n")):
        return False
    version = ask_claude(entry, "--version")[1].strip() or "unknown"
    say(f"the claude CLI at {entry.claude} (version: {version}) has no 'plugin eval' subcommand",
        f"  'claude plugin --help' exited {code} and does not list 'eval';"
        " no case was run, nothing was billed.",
        "  Install a Claude Code build whose 'claude plugin --help' lists eval,"
        " or fix PATH if another claude shadows it.",
        "  first lines of what 'claude plugin --help' printed:",
        *("    | " + line for line in entry.help_lines(text)[:20]), stream=sys.stderr)
    return True


def has_scored_result(entry, path):
    """True only when `path` is a non-empty file holding a real
    aggregate-result.json ("cases" present, AND no individual run in it recorded
    an error) - i.e. claude plugin eval actually evaluated the case cleanly, as
    opposed to either erroring out before producing anything to score, or
    producing a non-empty "cases" array from a run that itself errored (a rate
    limit, a timeout - "a run that started but ended badly is still graded on
    what it produced", per the docs, so a non-empty result with an error inside
    it is NOT the same thing as a genuine scored result)."""
    try:
        with open(path, encoding=entry.encoding, errors=entry.errors) as fh:
            cases = json.load(fh).get("cases")
        return bool(cases) and not any(
            entry.errored(run.get("error"))
            for case in cases for arm in ARMS
            for run in (case.get("arms") or {}).get(arm) or [])
    except (OSError, ValueError, AttributeError, TypeError):
        return False


def forget(path):
    """Never let a result file from a PREVIOUS run count as evidence for THIS
    one - a run that errors out without writing anything must not inherit a
    stale pass sitting there from last time."""
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except PermissionError:
        if not WINDOWS:
            raise
        os.chmod(path, stat.S_IWRITE)  # read-only, which `rm -f` also removes
        os.remove(path)


def run_case(entry, name, result):
    """True when the case ran and left a scored result."""
    forget(result)
    say(f"== {name} ==")
    scaffold = entry.names_scaffold(os.path.join(entry.evals, name, "case.yaml"))
    code, _ = run_claude(
        entry, "plugin", "eval", entry.plugin,
        "--case", name,
        "--trust-plugin",
        "--threshold", os.environ.get("EVAL_THRESHOLD") or "1.0",
        "--max-cost-usd", os.environ.get("EVAL_MAX_COST_USD") or "15",
        "--no-publish",
        "--json", result,
        *(["--scaffold"] if scaffold else []), "--allow-tools", "Write", "Edit")
    if code != 0:
        entry.warn(f"claude plugin eval exited {code} for {name}")
        return False
    if not has_scored_result(entry, result):
        entry.warn(f"{name} exited 0 but produced no scored result (empty or missing 'cases')"
                   " - a runner error (e.g. a --case filter that matched nothing), not a pass.")
        return False
    return True


def table_rows(entry, result):
    if not os.path.isfile(result):
        name = os.path.basename(result)[:-len(".json")]
        yield ROW.format(name, "n/a", "n/a", "n/a")
        return
    if entry.skips_empty and os.path.getsize(result) == 0:
        return
    # Not caught: a result nobody can read ends the run, with exit 1.
    with open(result, encoding=entry.encoding, errors=entry.errors) as fh:
        doc = json.load(fh)
    for case in entry.listed(doc, "cases"):
        aggregates = case.get("aggregates", {})
        score, delta = aggregates.get("score"), aggregates.get("delta")
        without = score - delta if score is not None and delta is not None else None
        cost = sum(run.get("costUsd", 0) or 0
                   for arm in ARMS for run in entry.listed(case.get("arms", {}), arm))
        numbers = [entry.number(n) if n is not None else "n/a" for n in (score, without)]
        signed = entry.signed(delta) if delta is not None else "n/a"
        yield ROW.format(case["name"], *numbers, signed) + f"  ${entry.number(cost)}"


def stop_with(pid):
    """Ends this process once the shell `pid` that started it is gone, so that
    killing the script still stops it before the next billed case. The case then
    running is left to finish, as it was when it was the shell's own child."""
    if WINDOWS:
        synchronize, forever = 0x00100000, 0xFFFFFFFF
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = ctypes.c_void_p
        handle = kernel32.OpenProcess(synchronize, False, pid)
        if not handle:
            sys.exit("run-plugin-evals: could not watch the script that started this "
                     f"(Windows error {ctypes.get_last_error()}) - no case was run")

    def wait():
        if WINDOWS:
            kernel32.WaitForSingleObject(ctypes.c_void_p(handle), forever)
        else:
            while os.getppid() == pid:
                time.sleep(0.5)
        os._exit(1)  # pylint: disable=protected-access

    threading.Thread(target=wait, daemon=True).start()


def restore(name, given):
    """Puts back what `claude` should inherit: "=value", or "" for unset."""
    os.environ.pop(name, None)
    if given:
        os.environ[name] = given[1:]


def read_args():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("entry", choices=("sh", "powershell"))
    parser.add_argument("--parent", type=int, default=0)
    parser.add_argument("--lc-ctype", default="")
    parser.add_argument("--arg-conv", default="")
    for name in ("claude", "shown-claude", "env", "powershell", "plugin-dir",
                 "shown-plugin-dir", "out-dir"):
        parser.add_argument("--" + name, default="")
    return parser.parse_args()


def main():
    global ENTRY  # pylint: disable=global-statement
    # Ctrl-C and a closed stdout end this quietly, as they end a shell script. A
    # SIGINT the caller ignores (a background job) stays ignored.
    if signal.getsignal(signal.SIGINT) is signal.default_int_handler:
        signal.signal(signal.SIGINT, signal.SIG_DFL)
    if hasattr(signal, "SIGPIPE"):
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)

    args = read_args()
    if not WINDOWS:
        # In a C locale python sets LC_CTYPE for itself and its children.
        restore("LC_CTYPE", args.lc_ctype)
    elif args.entry == "sh":
        # The .sh turned MSYS argument conversion off for this process only.
        restore("MSYS2_ARG_CONV_EXCL", args.arg_conv)
    if args.parent:
        stop_with(args.parent)

    ENTRY = ShEntry if args.entry == "sh" else PowerShellEntry
    entry = ENTRY(args)
    cases, problem = find_cases(entry)
    if problem:
        say(problem, stream=sys.stderr)
        return 2
    if not cases:
        say(f"no eval cases under {entry.none_under} - nothing ran (not a pass)")
        return 0
    if not entry.claude:
        say("claude CLI not found on PATH", stream=sys.stderr)
        return 127
    if eval_is_missing(entry):
        return 3

    os.makedirs(entry.out_dir, exist_ok=True)
    results = [entry.join(entry.out_dir, name + ".json") for name in cases]
    passed = [run_case(entry, name, result) for name, result in zip(cases, results)]

    say("", "== Delta table ==", ROW.format("CASE", "WITH", "W/OUT", "D") + "  COST")
    for result in results:
        for row in table_rows(entry, result):
            say(row)
    return 0 if all(passed) else 1


if __name__ == "__main__":
    sys.exit(main())
