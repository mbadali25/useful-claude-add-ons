#!/usr/bin/env python3
"""Suite for scripts/run-plugin-evals.{sh,ps1} (L-0713).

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

The .sh runs only where a non-WSL bash resolves and reports NOT RUN otherwise.
The .ps1 runs only where pwsh resolves; when it does not, the suite says so
rather than counting it as passed.

Run: python3 scripts/_test/plugin-evals-runner.py
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path, PureWindowsPath

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.dirname(HERE)
SH = os.path.join(SCRIPTS, "run-plugin-evals.sh")
PS1 = os.path.join(SCRIPTS, "run-plugin-evals.ps1")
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
    sys.exit(int(os.environ.get("STUB_HELP_EXIT", "0")))
with open(os.environ["STUB_LOG"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps(argv) + "\\n")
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


def run(runner: str, tmp: str, plugin: str, prefix: tuple[str, ...] = (),
        **stub) -> tuple[int, str, list[list[str]]]:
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
               STUB_LOG=log, STUB_RESULT=json.dumps(SCORED),
               **{k: str(v) for k, v in stub.items()})
    argv = [*prefix] + ([bash_path(), Path(SH).as_posix()] if runner == "sh"
                        else [pwsh_path(), "-NoProfile", "-NonInteractive", "-File", PS1])
    os.makedirs(os.path.join(tmp, "home"), exist_ok=True)
    done = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env, check=False, timeout=300)
    calls = []
    if os.path.exists(log):
        with open(log, encoding="utf-8") as fh:
            calls = [json.loads(line) for line in fh if line.strip()]
    return done.returncode, done.stdout + done.stderr, calls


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
)


CASES = {"helpers": HELPER_CASES, "sh": RUNNER_CASES, "ps1": RUNNER_CASES}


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
    for runner in runners:
        for name, case in CASES[runner]:
            with tempfile.TemporaryDirectory() as tmp:
                ok, detail = case(runner, tmp)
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
