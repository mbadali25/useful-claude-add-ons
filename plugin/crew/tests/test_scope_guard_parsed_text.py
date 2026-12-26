"""scope_guard: text PowerShell's parser read from a file may not be run (CLDDEV-306).

`[...Parser]::ParseFile($f, ...)` returns a syntax tree that holds the file's text. The
wildcard-script rule refused it being run only by accident: it needs a word that starts
with the variable, so `ParseFile( $f` was refused and `ParseFile($f` was not. Every case
here is spelled without a blank after the bracket unless its id says otherwise.

Every case calls `scope_guard.trust_refusal` in-process: it reads the command text and
starts nothing.
"""
import random

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard
from complexity import cpu_units

_PARSER = "[System.Management.Automation.Language.Parser]"
_FILE = _PARSER + "::ParseFile($f,[ref]$t,[ref]$e)"
_SPACED = _PARSER + "::ParseFile($f, [ref]$t, [ref]$e)"
_LITERAL = _PARSER + "::ParseFile('x.ps1',[ref]$t,[ref]$e)"


def refusal(tool, command):
    return scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"command": command}})


# The ticket's three ways, for each spelling of the call.
TICKET = []
for _call, _name in ((_FILE, "no-blank"), (_SPACED, "blank-between-arguments"),
                     (_LITERAL, "literal-path"),
                     (_FILE.replace("ParseFile", "ParseInput"), "parse-input"),
                     (_FILE.replace("ParseFile", "parsefile"), "lower-case"),
                     (_FILE.replace("::ParseFile", " :: ParseFile "), "blanks-around-the-member"),
                     (_FILE.replace("ParseFile", "'ParseFile'"), "quoted-member"),
                     (_FILE.replace("ParseFile", "Parse`File"), "backtick-member"),
                     (_FILE.replace(_PARSER, "[Parser]"), "using-namespace"),
                     (_FILE.replace(_PARSER, "$p"), "type-in-a-variable")):
    TICKET += [
        ("PowerShell", f"{_call}.Extent.Text | iex", f"piped-{_name}"),
        ("PowerShell", f"python ({_call}.Extent.Text) $v", f"operand-{_name}"),
        ("PowerShell", f"pwsh -c ({_call}.Extent.Text)", f"pwsh-operand-{_name}"),
    ]
TICKET += [
    ("Bash", f"pwsh -c '{_FILE}.GetScriptBlock().Invoke()'", "bash-script-block"),
    ("Bash", f"pwsh -c '{_SPACED}.GetScriptBlock().Invoke()'", "bash-script-block-spaced"),
    ("PowerShell", f"pwsh -c '{_FILE}.GetScriptBlock().Invoke()'", "ps-script-block"),
]

NEIGHBOURS = [
    # -- an expression runner, in front, behind, or on a later statement
    ("PowerShell", f"iex {_FILE}", "iex-in-front"),
    ("PowerShell", f"iex({_FILE}.Extent.Text)", "iex-glued"),
    ("PowerShell", f"Invoke-Expression -Command ({_FILE}.Extent.Text)", "invoke-expression"),
    ("PowerShell", f"i''ex ({_FILE}.Extent.Text)", "iex-split-by-quotes"),
    ("PowerShell", f"& 'iex' ({_FILE}.Extent.Text)", "iex-called"),
    ("PowerShell", f"{_FILE} | iex", "tree-piped-whole"),
    ("PowerShell", f"{_FILE}.Extent.Text |\niex", "newline-after-the-pipe"),
    ("PowerShell", f"{_FILE}.Extent.Text\n| iex", "newline-before-the-pipe"),
    ("PowerShell", f"{_FILE}.Extent.Text | % {{ iex $_ }}", "iex-in-a-block"),
    ("PowerShell", f"$a={_FILE}; iex $a.Extent.Text", "variable-iex"),
    ("PowerShell", f"$a={_FILE}\n$b=$a.FindAll({{$true}},$true)\nforeach($n in $b){{ iex $n.Extent.Text }}",
     "function-loader"),
    # -- a script block made from the tree or its text
    ("PowerShell", f"& {_FILE}.GetScriptBlock()", "called-block"),
    ("PowerShell", f"$a={_FILE}; . $a.GetScriptBlock()", "dot-sourced-block"),
    ("PowerShell", f"& ([scriptblock]::Create({_FILE}.Extent.Text))", "block-create"),
    ("PowerShell", f"$ExecutionContext.InvokeCommand.InvokeScript({_FILE}.Extent.Text)", "invoke-script"),
    ("PowerShell", f"$ExecutionContext.InvokeCommand.NewScriptBlock({_FILE}.Extent.Text)", "new-block"),
    # -- another program
    ("PowerShell", f"{_FILE}.Extent.Text | python", "piped-to-python"),
    ("PowerShell", f"{_FILE}.Extent.Text | python -", "piped-to-python-dash"),
    ("PowerShell", f"{_FILE}.Extent.Text | Select-Object -First 1 | sh", "piped-through-a-stage"),
    ("PowerShell", f"{_FILE}.Extent.Text | & $x", "piped-to-a-variable"),
    ("PowerShell", f"{_FILE}.Extent.Text | C:\\x\\py.exe", "piped-to-a-path"),
    ("PowerShell", f"{_FILE}.Extent.Text | % {{ python -c $_ }}", "piped-to-a-block"),
    ("PowerShell", f"{_FILE}.Extent.Text | % {{ $q=$_; python -c $q }}", "piped-to-a-block-variable"),
    ("PowerShell", f"python -c {_FILE}.Extent.Text", "python-c"),
    ("PowerShell", f"python -c \"$({_FILE}.Extent.Text)\"", "python-c-substitution"),
    ("PowerShell", f"& $py ({_FILE}.Extent.Text)", "variable-runner"),
    ("PowerShell", f"& C:\\x\\py.exe ({_FILE}.Extent.Text)", "path-runner"),
    ("PowerShell", f"C:\\x\\tool.exe ({_FILE}.Extent.Text)", "path-operand"),
    ("PowerShell", f"$r = python ({_FILE}.Extent.Text)", "assigned-runner"),
    ("PowerShell", f"if ($x) {{ python ({_FILE}.Extent.Text) }}", "runner-in-a-block"),
    ("PowerShell", f"sudo python ({_FILE}.Extent.Text)", "wrapped-runner"),
    ("PowerShell", f"$a={_FILE}; python -c $a.Extent.Text", "variable-python"),
    ("PowerShell", f"$a = {_FILE}; $b = $a.Extent.Text; $b | python", "two-variables"),
    ("PowerShell", f"${{a}}={_FILE}; python -c ${{a}}", "braced-variable"),
    ("PowerShell", f"$script:a={_FILE}; python -c $a", "scoped-variable"),
    ("PowerShell", f"$a={_FILE}; foreach($s in $a.EndBlock.Statements){{ python -c $s }}", "loop-variable"),
    ("PowerShell", f"[void]{_FILE}; python -c \"$t\"", "tokens"),
    ("PowerShell", f"[void]{_FILE}; $t.Text | python", "tokens-piped"),
    ("PowerShell", f"pwsh -c \"$({_FILE}.Extent.Text)\"", "pwsh-expanded-string"),
    ("PowerShell", f"$a={_FILE}; pwsh -c \"$a\"", "pwsh-expanded-variable"),
    # -- PowerShell started by Bash
    ("Bash", f"pwsh -c '{_FILE}.Extent.Text | iex'", "bash-iex"),
    ("Bash", f"pwsh -NoProfile -Command \"$a={_FILE.replace('$', chr(92) + '$')}; iex \\$a.Extent.Text\"",
     "bash-escaped-dollars"),
    ("Bash", f"pwsh -c '{_FILE}.Extent.Text' | sh", "bash-output-piped"),
    ("Bash", f"pwsh -c '{_FILE}.Extent.Text; 1' | sh", "bash-earlier-output-piped"),
    ("Bash", f"bash -c \"$(pwsh -c '{_FILE}.Extent.Text')\"", "bash-output-substituted"),
    ("Bash", f"eval \"$(pwsh -c '{_FILE}.Extent.Text')\"", "bash-output-eval"),
    ("Bash", f"x=$(pwsh -c '{_FILE}.Extent.Text'); python3 -c \"$x\"", "bash-output-variable"),
    ("Bash", f"/usr/bin/pwsh -c 'python ({_FILE}.Extent.Text)'", "bash-inner-runner"),
    ("Bash", f"powershell.exe -c '{_FILE}.GetScriptBlock().Invoke()'", "bash-windows-powershell"),
]

ALLOWED = [
    ("PowerShell", _FILE, "bare"),
    ("PowerShell", f"[void]{_FILE}; if ($e) {{ $e | % {{ $_.Message }}; exit 1 }}", "syntax-check"),
    ("PowerShell", f"$null={_FILE} | Out-Null", "out-null"),
    ("PowerShell", f"[void]{_FILE}; if ($e.Count) {{ exit 1 }}; python tests/run.py", "check-then-python"),
    ("PowerShell", f"python tests/run.py; [void]{_FILE}; $e.Count", "python-then-check"),
    ("PowerShell", f"[void]{_FILE}; if ($e) {{ python tools/report.py }}", "python-when-it-fails"),
    ("PowerShell", f"[void]{_FILE}; if (-not $e) {{ & $script }}", "call-when-it-passes"),
    ("PowerShell", f"$a={_FILE}; $a.FindAll({{ $args[0] -is [string] }}, $true) | % {{ $_.Name }}", "list-names"),
    ("PowerShell", f"Get-ChildItem *.ps1 | % {{ $f=$_.FullName; [void]{_FILE}; \"$f $($e.Count)\" }}",
     "check-each-file"),
    ("PowerShell", f"& {{ [void]{_FILE}; $e.Count }}", "called-block-literal"),
    ("PowerShell", f"[void]{_FILE} && python tests/run.py", "and-then-python"),
    ("PowerShell", f"pwsh -NoProfile -Command '[void]{_FILE}; $e.Count'", "nested-pwsh-check"),
    ("PowerShell", f"{_FILE}.Extent.Text | Out-File out.txt", "text-to-a-file"),
    ("PowerShell", f"{_FILE}.Extent.Text | Select-String 'start python'", "runner-words-as-text"),
    ("PowerShell", "'x' | iex", "iex-without-a-parse"),
    ("Bash", f"pwsh -NoProfile -c '[void]{_FILE}; $e.Count'", "bash-check"),
    ("Bash", f"pwsh -c '[void]{_LITERAL}; \"ps ok\"' && python3 -m pytest -q", "bash-check-then-pytest"),
    ("Bash", f"timeout 60 pwsh -c '{_LITERAL} | Out-Null'", "bash-timeout"),
    ("Bash", f"cd /tmp && pwsh -c '$x={_LITERAL}; $x.EndBlock.Statements.Count'", "bash-after-cd"),
    ("Bash", f"git commit -m 'refuse {_FILE} piped to iex'", "commit-message"),
    ("Bash", "pwsh -c [Parser]::ParseFile\\(\\\"x.ps1\\\",[ref]\\$null,[ref]\\$null\\)", "bash-unquoted-code"),
    ("Bash", f"echo '{_FILE}.Extent.Text | iex'", "bash-printed-without-powershell"),
    ("Bash", "grep -rn 'Parser.::ParseFile' plugin | head", "bash-grep"),
    ("Bash", "grep -rn '::ParseFile(' scripts | python3 tools/count.py", "bash-grep-piped"),
]


@pytest.mark.parametrize("tool,command", [c[:2] for c in TICKET], ids=[c[2] for c in TICKET])
def test_the_reported_ways_to_run_parsed_text_are_refused(tool, command):
    assert refusal(tool, command) is not None


@pytest.mark.parametrize("tool,command", [c[:2] for c in NEIGHBOURS], ids=[c[2] for c in NEIGHBOURS])
def test_a_neighbouring_way_to_run_parsed_text_is_refused(tool, command):
    assert refusal(tool, command) is not None


@pytest.mark.parametrize("tool,command", [c[:2] for c in ALLOWED], ids=[c[2] for c in ALLOWED])
def test_a_parse_that_runs_nothing_it_read_is_allowed(tool, command):
    assert refusal(tool, command) is None


SLOW = [
    (_FILE + "; " + "$a=$a; " * 20000, "many-assignments"),
    ("; ".join(f"$v{i}={_FILE}" for i in range(2000)) + "; python x", "many-parses"),
    (_FILE + " " * 100000 + "x", "long-blank-run"),
    (_FILE + " | x" * 30000, "long-pipeline"),
    (_FILE + "; python " + "$b " * 30000, "many-operands"),
    (_FILE + "; " + "(" * 30000, "many-brackets"),
    (_FILE + "; x" + ":" * 100000, "many-colons"),
    (_FILE + "; " + "foreach($a in " * 10000, "many-loops"),
    (_FILE + "; " + "pwsh -c " * 15000, "many-shells"),
    (_FILE + "; " + "a" * 100000, "long-word"),
    ("$a," * 10000 + "$b" + "()" * 10000 + _FILE, "many-names-then-brackets"),
    ("$a=(" * 10000 + (_FILE + ")") * 1000, "nested-assignments"),
    (_FILE + "; " + "pwsh -c '" * 15000, "many-quotes"),
    ("::" + " " * 100000 + _FILE + "]" * 50000, "blanks-after-the-colons"),
]


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("command", [c[0] for c in SLOW], ids=[c[1] for c in SLOW])
def test_the_parsed_text_rule_is_judged_in_time(tool, command):
    # The rule alone: the hook gives a whole command 9 seconds. CI 2026-12-23: 1.0 units at most.
    units = cpu_units(lambda: scope_guard.scope_data.parsed_text_refusal(command, tool), 6)[1]
    assert units < 6, units


_PIECES = [_FILE, "$a", "${a}", "=", "|", ";", "&", "\n", "(", ")", "{", "}", "$(", "'", '"', "pwsh", "-c", "python",
           "$_", "read", "x=", "for", "in", "[ref]", "%", ".", "xargs", "bash", "`", "\\", "::", "{}", "2>&1"]


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_no_mix_of_pieces_raises(tool):
    # An error here would leave the whole command unjudged.
    pick = random.Random(306)
    for _ in range(3000):
        command = " pwsh ".join(pick.choice(("", " ")).join(pick.choices(_PIECES, k=12)) for _ in range(2))
        reason = scope_guard.scope_data.parsed_text_refusal(command, tool)
        assert reason is None or "parser" in reason
