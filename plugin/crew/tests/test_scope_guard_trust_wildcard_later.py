"""CLDDEV-388: a wildcard script of a Python run is given a variable anywhere after it.

Rows for a variable as a later positional argument of the script, and for the everyday commands
around it, which stay allowed.

Every case calls `scope_guard.trust_refusal` in-process; nothing is started.
"""
import json
import os

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard


def refusal(tool, command, cwd):
    return scope_guard.trust_refusal(
        {"tool_name": tool, "tool_input": {"command": command}, "cwd": str(cwd)})


_PARSE = "[System.Management.Automation.Language.Parser]::ParseFile("
_B = "[void]" + _PARSE + "$f,[ref]$t,[ref]$e)"
_A = '"{' + "[void]" + _PARSE + '$v,[ref]$t,[ref]$e)}"'

BOTH = [
    (f"python *.pr* {_A}", "later-in-a-quoted-argument"),
    (f"python *.pr* '{{{_PARSE}'$v',[ref]$t,[ref]$e)}}'", "single-quoted-argument"),
    (f"python *.pr* \"; pwsh -Command '{_B}'\"", "separator-inside-the-argument"),
    (f"$x -Command '{_B}'; python *.pr* {_A}", "second-command"),
    (f"echo \\'; python *.pr* {_A}", "after-an-escaped-quote"),
    ('python *.pr* "x $v"', "text-before-dollar"),
    ("python *.pr* x $v", "second-operand"),
    ('python *.py "x $v"', "py-text-before-dollar"),
    ("python *.py x $v", "py-second-operand"),
    ('python verify_tr*.py "x $v"', "trust-script-wildcard"),
    ("python3 tools/v?rify_*.py x y $v", "question-mark-and-two-words"),
    ("python.exe scripts/*.py x ${v}", "exe-host-braced-variable"),
    ("cd d && python *.py x $v", "after-cd"),
    ("if true; then python *.py x $v; fi", "inside-a-condition"),
    ("python *.py > out.txt x $v", "after-a-redirect"),
    ("python *.py x $v --flag", "before-an-option"),
]
BASH = [
    ("(python *.py x $v)", "in-a-subshell"),
    ("! python *.py x $v", "negated"),
    ("A=1 python *.py x $v", "after-an-assignment"),
    ("echo $((1<<2)); python *.py x $v", "after-arithmetic"),
    ("python *.py x $(date)", "later-substitution"),
]
POWERSHELL = [
    ("& python *.py x $v", "call-operator"),
    ("$r = python *.py x $v", "assigned"),
    ("if ($a) {python *.py x $v}", "inside-a-block"),
]

REFUSED = ([pytest.param(tool, command, id=f"{tool}-{case}")
            for tool in ("Bash", "PowerShell") for command, case in BOTH]
           + [pytest.param("Bash", command, id=f"Bash-{case}") for command, case in BASH]
           + [pytest.param("PowerShell", command, id=f"PowerShell-{case}") for command, case in POWERSHELL])


@pytest.mark.parametrize("tool,command", REFUSED)
def test_a_positional_variable_after_a_wildcard_script_is_refused(tool, command, tmp_path):
    assert refusal(tool, command, tmp_path) is not None


ORDINARY = [
    ("python tests/test_*.py", "no-variable"),
    ("python tests/test_*.py -v -k name", "options-only"),
    ("python tests/test_*.py > \"$LOG\"", "redirect-to-a-variable"),
    ("python tests/test_*.py >$LOG 2>&1", "redirect-glued"),
    ("python tests/test_*.py 2>>$LOG && echo $?", "status-in-the-next-command"),
    ("python tests/test_*.py | tee \"$LOG\"", "pipe-to-tee"),
    ("python tests/test_*.py # reads $HOME", "comment"),
    ("python tests/test_*.py --basetemp=\"$T\"", "attached-quoted-value"),
    ("PYTHONPATH=$R python tests/test_*.py", "variable-before"),
    ("python -m pytest tests/test_*.py -q --basetemp \"$T\"", "module-run"),
    ("python -m py_compile scripts/*.py && git diff $BASE -- '*.py'", "compile-then-diff"),
    ("\"$PY\" -m pytest plugin/*/test_*.py -x --rootdir $R", "variable-host-module-run"),
    ("python scripts/lint.py src/*.py --out \"$OUT\" x $v", "wildcard-is-an-argument"),
    ("python -c \"import sys\" *.py x $v", "program-string"),
    ("pytest tests/test_*.py --basetemp $T", "not-a-python-host"),
    ("ruff check scripts/*.py --config $CFG", "linter"),
    ("ls *.py x $v", "listing"),
    ("for f in tests/*.py; do python \"$f\" x $v; done", "loop-over-files"),
    ("echo \"run python *.py then $X\"", "prose-in-a-string"),
    ("git commit -m \"run python *.py for $X\"", "commit-message"),
    ("\"$RG\" -g '*.py' -e pat \"$DIR\"", "variable-that-is-not-a-host"),
    ("python tests/test_*.py --basetemp \"$T\"", "option-value"),
    ("python tests/test_*.py --cov=$C", "attached-value"),
    ("python -Im pytest tests/test_*.py -k \"$K\"", "grouped-module-option"),
    ("cat <<EOF\npython *.py x $v\nEOF", "here-document-body"),
    ('python tests/test_*.py --out "$DIR/report.xml"', 'option-then-path'),
    ('python tests/test_*.py --out=$DIR/x', 'attached-path'),
    ('python tests/test_*.py -o"$X"', 'glued-option-value'),
    ('python tests/test_*.py -k "not $SKIP"', 'option-then-expression'),
    ('python tests/test_*.py -v x "$T"', 'positional-after-an-option'),
    ('/usr/bin/python3 "$(dirname "${BASH_SOURCE[0]}")/tool.py" --root "$ROOT"', 'script-from-a-substitution'),
    ('python3 "$(dirname "${BASH_SOURCE[0]}")/tool.py" x "$ROOT"', 'substituted-script-positional'),
    ('python "${DIRS[0]}/tool.py" x $v', 'script-from-an-array'),
    ('python tool[1].py x $v', 'bracket-only-script'),
    ('rg "*.py" x "$DIR"', 'search-tool'),
    ('python "$DIR"/test_*.py x $v', 'variable-directory'),
    ('python tests/test_[ab]*.py x $v', 'bracket-class'),
]
ORDINARY_POWERSHELL = [
    ('python tests\\\\test_*.py x "a`tb"', 'escape-in-a-positional'),
    ("python tests\\test_*.py > $log", "redirect"),
    ("python tests\\test_*.py; $LASTEXITCODE", "status"),
    ("$rows | ? { $_.name -like 'x' }", "where-alias"),
    ("[System.IO.File]::ReadAllText($p)", "type-call"),
    ("Get-ChildItem *.py | ForEach-Object { python $_.FullName x $v }", "pipeline"),
    ("$t = @'\npython *.py x $v\n'@", "here-string-body"),
]


@pytest.mark.parametrize(
    "tool,command",
    [pytest.param(tool, command, id=f"{tool}-{case}")
     for tool in ("Bash", "PowerShell") for command, case in ORDINARY]
    + [pytest.param("Bash", "grep -rn python *.py $DIR", id="Bash-search")]
    + [pytest.param("PowerShell", command, id=f"PowerShell-{case}") for command, case in ORDINARY_POWERSHELL])
def test_an_everyday_command_near_the_rule_is_allowed(tool, command, tmp_path):
    assert refusal(tool, command, tmp_path) is None


_DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "scope_guard_wildcard_ordinary.json")
with open(_DATA, encoding="utf-8") as _handle:
    REVIEWED = [pytest.param(tool, command, id=case) for case, tool, command in json.load(_handle)]


@pytest.mark.parametrize("tool,command", REVIEWED)
def test_a_reviewed_everyday_command_stays_allowed(tool, command, tmp_path):
    """Everyday commands collected in review."""
    assert refusal(tool, command, tmp_path) is None
