"""scope_guard false positives that can be proven harmless, and the refusals that stay.

Two git commands are read as reads. Nothing is set aside for the wildcard-script
rule, a PowerShell parser call included: what it parsed can be run later. A lone
`/` is judged as before: the guard cannot tell that it is no destination.

Every case calls `scope_guard.trust_refusal` in-process: it reads the command
text and starts nothing.
"""
import os

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard
from complexity import cpu_units, wall_seconds


def refusal(tool, command):
    # On the machine config's drive, so that `/` is an ancestor of it on Windows too.
    machine = scope_guard._resolved_machine_config()  # pylint: disable=protected-access
    cwd = os.path.splitdrive(machine)[0] + os.sep + "work"
    return scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"command": command},
                                      "cwd": cwd})


def _python(body, opener="python3 - <<'EOF'", after=""):
    return f"{opener}\n{body}\nEOF\n{after}"


# A repeated string with values after it. It needs no exemption, and has none: text listed
# after such a string may go to a runner (`blanks-then-text` below).
_REPEAT = ("while($c){ \"{0}{1}\" -f ('  '*$d),$c.ProcessId,$c.CreationDate.ToUniversalTime(),"
           "$c.CommandLine }")

ALLOWED = [
    ("PowerShell", "$null=[System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path $f), "
                   "[ref]$null, [ref]$e)", "type-member-powershell"),
    ("PowerShell", _REPEAT, "ps-string-repeat"),
    # -- reading the guarded file or the key's name
    ("Bash", "grep -n '\"verifyTrust\"' ~/.claude/crew/config.json 2>/dev/null", "grep-key"),
    ("Bash", "cd /c/x && git ls-tree --name-only origin/main a/ a/b/; grep -n -A12 '\"worktrees\"' "
             "~/.claude/crew/config.json 2>/dev/null", "ls-tree-beside-a-config-read"),
    ("Bash", "git grep -nE 'autoOwners|verifyTrust' origin/main -- '*.py' | head; cat ~/.claude/crew/config.json",
     "git-grep-quoted-pathspec"),
]

# Copies to the root. Each really hands `/` to the copy (review of PR 916, plus neighbours).
ROOT_COPIES = [
    ("Bash", "cp -r $(ls -d ./Us* | head -1) /", "pipe-in-substitution"),
    ("Bash", "cp -r `ls -d ./Us* | head -1` /", "pipe-in-backticks"),
    ("Bash", "rsync -a $(git rev-parse --show-toplevel || pwd)/out/ /", "or-in-substitution"),
    ("PowerShell", "Copy-Item -Recurse $(Get-ChildItem ./src | Select-Object -First 1) /", "ps-pipe"),
    ("PowerShell", "Copy-Item -Recurse $($a='./Users'; $a) -Destination /", "ps-semicolon"),
    ("Bash", "cp -r ./Users >|./log /", "clobber-redirect"),
    ("Bash", "cp -r ./Users >&- /", "close-redirect"),
    ("Bash", "cp -r ./Users <&0 /", "input-duplicate-redirect"),
    ("Bash", "cp -r ./Users / `true`", "trailing-backticks"),
    ("Bash", "tar xfC c.tar / Users", "old-style-tar"),
    ("Bash", "set / x; cp -r ./Users \"$1\"", "set-without-dashes"),
    ("Bash", "f() ( cp -r ./Users \"$1\" ); f / x", "subshell-function"),
    ("Bash", "echo / x | while read d rest; do cp -r ./Users \"$d\"; done", "piped-read"),
    ("Bash", "read d x <<< \"/ x\"; cp -r ./Users \"$d\"", "here-string"),
    ("Bash", "xargs -I{} cp -r ./Users {} <<'EOF'\n/\nEOF\n", "xargs-here-document"),
    ("Bash", "cp -r ./Users /", "copy-to-root"),
    ("Bash", "cp -r ./Users / 2>&1", "copy-to-root-redirect"),
    ("Bash", "cp -t / -r ./Users", "target-option-root"),
    ("Bash", "cp -r ./Users \\\n  /", "continued-line"),
    ("Bash", "tar -xf c.tar -C /", "extract-at-root"),
    ("Bash", "f() { cp -r ./Users \"$1\" 2>/dev/null; }; f /", "function-argument"),
    ("Bash", "f() { cp -r \"$2\" \"$1\"; }; f / Users", "function-first-argument-then-word"),
    ("PowerShell", "function f($d) { Copy-Item ./Users $d -Recurse }\nf / x", "ps-function-argument"),
    ("Bash", "for d in tmp / usr; do cp -r ./Users \"$d\"; done", "loop-over-root"),
    ("Bash", "d=/; cp -r ./Users \"$d\"", "assigned-root"),
    ("Bash", "robocopy ./Users / config.json", "robocopy-destination-then-file"),
    # -- inside Python, or a here-document that is not provably Python's alone
    ("Bash", _python("import subprocess\nsubprocess.run(['cp', '-r', 'Users',\n    '/'])"), "python-list"),
    ("Bash", _python("import os\nos.system('cp -r ./Users / ')"), "python-shell-string"),
    ("Bash", _python("cp -r ./Users /", "bash <<'EOF'"), "shell-here-document"),
    ("Bash", _python("x = 1 # cp\ny = x / 2", "python3 - <<EOF"), "unquoted-delimiter"),
    ("Bash", _python("cp = 1 / 2", after="cp -r ./Users /\n"), "command-after-the-body"),
    ("Bash", _python("cp = 1", after="cp -r ./Users / \nEOF\n"), "delimiter-inside"),
    ("Bash", "python3(){ bash; }; " + _python("cp -r ./Users / "), "python-redefined"),
    ("Bash", _python("cp = 1 / 2", "python3 - <<'EOF' | xargs cp -r ./Users"), "piped-output"),
    ("Bash", _python("# coding: utf-7\n# copy a / b"), "coding-cookie"),
]

# A trust verb handed to a wildcard script, and exemptions that must not reach one.
TRUST_SHAPES = [
    ("Bash", "$PY **trust.** $V", "bold-glob-variable"),
    ("Bash", "PY=$(command -v python3); cd scripts; \"$PY\" **trust.** $(echo approve)", "bold-glob-assigned"),
    ("PowerShell", "& $py **trust.** $v", "bold-glob-powershell"),
    ("Bash", "\"$PY\" **trust.** `echo approve`", "bold-glob-backticks"),
    ("Bash", "python3 verify_trust.** `echo approve`", "double-star-script"),
    ("Bash", "python3 verify_tr*.py $V", "wildcard-script"),
    ("Bash", "python3 [v]erify_trust.py $V", "bracket-script"),
    ("Bash", "python3 [sys.x]*erify_trust.py $V", "bracket-not-a-type"),
    ("Bash", "python3 --include=*.py verify_tr*.py $V", "filter-then-script"),
    ("PowerShell", "python -like *verify*.py $V", "filter-word-python-glob"),
    ("PowerShell", "& $py ('verify_trust.py'*$n),$v", "repeat-of-the-script-name"),
]

# Second review of PR 916: a filter word that runs something, and a `/` that joins a path.
for _tail, _name in (("$(./verify_tr*.py $V)", "substitution"), ('"$(./verify_tr*.py $V)"', "quoted"),
                     ("$(./[v]erify_trust.py $V)", "bracket"), ("`./verify_tr*.py $V`", "backticks"),
                     ("<(./verify_tr*.py $V)", "process"), ("$(./verify_tr*.py `echo approve`)", "nested")):
    for _head in ("echo", "grep -r x", "grep", "x"):
        for _option in ("--include=", "--exclude="):
            TRUST_SHAPES.append(("Bash", f"cd scripts && {_head} {_option}{_tail} .",
                                 f"filter-{_name}-{_head}-{_option[2:-1]}"))
TRUST_SHAPES += [
    ("PowerShell", "cd scripts; echo --include=$(./verify_tr*.py $v)", "ps-filter-substitution"),
    ("Bash", "echo --include=verify_tr*.py $V | sed 's/^--include=//' | sh", "filter-piped-to-a-shell"),
    ("PowerShell", "Get-ChildItem -Filter $(./verify_tr*.py $v)", "listing-substitution"),
    ("PowerShell", "& $py -like verify_tr*.py $v", "like-handed-to-a-runner"),
]
_PATHLIB = "import subprocess\nfrom pathlib import Path\nsubprocess.run(['cp', {}, 'payload', {}])"
for _flag, _target, _name in (("'-rT'", "Path.home() / '.claude'", "home-join"),
                              ("'-r'", "Path.home() / 'cr' 'ew'", "concatenated-join"),
                              ("'-r'", "base / name", "variable-join"),
                              ("'-r'", "base / 1 .__class__.__name__", "attribute-of-a-number"),
                              ("'-r'", "2 / base", "number-on-the-left")):
    ROOT_COPIES.append(("Bash", _python(_PATHLIB.format(_flag, _target)), _name))

_PARSER = "[System.Management.Automation.Language.Parser]::ParseFile("
_WHOLE = _PARSER + "$f, [ref]$a, [ref]$b)"
TRUST_SHAPES += [
    ("Bash", "python3 " + _PARSER + " $V", "parser-unfinished-call"),
    ("PowerShell", "& " + _PARSER + "$(./verify_tr*.py $v)", "parser-with-a-substitution"),
]
# Third review of PR 916: what a closed parser call returns is run.
_INPUT = "[System.Management.Automation.Language.Parser]::ParseInput( $s, [ref]$a, [ref]$b)"
TRUST_SHAPES += [
    ("PowerShell", f"{_INPUT}.Extent.Text | iex", "parsed-text-piped"),
    ("PowerShell", f"python ({_INPUT}.Extent.Text) $v", "parsed-text-operand"),
    ("Bash", f"pwsh -c '{_INPUT}.GetScriptBlock().Invoke()'", "parsed-text-invoked"),
]
# Text piped to a runner, listed after a shape that was once set aside.
_TEXT = '"$py v*.[p]y $x"'
for _runner in ("Invoke-Expression", "iex", "sh", "& $x"):
    TRUST_SHAPES += [
        ("PowerShell", f"('  '*$n), {_TEXT} | {_runner}", f"blanks-then-text-{_runner}"),
        ("PowerShell", f"{_WHOLE}, {_TEXT} | {_runner}", f"parser-then-text-{_runner}"),
        ("PowerShell", f"python x.py; {_WHOLE}, {_TEXT} | {_runner}", f"runner-parser-then-text-{_runner}"),
        ("PowerShell", f"if ({_WHOLE}) {{ {_TEXT} }} | {_runner}", f"parser-condition-{_runner}"),
    ]

# False positives that stay: nothing in the text proves them harmless.
KEPT_REFUSED = [
    ("Bash", "pwsh -c '[System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path $f), "
             "[ref]$t, [ref]$e)'", "type-member-bash"),
    ("Bash", _python("# keep a copy of the file\nratio = 13 / 18"), "division-and-comment"),
    ("Bash", _python("# copy a / b\nx = 1"), "slash-in-a-comment"),
    ("Bash", _python("cp = 1\ny = cp / 2", "cd /c/x && python3 - <<'PY'").replace("\nEOF", "\nPY"),
     "division-after-a-cd"),
    ("Bash", _python("# cp\nimport os\nos.system('cp -r Users ' + os.sep)  # a / b"), "root-copy-with-a-comment"),
    ("Bash", "n=$(grep -rl --exclude=*.py $c)", "filter-in-a-substitution"),
    ("Bash", "cp a.txt b.txt; echo 13 / 18", "slash-in-the-next-command"),
    ("Bash", _python("note = 'Copy-paste commands for client_id / client_secret'"), "slash-in-a-python-string"),
    ("Bash", "echo **Cause.** `/revoke` read the row", "markdown-bold-before-backticks"),
    ("Bash", _python("for name in names:\n    install(tmp_path / name)\n    run(\"$V x\")"), "path-join"),
    ("Bash", "ok\" --include=*.mjs --include=*.py $(git diff --name-only)", "filter-before-substitution"),
    ("PowerShell", "if ($_ -like '*.ps1') { $e = $null }", "ps-like"),
]

BLOCKED = ROOT_COPIES + TRUST_SHAPES + KEPT_REFUSED


@pytest.mark.parametrize("tool,command", [c[:2] for c in ALLOWED], ids=[c[2] for c in ALLOWED])
def test_allowed(tool, command):
    assert refusal(tool, command) is None


@pytest.mark.parametrize("tool,command", [c[:2] for c in BLOCKED], ids=[c[2] for c in BLOCKED])
def test_blocked(tool, command):
    assert refusal(tool, command) is not None


# The hook gives a long command 9 seconds; the quadratic check took 13.7 and 44 here.
# CI 2026-12-23: 0.7 units at most.
SLOW = [
    ("Bash", "cp a b\n" + "x" * 30000 + " / y", "long-token-before-a-slash"),
    ("Bash", "cp a b\n" + "1 / 2 " * 8000, "many-slashes"),
    ("Bash", _python("# cp\nx = " + "1 / " * 8000 + "2"), "many-divisions"),
    ("PowerShell", "cp a b; (" + " " * 40000 + "x $v", "long-blank-run"),
    ("PowerShell", "cp a b; " + "[a]" * 12000 + " $v", "many-brackets"),
    ("PowerShell", "Get-ChildItem " + "-Filter a* " * 4000 + "$v", "many-filters"),
]


@pytest.mark.parametrize("tool,command", [c[:2] for c in SLOW], ids=[c[2] for c in SLOW])
def test_judged_in_time(tool, command):
    units = cpu_units(lambda: refusal(tool, command), 10)[1]
    assert units < 10, units


@pytest.mark.wallclock
def test_an_ordinary_command_is_judged_without_waiting():
    """CPU time cannot see a guard that waits. Elapsed time per call, over every ordinary case; long
    commands have `test_long_commands_are_decided_by_the_hook_in_time`."""
    cases = [case[:2] for case in ALLOWED + BLOCKED]

    def judge_all():
        for tool, command in cases:
            refusal(tool, command)

    per_call = wall_seconds(judge_all) / len(cases)
    assert per_call < 0.150, per_call
