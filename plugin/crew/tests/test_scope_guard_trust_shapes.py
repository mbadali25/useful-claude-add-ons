"""scope_guard's narrow file-command rule and its wildcard rule (crew 1.3.208,
the fixes after the independent review of PR #818).

Every case calls `scope_guard.trust_refusal` in-process. For a shell payload
that only reads the command text: nothing here starts a hook, runs a command or
opens a trust store. `test_scope_guard_trust.py` drives the hook itself.

Cases are grouped by what they prove. A ROUTE was allowed (or, for an ordinary
example, refused) by the reviewed head and is changed by the fix. A CONTROL has
the same verdict before and after, and holds a check in place.
"""
import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard


def refusal(tool, command):
    return scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"command": command}})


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


@pytest.mark.parametrize("tool,command", NAME_ROUTES + NAME_CONTROLS + NAME_DRAFT_CASES)
def test_a_trust_name_outside_the_narrow_file_command_rule_is_refused(tool, command):
    assert refusal(tool, command) is not None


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
    pytest.param("Bash", "cat *.py.bak $X", id="file-command-py-bak"),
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
    pytest.param("Bash", "ls *.py $X", id="file-command-py"),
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

# Refused on main and allowed by the reviewed head: the property shapes.
PROPERTY_SHAPES = [
    pytest.param("PowerShell", "foreach($n in $issues){ Add-Row $n.key "
                 f"{_PROPERTY} $n.fields.status.name }}", id="ps-cast-property"),
    pytest.param("PowerShell", "function Add-Row($k,$p,$s){ $rows.Add($k) }\n"
                 f"foreach($n in $issues){{ Add-Row $n.key {_PROPERTY} $n.fields.status.name }}",
                 id="ps-cast-property-after-a-function"),
    pytest.param("PowerShell", "foreach ($r in $rows) { Add-Content jira.md "
                 f'("- [{{0}}] {{1}}" -f {_INDEXED}, $r.key) }}', id="ps-indexed-property"),
    pytest.param("PowerShell", f'$rows | ForEach-Object {{ "- **{_PRIORITY}** $($_.key)" }}',
                 id="ps-bold-property"),
    pytest.param("Bash", f'$rows | ForEach-Object {{ "- **{_PRIORITY}** $($_.key)" }}',
                 id="bash-reading-of-bold-property"),
]


@pytest.mark.parametrize("tool,command", ORDINARY + PROPERTY_SHAPES + [
    pytest.param("PowerShell", "Write-Output *.py `hello`", id="ps-backtick-escape"),
])
def test_an_ordinary_command_near_the_wildcard_rule_is_allowed(tool, command):
    assert refusal(tool, command) is None
