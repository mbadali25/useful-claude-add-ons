#!/usr/bin/env python3
"""Suite for scripts/run-plugin-evals.{sh,ps1} and run_plugin_evals.py (L-0713).

The runners discover their cases from `<plugin>/evals/*/case.yaml`. Every case
here builds a throwaway plugin directory in a temp dir and puts a stub `claude`
first on PATH, so no real model call is ever made and nothing in this
repository is read as a case. The stub records its argv and writes the result
JSON the case asks it to.

Must-allow: an empty evals/ prints "no eval cases", exits 0 and never calls
`claude`; one case with a scored result exits 0, called once with
`--case <name>` (and `--scaffold` when case.yaml names a scaffold_script).
Must-block: a non-zero exit, and an exit-0 run with no scored result, each
exit 1; a `claude` whose `plugin --help` lacks `eval`, or fails, exits 3
before any case runs and prints the first lines of that help (an aliased
`eval|ev` entry counts, a wrapped description line starting with "eval" does
not, a very long help is no false exit 3); a case folder that cannot be listed
exits 2 (could-not-tell), never
"no eval cases". Root can list any folder, so as root that case runs the
runner as `nobody` through setpriv; with neither, it says NOT RUN.

Parity (CLDDEV-332): both entry points were whole scripts before their logic moved
to run_plugin_evals.py. Frozen copies of those are in plugin-evals-frozen/. Each
parity case runs the frozen script and the current one on the same fixture and
compares exit code, stdout, stderr, the arguments `claude` got and the files left
behind. PowerShell's stderr is compared by its words, because Write-Error frames
them with the script's own line numbers.

The .sh runs only where a non-WSL bash resolves and reports NOT RUN otherwise.
The .ps1 runs only where pwsh resolves; when it does not, the suite says so
rather than counting it as passed.

Run: python3 scripts/_test/plugin-evals-runner.py
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PureWindowsPath

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
SH = os.path.join(SCRIPTS, "run-plugin-evals.sh")
PS1 = os.path.join(SCRIPTS, "run-plugin-evals.ps1")
RUNNER_PY = os.path.join(SCRIPTS, "run_plugin_evals.py")
FROZEN = os.path.join(HERE, "plugin-evals-frozen")
WINDOWS_BASH_FALLBACKS = (r"C:\Program Files\Git\bin\bash.exe",
                          r"C:\Program Files\Git\usr\bin\bash.exe")

SCORED = {"cases": [{"name": "x", "aggregates": {"score": 1.0, "delta": 0.5},
                     "arms": {"with": [{"costUsd": 0.01}], "without": []}}]}

STUB = '''#!/usr/bin/env python3
import json, os, sys
argv = sys.argv[1:]
# The runner's pre-flight probes are answered here and not logged: the log
# holds only `plugin eval` calls. STUB_NO_EVAL drops `eval` from the help;
# STUB_HELP_EXIT makes the help call itself fail.
if argv == ["--version"]:
    print("0.0.0-stub (Claude Code)")
    sys.exit(0)
if argv == ["plugin", "--help"]:
    # STUB_HELP_STYLE: alias -> the command is listed as `eval|ev`; wrapped ->
    # no eval command, only a deeply indented description line that starts
    # with the word eval (as real help wraps long descriptions); long -> the
    # real-shaped help with eval first, then filler past any pipe buffer (grep -q
    # stops at the first match while the writer is still writing).
    style = os.environ.get("STUB_HELP_STYLE", "")
    lines = ["Usage: claude plugin [options] [command]", "", "Commands:",
             "  enable [options] <plugin>             Enable a disabled plugin"]
    if style == "wrapped":
        lines += ["  other [options] <x>                   Does something and then",
                  "                                        eval suite style notes"]
    elif not os.environ.get("STUB_NO_EVAL"):
        name = "eval|ev" if style == "alias" else "eval"
        lines.append("  " + name + " [options] [target]       Run a plugin's eval suite")
    lines.append("  help [command]                        display help for command")
    if style == "long":
        lines += ["  filler [options] <x>                  " + "x" * 40] * 8000
    print("\\n".join(lines))
    if os.environ.get("STUB_HELP_STDERR"):
        print("a line on stderr", file=sys.stderr)
    sys.exit(int(os.environ.get("STUB_HELP_EXIT", "0")))
with open(os.environ["STUB_LOG"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps(argv) + "\\n")
if os.environ.get("STUB_SEEN"):
    # What claude inherits. Python may change LC_CTYPE for itself as it starts, so
    # this is read from what the process was given, where the system shows that.
    given = dict(os.environ)
    if os.path.exists("/proc/self/environ"):
        with open("/proc/self/environ", encoding="utf-8", errors="replace") as fh:
            given = dict(v.split("=", 1) for v in fh.read().split("\\0") if "=" in v)
    names = ("LC_CTYPE", "LC_ALL", "LANG", "MSYS2_ARG_CONV_EXCL", "MSYS_NO_PATHCONV")
    with open(os.environ["STUB_SEEN"], "a", encoding="utf-8") as fh:
        fh.write(json.dumps([{n: given.get(n) for n in names}, sys.stdin.readline()]) + "\\n")
if os.environ.get("STUB_SLEEP"):
    import time
    time.sleep(float(os.environ["STUB_SLEEP"]))
if os.environ.get("STUB_PER_CASE"):
    # {case name: [text of the result file or null, exit code]}
    result, code = json.loads(os.environ["STUB_PER_CASE"])[argv[argv.index("--case") + 1]]
    print("claude says hello", flush=True)
    print("claude grumbles", file=sys.stderr, flush=True)
    if result is not None:
        with open(argv[argv.index("--json") + 1], "w", encoding="utf-8") as fh:
            fh.write(result)
    sys.exit(code)
mode = os.environ.get("STUB_MODE", "scored")
if "--json" in argv and mode != "nothing":
    with open(argv[argv.index("--json") + 1], "w", encoding="utf-8") as fh:
        json.dump(json.loads(os.environ["STUB_RESULT"]) if mode == "scored" else {"cases": []}, fh)
sys.exit(int(os.environ.get("STUB_EXIT", "0")))
'''


def bash_path(candidates=None) -> str | None:
    if candidates is None:
        candidates = [shutil.which("bash")]
        if os.name == "nt":
            candidates.extend(WINDOWS_BASH_FALLBACKS)
    for candidate in candidates:
        if not candidate or not os.path.isfile(candidate):
            continue
        path = Path(candidate).absolute()
        if any(p.match("System32/bash.exe")
               or any(part.casefold() == "windowsapps" for part in p.parts)
               for p in (PureWindowsPath(path), PureWindowsPath(path.resolve()))):
            continue
        return str(path)
    return None


def git_bash_wrapper(script: str) -> str:
    python = PureWindowsPath(sys.executable).as_posix()
    stub = PureWindowsPath(script).as_posix()
    return f'#!/bin/sh\nexec "{python}" "{stub}" "$@"\n'


def pwsh_path() -> str | None:
    for candidate in (shutil.which("pwsh"), "/snap/bin/pwsh", "/usr/bin/pwsh",
                      "/opt/microsoft/powershell/7/pwsh",
                      r"C:\Program Files\PowerShell\7\pwsh.exe"):
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


def make_plugin(tmp: str, cases: dict[str, str]) -> str:
    plugin = os.path.join(tmp, "plugin")
    os.makedirs(os.path.join(plugin, "evals"))
    for name, case_yaml in cases.items():
        os.makedirs(os.path.join(plugin, "evals", name))
        with open(os.path.join(plugin, "evals", name, "case.yaml"), "w",
                  encoding="utf-8", newline="\n") as fh:
            fh.write(case_yaml)
    return plugin


def prepare(runner: str, tmp: str, plugin: str, entry: str | None = None,
            **stub) -> tuple[list[str], dict[str, str], str]:
    """(argv, environment, call log) for one run of a runner on the stub claude."""
    bindir = os.path.join(tmp, "bin")
    os.makedirs(bindir, exist_ok=True)
    if os.name == "nt":
        # pwsh uses claude.cmd. Git Bash needs an extensionless wrapper
        # because it does not resolve a bare claude to a .cmd file.
        script = os.path.join(bindir, "claude_stub.py")
        with open(script, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(STUB)
        with open(os.path.join(bindir, "claude.cmd"), "w", encoding="utf-8",
                  newline="\r\n") as fh:
            fh.write(f'@"{sys.executable}" "{script}" %*\n')
        if runner == "sh":
            wrapper = Path(bindir, "claude")
            wrapper.write_bytes(git_bash_wrapper(script).encode("utf-8"))
            wrapper.chmod(0o755)
    else:
        claude = os.path.join(bindir, "claude")
        with open(claude, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(STUB.replace("python3", sys.executable, 1))
        os.chmod(claude, os.stat(claude).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    log = os.path.join(tmp, "calls.jsonl")
    env = dict(os.environ, PATH=bindir + os.pathsep + os.environ.get("PATH", ""),
               EVAL_PLUGIN_DIR=plugin, EVAL_OUTPUT_DIR=os.path.join(tmp, "out"),
               HOME=os.path.join(tmp, "home"), USERPROFILE=os.path.join(tmp, "home"),
               STUB_LOG=log, STUB_RESULT=json.dumps(SCORED))
    env.update({k: str(v) for k, v in stub.items()})
    argv = ([bash_path(), Path(entry or SH).as_posix()] if runner == "sh"
            else [pwsh_path(), "-NoProfile", "-NonInteractive", "-File", entry or PS1])
    os.makedirs(os.path.join(tmp, "home"), exist_ok=True)
    return argv, env, log


def read_calls(log: str) -> list:
    if not os.path.exists(log):
        return []
    with open(log, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def run(runner: str, tmp: str, plugin: str, prefix: tuple[str, ...] = (),
        **stub) -> tuple[int, str, list[list[str]]]:
    argv, env, log = prepare(runner, tmp, plugin, **stub)
    done = subprocess.run([*prefix, *argv], capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env, check=False, timeout=300)
    return done.returncode, done.stdout + done.stderr, read_calls(log)


def case_empty(runner, tmp):
    code, out, calls = run(runner, tmp, make_plugin(tmp, {}))
    return code == 0 and "no eval cases" in out and not calls, (code, out, calls)


def case_missing_plugin_dir(runner, tmp):
    code, out, calls = run(runner, tmp, os.path.join(tmp, "no-such-plugin"))
    return code == 2 and "does not exist" in out and not calls, (code, out[-300:], calls)


def case_no_evals_folder(runner, tmp):
    plugin = os.path.join(tmp, "plugin")
    os.makedirs(plugin)
    code, out, calls = run(runner, tmp, plugin)
    return code == 0 and "no eval cases" in out and not calls, (code, out[-300:], calls)


def case_scored_scaffold(runner, tmp):
    plugin = make_plugin(tmp, {"b-plain": "name: b-plain\n",
                               "a-scaffold": "name: a\ncontext:\n  scaffold_script: fixture.sh\n"})
    code, out, calls = run(runner, tmp, plugin)
    ok = (code == 0 and len(calls) == 2
          and calls[0][:4] == ["plugin", "eval", plugin, "--case"] and calls[0][4] == "a-scaffold"
          and "--scaffold" in calls[0] and calls[1][4] == "b-plain" and "--scaffold" not in calls[1]
          and all(c[-3:] == ["--allow-tools", "Write", "Edit"] for c in calls))
    return ok, (code, out, calls)


def case_nonzero_exit(runner, tmp):
    code, out, calls = run(runner, tmp, make_plugin(tmp, {"a": "name: a\n"}), STUB_EXIT=1)
    return code == 1 and len(calls) == 1, (code, out, calls)


def case_no_scored_result(runner, tmp):
    code, out, calls = run(runner, tmp, make_plugin(tmp, {"a": "name: a\n"}), STUB_MODE="empty")
    return code == 1 and "no scored result" in out, (code, out, calls)


def case_cli_without_eval(runner, tmp):
    code, out, calls = run(runner, tmp, make_plugin(tmp, {"a": "name: a\n"}), STUB_NO_EVAL=1)
    return (code == 3 and "no 'plugin eval' subcommand" in out and "0.0.0-stub" in out
            and not calls), (code, out[-400:], calls)


def case_plugin_help_fails(runner, tmp):
    code, out, calls = run(runner, tmp, make_plugin(tmp, {"a": "name: a\n"}), STUB_HELP_EXIT=1)
    return (code == 3 and "exited 1" in out and not calls), (code, out[-400:], calls)


def case_alias_allowed(runner, tmp):
    code, out, calls = run(runner, tmp, make_plugin(tmp, {"a": "name: a\n"}), STUB_HELP_STYLE="alias")
    return code == 0 and len(calls) == 1, (code, out[-400:], calls)


def case_wrapped_description(runner, tmp):
    code, out, calls = run(runner, tmp, make_plugin(tmp, {"a": "name: a\n"}),
                           STUB_HELP_STYLE="wrapped")
    return code == 3 and not calls, (code, out[-400:], calls)


def case_long_help(runner, tmp):
    code, out, calls = run(runner, tmp, make_plugin(tmp, {"a": "name: a\n"}), STUB_HELP_STYLE="long")
    return code == 0 and len(calls) == 1, (code, out[-400:], calls)


def case_help_printed_on_exit3(runner, tmp):
    code, out, calls = run(runner, tmp, make_plugin(tmp, {"a": "name: a\n"}), STUB_NO_EVAL=1)
    return (code == 3 and "first lines of what" in out
            and "| Usage: claude plugin [options] [command]" in out
            and "|   enable [options] <plugin>" in out and not calls), (code, out[-600:], calls)


def as_unprivileged(tmp: str) -> tuple[str, ...] | None:
    """The argv prefix that runs the runner without root's read-anything
    override: () when not root, setpriv to `nobody` as root, None when neither
    is possible (Windows, or root with no setpriv)."""
    if os.name == "nt" or not hasattr(os, "geteuid"):
        return None
    if os.geteuid() != 0:
        return ()
    setpriv = shutil.which("setpriv")
    if not setpriv:
        return None
    for path in (tmp, os.path.join(tmp, "home")):
        os.makedirs(path, exist_ok=True)
        os.chmod(path, 0o777)
    return (setpriv, "--reuid=65534", "--regid=65534", "--clear-groups")


def case_unreadable_case_dir(runner, tmp):
    prefix = as_unprivileged(tmp)
    if prefix is None:
        return None, "no way to drop root's read-anything override here"
    if prefix and runner == "ps1":
        probe = subprocess.run([*prefix, pwsh_path(), "-NoProfile", "-NonInteractive",
                                "-Command", "exit 0"], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", check=False, timeout=120)
        if probe.returncode != 0:
            return None, f"pwsh does not start as nobody here (exit {probe.returncode})"
    plugin = make_plugin(tmp, {"a-locked": "name: a\n"})
    for root, dirs, files in os.walk(tmp):
        for name in dirs + files:
            os.chmod(os.path.join(root, name), 0o755)
    locked = os.path.join(plugin, "evals", "a-locked")
    os.chmod(locked, 0)
    try:
        code, out, calls = run(runner, tmp, plugin, prefix)
    finally:
        os.chmod(locked, 0o755)
    return (code == 2 and "could not tell" in out and "no eval cases" not in out
            and not calls), (code, out[-300:], calls)


def case_git_bash_order(_runner, _tmp):
    expected = (r"C:\Program Files\Git\bin\bash.exe",
                r"C:\Program Files\Git\usr\bin\bash.exe")
    return WINDOWS_BASH_FALLBACKS == expected, WINDOWS_BASH_FALLBACKS


def case_skip_wsl(_runner, tmp):
    launcher = os.path.join(tmp, "Windows", "sYsTeM32", "BASH.exe")
    alias = os.path.join(tmp, "Microsoft", "wInDoWsApPs", "bash.exe")
    git_bash = os.path.join(tmp, "Program Files", "Git", "bin", "bash.exe")
    for path in (launcher, alias, git_bash):
        os.makedirs(os.path.dirname(path))
        with open(path, "xb"):
            pass
    resolved = (bash_path([launcher, git_bash]), bash_path([launcher]),
                bash_path([alias, git_bash]), bash_path([alias]))
    return resolved == (git_bash, None, git_bash, None), resolved


def case_git_bash_wrapper(_runner, _tmp):
    wrapper = git_bash_wrapper(r"G:\test dir\claude_stub.py")
    expected = (f'#!/bin/sh\nexec "{Path(sys.executable).as_posix()}" '
                '"G:/test dir/claude_stub.py" "$@"\n')
    return wrapper == expected, repr(wrapper)


def make_repo(tmp: str) -> str:
    """A repository holding the current runner and, beside it, the frozen one, so
    both take the same folder for the repository root."""
    scripts = os.path.join(tmp, "repo", "scripts")
    os.makedirs(scripts)
    for source in (SH, PS1, RUNNER_PY):
        shutil.copy(source, scripts)
    for suffix in ("sh", "ps1"):
        shutil.copy(os.path.join(FROZEN, "runner." + suffix),
                    os.path.join(scripts, "frozen." + suffix))
    return scripts


def tree(folder: str) -> dict[str, bytes]:
    found = {}
    for root, _dirs, files in os.walk(folder):
        for name in files:
            path = os.path.join(root, name)
            with open(path, "rb") as fh:
                found[os.path.relpath(path, folder)] = fh.read()
    return found


def words(text: str) -> str:
    """Text without what PowerShell's error view adds: colour, wrapping, a margin."""
    return re.sub(r"[\s|]+", "", re.sub(r"\x1b\[[0-9;]*m", "", text))


def parity(runner: str, tmp: str, plugin: str, *, stale=None, stderr=True, out="out",
           frozen_stdout=None, **stub):
    """(the same?, what differed, the current runner's (code, stdout, stderr, calls)).
    `frozen_stdout` is one (text, what to read it as) for a frozen row that depends
    on the PowerShell version."""
    scripts = make_repo(tmp)
    out_dir = os.path.join(tmp, out)
    seen = os.path.join(tmp, "seen.jsonl")

    def one(name):
        for left in tree(out_dir):  # Windows will not delete a read-only file
            os.chmod(os.path.join(out_dir, left), stat.S_IWRITE)
        shutil.rmtree(out_dir, ignore_errors=True)
        os.makedirs(out_dir)
        for stale_name, text in (stale or {}).items():
            Path(out_dir, stale_name).write_text(text, encoding="utf-8")
            os.chmod(os.path.join(out_dir, stale_name), stat.S_IREAD)
        argv, env, log = prepare(runner, tmp, plugin,
                                 entry=os.path.join(scripts, f"{name}.{runner}"),
                                 **{"STUB_SEEN": seen, **stub})
        for path in (log, seen):
            if os.path.exists(path):
                os.remove(path)
        done = subprocess.run(argv, input=b"typed one\ntyped two\ntyped three\n",
                              capture_output=True, env=env, check=False, timeout=300, cwd=tmp)
        # Windows: the frozen .sh wrote \n itself and \r\n through python.
        outs = [s.decode("utf-8", "replace").replace("\r\n", "\n")
                for s in (done.stdout, done.stderr)]
        return (done.returncode, *outs, read_calls(log), read_calls(seen), tree(out_dir))

    old, new = one("frozen"), one("run-plugin-evals")
    if runner == "ps1":  # Write-Warning's colour, which depends on the terminal
        old = (old[0], re.sub(r"\x1b\[[0-9;]*m", "", old[1]), *old[2:])
    if frozen_stdout:
        old = (old[0], old[1].replace(*frozen_stdout, 1), *old[2:])
    names = ("exit code", "stdout", "stderr", "calls", "what claude inherits", "files")
    differ = [(n, o, w) for n, o, w in zip(names, old, new)
              if o != w and not (n == "stderr" and (runner == "ps1" or not stderr))]
    if stderr and runner == "ps1":
        differ += [("stderr", old[2], line) for line in new[2].splitlines()
                   if words(line) not in words(old[2])]
        if bool(old[2]) != bool(new[2]):
            differ.append(("stderr", old[2], new[2]))
    return not differ, differ, new


def scored(score=1.0, delta=0.5, cost=0.01, error=None, name="x") -> str:
    ran = {"costUsd": cost} if error is None else {"costUsd": cost, "error": error}
    return json.dumps({"cases": [{"name": name, "aggregates": {"score": score, "delta": delta},
                                  "arms": {"with": [ran], "without": [{"costUsd": None}]}}]})


def plain(*names: str) -> dict[str, str]:
    return {name: "name: x\n" for name in names}


def parity_nothing_to_run(runner, tmp):
    broken = os.path.join(tmp, "broken")
    os.makedirs(broken)
    Path(broken, "evals").write_text("a file\n", encoding="utf-8")
    bare = make_plugin(tmp, {})
    Path(bare, "evals", "not-a-case").mkdir()
    Path(bare, "evals", ".hidden").mkdir()
    got = []
    for number, (plugin, code) in enumerate(((bare, 0), (broken, 2),
                                             (os.path.join(tmp, "absent"), 2))):
        home = os.path.join(tmp, str(number))
        os.makedirs(home)
        same, differ, new = parity(runner, home, plugin)
        got.append((same and new[0] == code and not new[3], differ, new))
    return all(g[0] for g in got), got


def parity_results(runner, tmp):
    """Every kind of result, in one run, under names that are hard to pass on."""
    # The frozen .ps1 read [ab] in a result's path as a wildcard, so it called such
    # a case unscored whatever it scored.
    odd = "it's [ab] {c,d} x" if runner == "sh" else "it's {c,d} x"
    per_case = {
        "a-pass": [scored(name="a-pass"), 0],
        "b-Half": [scored(0.625, 0.125, 0.125, name="b-Half"), 0],
        "c.dot": [scored(0.0, -0.001, 1234.5, name="c.dot"), 0],
        "c1": [scored(0.375, -0.125, 0.875, name="c1"), 0],
        "c2": [scored(0.005, 0.375, 999.995, name="c2"), 0],
        "c3": [scored(1, 1, 3, name="c3"), 0],
        "d-error": [scored(error="rate limit"), 0],
        "e-no-error": [scored(error=""), 0],
        "f-empty": ['{"cases": []}', 0],
        "g-exit": [None, 1],
        "h-exit-scored": [scored(None, None, name="h"), 7],
        odd: [scored(name="it's"), 0],
        "it's{c,d}": [scored(name="no space"), 0],  # nothing else would quote it
        "j-exit-0-no-file": [None, 0],
        "k-no-aggregates": ['{"cases": [{"name": "k"}]}', 0],
    }
    # Some pwsh builds print c.dot's delta of -0.001 as -+0.00 instead of +0.00.
    row = f"{'c.dot':<38}   0.00   0.00 "
    negative_zero = (row + " -+0.00  $", row + "  +0.00  $") if runner == "ps1" else None
    if os.name == "nt" and runner == "ps1":
        # npm installs a claude.ps1 beside claude.cmd, and PowerShell prefers it.
        stub = os.path.join(tmp, "bin", "claude_stub.py")
        os.makedirs(os.path.dirname(stub))
        Path(tmp, "bin", "claude.ps1").write_text(
            f'& "{sys.executable}" "{stub}" $args\nexit $LASTEXITCODE\n', encoding="utf-8")
    same, differ, new = parity(runner, tmp, make_plugin(tmp, plain(*per_case)),
                               out="o'ut dir", frozen_stdout=negative_zero, STUB_PER_CASE=json.dumps(per_case))
    return (same and new[0] == 1 and len(new[3]) == len(per_case)
            and new[1].count("claude says hello") == len(per_case)), (differ, new)


def parity_odd_error_values(runner, tmp):
    values = {"a": {}, "b": [], "c": [0], "d": [[]], "e": 0, "f": "0", "g": False, "h": [0, 0]}
    per_case = {name: [scored(error=value), 0] for name, value in values.items()}
    same, differ, new = parity(runner, tmp, make_plugin(tmp, plain(*per_case)),
                               STUB_PER_CASE=json.dumps(per_case))
    return same and new[0] == 1, (differ, new)


def parity_unreadable_result(runner, tmp):
    got = []
    for number, text in enumerate(("{not json", "", '{"cases": null}')):
        home = os.path.join(tmp, str(number))
        os.makedirs(home)
        per_case = {"a": [text, 0], "b": [scored(name="b"), 0]}
        # The frozen .sh printed a python traceback, with its own line numbers.
        same, differ, new = parity(runner, home, make_plugin(home, plain(*per_case)),
                                   stderr=False, STUB_PER_CASE=json.dumps(per_case))
        got.append((same and new[0] == 1 and len(new[3]) == 2, differ, new))
    return all(g[0] for g in got), got


def parity_stale_result(runner, tmp):
    same, differ, new = parity(runner, tmp, make_plugin(tmp, plain("a")), STUB_MODE="nothing",
                               stale={"a.json": scored(), "other.json": "kept"})
    return same and new[0] == 1 and list(new[5]) == ["other.json"], (differ, new)


def parity_scaffold(runner, tmp):
    cases = {"a": "scaffold_script: x\n", "b": "context:\n\t scaffold_script: x\n",
             "c": "# scaffold_script: x\n", "d": "Scaffold_Script: x\n",
             "e": "name: x\r\n  scaffold_script:\r\n", "f": "", "g": "x_scaffold_script: x\n"}
    same, differ, new = parity(runner, tmp, make_plugin(tmp, cases))
    asked = [call[4] for call in new[3] if "--scaffold" in call]
    return (same and new[0] == 0
            and asked == list("abe" if runner == "sh" else "abde")), (differ, new)


def parity_order(runner, tmp):
    cases = plain("b", "A", "a", "a-b", "ab", "a1", "B-1", "c-d", "C-e")
    if os.name == "nt":
        del cases["A"]
    got = []
    for number, lang in enumerate(("C", "en_US.UTF-8")):
        home = os.path.join(tmp, str(number))
        os.makedirs(home)
        same, differ, new = parity(runner, home, make_plugin(home, cases), LC_ALL="", LANG=lang,
                                   LC_COLLATE="")
        got.append((same and len(new[3]) == len(cases), differ, new))
    return all(g[0] for g in got), got


def parity_defaults(runner, tmp):
    crew = os.path.join(tmp, "repo", "plugin")
    os.makedirs(os.path.join(crew, "crew", "evals", "a"))
    Path(crew, "crew", "evals", "a", "case.yaml").write_text("name: a\n", encoding="utf-8")
    same, differ, new = parity(runner, tmp, "", EVAL_OUTPUT_DIR="", EVAL_THRESHOLD="",
                               EVAL_MAX_COST_USD="")
    return (same and new[0] == 0 and len(new[3]) == 1 and "1.0" in new[3][0]
            and "15" in new[3][0]), (differ, new)


def parity_overrides(runner, tmp):
    make_plugin(tmp, plain("a"))
    same, differ, new = parity(runner, tmp, "plugin/", EVAL_THRESHOLD="0.5",
                               EVAL_MAX_COST_USD="3", EVAL_OUTPUT_DIR="new/out")
    return same and new[0] == 0 and "0.5" in new[3][0] and "3" in new[3][0], (differ, new)


def parity_cli(runner, tmp):
    got = []
    for number, (code, stub) in enumerate((
            (3, {"STUB_NO_EVAL": 1, "STUB_HELP_STDERR": 1}), (3, {"STUB_HELP_EXIT": 5}),
            (127, {"PATH": os.pathsep.join(
                p for p in os.environ.get("PATH", "").split(os.pathsep)
                if p and not list(Path(p).glob("claude*")))}))):
        home = os.path.join(tmp, str(number))
        os.makedirs(home)
        same, differ, new = parity(runner, home, make_plugin(home, plain("a")), **stub)
        got.append((same and new[0] == code, differ, new))
    return all(g[0] for g in got), got


def parity_inherited(runner, tmp):
    got = []
    for number, env in enumerate((
            {"LC_ALL": "", "LANG": "", "LC_CTYPE": ""}, {"LC_ALL": "", "LC_CTYPE": "C"},
            {"MSYS2_ARG_CONV_EXCL": "--none", "LC_ALL": "C"})):
        home = os.path.join(tmp, str(number))
        os.makedirs(home)
        same, differ, new = parity(runner, home, make_plugin(home, plain("a", "b")), **env)
        typed = [seen[1] for seen in new[4]]
        got.append((same and new[0] == 0 and typed[0].strip() == "typed one", differ, new))
    return all(g[0] for g in got), got


def parity_shell_paths(runner, tmp):
    if runner != "sh" or os.name != "nt":
        return True, "only Git Bash has a second spelling of a path"
    plugin = make_plugin(tmp, plain("a"))
    drive, rest = os.path.splitdrive(plugin)
    posix = "/" + drive[0].lower() + rest.replace("\\", "/")
    got = []
    for number, (given, code) in enumerate(((posix, 0), (posix + "-absent", 2),
                                            ("/tmp/no-such-plugin", 2))):
        home = os.path.join(tmp, str(number))
        os.makedirs(home)
        same, differ, new = parity(runner, home, given,
                                   EVAL_OUTPUT_DIR=os.path.dirname(posix) + "/posix-out")
        got.append((same and new[0] == code and (code == 0 or given in new[2]), differ, new))
    return all(g[0] for g in got), got


def real_bash(bash: str) -> Path:
    """Git's bin/bash.exe only starts usr/bin/bash.exe, which sits by its tools."""
    real = Path(bash).parent.parent / "usr" / "bin" / "bash.exe"
    return real if real.is_file() else Path(bash)


def case_killed(runner, tmp):
    """Killing the script stops it before the next case, which would be billed."""
    plugin = make_plugin(tmp, plain("a", "b"))
    argv, env, log = prepare(runner, tmp, plugin, STUB_SLEEP=3)
    if os.name == "nt" and runner == "sh":
        argv[0] = str(real_bash(argv[0]))
    with subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as script:
        deadline = time.monotonic() + 60
        while not read_calls(log) and time.monotonic() < deadline:
            time.sleep(0.1)
        script.kill()
    time.sleep(6)  # the first case ends 3 s in; a second would have been logged by now
    calls = read_calls(log)
    return [call[4] for call in calls] == ["a"], calls


def case_no_python(runner, tmp):
    """Nothing on PATH that starts as a python: says so, and calls no claude."""
    plugin = make_plugin(tmp, plain("a"))
    argv, env, log = prepare(runner, tmp, plugin)
    fakes = os.path.join(tmp, "fakes")
    os.makedirs(fakes)
    if os.name == "nt" and runner == "ps1":
        for name in ("python3", "python", "py"):
            Path(fakes, name + ".cmd").write_text("@exit /b 0\r\n", encoding="utf-8")
        env["PATH"] = os.pathsep.join([fakes, os.path.join(tmp, "bin"),
                                       os.path.join(os.environ["SystemRoot"], "System32")])
    else:
        # Only what the entry needs to reach its search for a python.
        for tool in ("dirname",):
            found = shutil.which(tool)
            if os.name != "nt" and found:
                os.symlink(found, os.path.join(fakes, tool))
        for name in ("python3", "python", "py"):
            fake = Path(fakes, name)
            fake.write_bytes(b"#!/bin/sh\nexit 0\n")
            fake.chmod(0o755)
        env["PATH"] = fakes
        if os.name == "nt":  # Git Bash's own tools; it ships no python
            env["PATH"] += os.pathsep + str(real_bash(argv[0]).parent)
    done = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env, check=False, timeout=300)
    out = done.stdout + done.stderr
    return (done.returncode == 1 and "noworkingpython" in words(out)
            and not read_calls(log)), (done.returncode, out[-500:])


HELPER_CASES = (
    ("must-block: skip System32 and WindowsApps WSL launchers", case_skip_wsl),
    ("must-allow: prefer Git's Bash launcher so coreutils are on PATH", case_git_bash_order),
    ("must-allow: Git Bash wrapper quotes paths and uses LF", case_git_bash_wrapper),
)


RUNNER_CASES = (
    ("must-allow: empty evals/ says no eval cases, exit 0, claude never called", case_empty),
    ("must-allow: a plugin with no evals/ folder says no eval cases", case_no_evals_folder),
    ("must-allow: each discovered case runs once, scaffold only where named", case_scored_scaffold),
    ("must-block: an EVAL_PLUGIN_DIR that does not exist exits 2", case_missing_plugin_dir),
    ("must-block: a non-zero claude exit fails the run", case_nonzero_exit),
    ("must-block: exit 0 with no scored result fails the run", case_no_scored_result),
    ("must-block: a claude whose plugin help lacks eval exits 3, no case run",
     case_cli_without_eval),
    ("must-block: a failing claude plugin --help exits 3, no case run", case_plugin_help_fails),
    ("must-allow: an aliased `eval|ev` command entry passes the probe", case_alias_allowed),
    ("must-block: a wrapped description line starting with eval is not the command (exit 3)",
     case_wrapped_description),
    ("must-allow: a very long help is not a false exit 3", case_long_help),
    ("must-block: on exit 3 the first lines of the help are printed", case_help_printed_on_exit3),
    ("must-block: a case folder that cannot be listed exits 2, not no eval cases",
     case_unreadable_case_dir),
    ("must-block: killing the script stops it before the next case", case_killed),
    ("must-block: no working python exits 1 and says so, no case run", case_no_python),
    ("parity: nothing to run, or no way to tell", parity_nothing_to_run),
    ("parity: every kind of result, under hard names", parity_results),
    ("parity: an error value that is not text", parity_odd_error_values),
    ("parity: a result file nobody can read", parity_unreadable_result),
    ("parity: a stale read-only result is no evidence", parity_stale_result),
    ("parity: which case.yaml asks for --scaffold", parity_scaffold),
    ("parity: case order follows the locale", parity_order),
    ("parity: the default folders and limits", parity_defaults),
    ("parity: a relative plugin folder and other limits", parity_overrides),
    ("parity: a claude with no eval, a failing one, none", parity_cli),
    ("parity: what claude inherits", parity_inherited),
    ("parity: Git Bash's own spelling of a path", parity_shell_paths),
)


CASES = {"helpers": HELPER_CASES, "sh": RUNNER_CASES, "ps1": RUNNER_CASES}


def run_one(runner: str, case):
    with tempfile.TemporaryDirectory() as tmp:
        return case(runner, tmp)


def main() -> int:
    passed = failed = not_run = 0
    runners = ["helpers"]
    if bash_path():
        runners.append("sh")
    else:
        print("  NOT RUN  run-plugin-evals.sh - no Git Bash resolves here; not a pass")
        not_run += 1
    if pwsh_path():
        runners.append("ps1")
    else:
        print("  NOT RUN  run-plugin-evals.ps1 - pwsh does not resolve here; not a pass")
    pool = ThreadPoolExecutor(4)  # each case has a folder and a claude of its own
    for runner in runners:
        for (name, _), (ok, detail) in zip(CASES[runner], pool.map(
                lambda entry, runner=runner: run_one(runner, entry[1]), CASES[runner])):
            if ok is None:
                not_run += 1
                print(f"  NOT RUN [{runner}] {name} - {detail}; not a pass")
            elif ok:
                passed += 1
                print(f"  ok   [{runner}] {name}")
            else:
                failed += 1
                print(f"  FAIL [{runner}] {name}\n       got {detail}")
    print(f"\nplugin-evals-runner: {passed} passed, {failed} failed, {not_run} not run")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
