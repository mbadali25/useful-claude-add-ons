"""scope_guard's narrow file-command rule and its wildcard rule (crew 1.3.208,
the fixes after the independent review of PR #818).

Every case calls `scope_guard.trust_refusal` in-process. For a shell payload
that only reads the command text: nothing here starts a hook, runs a command or
opens a trust store. `test_scope_guard_trust.py` drives the hook itself.

Cases are grouped by what they prove. A ROUTE was allowed (or, for an ordinary
example, refused) by the reviewed head and is changed by the fix. A CONTROL has
the same verdict before and after, and holds a check in place. A DRAFT case was
written during a fix against its own first draft and never run against the
head it was reviewed on, so it holds a check but is no evidence of what that
head did.

Fix round 3 (the third independent review): no exempted operand may match the
trust store or its lock; the cast-property `Add-*` shape is gone; the bold
shape is PowerShell's alone; a pattern the guard cannot read, and an error in
the trust check, refuse in every scope mode; and an assignment, a text-building
method or a text command is told apart from a command that runs something.

Review 4 (the fourth independent review): a segment runs when the text as
written or with its quotes deleted says so; a text command or a PowerShell value
runs when a later segment of its pipeline does; a word in front of the command
word may carry the runner; a static call on a variable type and a glued
dot-source run; quotes are tracked across the whole command; and one long line
is judged in time.

Review 5 (the fifth independent review), findings 1 and 2 only: openers glued
into one word, a large quoted body of data and a long PowerShell static-call
chain are judged in time too. The rest of a word past `_OPENED_HEAD` characters
after an opener is not read, and counts as a run.

Review 6 (the sixth), finding 2: openers glued into a few words, all reading the
same long following word, are judged in time. The openers of one reading read
`_OPENED_CHARS` characters of words between them; past that an opener is not
read, and its segment counts as a run.
"""
import json
import random
import re
import shutil
import subprocess
import threading

import pytest

from complexity import cpu_budget, cpu_growth, deep_match_calibration, guard_work, scan_units, slowest_regex
import context  # noqa: F401  pylint: disable=unused-import
import scope_guard
from scope_fixtures import make_repo


def refusal(tool, command):
    return scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"command": command}})


# CLDDEV-186: exercise both the interpreter and the adjacent-token fallback.
@pytest.mark.parametrize("command", [
    pytest.param("python3 scripts/bb.py approve 65", id="interpreter"),
    pytest.param("launcher ./bb.py approve 65", id="adjacent"),
    pytest.param("python scripts/bb.py approve 65", id="python"),
])
def test_relative_helper_reason(command):
    assert refusal("Bash", command) == (
        "it hands a verify trust verb to a script named by a relative path; name it by its "
        "absolute path so the guard can read it, or run it from a terminal")


# CLDDEV-186: naming the trust script takes precedence over path advice.
def test_relative_trust_script_reason():
    name = "verify" + "_trust.py"
    assert refusal("Bash", f"python3 scripts/{name} approve") == (
        f"it changes the verify trust store (`{name} approve`, `allow-owner`, "
        "`disallow-owner` or `revoke`); only a person at a terminal trusts a repo")


# CLDDEV-186: unsafe tokens and other trust references keep the generic reason.
@pytest.mark.parametrize("token", [
    "b*.py", "$NAME", "~/bb.py", "../bb.py", "/dev/stdin", "dev/fd/x.py",
    "`bb.py`", "{bb.py}", "//server/share/bb.py",
])
def test_other_script_reason(token):
    expected = ("it hands a verify trust verb to a script read from stdin, a copy or a wildcard "
                "path; only a person at a terminal trusts a repo")
    assert refusal("Bash", f"python3 {token} approve") == expected


# CLDDEV-186: the whole command must be free of trust script references.
def test_relative_helper_beside_trust_script():
    command = "python3 bb.py approve 65; echo verify" + "_trust.py"
    assert refusal("Bash", command) == (
        "it hands a verify trust verb to a script read from stdin, a copy or a wildcard "
        "path; only a person at a terminal trusts a repo")


# CLDDEV-186: FP1, FP4 and FP5 stay allowed.
@pytest.mark.parametrize("command", [
    "grep -n trust docs/crew/verify-rationale.md docs/crew/verify-guide.md",
    "git merge topic && git status -- docs/crew/verify-rationale.md && git diff .crew/verify.json",
    """pwsh -Command '[System.IO.Path]::GetFileName("bb.py")'""",
    "grep -n 'verify" + r"_trust\|approve' helper.py",
])
def test_unrelated_commands_stay_allowed(command):
    assert refusal("Bash", command) is None


# CLDDEV-186: FP2 depends on the loader and the literal directory.
def test_guard_loader_and_workarounds():
    loader = ('python3 -c "import importlib.util as u; '
              "s = u.spec_from_file_location('sg', '{directory}/scope_guard.py'); "
              'm = u.module_from_spec(s); s.loader.exec_module(m)"')
    reason = refusal("Bash", loader.format(directory="/tmp/hooks/scripts"))
    assert "imports from the plugin scripts directory at run time" in reason
    assert refusal("Bash", loader.format(directory="/tmp")) is None
    plain = ('python3 -c "import sys; sys.path.insert(0, \'/tmp/hooks/scripts\'); '
             'import scope_guard"')
    assert refusal("Bash", plain) is None


# --- the narrow rule: one literal read or copy command ------------------------

NAME_ROUTES = [
    # Anything in front of the command word.
    pytest.param("Bash", "A=1 ls verify-trust.html $X", id="assignment"),
    pytest.param("Bash", "env ls verify-trust.html $X", id="wrapper-env"),
    pytest.param("Bash", "sudo ls verify-trust.html $X", id="wrapper-sudo"),
    pytest.param("Bash", "env --unset ls ./tool verify-trust.html $X", id="wrapper-env-long-option"),
    pytest.param("Bash", "sudo --user ls ./tool verify-trust.html $X", id="wrapper-sudo-long-option"),
    pytest.param("PowerShell", "sudo Get-Item verify-trust.html $x", id="ps-wrapper-sudo"),
    # The command word itself.
    pytest.param("Bash", '"ls" verify-trust.html $X', id="quoted-command-word"),
    pytest.param("Bash", "ls.exe verify-trust.html $X", id="command-word-exe"),
    pytest.param("PowerShell", '"Get-Item" verify-trust.html $x', id="ps-quoted-command-word"),
    pytest.param("Bash", "Copy-Item verify-trust.html $X", id="bash-given-a-cmdlet"),
    pytest.param("PowerShell", "cat verify-trust.html $x", id="ps-given-a-bash-command"),
    pytest.param("PowerShell", "cp verify-trust.html $x", id="ps-given-an-alias"),
    pytest.param("Bash", "mv verify-trust.html $X", id="unlisted-mv"),
    pytest.param("Bash", "rm verify-trust.html $X", id="unlisted-rm"),
    pytest.param("Bash", "file verify-trust.html $X", id="unlisted-file"),
    pytest.param("PowerShell", "Move-Item verify-trust.html $x", id="ps-unlisted-move"),
    pytest.param("PowerShell", "Remove-Item verify-trust.html $x", id="ps-unlisted-remove"),
    # A line continuation (judged as written, never as joined), a carriage return, redirects.
    pytest.param("Bash", "ls verify-trust.html \\\n$X", id="bash-continuation"),
    pytest.param("Bash", "ls a\r$PY verify-trust.html $X", id="carriage-return"),
    pytest.param("PowerShell", "Get-Item a\r$py verify-trust.html $x", id="ps-carriage-return"),
    pytest.param("Bash", "ls verify-trust.html $X > out", id="redirect-out"),
    pytest.param("Bash", "cat verify-trust.html $X < in", id="redirect-in"),
    pytest.param("PowerShell", "Get-Item verify-trust.html $x > out", id="ps-redirect-out"),
    # Options.
    pytest.param("Bash", "grep --pager=./tool x verify-trust.html $X", id="pager-option"),
    pytest.param("PowerShell", "grep --pager=./tool x verify-trust.html $x", id="ps-pager-option"),
    pytest.param("Bash", "grep x verify-trust.html $X", id="grep-is-not-listed"),
    pytest.param("PowerShell", "Select-String x verify-trust.html $x",
                 id="ps-select-string-is-not-listed"),
    pytest.param("Bash", "cp --backup verify-trust.html $X", id="unlisted-long-option"),
    pytest.param("Bash", "cp -S verify-trust.html $X", id="unlisted-short-option"),
    pytest.param("Bash", "ls -- verify-trust.html $X", id="double-dash"),
    pytest.param("PowerShell", "Get-Item verify-trust.html -OutVariable x $y",
                 id="ps-unlisted-option"),
    pytest.param("PowerShell", "Copy-Item verify-trust.html $x -Force", id="ps-copy-force"),
    pytest.param("PowerShell", "Get-Item verify-trust.html @more $x", id="ps-splat"),
    # The file name.
    pytest.param("Bash", "ls verify_trust $X", id="bare-name"),
    pytest.param("PowerShell", "Get-Item verify_trust $x", id="ps-bare-name"),
    pytest.param("Bash", "ls verify-trust.h* $X", id="wildcard-extension"),
    pytest.param("PowerShell", "Get-Item verify-trust.h? $x", id="ps-wildcard-extension"),
    pytest.param("Bash", "ls verify_trust/notes.html $X", id="name-in-a-directory"),
    pytest.param("Bash", """cp "verify-trust"'.html' "$X\"""", id="joined-quoted-pieces"),
    pytest.param("PowerShell", "Copy-Item verify-trust.html:part $x", id="ps-file-stream"),
    pytest.param("PowerShell", 'Copy-Item "$src:verify-trust.html" $x', id="ps-scoped-variable"),
    pytest.param("PowerShell", "Get-Item a,verify-trust.html $x", id="ps-array"),
    pytest.param("PowerShell", "Copy-Item \u201cverify-trust.html\u201d $x", id="ps-curly-quotes"),
]

NAME_CONTROLS = [
    # Refused by the reviewed head too. Each one holds a check of the new rule.
    pytest.param("Bash", "python3 verify-trust.html $X", id="command-list"),
    pytest.param("PowerShell", "python verify-trust.html $x", id="ps-command-list"),
    pytest.param("Bash", "ls verify-trust.html $(tool)", id="word-reader-substitution"),
    pytest.param("PowerShell", "Get-Item verify-trust.html (tool $x)", id="ps-word-reader-paren"),
    pytest.param("PowerShell", "Get-Item verify-trust.html `\n$x", id="ps-continuation"),
    pytest.param("Bash", "/bin/ls verify-trust.html $X", id="command-word-path"),
    pytest.param("Bash", "$LS verify-trust.html $X", id="command-word-variable"),
    pytest.param("Bash", "ls verify-trust.html $X; tool", id="second-command"),
    pytest.param("Bash", "ls verify-trust.html $X | tool", id="pipe"),
    pytest.param("Bash", "ls verify_trust.py $X", id="extension-py"),
    pytest.param("Bash", "ls verify_trust.pyc $X", id="extension-pyc"),
    pytest.param("PowerShell", "Get-Item verify_trust.PYZ $x", id="ps-extension-pyz"),
    pytest.param("Bash", "ls verify_trust.py.bak $X", id="extension-py-bak"),
    pytest.param("Bash", 'ls verify_trust.p""yc $X', id="extension-split-by-quotes"),
    pytest.param("Bash", "cp verify-trust.html approve", id="literal-verb"),
    pytest.param("PowerShell", "Copy-Item verify-trust.html revoke", id="ps-literal-verb"),
]


# Written during the fix and never run against the reviewed head. (Its first form had
# the variable BEFORE the name, which main allows too: main reads what follows a name.)
NAME_DRAFT_CASES = [
    pytest.param("Bash", "ls verify-trust.html -$X", id="variable-in-an-option"),
    pytest.param("Bash", "cp \"verify-trust.html\"'x.py' $X", id="joined-quoted-python-tail"),
]


# Fix round 3, finding 1: allowed by the reviewed head (341d7b196), refused by main's
# name check once no exemption applies. An operand that may be the store or its lock.
STORE_ROUTES = [
    pytest.param("Bash", 'cp verify-trust*.json "$DST"', id="store-wildcard-source"),
    pytest.param("Bash", "cp notes.html verify-trust*.json", id="store-wildcard-destination"),
    pytest.param("PowerShell", "Copy-Item verify-trust*.json $dst", id="ps-store-wildcard-source"),
    pytest.param("PowerShell", "Get-Content verify-trust.json $x", id="ps-store-literal-read"),
    pytest.param("Bash", "cat verify-trust.json $X", id="store-literal-read"),
    pytest.param("Bash", "ls VERIFY-TRUST.JSON.LOCK $X", id="store-lock-any-case"),
]


@pytest.mark.parametrize("tool,command",
                         NAME_ROUTES + NAME_CONTROLS + NAME_DRAFT_CASES + STORE_ROUTES)
def test_a_trust_name_outside_the_narrow_file_command_rule_is_refused(tool, command):
    assert refusal(tool, command) is not None


# Fix round 3, finding 1: the exemption itself, so a pattern without the full trust
# name (which main's name check never reads) still earns none.
@pytest.mark.parametrize("tool,command", [
    pytest.param("Bash", 'cp verify-trust*.json "$DST"', id="wildcard-source"),
    pytest.param("Bash", "cp notes.html verify-trust*.json", id="wildcard-destination"),
    pytest.param("Bash", 'cp verify?trust.json "$DST"', id="question-mark-in-the-name"),
    pytest.param("Bash", 'cp *.json "$DST"', id="all-json"),
    pytest.param("Bash", "cp notes.html *.lock", id="any-lock"),
    pytest.param("Bash", "ls v*-TRUST.JSON.lock", id="lock-any-case"),
    pytest.param("Bash", "cat verify-trust.json", id="literal-store"),
    pytest.param("PowerShell", "Copy-Item *.json $dst", id="ps-all-json"),
    pytest.param("PowerShell", "Get-Item docs/verify-trust.json.lock", id="ps-literal-lock"),
])
def test_no_exempted_operand_can_match_the_trust_store_or_its_lock(tool, command):
    assert scope_guard._plain_file_command(command, tool) is False  # pylint: disable=protected-access


@pytest.mark.parametrize("tool,command", [
    pytest.param("Bash", "ls docs/verify-trust*.html", id="html-wildcard"),
    pytest.param("Bash", "cp scripts/*.psv $DST", id="psv-wildcard"),
    pytest.param("PowerShell", "Copy-Item scripts/*.ps1 $dest", id="ps-ps1-wildcard"),
    pytest.param("Bash", "cp verify-trust.jsonl $DST", id="another-extension"),
])
def test_an_operand_that_cannot_be_the_store_keeps_the_exemption(tool, command):
    assert scope_guard._plain_file_command(command, tool) is True  # pylint: disable=protected-access


@pytest.mark.parametrize("tool,command", [
    pytest.param("Bash", "ls docs/*verify-trust-explained.html", id="ls-glob-before-name"),
    pytest.param("Bash", "ls docs/verify-trust*.html", id="ls-glob-after-name"),
    pytest.param("Bash", "ls -la docs/verify-trust*.html", id="ls-listed-options"),
    pytest.param("Bash", "ls docs/verify-trust-explained.html $X", id="ls-variable"),
    pytest.param("Bash", "cat -n docs/verify-trust-explained.html $X", id="cat-listed-option"),
    pytest.param("Bash", "head docs/verify-trust-explained.html $X", id="head"),
    pytest.param("Bash", "tail docs/verify-trust-explained.html $X", id="tail"),
    pytest.param("Bash", 'cp "$SRC/verify-trust-explained.html" "$DST/"', id="cp-variable-paths"),
    pytest.param("Bash", "cp -npv verify-trust.html $DST", id="cp-listed-options"),
    pytest.param("Bash", 'cp "verify-trust guide.html" "$dst"', id="cp-name-with-space"),
    pytest.param("Bash", "cp 'verify-trust guide.html' $dst", id="cp-single-quoted-name"),
    pytest.param("Bash", "cp scripts/*.psv $DST", id="cp-psv-wildcard"),
    pytest.param("PowerShell", "Get-ChildItem docs/verify-trust*.html -File", id="ps-get-childitem"),
    pytest.param("PowerShell", "get-item docs\\verify-trust-explained.html $x", id="ps-get-item"),
    pytest.param("PowerShell", "Get-Content docs/verify-trust-explained.html $x -Raw",
                 id="ps-get-content"),
    pytest.param("PowerShell", 'Copy-Item "$src/verify-trust-explained.html" "$dst/"',
                 id="ps-copy-variable-paths"),
    pytest.param("PowerShell", 'Copy-Item "C:\\my docs\\verify-trust guide.html" $dst',
                 id="ps-copy-drive-path-with-space"),
    pytest.param("PowerShell", "Copy-Item scripts/*.ps1 $dest", id="ps-copy-ps1-wildcard"),
])
def test_one_plain_file_command_naming_another_file_is_allowed(tool, command):
    assert refusal(tool, command) is None


def test_the_command_and_option_lists_are_exactly_these():
    assert scope_guard._FILE_COMMAND_OPTIONS == {
        "Bash": {"ls": "1AadhlRrSt", "cat": "n", "head": "", "tail": "", "cp": "npv"},
        "PowerShell": {"get-childitem": ("-file", "-name", "-recurse"), "get-item": (),
                       "get-content": ("-raw",), "copy-item": ()}}


def test_a_call_with_no_known_shell_gets_no_file_command_exemption():
    command = "ls docs/verify-trust-explained.html $X"

    assert scope_guard.shell_refusal(command, None) is not None
    assert scope_guard.shell_refusal(command, None, tool="Bash") is None
    assert scope_guard.shell_refusal(command, None, tool="PowerShell") is not None


# --- the wildcard rule: main's `.p` check, minus three property shapes --------

_PRIORITY = "$($_.fields.priority.name)"
_PROPERTY = "([string]($n.fields.parent.key))"
_INDEXED = "$rows[0].priority"

WILDCARD_ROUTES = [
    pytest.param("Bash", "strace -f $PY v*.py.bak $X", id="tracer-py-bak"),
    pytest.param("Bash", "ltrace $PY v*.pdf $X", id="tracer-pdf"),
    pytest.param("Bash", "gdb --args $PY v*.py.txt $X", id="debugger-py-txt"),
    pytest.param("Bash", "doas $PY v*.pth $X", id="runner-pth"),
    pytest.param("PowerShell", "Measure-Command $py v*.py.bak $x", id="ps-tracer-py-bak"),
    pytest.param("PowerShell", f"strace $py {_PROPERTY} $x", id="ps-tracer-cast-property"),
    pytest.param("PowerShell", f"strace $py {_INDEXED}, $x", id="ps-tracer-indexed-property"),
    pytest.param("PowerShell", f"strace $py **{_PRIORITY}** $x", id="ps-tracer-bold-property"),
    pytest.param("Bash", f"strace $PY **{_PRIORITY}** $X", id="tracer-bold-property"),
    pytest.param("PowerShell", f"Add-Row (strace $py {_PROPERTY} $x)", id="ps-nested-tracer"),
    pytest.param("PowerShell", f"Add-Row $n.key {_PROPERTY} $x; python -V",
                 id="ps-property-beside-a-runner"),
    pytest.param("Bash", f"Add-Row $n.key {_PROPERTY} $X", id="bash-cast-property"),
    pytest.param("Bash", f"ls {_INDEXED} $X", id="bash-indexed-is-a-wildcard"),
    pytest.param("PowerShell", "Write-Output *.py.bak `$x", id="ps-escaped-variable"),
]

WILDCARD_CONTROLS = [
    pytest.param("PowerShell", "Add-Row ([string]($n.fields.parent.pyc)) $x",
                 id="ps-python-property-name"),
    pytest.param("Bash", "python3 v*.[p]y $X", id="pattern-extension-where-something-runs"),
    pytest.param("Bash", "python3 v*.$E $X", id="variable-extension-where-something-runs"),
    pytest.param("Bash", "python3 v*.* $X", id="all-wildcard-extension-where-something-runs"),
    pytest.param("PowerShell", "& python v*.$e $x", id="ps-variable-extension-where-something-runs"),
    pytest.param("Bash", "./v*.py `tool`", id="backtick-where-something-runs"),
    pytest.param("Bash", "python3 v*.py.bak $X", id="py-bak-where-something-runs"),
]


# Written after the fix had started, against its own first draft. They were never run
# against the reviewed head, so they are not evidence of what it allowed.
_LOOP = "foreach($n in $issues){ Add-Row $n.key "
WILDCARD_DRAFT_CASES = [
    pytest.param("PowerShell", f"{_LOOP}{_PROPERTY} $x }}; python -V", id="ps-loop-beside-a-runner"),
    pytest.param("PowerShell", f"foreach($n in $issues){{ strace $py {_PROPERTY} $x }}",
                 id="ps-loop-around-a-tracer"),
    pytest.param("PowerShell", f"{_LOOP}(strace $py {_PROPERTY} $x) }}", id="ps-loop-nested-tracer"),
    pytest.param("PowerShell", "foreach($n in (strace $py v*.py.bak $x)){ Add-Row $n.key "
                 f"{_PROPERTY} $n.key }}", id="ps-loop-header-holds-a-tracer"),
    pytest.param("PowerShell", f"{_LOOP}([string]($n.fields.pyc)) $x }}",
                 id="ps-loop-python-property-name"),
    pytest.param("PowerShell", f"strace $py a,\nAdd-Row {_PROPERTY} $x", id="ps-comma-newline"),
    pytest.param("PowerShell", f'strace $py "a | ForEach-Object {{ "- **{_PRIORITY}** $x',
                 id="ps-string-that-looks-like-a-pipe"),
    pytest.param("PowerShell", f'strace $py "\n$rows | ForEach-Object {{ "- **{_PRIORITY}** $x',
                 id="ps-string-that-looks-like-a-line"),
]


@pytest.mark.parametrize("tool,command",
                         WILDCARD_ROUTES + WILDCARD_CONTROLS + WILDCARD_DRAFT_CASES)
def test_a_wildcard_script_given_a_variable_is_refused(tool, command):
    assert refusal(tool, command) is not None


# Allowed on main, refused by the reviewed head: nothing here runs the wildcard word.
ORDINARY = [
    pytest.param("Bash", 'cp build/*.* "$DST"', id="cp-all-wildcard"),
    pytest.param("Bash", 'cp build/*.$EXT "$DST"', id="cp-variable-extension"),
    pytest.param("PowerShell", "Copy-Item build/*.* $dest", id="ps-copy-all-wildcard"),
    pytest.param("PowerShell", "Copy-Item build/*.$ext $dest", id="ps-copy-variable-extension"),
    pytest.param("Bash", 'echo "**Done.** $NAME"', id="echo-markdown"),
    pytest.param("PowerShell", 'Write-Output "**Done.** $name"', id="ps-output-markdown"),
]

# Refused on main and allowed by the reviewed head: the two property shapes left,
# both PowerShell's own (fix round 3).
PROPERTY_SHAPES = [
    pytest.param("PowerShell", "foreach ($r in $rows) { Add-Content jira.md "
                 f'("- [{{0}}] {{1}}" -f {_INDEXED}, $r.key) }}', id="ps-indexed-property"),
    pytest.param("PowerShell", f'$rows | ForEach-Object {{ "- **{_PRIORITY}** $($_.key)" }}',
                 id="ps-bold-property"),
]

# Fix round 3, finding 5: refused by the reviewed head, allowed on main. Nothing here
# runs the wildcard word: a string assigned, a text-building method, and a runner word
# that is only text.
ORDINARY_TEXT = [
    pytest.param("PowerShell", '$msg = "**Done.** $name"', id="ps-assignment-markdown"),
    pytest.param("PowerShell", '$msg += "**Done.** $name"', id="ps-add-assignment-markdown"),
    pytest.param("PowerShell", '$msg="**Done.** $name"', id="ps-glued-assignment-markdown"),
    pytest.param("PowerShell", '$sb.AppendLine("**Done.** $name")', id="ps-string-builder-markdown"),
    pytest.param("PowerShell", 'Write-Output "Please source the **Done.** $name"',
                 id="ps-output-runner-word"),
    pytest.param("Bash", 'echo "Run start then **Done.** $NAME"', id="echo-runner-word"),
]


@pytest.mark.parametrize("tool,command", ORDINARY + ORDINARY_TEXT + PROPERTY_SHAPES + [
    pytest.param("PowerShell", "Write-Output *.py `hello`", id="ps-backtick-escape"),
])
def test_an_ordinary_command_near_the_wildcard_rule_is_allowed(tool, command):
    assert refusal(tool, command) is None


# Fix round 3, findings 2, 3 and 6: refused on main. A ROUTE was allowed by the
# reviewed head; a CONTROL was refused by it too and holds one limit of a shape. Each
# differs from an allowed shape above in one thing only.
SHAPE_LIMITS = [
    # Finding 2 (owner: "Remove exception"): the cast-property shape for any `Add-*` (ROUTE).
    pytest.param("PowerShell", "foreach($n in $issues){ Add-Row $n.key "
                 f"{_PROPERTY} $n.fields.status.name }}", id="ps-cast-property"),
    pytest.param("PowerShell", "function Add-Row($k,$p,$s){ $rows.Add($k) }\n"
                 f"foreach($n in $issues){{ Add-Row $n.key {_PROPERTY} $n.fields.status.name }}",
                 id="ps-cast-property-after-a-function"),
    pytest.param("PowerShell", "foreach($n in $issues){ Add-Type $n.key "
                 f"{_PROPERTY} $n.fields.status.name }}", id="ps-cast-property-builtin-add"),
    # Finding 3 (owner: "PowerShell only"): Bash runs the bold "property" as code (ROUTE).
    pytest.param("Bash", f'$rows | ForEach-Object {{ "- **{_PRIORITY}** $($_.key)" }}',
                 id="bash-reading-of-bold-property"),
    # Finding 6: the indexed shape in full, in Bash text (CONTROL).
    pytest.param("Bash", "foreach ($r in $rows) { Add-Content jira.md "
                 f'("- [{{0}}] {{1}}" -f {_INDEXED}, $r.key) }}', id="bash-reading-of-indexed-property"),
    # Finding 6: each full shape with a property named like Python (CONTROL).
    pytest.param("PowerShell", '$rows | ForEach-Object { "- **$($_.fields.pyc)** $($_.key)" }',
                 id="ps-bold-python-property"),
    pytest.param("PowerShell", "foreach ($r in $rows) { Add-Content jira.md "
                 '("- [{0}] {1}" -f $rows[0].pyc, $r.key) }', id="ps-indexed-python-property"),
    # The bold shape beside a runner, and the indexed shape's loop header holding a
    # tracer (CONTROL: the shape is not applied, or its header is still judged).
    pytest.param("PowerShell", f'$rows | ForEach-Object {{ "- **{_PRIORITY}** $($_.key)" }}; '
                 "python -V", id="ps-bold-property-beside-a-runner"),
    pytest.param("PowerShell", "foreach ($r in (strace $py v*.py.bak $x)) { Add-Content jira.md "
                 f'("- [{{0}}] {{1}}" -f {_INDEXED}, $r.key) }}', id="ps-indexed-header-holds-a-tracer"),
]

# Fix round 3, findings 5 and 6: a pattern extension main's `.p` check does not read
# (`.[p]y`), so only `_segment_runs` refuses each. CONTROL, refused by the reviewed head
# too, unless marked ADDED: allowed by it and by main, though something runs.
WHERE_SOMETHING_RUNS = [
    pytest.param("Bash", "$PY v*.[p]y $X", id="bash-variable-command"),
    pytest.param("Bash", "if true; then $PY v*.[p]y $X; fi", id="bash-variable-command-after-keyword"),
    pytest.param("Bash", "/tmp/p v*.[p]y $X", id="bash-path-command"),
    pytest.param("PowerShell", "& $py v*.[p]y $x", id="ps-call-operator-variable"),
    pytest.param("PowerShell", "$out = python v*.[p]y $x", id="ps-assigned-runner"),
    pytest.param("PowerShell", "$out = cmd /c python v*.[p]y $x", id="ps-assigned-command"),
    pytest.param("PowerShell", "$sb.Invoke() v*.[p]y $x", id="ps-unlisted-method"),
    pytest.param("Bash", "ssh host python3 v*.[p]y $X", id="bash-runner-argument"),
    pytest.param("PowerShell", "% { python v*.[p]y $_ }", id="ps-block-runs-runner"),
    pytest.param("Bash", 'echo "$(python3 v*.[p]y $X)"', id="bash-substitution-in-text"),  # ADDED
    pytest.param("PowerShell", 'Write-Output "$(python v*.[p]y $x)"',
                 id="ps-subexpression-in-text"),  # ADDED
]


@pytest.mark.parametrize("tool,command", SHAPE_LIMITS + WHERE_SOMETHING_RUNS + [
    # Finding 4: a reversed range in a pattern extension is read as possibly Python.
    pytest.param("Bash", "python3 v*.[z-a]y $X", id="reversed-range-extension"),
])
def test_a_shape_outside_its_limits_or_a_run_pattern_is_refused(tool, command):
    assert refusal(tool, command) is not None


# --- review 4: where something runs, read more closely --------------------------

# Each has a pattern extension main's `.p` check does not read, so only the run
# answer refuses it, and main allows every one. Unmarked, a ROUTE: refused by
# 341d7b196, allowed by fix round 3. CONTROL: refused by fix round 3 too. ADDED:
# allowed by both. (Measured in-process against the three guards, 2026-12-01.)
RUNS_REVIEW_4 = [
    # Finding 1: a runner word a shell joins from quoted pieces (ROUTE).
    pytest.param("Bash", "pyth''on3 v*.[p]y $X", id="bash-runner-split-by-single-quotes"),
    pytest.param("Bash", 'pyth""on3 v*.[p]y $X', id="bash-runner-split-by-double-quotes"),
    pytest.param("Bash", "pyt\\hon3 v*.[p]y $X", id="bash-runner-split-by-backslash"),  # CONTROL
    pytest.param("Bash", "echo \"$(pyth''on3 v*.[p]y $X)\"", id="bash-split-runner-in-substitution"),  # ADDED
    pytest.param("PowerShell", "& pyth''on v*.[p]y $x", id="ps-runner-split-by-quotes"),
    # Finding 2: a text command whose words a later segment of the pipeline runs (ROUTE).
    pytest.param("Bash", "echo python3 v*.[p]y $X | sh", id="bash-text-piped-to-shell"),
    pytest.param("Bash", "echo $PY v*.[p]y $X | sh", id="bash-variable-text-piped-to-shell"),  # ADDED
    pytest.param("Bash", "echo $PY v*.[p]y $X | cat | bash", id="bash-text-piped-through-to-shell"),  # ADDED
    pytest.param("Bash", "printf '%s ' $PY v*.[p]y $X |\n sh", id="bash-text-piped-on-the-next-line"),  # ADDED
    pytest.param("PowerShell", 'Write-Output "python v*.[p]y $x" | iex',
                 id="ps-text-piped-to-expression"),
    pytest.param("PowerShell", 'Write-Output "$py v*.[p]y $x" | Invoke-Expression',
                 id="ps-variable-text-piped-to-expression"),  # ADDED
    # Finding 3: the runner carried by a wrapper's option (ROUTE).
    pytest.param("Bash", 'env -S "python3 -B" v*.[p]y $X', id="bash-wrapper-option-value"),
    pytest.param("Bash", "env -Spython3 v*.[p]y $X", id="bash-wrapper-option-glued-value"),  # ADDED
    pytest.param("Bash", "env --split-string=python3 v*.[p]y $X", id="bash-wrapper-long-option-value"),  # ADDED
    pytest.param("Bash", 'env -S "$PY -B" v*.[p]y $X', id="bash-wrapper-option-variable"),  # ADDED
    pytest.param("Bash", "exec -a name v*.[p]y $X", id="bash-wrapper-is-a-runner"),
    # Finding 4: a PowerShell string or variable piped to an expression runner, and a
    # static call on a type held in a variable (ROUTE).
    pytest.param("PowerShell", '"$py v*.[p]y $x" | Invoke-Expression',
                 id="ps-string-piped-to-expression"),
    pytest.param("PowerShell", '$py + " v*.[p]y $x" | iex', id="ps-variable-piped-to-expression"),
    pytest.param("PowerShell", '$line = "$py v*.[p]y $x" | iex', id="ps-assigned-pipeline"),
    pytest.param("PowerShell", "$t::Invoke() v*.[p]y $x", id="ps-static-call-on-a-variable-type"),
    pytest.param("PowerShell", "$t::Add() v*.[p]y $x", id="ps-static-call-named-like-a-text-method"),
    # Finding 5: quotes are tracked across the whole command.
    pytest.param("Bash", "echo 'a; echo b' \"$(python3 v*.[p]y $X)\"",
                 id="bash-separator-inside-single-quotes"),  # ADDED
    pytest.param("Bash", "echo $'a\\'' \"$(python3 v*.[p]y $X)\"", id="bash-escaped-quote-in-dollar-quotes"),  # ADDED
    pytest.param("Bash", "echo 'a' 'b $(python3 v*.[p]y $X)", id="bash-quote-never-closed"),  # ADDED
    # NITs: a dot-source glued to a variable, and branches that had no case.
    pytest.param("PowerShell", ".$tool v*.[p]y $x", id="ps-glued-dot-source"),  # ADDED
    pytest.param("Bash", ".$TOOL v*.[p]y $X", id="bash-glued-dot"),  # ADDED
    pytest.param("PowerShell", "$out=python v*.[p]y $x", id="ps-glued-assigned-runner"),  # CONTROL
    pytest.param("Bash", 'echo "$($PY v*.[p]y $X)"', id="bash-variable-command-in-substitution"),  # CONTROL
    pytest.param("PowerShell", "Write-Output (python v*.[p]y $x)", id="ps-parenthesis-runs-a-runner"),  # CONTROL
    pytest.param("PowerShell", "Write-Output { python v*.[p]y $x }", id="ps-brace-runs-a-runner"),  # CONTROL
    # Finding 6: an opened command is read from a bounded number of words. A command
    # word past them could not be read, and a runner word past them still counts.
    pytest.param("Bash", 'echo "$(' + "A=1 " * 40 + 'python3 v*.[p]y $X)"',
                 id="bash-command-word-past-the-words-read"),  # CONTROL
    pytest.param("Bash", 'echo "$(ssh host ' + "x " * 40 + 'python3 v*.[p]y $X)"',
                 id="bash-runner-past-the-words-read"),  # CONTROL
]


@pytest.mark.parametrize("tool,command", RUNS_REVIEW_4)
def test_a_run_the_fourth_review_found_is_refused(tool, command):
    assert refusal(tool, command) is not None


# Review 4: allowed before and after. Each differs from a refused case above in one
# thing: no pipe, a pipe to a command that runs nothing, a wrapper option that names
# a variable, a text method called with a dot, quotes that balance or never close.
ORDINARY_REVIEW_4 = [
    pytest.param("Bash", 'echo "**Done.** $NAME" | tee -a log.txt', id="text-piped-to-a-file-command"),
    pytest.param("Bash", 'echo "**Done.** $NAME"; python3 -V', id="text-before-a-separate-runner"),
    pytest.param("Bash", 'echo "**Done.** $NAME" && sh ./next', id="text-and-then-a-runner"),
    pytest.param("PowerShell", 'Write-Output "**Done.** $name" | Out-File log.txt',
                 id="ps-text-piped-to-a-file-command"),
    pytest.param("PowerShell", '"**Done.** $name" | Out-File log.txt', id="ps-string-piped-to-a-file"),
    pytest.param("PowerShell", '$msg = "**Done.** $name"; python -V', id="ps-string-before-a-runner"),
    pytest.param("Bash", 'env -u PYTHONPATH cp build/*.* "$DST"', id="wrapper-option-names-a-variable"),
    pytest.param("Bash", "# don't overwrite\ncp build/*.* \"$DST\"", id="apostrophe-in-a-comment"),
    pytest.param("Bash", 'echo "it\'s **Done.** $NAME"', id="apostrophe-inside-double-quotes"),
    pytest.param("PowerShell", '$list.Add("**Done.** $name")', id="ps-text-method-with-a-dot"),
]


@pytest.mark.parametrize("tool,command", ORDINARY_REVIEW_4)
def test_an_ordinary_command_the_fourth_review_fixes_must_keep_is_allowed(tool, command):
    assert refusal(tool, command) is None


# Finding 5, on the text as written alone (the quote-deleted reading would hide a
# quote-tracking fault): one answer for each segment. A quote that never closes hides
# the rest from this reading; `bash-quote-never-closed` above holds the other one.
@pytest.mark.parametrize("tool,text,expected", [
    pytest.param("Bash", "echo 'a; echo b' \"$(python3 x)\"", [False, True],
                 id="separator-inside-single-quotes"),
    pytest.param("Bash", "echo $'a\\'' \"$(python3 x)\"", [True], id="escaped-quote-in-dollar-quotes"),
    pytest.param("Bash", "echo \"a; echo b\" '$(python3 x)'", [False, False],
                 id="separator-inside-double-quotes"),
    pytest.param("Bash", "echo '$(python3 x)'", [False], id="substitution-inside-single-quotes"),
    pytest.param("Bash", "echo \\$'a\\' \"$(python3 x)\" 'b'", [True],
                 id="escaped-dollar-before-a-quote"),
    pytest.param("PowerShell", "Write-Output 'a; b' \"$(python x)\"", [False, True],
                 id="ps-separator-inside-single-quotes"),
    pytest.param("PowerShell", "Write-Output 'it''s $(python x)'", [False], id="ps-doubled-quote"),
])
def test_quotes_are_tracked_across_the_whole_command(tool, text, expected):
    assert scope_guard._runs_by_segment(text, tool) == expected  # pylint: disable=protected-access


# The pipeline rule on its own: only a text segment takes its answer from a later
# segment, and only across a pipe.
@pytest.mark.parametrize("tool,text,expected", [
    pytest.param("Bash", "echo a | sh", [True, True], id="text-to-shell"),
    pytest.param("Bash", "echo a | cat | sh", [True, False, True], id="text-through-to-shell"),
    pytest.param("Bash", "echo a |\n sh", [True, False, True], id="pipe-then-newline"),
    pytest.param("Bash", "echo a; sh", [False, True], id="semicolon"),
    pytest.param("Bash", "echo a && sh", [False, False, True], id="and-then"),
    pytest.param("Bash", "echo a | cat; sh", [False, False, True], id="pipeline-ends"),
    pytest.param("Bash", "ls a | sh", [False, True], id="not-a-text-command"),
    pytest.param("PowerShell", "$a | iex", [True, True], id="ps-value-to-expression"),
    pytest.param("PowerShell", '"a" | Out-File b', [False, False], id="ps-string-to-a-file"),
])
def test_a_text_segment_runs_when_a_later_segment_of_its_pipeline_runs(tool, text, expected):
    assert scope_guard._runs_by_segment(text, tool) == expected  # pylint: disable=protected-access


# Without a known shell (NIT: the branch had no case): a runner word anywhere, or a
# variable or path command word.
@pytest.mark.parametrize("text,expected", [
    pytest.param("echo python3", [True], id="runner-word-anywhere"),
    pytest.param("$TOOL a", [True], id="variable-command-word"),
    pytest.param("/tmp/tool a", [True], id="path-command-word"),
    pytest.param("echo a; ls b", [False, False], id="nothing-runs"),
])
def test_without_a_known_shell_a_runner_word_anywhere_runs(text, expected):
    assert scope_guard._runs_by_segment(text, None) == expected  # pylint: disable=protected-access


def test_a_run_answer_of_the_wrong_length_reads_every_segment_as_running():
    text = "cp v*.[p]y $X"

    assert scope_guard._wildcard_script_refusal(text, [False]) is None  # pylint: disable=protected-access
    assert scope_guard._wildcard_script_refusal(text, []) is not None  # pylint: disable=protected-access


@pytest.mark.parametrize("part,expected", [
    pytest.param("verify-trus[t].json", True, id="bracket"),
    pytest.param("verify-{trust,x}.json", True, id="brace"),
    pytest.param("*****q", True, id="many-stars"),
    pytest.param("****q", False, id="four-stars"),
    pytest.param("*.lock", True, id="lock-wildcard"),
    pytest.param("notes.html", False, id="another-file"),
])
def test_a_part_that_may_be_the_store_or_its_lock(part, expected):
    assert scope_guard._may_name_store(part) is expected  # pylint: disable=protected-access


# Finding 6: one reading is judged once, and a long line of openers stays well
# inside crew_hook's 15 s cap (the guard fails closed past it).
def test_a_command_with_no_continuation_is_judged_once(monkeypatch):
    seen = []
    monkeypatch.setattr(scope_guard, "_trust_reading_refusal",
                        lambda reading, *rest: seen.append((reading, rest[-1])))

    assert refusal("Bash", "ls docs") is None
    # Once for the cheap checks, once for the scans (CLDDEV-215 review 6), then once for the
    # paths held in variables (CLDDEV-319), once for their spelling (CLDDEV-321) and once for a folder
    # that nothing follows (CLDDEV-324).
    assert seen[:2] == [("ls docs", False), ("ls docs", True)]
    assert [(reading, type(deep)) for reading, deep in seen[2:]] == [
        ("ls docs", scope_guard.scope_data.Budget), ("ls docs", scope_guard.scope_spelled.Added),
        ("ls docs", scope_guard.scope_moves.Moved)]


@pytest.mark.wallclock
@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("opener", ["( ", "{ ", "$( ", "` ", "A=1 ( "])
def test_a_long_line_of_openers_is_judged_well_inside_the_guard_cap(tool, opener):
    # 16,000 since fix round 5: each word is cheaper to read, so 6,000 no longer took
    # 3 s with `_OPENED_WORDS` removed (10 s now, 0.1 s with it).
    _check_cost(tool, lambda size: "echo " + opener * (4000 * size) + "v*.[p]y $X")


# Historical seconds describe the regressions. The cap check now uses
# calibration units to catch constant slowdowns even when growth stays linear.
def _check_cost(tool, make, most=6.0, **unit):
    commands = {size: make(size) for size in (1, 4)}

    def run(size):
        return refusal(tool, commands[size])

    growth = cpu_growth(run)
    budget = cpu_budget(lambda: run(4), **unit)
    # Windows 2026-12-19 maxima: growth 6.55 for Bash quoted f(x) (6.0 in review,
    # budget 1.83 here).
    assert growth <= 8.0, growth
    assert budget <= most, budget
    return run(4)


# Review 5, finding 1: the openers above stand apart, one word each. Glued into one
# word, each one read the rest of the word again: 13 s for 40,000 of them.
@pytest.mark.wallclock
@pytest.mark.parametrize("tool,opener", [
    pytest.param("Bash", "(", id="bash-parentheses"),
    pytest.param("Bash", "$(", id="bash-substitutions"),
    pytest.param("Bash", "`", id="bash-backticks"),
    pytest.param("Bash", "{", id="bash-braces"),
    pytest.param("PowerShell", "(", id="ps-parentheses"),
    pytest.param("PowerShell", "$(", id="ps-subexpressions"),
    pytest.param("PowerShell", "{", id="ps-braces"),
])
def test_openers_glued_into_one_word_are_judged_well_inside_the_guard_cap(tool, opener):
    def make(size):
        return "echo " + opener * (10_000 * size // len(opener)) + " v*.[p]y $X"

    reason = _check_cost(tool, make)
    # What the glued openers start cannot be told, so the wildcard word is refused.
    assert reason is not None


def json_body(size):
    """At full size, about 157,000 characters of minified JSON, built here: one word, with
    12,000 braces that are openers once its quotes are deleted."""
    return json.dumps([{"id": i, "v": {"k": [i, {"z": i}]}} for i in range(1000 * size)],
                      separators=(",", ":"))


def quoted_json(size, before, quote, after):
    body = json_body(size)
    if quote == '"':
        body = body.replace('"', '\\"')
    return before + quote + body + quote + after


SINGLE = ("Bash", "curl -d ", "'", " $URL")
DOUBLE = ("Bash", "curl -d ", '"', " $URL")
PS_SINGLE = ("PowerShell", "Invoke-RestMethod -Body ", "'", " $u")
# `scan_units` for the double-quoted case. On GitHub's runners clean code reads 2.23 to 2.46, and 2.96 or
# more with four `sorted(reading)` calls in a thread or the slow pattern below planted. In `_check_cost`'s
# units clean code read 4.0 to 6.2 there and those faults from 5.3, so no limit told them apart (CLDDEV-322).
DOUBLE_UNITS = 2.6


# An ordinary upload of a large body: 15.3 s (Bash) and 15.9 s (PowerShell) before,
# past crew_hook's cap, so the guard refused it; 0.3 s before 1.3.208.
# The tests after this one see smaller faults in the lines run, the characters read and
# the time of each regex (CLDDEV-322).
@pytest.mark.wallclock
@pytest.mark.parametrize("tool,before,quote,after", [
    pytest.param(*SINGLE, id="bash-single-quoted-json"),
    pytest.param(*DOUBLE, id="bash-double-quoted-json"),
    pytest.param(*PS_SINGLE, id="ps-single-quoted-json"),
])
def test_a_large_quoted_json_body_is_allowed_well_inside_the_guard_cap(tool, before, quote, after):
    commands = {size: quoted_json(size, before, quote, after) for size in (1, 4)}
    if quote == "'":
        assert _check_cost(tool, commands.get) is None
        return
    assert cpu_growth(lambda size: refusal(tool, commands[size])) <= 8.0
    cost = scan_units(lambda: refusal(tool, commands[4]), commands[4])
    assert cost <= DOUBLE_UNITS, cost
    assert refusal(tool, commands[4]) is None


# Sorting runs no more lines of the guard and no regex, so only the cost shows it, and in another thread
# only a clock of the whole process does.
@pytest.mark.wallclock
def test_sorting_in_a_thread_is_seen_on_an_allowed_large_quoted_json_body(monkeypatch):
    command, judged = quoted_json(4, *DOUBLE[1:]), scope_guard._trust_reading_refusal  # pylint: disable=protected-access

    def slow(reading, *rest):
        thread = threading.Thread(target=lambda: [sorted(reading) for _ in range(4)])
        thread.start()
        thread.join()
        return judged(reading, *rest)

    monkeypatch.setattr(scope_guard, "_trust_reading_refusal", slow)
    cost = scan_units(lambda: refusal("Bash", command), command)
    assert cost > DOUBLE_UNITS, cost


# The slowest regex here reads 9 to 13 times slower than a plain one, and the pattern planted
# below 22 to 59 times (Python 3.11, 3.13 and 3.14 on Windows, 3.14 on Linux). It adds about
# 1 unit to a whole judgement that varies by as much.
@pytest.mark.wallclock
@pytest.mark.parametrize("shape", [
    pytest.param(SINGLE, id="bash-single-quoted-json"),
    pytest.param(DOUBLE, id="bash-double-quoted-json"),
    pytest.param(PS_SINGLE, id="ps-single-quoted-json"),
])
def test_no_regex_is_slow_on_an_allowed_large_quoted_json_body(shape, monkeypatch):
    command, limit = quoted_json(1, *shape[1:]), 20
    monkeypatch.setattr(scope_guard.scope_data, "_READING_SECONDS", 120.0)

    def slowest():
        return slowest_regex(lambda: refusal(shape[0], command), limit)

    rate, pattern = slowest()
    assert rate < limit, (rate, pattern)
    store = scope_guard._STORE_DIR_RE  # pylint: disable=protected-access
    monkeypatch.setattr(scope_guard, "_STORE_DIR_RE", re.compile(r"[^\n]{0,60}?" + store.pattern, store.flags))
    rate, pattern = slowest()
    assert rate > limit and pattern == scope_guard._STORE_DIR_RE.pattern  # pylint: disable=protected-access


def _json_work(monkeypatch, tool, *shape):
    """The lines run and the characters regexes read, for each character of an allowed command.
    The guard's own time limit is out of the way: it would end the work early on a busy machine."""
    command, reasons = quoted_json(1, *shape), []
    with monkeypatch.context() as patch:
        patch.setattr(scope_guard.scope_data, "_READING_SECONDS", 120.0)
        work = guard_work(lambda: reasons.append(refusal(tool, command)))
    assert reasons == [None, None]
    return [count / len(command) for count in work]


# Measured 10.7, 20.3 and 10.7 lines, 148.7, 144.6 and 119.2 characters: the same on Python
# 3.11, 3.13 and 3.14, and within 1 character on Linux. The limits leave about 10%.
# "allow" in the names of these tests keeps every reading on (`_older_trust_rules_alone`).
JSON_WORK = [
    pytest.param(SINGLE, 11.8, 163, id="bash-single-quoted-json"),
    pytest.param(DOUBLE, 22.4, 159, id="bash-double-quoted-json"),
    pytest.param(PS_SINGLE, 11.8, 131, id="ps-single-quoted-json"),
]


@pytest.mark.parametrize("shape,most_lines,most_reads", JSON_WORK)
def test_a_large_quoted_json_body_is_allowed_with_no_more_work_than_it_was(
        shape, most_lines, most_reads, monkeypatch):
    lines, reads = _json_work(monkeypatch, *shape)
    assert lines <= most_lines and reads <= most_reads, (lines, reads)


@pytest.mark.parametrize("shape,most_lines,most_reads", JSON_WORK)
def test_more_work_on_an_allowed_large_quoted_json_body_is_seen(shape, most_lines, most_reads, monkeypatch):
    openers, judged = scope_guard._openers, scope_guard._trust_reading_refusal  # pylint: disable=protected-access
    with monkeypatch.context() as patch:  # the openers found twice: more lines
        patch.setattr(scope_guard, "_openers", lambda *args: (openers(*args), openers(*args))[1])
        assert _json_work(monkeypatch, *shape)[0] > most_lines
    with monkeypatch.context() as patch:  # four more regex passes over each reading: no more lines
        patch.setattr(scope_guard, "_trust_reading_refusal", lambda reading, *rest: (
            [re.sub(r"[\"']", "", reading) for _ in range(4)] and judged(reading, *rest)))
        assert _json_work(monkeypatch, *shape)[1] > most_reads
    with monkeypatch.context() as patch:  # the 15 s fault
        patch.setattr(scope_guard, "_OPENED_HEAD", 10**9)
        patch.setattr(scope_guard, "_OPENED_CHARS", 10**12)
        assert _json_work(monkeypatch, *shape)[1] > 10 * most_reads


@pytest.mark.wallclock
@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_a_large_quoted_word_of_calls_is_allowed_well_inside_the_guard_cap(tool):
    def make(size):
        return "echo '" + "f(x)" * (7500 * size) + "'"

    reason = _check_cost(tool, make)
    assert reason is None


# Every opener asks whether the same following words are runners, and `_is_runner`
# works each word out once. Counted, not timed: since review 6 the openers of a
# reading stop at `_OPENED_CHARS`, so the timed test below passes without the memo.
@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_a_word_is_worked_out_as_a_runner_once_for_all_openers(tool, monkeypatch):
    asked = []
    basename = scope_guard._basename  # pylint: disable=protected-access
    monkeypatch.setattr(scope_guard, "_RUNNER_WORDS", {})
    monkeypatch.setattr(scope_guard, "_basename", lambda token: asked.append(token) or basename(token))

    runs = scope_guard._runs_by_segment("echo ( ( ( ( zzword zzword", tool)  # pylint: disable=protected-access

    assert runs == [False]
    assert asked.count("zzword") == 1


# Words just inside `_OPENED_HEAD`, each full of openers, and every opener asking
# about the same 32 following words (fix round 5 called this the worst case).
@pytest.mark.wallclock
@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_words_full_of_openers_are_judged_well_inside_the_guard_cap(tool):
    def make(size):
        return ("(a" * 128 + " ") * (40 * size)

    _check_cost(tool, make)


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_a_word_too_long_to_read_after_an_opener_counts_as_a_run(tool):
    # 256 is `_OPENED_HEAD`, written out: a test sized by the constant would build a
    # word as long as a mutation makes it.
    read, unread = "echo x(" + "a" * 256, "echo x(" + "a" * 257

    assert scope_guard._runs_by_segment(read, tool) == [False]  # pylint: disable=protected-access
    assert scope_guard._runs_by_segment(unread, tool) == [True]  # pylint: disable=protected-access
    assert refusal(tool, read + " v*.[p]y $X") is None
    assert refusal(tool, unread + " v*.[p]y $X") is not None


def test_only_a_possible_config_path_needs_an_assembly_scan(monkeypatch, tmp_path):
    scans = []
    lookups = []
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path",
                        lambda: lookups.append(True))
    monkeypatch.setattr(scope_guard, "_assembled_config_named",
                        lambda text, nearby: scans.append(text))
    command = "echo " + ("(A=" * 85 + " ") * 31 + "a" * 150_000
    scope_guard._machine_config_named(command, str(tmp_path))
    assert not scans
    assert not lookups
    scope_guard._machine_config_named(command + " ~/.claude/crew/*", str(tmp_path))
    assert len(scans) == 1
    assert len(lookups) == 1


# Review 6, finding 2: 31 words of 256 glued brackets hold 7,936 openers, and every
# one of them reads the same 32 following words. One plain word of 150,000
# characters among those was read once for each: 22.5 s in both shells, and past
# 120 s for a PowerShell variable word. Now the openers of one reading read 500,000
# characters of words between them; past that the opener's segment counts as a run,
# so the wildcard word is refused.
@pytest.mark.wallclock
@pytest.mark.parametrize("tool,word", [
    pytest.param("Bash", "a" * 150_000, id="bash-plain-word"),
    pytest.param("PowerShell", "a" * 150_000, id="ps-plain-word"),
    pytest.param("PowerShell", "$" + "a" * 150_000, id="ps-variable-word"),
    pytest.param("PowerShell", "$a" + ".b" * 75_000, id="ps-member-chain-word"),
    pytest.param("Bash", "A=" + "a" * 150_000, id="bash-assignment-word"),
])
def test_glued_openers_before_one_long_word_are_judged_well_inside_the_guard_cap(tool, word):
    def make(size):
        return "echo " + ("(" * (64 * size) + " ") * 31 + word[:len(word) * size // 4] + " v*.[p]y $X"

    # The member chain is one regex group repeated 75,000 times. In its own unit it works out at 1.4
    # to 2.8 on seven kinds of CI machine (CLDDEV-315), so its limit is lower than the others'.
    deep = {"most": 4.0, "unit": deep_match_calibration} if ".b" in word else {}
    reason = _check_cost(tool, make, **deep)
    assert reason is not None


# The same openers with a head each (`(A=(A=`), so no two of them read the same
# words, and the same shape repeated in ten segments of one line (14.6 s before).
@pytest.mark.wallclock
@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("opener,count,length,segments", [
    pytest.param("(A=", 85, 150_000, 1, id="a-head-each"),
    pytest.param("(", 256, 7000, 10, id="ten-segments"),
])
def test_glued_openers_in_other_shapes_are_judged_well_inside_the_guard_cap(
        tool, opener, count, length, segments):
    def make(size):
        heads = (opener * (count * size // 4) + " ") * 31
        segment = "echo " + heads + "a" * (length * size // 4) + " v*.[p]y $X"
        return " ; ".join([segment] * segments)

    reason = _check_cost(tool, make)
    assert reason is not None


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_an_opener_past_what_a_reading_may_read_counts_as_a_run(tool):
    # 500,000 is `_OPENED_CHARS`, written out (32 openers, each reading the one long
    # word): a test sized by the constant would build what a mutation makes it.
    read = "echo " + "( " * 32 + "a" * 15_625
    unread = "echo " + "( " * 32 + "a" * 15_626

    assert scope_guard._runs_by_segment(read, tool) == [False]  # pylint: disable=protected-access
    assert scope_guard._runs_by_segment(unread, tool) == [True]  # pylint: disable=protected-access
    # The two words after the long one are read by most of the openers too, so the
    # allowed command has a shorter long word.
    assert refusal(tool, "echo " + "( " * 32 + "a" * 15_000 + " v*.[p]y $X") is None
    assert refusal(tool, unread + " v*.[p]y $X") is not None


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_what_openers_may_read_is_counted_over_every_segment_of_a_reading(tool):
    # Each segment's 32 openers read 32 x 8,000 = 256,000 characters: one segment is
    # inside the 500,000, the second of two is past it, and a segment with no opener
    # is read as before.
    segment = "echo " + "( " * 32 + "a" * 8_000

    assert scope_guard._runs_by_segment(segment, tool) == [False]  # pylint: disable=protected-access
    assert scope_guard._runs_by_segment(  # pylint: disable=protected-access
        segment + " ; " + segment + " ; echo x", tool) == [False, True, False]
    assert refusal(tool, segment + " v*.[p]y $X ; " + segment) is None
    assert refusal(tool, segment + " ; " + segment + " v*.[p]y $X") is not None


# Review 5, finding 2: a variable followed by a long run of `::name` and no call was
# read once from every `::`: 4.7 s for 15,000 characters and 18.4 s for 30,000.
@pytest.mark.wallclock
@pytest.mark.parametrize("length", [15_000, 30_000])
@pytest.mark.parametrize("front", ["", "( "], ids=["command-word", "after-an-opener"])
def test_a_long_static_call_chain_is_judged_well_inside_the_guard_cap(front, length):
    def make(size):
        return front + "$a" + "::b" * (length * size // 12) + " v*.[p]y $X"

    _check_cost("PowerShell", make)


@pytest.mark.parametrize("word,expected", [
    pytest.param("$t::Run(", ("::", "Run"), id="static-call"),
    pytest.param("$script:t::a::Run(", ("::", "Run"), id="static-call-after-static-members"),
    pytest.param("$sb.AppendLine(", (".", "AppendLine"), id="method"),
    pytest.param("[void]$sb.Rows[0].Add(", (".", "Add"), id="method-after-a-cast-and-an-index"),
    pytest.param("$a.b::c::Run(", ("::", "Run"), id="static-call-after-a-member"),
    pytest.param("$a[0]::b.Run(", (".", "Run"), id="method-after-an-index-and-a-static-member"),
    pytest.param("$a::b::c", None, id="no-call"),
    pytest.param("$a:b(", None, id="one-colon"),
])
def test_a_powershell_method_word_reads_the_same_as_before_review_5(word, expected):
    match = scope_guard._PS_METHOD_RE.match(word)  # pylint: disable=protected-access

    assert (match.groups() if match else None) == expected


# --- CLDDEV-356: two proofs in front of the wildcard rule ---------------------

_PARSER = "[System.Management.Automation.Language.Parser]::ParseFile("
_PARSE = "[void]" + _PARSER + "(Resolve-Path $f).Path,[ref]$t,[ref]$e)"
_BARE_PARSE = "[void]" + _PARSER + "$f,[ref]$t,[ref]$e)"
_LISTING = ("$all = Get-CimInstance Win32_Process; $ids = @{}; $all | ForEach-Object { "
            "$ids[[int]$_.ProcessId] = $_.Name }; $all | Where-Object { $_.Name -match '^(bash|python|pwsh)$' } "
            '| ForEach-Object { "{0} ppid={1} {2} {3}" -f $_.ProcessId, $_.ParentProcessId, '
            "$ids[[int]$_.ParentProcessId], $_.CreationDate }")

# Refused before CLDDEV-356. PowerShell text that only reads.
READS_ONLY = [
    pytest.param("$ids[$_.ParentProcessId] $_.Name", id="indexed-by-a-property"),
    pytest.param("$q | % { $ids[$_.ParentProcessId] $_.Name }", id="in-a-block"),
    pytest.param("$seen[$_.ProcessId]=1; $seen[[int]$_.ProcessId] $x", id="assigned-and-read"),
    pytest.param(_LISTING, id="process-listing"),
    pytest.param('foreach ($p in $q) { if (-not $seen[$p.Pid]) { "x $($seen[$p.Pid]) $p" } }', id="statement-words"),
]

# Refused before CLDDEV-356. The parse expression, which only parses.
PARSES_ONLY = [
    pytest.param("Bash", "pwsh -NoProfile -Command 'foreach ($f in \"a.ps1\",\"b.ps1\") { $t=$null;$e=$null; "
                 + _PARSE + '; "$f $($e.Count)" }\'', id="bash-loop"),
    pytest.param("Bash", "pwsh -NoProfile -Command '$n=0; foreach($f in git ls-files \"*.ps1\"){$a="
                 + _PARSER + "(Resolve-Path $f).Path,[ref]$null,[ref]$null)}'", id="bash-assigned"),
    pytest.param("Bash", 'pwsh -NoProfile -Command "\\$t=\\$null;\\$e=\\$null;[void]' + _PARSER
                 + "(Resolve-Path '$f'),[ref]\\$t,[ref]\\$e); 'n ' + \\$e.Count\"", id="bash-escaped-dollars"),
    pytest.param("PowerShell", "pwsh -NoProfile -File scripts/check.ps1; $bad=0; foreach($f in git ls-files "
                 "'*.ps1' '*.psm1'){$e=$null;[void]" + _PARSER + "(Resolve-Path $f).Path,[ref]$null,[ref]$e); "
                 'if($e){$bad++; $e}}; "files: $bad"', id="ps-loop-beside-a-script-run"),
]


@pytest.mark.parametrize("command", READS_ONLY)
def test_powershell_text_that_only_reads_is_allowed(command):
    assert refusal("PowerShell", command) is None


@pytest.mark.parametrize("tool,command", PARSES_ONLY)
def test_the_parse_expression_is_a_plain_word(tool, command):
    assert refusal(tool, command) is None


# Refused before and after, in both shells.
_NOT_PYTHON_NAMES = ["*.pr*", "*.patch", "*.pdf", "*.pth", "v*.psm1", "*.properties", "*.p1", "*.p_y",
                     "*.p-y", "a[0].patch"]
_SCRIPT_NAMES = ["*.py", "*.pyw", "*.p*", "*.p?", "*.p[y]", '*.P"y"', "*.p\\y", "*.p{y,x}", "*.p$e",
                 "v*.*", "v*.p''y"]
STILL_REFUSED = [pytest.param("python *.pr* $v", id="the-design-flip")] + [
    f"python {name} $v" for name in _NOT_PYTHON_NAMES[1:] + _SCRIPT_NAMES] + [
    "./*.patch $v", ". *.patch $v", "*.patch $v", "$PY *.pr* $v", "strace $PY v*.pdf $v",
    'set -- *.pr* $v; python "$@"', 'A=(*.patch $v); python "${A[@]}"', "for f in *.patch $v; do python $f; done",
    "echo *.patch $v | xargs python", "ls *.pr[a] $v | xargs python",
    "perl -e 'exec @ARGV' *.pr* $v", "coverage run *.pr* $v", "ipython *.pr* $v", "make -f *.pr* $v",
    "python -c \"x;y(glob.glob('v*.pr')[0])\" $v",
    "git diff --stat '*.psm1' $b", "ls a[0].patch $x",
]

NOT_PROVEN = [
    "& *.pr* $v", ". *.pr* $v", "python $x[$_.Pr] $v", "strace $py ($x[$_.Pr]) $v", '& "$x[$_.Pr]" $v',
    "$x = python *.pr* $v", "$x=(python *.py $v)", "@(python *.py $v)", "if (python *.py $v) { 1 }",
    "do { python *.py $v } while (1)", "return python *.pr* $v", "foreach ($a in python *.pr* $v) { $a }",
    "$q | % python *.py $v", pytest.param("$q | % Invoke *.pr* $v", id="block-command-without-a-block"),
    "$q | sort { python *.py $v }", '"a $(1; python *.py $v) b"',
    pytest.param('"a $(1; python *.pr* $v) b"', id="command-in-a-string"), '"$("$(python *.py $v)")"',
    '"it\'s"; python *.py $v; "it\'s"', '"a`"; python *.py $v; "`""', "7z *.py $v", "7z *.pr* $v",
    "0$a *.pr* $v", "$function:select={ $a }; select *.py $v", "$function:select={ $a }; select *.pr* $v",
    "$o.$m( *.py, $v )", "sal x python; x *.py $v", "$q > *.py $v", "$q > *.pr* $v",
    # One rule of A each, with no `.py` to refuse it.
    "${a\"}\" ; python *.pr* $v ; \"\"",
    '"${a"}" ; python *.pr* $v ; "b"',
    pytest.param('{"${a"}"; python *.pr* $v; "{""}', id="quote-in-a-braced-name"),
    pytest.param('"a\u201d ; python *.pr* $v ; \u201cb"', id="curly-quote"),
    pytest.param("$a\rpython *.pr* $v", id="lone-carriage-return"),
    pytest.param('$alias:select="x"; select *.pr* $v', id="drive-variable"),
    pytest.param('Write-Output --% "\npython *.pr* $v\n"', id="stop-parsing"),
    "# '\npython *.pr* $v\n'", "<# \" #> python *.pr* $v",
    "@'\n'\n'@; python *.pr* $v; '", "[IO.File]::Delete($v); select *.pr* $v",
    "$t::Add($v); select *.pr* $v", "$a.Run($v); select *.pr* $v", "$a.Add[int]($v); select *.pr* $v",
    "$q | ? $sb *.pr* $v", "$q | % { $a }, $sb; select *.pr* $v", "else { select *.pr* $v }",
    "$a = foreach ($b in $c) { select *.pr* $v }", "select *.pr* $v (", "select *.pr* $v }",
    "function f { select *.pr* $v }", "$env:a; select *.pr* $v",
]

_ASSIGNED = "$a=" + _PARSER + "(Resolve-Path $f),[ref]$t,[ref]$e)"
PARSE_NOT_PROVEN = [
    _PARSE + "; python *.py $v", _PARSE + "; & *.pr* $v",
    'pwsh -Command "[void]' + _PARSER + '(Resolve-Path *.py),[ref]$t,[ref]$e)" $v',
    'python "' + _BARE_PARSE + '" $v',
    'pwsh -Command "' + _ASSIGNED + '; $a.GetScriptBlock().Invoke($v)"',
    pytest.param('pwsh -Command "' + _ASSIGNED + '.EndBlock"', id="parse-then-a-member"),
]


def _both_shells(rows):
    """Each row in both shells, but one: PowerShell read it as text, and allowed it, before CLDDEV-356."""
    named = [row if hasattr(row, "values") else pytest.param(row, id=row) for row in rows]
    return [pytest.param(row.values[0], tool, id=f"{row.id}-{tool}") for row in named
            for tool in ("Bash", "PowerShell")
            if (tool, row.values[0]) != ("PowerShell", "echo *.patch $v | xargs python")]


@pytest.mark.parametrize("command,tool", _both_shells(STILL_REFUSED + NOT_PROVEN + PARSE_NOT_PROVEN))
def test_what_neither_proof_covers_stays_refused(command, tool):
    assert refusal(tool, command) is not None


def test_past_the_text_limit_neither_proof_is_tried():
    long = "; $a" * (scope_guard.scope_data.TEXT_ONLY_LIMIT // 4)
    assert refusal("PowerShell", "$ids[$_.ParentProcessId] $_.Name" + long) is not None
    assert scope_guard.scope_data.without_parse_call(_BARE_PARSE + long) == _BARE_PARSE + long


# The parser check of `only_reads`: PowerShell's own parser reads what it accepted. Nothing is invoked.
_ORACLE = r"""param([string]$In)
$ok = 'get-ciminstance','get-process','select-object','select','sort-object','sort','group-object','group',
  'measure-object','format-table','ft','format-list','fl','out-string','write-output','write-host','get-date',
  'start-sleep','?','%','where-object','foreach-object','foreach'
$methods = 'substring','tostring','touniversaltime','tolocaltime','containskey','contains','startswith',
  'endswith','add','min','max','round','trim','replace','split','indexof'
$clean = 0
foreach ($text in ([IO.File]::ReadAllText($In) | ConvertFrom-Json)) {
    $t = $null; $e = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseInput($text, [ref]$t, [ref]$e)
    if ($e.Count) { continue }
    $clean++
    foreach ($n in $ast.FindAll({ $true }, $true)) {
        $why = $null
        if ($n -is [System.Management.Automation.Language.CommandAst]) {
            $name = $n.GetCommandName()
            if ($null -eq $name -or $ok -notcontains $name -or "$($n.InvocationOperator)" -ne 'Unknown') {
                $why = "command $name"
            } elseif ($name -in '?', '%', 'foreach', 'where-object', 'foreach-object') {
                $first = $n.CommandElements | Select-Object -Skip 1 -First 1
                if ($first -isnot [System.Management.Automation.Language.ScriptBlockExpressionAst]) {
                    $why = "block command $name"
                }
            }
        }
        elseif ($n -is [System.Management.Automation.Language.InvokeMemberExpressionAst]) {
            if ("$($n.Member)" -notin $methods) { $why = "method $($n.Member)" }
        }
        elseif ($n -is [System.Management.Automation.Language.FunctionDefinitionAst]) { $why = 'function' }
        elseif ($n -is [System.Management.Automation.Language.FileRedirectionAst]) { $why = 'redirect' }
        if ($why) { "BAD $why :: $($text | ConvertTo-Json)"; break }
    }
}
"CLEAN $clean"
"""
_ATOMS = [
    "python", "*.pr*", "$v", "$x[$_.Pr]", "(", ")", "{", "}", "|", ";", '"', "'", "$(", '"$(', ')"', "=", "$a=",
    ",", "%", "?", "foreach", "foreach (", "$a in", "if (", "return", "in", "&", ".", "-not", "-f", "`", "\n",
    "\r", "@(", "@{", "a=", "7z", "1", "'x'", '"y"', "$q", ".Name", ".ToString(", "::", "[int]", "[math]::Round(",
    ".Invoke(", "select", "sort", "group", "else", "do", "while (", "#", "@'", "'@", "<", ">", "..", "+", "x",
    "measure", "write-output", "${a}", "$a:b", "\\", "--%", "!", "throw", "[x]", "-x", ":", "*", "try",
    "catch", "0", "$", "@", "\u201d",
]
_SEEDS = [
    "$q | % { $ids[$_.ParentProcessId] }", '"$($a.Name) *.pr $v"', "foreach ($a in $b) { $c[$a.Pid]=1 }",
    'if (-not $a[$b.Pid]) { "x $($b.Name)" }', "$a = Get-Process | sort { $_.Name } | select -First 3",
    "$a=@{}; $b | ? { $_.Name -match 'python' } | % { \"{0} {1}\" -f $_.Pid, $a[$_.Ppid] }",
]


def _accepted_texts(tries=60_000):
    rng, kept = random.Random(20261228), set()
    pieces = re.compile(r"\s+|\w+|.", re.S)
    for _ in range(tries):
        if rng.random() < .5:
            text = " ".join(rng.choice(_ATOMS) for _ in range(rng.randint(1, 7)))
        else:
            parts = pieces.findall(rng.choice(_SEEDS))
            for _ in range(rng.randint(1, 3)):
                at = rng.randrange(len(parts) + 1)
                if rng.random() < .3 and at < len(parts):
                    del parts[at]
                else:
                    parts.insert(at, rng.choice(["", " "]) + rng.choice(_ATOMS) + rng.choice(["", " "]))
            text = "".join(parts)
        if scope_guard.scope_data.only_reads(text):
            kept.add(text)
    return sorted(kept)


def test_powershells_parser_finds_nothing_unlisted_in_what_the_proof_accepts(tmp_path):
    shell = shutil.which("pwsh") or shutil.which("powershell")
    if not shell:
        pytest.skip("not run: no PowerShell on this machine")
    texts = _accepted_texts()
    assert len(texts) > 500, len(texts)
    script, data = tmp_path / "oracle.ps1", tmp_path / "texts.json"
    script.write_text(_ORACLE, encoding="utf-8")
    data.write_text(json.dumps(texts), encoding="utf-8")
    done = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                           str(script), "-In", str(data)], capture_output=True, text=True, timeout=600, check=False)
    lines = done.stdout.splitlines()
    assert done.returncode == 0 and lines and lines[-1].startswith("CLEAN "), done.stdout + done.stderr
    assert int(lines[-1].split()[1]) > 100, lines[-1]
    assert not [line for line in lines if line.startswith("BAD ")], lines[:20]


# --- errors: a pattern or a trust check that raises refuses (finding 4) --------

def test_a_pattern_fnmatch_cannot_read_may_name_python(monkeypatch):
    def broken(_name, _pattern):
        raise re.error("bad character range")
    monkeypatch.setattr(scope_guard.fnmatch, "fnmatchcase", broken)

    assert scope_guard._may_name_python("v*.[p]y") is True  # pylint: disable=protected-access


def test_an_error_in_the_trust_check_refuses_with_scope_off(tmp_path, monkeypatch, capsys):
    repo = make_repo(tmp_path, mode="off")
    payload = {"tool_name": "Bash", "cwd": str(repo), "tool_input": {"command": "ls"}}

    def broken(_data):
        raise RuntimeError("forced")
    monkeypatch.setattr(scope_guard, "trust_refusal", broken)
    monkeypatch.setattr(scope_guard, "_store_held", lambda _data: None)
    monkeypatch.setattr(scope_guard, "_read_payload", lambda: payload)
    # `main` turns git memoising on for the process; put it back after this test.
    monkeypatch.setattr(scope_guard.crew_ticket, "_GIT_MEMO", scope_guard.crew_ticket._GIT_MEMO)  # pylint: disable=protected-access

    code = scope_guard.main()

    assert (code, "SCOPE GUARD" in capsys.readouterr().err) == (2, True)
