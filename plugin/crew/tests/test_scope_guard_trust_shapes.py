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
"""
import re

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard
from scope_fixtures import make_repo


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
