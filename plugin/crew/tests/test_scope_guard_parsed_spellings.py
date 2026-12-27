"""scope_guard: further ways to run text PowerShell's parser read (CLDDEV-312).

`test_scope_guard_parsed_text.py` holds the plain spellings (CLDDEV-306). Here are the
spellings of the call, the holders of its text, the runners and the Bash forms that rule did
not follow. Every case calls `scope_guard.trust_refusal` in-process and starts nothing.
"""
import random

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard
from complexity import cpu_units, line_events

_PARSER = "[System.Management.Automation.Language.Parser]"
_ARGS = "($f,[ref]$t,[ref]$e)"
_FILE = _PARSER + "::ParseFile" + _ARGS
_TEXT = _FILE + ".Extent.Text"
_INVOKED = ".Invoke($null,@($f,[ref]$t,[ref]$e))"


def refusal(tool, command):
    return scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"command": command}})


REFUSED = []
# Each spelling of the call, run by a word the guard finds anywhere and by one it has to follow.
for _call, _name in (
        (_PARSER + "::('ParseFile')" + _ARGS, "member-in-brackets"),
        (_PARSER + "::( \"ParseInput\" )" + _ARGS, "member-in-brackets-blanks"),
        (_PARSER + "::('Parse' + 'File')" + _ARGS, "member-joined"),
        (_PARSER + "::<##>ParseFile" + _ARGS, "empty-comment"),
        (_PARSER + "::<# a; b | c #>ParseFile" + _ARGS, "comment-with-separators"),
        (_PARSER + "<##>::ParseFile" + _ARGS, "comment-before-the-colons"),
        (_PARSER + "::\nParseFile" + _ARGS, "newline"),
        (_PARSER + "::\r\n  ParseFile" + _ARGS, "crlf"),
        (_PARSER + "::# note\nParseFile" + _ARGS, "line-comment"),
        (_PARSER + ".GetMethod('ParseFile')" + _INVOKED, "get-method"),
        (_PARSER + ".GetMethod(\"ParseInput\")" + _INVOKED, "get-method-input"),
        ("('System.Management.Automation.Language.Parser' -as [type]).GetMethod('ParseFile')" + _INVOKED,
         "get-method-of-a-named-type"),
        (_PARSER + ".InvokeMember('ParseFile','InvokeMethod',$null,$null,@($f,$t,$e))", "invoke-member")):
    REFUSED += [
        ("PowerShell", f"{_call}.Extent.Text | iex", f"{_name}-iex"),
        ("PowerShell", f"{_call}.Extent.Text | python", f"{_name}-piped"),
        ("PowerShell", f"python -c ({_call}.Extent.Text)", f"{_name}-operand"),
        ("PowerShell", f"$a={_call}; python -c $a.Extent.Text", f"{_name}-variable"),
    ]
REFUSED += [
    ("PowerShell", f"$m='ParseFile'; $a={_PARSER}::$m{_ARGS}; python -c $a.Extent.Text", "member-in-a-variable"),
    ("PowerShell", f"$m={_PARSER}.GetMethod('ParseFile'); $a=$m{_INVOKED}; python -c $a", "method-in-a-variable"),
    ("PowerShell",
     f"$m={_PARSER}.GetMethods() | ? {{ $_.Name -eq 'ParseFile' }}; $a=$m[0]{_INVOKED}; python -c $a",
     "method-found-by-name"),
    ("Bash", f"pwsh -c '{_PARSER}::(\"ParseFile\"){_ARGS}.Extent.Text | iex'", "bash-member-in-brackets"),
    ("Bash", f"pwsh -c '{_PARSER}::<##>ParseFile{_ARGS}.Extent.Text' | sh", "bash-comment"),
    ("Bash", f"pwsh -c '{_PARSER}.GetMethod(\"ParseFile\"){_INVOKED}.Extent.Text' | python3", "bash-get-method"),
    # -- between the pipe and the runner
    ("PowerShell", f"{_TEXT} | <##> python", "pipe-empty-comment"),
    ("PowerShell", f"{_TEXT} | <# to; the | runner #> python", "pipe-comment"),
    ("PowerShell", f"{_TEXT} | # note\npython", "pipe-line-comment"),
    ("PowerShell", f"{_TEXT} | # note\n# more\n  python", "pipe-two-line-comments"),
    ("PowerShell", f"{_TEXT} <# x #> | <# y #> & <# z #> $x", "comments-everywhere"),
    ("PowerShell", f"'<#'; {_TEXT} | python; '#>'", "comment-marks-in-strings"),
    ("PowerShell", f"'<#'; {_TEXT} | <##> python; '#>'", "comment-marks-in-strings-and-a-comment"),
    ("PowerShell", f"python -c <##> ({_TEXT})", "comment-before-the-operand"),
    ("PowerShell", f"python -c `\n ({_TEXT})", "continued-line"),
    ("Bash", f"pwsh -c '{_TEXT}' | # note\nsh", "bash-pipe-comment"),
    ("Bash", f"pwsh -c '{_TEXT} | <##> python'", "bash-inner-pipe-comment"),
    ("Bash", f"pwsh -c '\"<#\"; {_TEXT} | <##> python; \"#>\"'", "bash-comment-marks-in-strings"),
    # -- holders
    ("PowerShell", f"Set-Variable a ({_TEXT}); python -c $a", "set-variable"),
    ("PowerShell", f"Set-Variable -Name a -Value ({_TEXT}); python -c $a", "set-variable-named"),
    ("PowerShell", f"Set-Variable -Value ({_TEXT}) -Name 'a'; python -c $a", "set-variable-value-first"),
    ("PowerShell", f"{_TEXT} | Set-Variable -Name a; python -c $a", "set-variable-piped"),
    ("PowerShell", f"set a ({_TEXT}); python -c $a", "set-alias"),
    ("PowerShell", f"Set-Item variable:a ({_TEXT}); python -c $a", "variable-drive"),
    ("PowerShell", f"$a={_TEXT}; python -c (Get-Variable a -ValueOnly)", "get-variable"),
    ("PowerShell", f"$a={_TEXT}; python -c (gv -Name a).Value", "get-variable-alias"),
    ("PowerShell", f"$a={_TEXT}; python -c (Get-Content variable:a)", "variable-drive-read"),
    ("PowerShell", f"switch ({_TEXT}) {{ default {{ python -c $_ }} }}", "switch"),
    ("PowerShell", f"switch -Regex ({_TEXT}) {{ '.' {{ python -c $_ }} }}", "switch-option"),
    ("PowerShell", f"$a={_TEXT}; switch ($a) {{ default {{ python -c $_ }} }}", "switch-variable"),
    ("PowerShell", f"({_TEXT}).ForEach({{ python -c $_ }})", "foreach-method"),
    ("PowerShell", f"$a={_FILE}; $a.EndBlock.Statements.ForEach({{ python -c $_ }})", "foreach-method-variable"),
    ("PowerShell", f"@({_TEXT}).Where{{ python -c $_ }}", "where-method"),
    ("PowerShell", f"& {{ python -c $args[0] }} ({_TEXT})", "called-block-args"),
    ("PowerShell", f"& {{ param($x) python -c $x }} ({_TEXT})", "called-block-param"),
    ("PowerShell", f"& {{ $q = $args[0]; $q | python }} {_TEXT}", "called-block-args-copied"),
    ("PowerShell", f"$a={_TEXT}; . {{ python -c $args[0] }} $a", "sourced-block-args"),
    ("PowerShell", f"{{ python -c $args[0] }}.Invoke({_TEXT})", "invoked-block"),
    ("PowerShell", f"function f {{ python -c $args[0] }}; f ({_TEXT})", "function-args"),
    ("PowerShell", f"function f($x) {{ python -c $x }}; f ({_TEXT})", "function-param"),
    ("PowerShell", f"function f\n{{\n  param($x)\n  python -c $x\n}}\nf ({_TEXT})", "function-over-lines"),
    ("PowerShell", f"filter f {{ python -c $_ }}; {_TEXT} | f", "filter"),
    ("PowerShell", f"$function:f = {_TEXT}; f", "function-drive"),
    ("PowerShell", f"${{function:f}} = {_TEXT}; f", "function-drive-braced"),
    ("PowerShell", f"Set-Item function:f ({_TEXT}); f", "function-drive-set-item"),
    ("PowerShell", f"Set-Item Function::f ({_TEXT}); f", "function-provider"),
    ("PowerShell", f"Set-Item Microsoft.PowerShell.Core\\Function::f ({_TEXT}); f", "function-provider-full-name"),
    ("PowerShell", f"Set-Item Variable::a ({_TEXT}); python -c $a", "variable-provider"),
    ("PowerShell", f"Set-Item 'Microsoft.PowerShell.Core\\Variable::a' ({_TEXT}); python -c $a",
     "variable-provider-full-name"),
    ("PowerShell", f"function script:f {{python -c $args[0]}}; f ({_TEXT})", "function-script-scope"),
    ("PowerShell", f"function global:f {{python -c $args[0]}}; f ({_TEXT})", "function-global-scope"),
    ("PowerShell", f"function global:f($x) {{python -c $x}}; f ({_TEXT})", "function-global-scope-param"),
    ("PowerShell", f"filter script:f {{python -c $_}}; {_TEXT} | f", "filter-script-scope"),
    ("PowerShell", f"function f {{python -c $args[0]}}; global:f ({_TEXT})", "function-called-with-a-scope"),
    # A name read as empty is still a variable that is set: main refuses these.
    ("PowerShell", f"${{global:`}}}}=python -c ({_TEXT})", "empty-name-python"),
    ("PowerShell", f"${{global:`}}}}=bash -c ({_TEXT})", "empty-name-bash"),
    ("Bash", "pwsh -c 'param($x) $y pwsh -c $p::ParseFile($f)'", "variable-after-param"),
    # `param` that is an argument opens no block. Main refuses these.
    ("Bash", f"pwsh -c '{_TEXT}' | while read param $(true) a b; do python3 -c \"$b\"; done", "read-param"),
    ("Bash", f"pwsh -c '{_TEXT}' | while read -r param $(true) a b; do python3 -c \"$b\"; done", "read-r-param"),
    ("Bash", f"pwsh -c '{_TEXT}' | while read param $u $(true) a b; do python3 -c \"$b\"; done",
     "read-param-variable"),
    ("PowerShell", f"{_TEXT} | % {{ 1 | echo param (1) & & {{ python -c $_ }} }}", "echo-param"),
    ("PowerShell", f"{_TEXT} | % {{ 1 | echo param (1) & {{ python -c $_ }} }}", "echo-param-one-amp"),
    ("Bash", f"pwsh -c '{_TEXT} | % {{ 1 | echo param (1) & & {{ python -c $_ }} }}'", "bash-echo-param"),
    ("PowerShell", f"[void]{_FILE}; gci function: | Set-Item -Value ({_TEXT})", "function-drive-piped"),
    ("PowerShell", f"cd function:; Set-Item f ({_TEXT}); f", "function-drive-entered"),
    ("PowerShell", f"New-Item -Path function: -Name f -Value ({_TEXT}); f", "function-drive-new-item"),
    ("PowerShell", f"& ([scriptblock]::('Create')({_TEXT}))", "block-create-member-in-brackets"),
    ("PowerShell", f"& ([scriptblock]::<##>Create({_TEXT}))", "block-create-comment"),
    ("PowerShell", f"$s=[scriptblock]; & ($s::Create({_TEXT}))", "block-type-in-a-variable"),
    ("PowerShell", f"[scriptblock].GetMethod('Create').Invoke($null,@({_TEXT}))", "block-create-get-method"),
    ("PowerShell", f"Add-Type -TypeDefinition ({_TEXT}); [X]::Run()", "add-type"),
    ("PowerShell", f"$a={_TEXT}; Add-Type $a", "add-type-variable"),
    ("PowerShell", f"$ExecutionContext.InvokeCommand.ExpandString({_TEXT})", "expand-string"),
    ("PowerShell", f"Start-Job -ScriptBlock {{ python -c $args[0] }} -ArgumentList ({_TEXT})", "start-job"),
    # -- Bash forms
    ("Bash", f"p\\wsh -c '{_TEXT}' | sh", "backslash-in-pwsh"),
    ("Bash", f"p\\wsh -c '{_TEXT} | python'", "backslash-in-pwsh-inner"),
    ("Bash", f"/usr/bin/p\\wsh -c '1; [void]{_FILE}; python \"$t\"'", "backslash-in-a-path"),
    ("Bash", f"|pwsh\\\n2>&1$a(2>&1$(#>${{a}}ie {_FILE} xx=)", "backslash-that-ends-pwsh"),
    ("Bash", f"pw\\\nsh -c '{_TEXT}' | sh", "continued-pwsh"),
    ("Bash", f"pwsh -c '{_TEXT}' | s\\h", "backslash-in-the-runner"),
    ("Bash", f"$'pwsh' -c '{_TEXT}' | sh", "dollar-quoted-pwsh"),
    ("Bash", f"x=`pwsh -c '{_TEXT}'`; python3 -c \"$x\"", "backticks-variable"),
    ("Bash", f"python3 -c \"`pwsh -c '{_TEXT}'`\"", "backticks-operand"),
    ("Bash", f"`pwsh -c '{_TEXT}'`", "backticks-as-the-command"),
    ("Bash", f"$(pwsh -c '{_TEXT}')", "substitution-as-the-command"),
    ("Bash", f"mapfile -t a < <(pwsh -c '{_TEXT}'); python3 -c \"${{a[0]}}\"", "mapfile"),
    ("Bash", f"readarray -t a < <(pwsh -c '{_TEXT}'); python3 -c \"${{a[@]}}\"", "readarray"),
    ("Bash", f"mapfile < <(pwsh -c '{_TEXT}'); python3 -c \"${{MAPFILE[*]}}\"", "mapfile-default-name"),
    ("Bash", f"pwsh -c '{_TEXT}' | {{ mapfile -t a; python3 -c \"${{a[0]}}\"; }}", "mapfile-piped-group"),
    ("Bash", f"x=$(pwsh -c '{_TEXT}'); python3 -c \"${{x:-1}}\"", "expansion-with-a-default"),
    ("Bash", f"x=$(pwsh -c '{_TEXT}'); python3 -c \"${{x%y}}\"", "expansion-trimmed"),
    ("Bash", f"printf -v x '%s' \"$(pwsh -c '{_TEXT}')\"; python3 -c \"$x\"", "printf-v"),
    ("Bash", f"pwsh -c '{_TEXT}' | (sh)", "piped-to-a-subshell"),
    ("Bash", f"pwsh -c '{_TEXT}' | tee >(sh)", "process-substitution"),
    ("Bash", f"bash <<< \"$(pwsh -c '{_TEXT}')\"", "here-string"),
    ("Bash", f". <(pwsh -c '{_TEXT}')", "sourced-substitution"),
]
RUNNERS = ["php", "php8.3", "fish", "bun", "deno", "ssh host", "docker run -i x", "podman exec -i x sh",
           "pwsh-preview", "pwsh-lts", "csh", "tcsh", "nu", "npx", "node.exe", "nodejs", "tsx",
           "lua5.4", "Rscript", "julia", "osascript",
           "tclsh", "kubectl exec -i x -- sh", "busybox sh", "parallel", "at now", "npx.cmd", "perl5.38", "ruby3.2"]
for _runner in RUNNERS:
    REFUSED += [
        ("PowerShell", f"{_TEXT} | {_runner}", f"runner-ps-{_runner}"),
        ("PowerShell", f"{_runner} ({_TEXT})", f"runner-operand-{_runner}"),
        ("Bash", f"pwsh -c '{_TEXT}' | {_runner}", f"runner-bash-{_runner}"),
    ]
REFUSED += [("Bash", f"pwsh-preview -c '{_TEXT} | python'", "pwsh-preview-host"),
            ("Bash", f"p\\wsh-preview -c '{_TEXT}' | sh", "backslash-in-pwsh-preview")]

ALLOWED = [
    ("PowerShell", f"[void]{_PARSER}::('ParseFile'){_ARGS}; if ($e) {{ exit 1 }}", "member-in-brackets-check"),
    ("PowerShell", f"$null={_PARSER}.GetMethod('ParseFile'){_INVOKED}; $e.Count", "get-method-check"),
    ("PowerShell", f"# check it\n[void]{_FILE} <# only syntax #>; $e.Count", "commented-check"),
    ("PowerShell", f"[void]{_FILE} # then python runs\npython tests/run.py", "commented-check-then-python"),
    ("PowerShell", f"{_TEXT} | # python\nSelect-String x", "runner-in-a-comment"),
    ("PowerShell", f"{_TEXT} | <# python #> Measure-Object", "runner-in-a-block-comment"),
    ("PowerShell", f"switch ($e.Count) {{ 0 {{ 'ok' }} default {{ $_ }} }}; [void]{_FILE}", "switch-on-a-count"),
    ("PowerShell", f"$a={_FILE}; $a.EndBlock.Statements.ForEach({{ $_.GetType().Name }})", "foreach-method-prints"),
    ("PowerShell", f"& {{ param($x) $x.Length }} ({_TEXT})", "called-block-measures"),
    ("PowerShell", f"function f($x) {{ $x.Length }}; f ({_TEXT}); python tests/run.py", "function-measures"),
    ("PowerShell", f"function f {{ python tools/a.py $args }}; f 1; [void]{_FILE}; $e.Count",
     "function-beside-a-check"),
    ("PowerShell", f"Set-Variable -Name n -Value 1; [void]{_FILE}; python tests/run.py $n", "set-variable-beside"),
    ("PowerShell", f"Add-Type -AssemblyName System.Web; [void]{_FILE}; $e.Count", "add-type-beside"),
    ("PowerShell", f"function T([scriptblock]$B) {{ & $B }}; T {{ 1 }}; [void]{_FILE}; $e.Count", "typed-parameter"),
    ("PowerShell", f"[void]{_FILE}; Get-ChildItem function: | Measure-Object", "function-drive-listed"),
    ("PowerShell", f"[void]{_FILE}; \"in function: $name\"", "function-in-a-message"),
    ("PowerShell", "Select-String 'ParseFile' *.ps1 | python tools/count.py", "search-for-the-name"),
    ("PowerShell", f"[void]{_FILE}; docker ps; ssh host uptime", "listed-runners-beside"),
    ("Bash", f"x=`pwsh -c '[void]{_FILE}; $e.Count'`; echo \"$x\"", "bash-backticks-printed"),
    ("Bash", f"[ \"$(pwsh -c '[void]{_FILE}; $e.Count')\" = 0 ] && python3 -m pytest", "bash-count-compared"),
    ("Bash", f"n=\"$(pwsh -c '[void]{_FILE}; $e.Count')\"; echo \"$n\"", "bash-count-assigned"),
    ("Bash", f"if [[ $(pwsh -c '[void]{_FILE}; $e.Count') == 0 ]]; then echo ok; fi", "bash-count-in-if"),
    ("Bash", f"mapfile -t a < <(pwsh -c '{_TEXT}'); echo \"${{#a[@]}}\"", "bash-mapfile-counted"),
    ("Bash", f"p\\wsh -c '[void]{_FILE}; $e.Count'", "bash-backslash-check"),
    ("Bash", f"pwsh-preview -c '[void]{_FILE}; $e.Count'", "bash-preview-check"),
    ("Bash", f"docker run x pwsh -c '[void]{_FILE}; $e.Count'", "bash-check-in-a-container"),
    ("Bash", f"pwsh -c '[void]{_FILE}; $e.Count' # then python\npython3 -m pytest -q", "bash-comment-check"),
    ("Bash", f"pwsh -c '[void]{_FILE}; $e.Count' && docker ps && php -v", "bash-listed-runners-beside"),
    ("Bash", f"pwsh -c '{_TEXT}' | tee out.txt", "bash-tee"),
    ("Bash", f"pwsh -c '{_TEXT}' | (head -5)", "bash-subshell-prints"),
    ("Bash", "grep -rn \"'ParseFile'\" scripts | python3 tools/count.py", "bash-search-for-the-name"),
]


@pytest.mark.parametrize("tool,command", [c[:2] for c in REFUSED], ids=[c[2] for c in REFUSED])
def test_a_further_way_to_run_parsed_text_is_refused(tool, command):
    assert refusal(tool, command) is not None


@pytest.mark.parametrize("tool,command", [c[:2] for c in REFUSED], ids=[c[2] for c in REFUSED])
def test_the_refusal_is_this_rules_own(tool, command):
    # Another rule may refuse a case by accident, and stop doing so.
    assert scope_guard.scope_data.parsed_text_refusal(command, tool) is not None


@pytest.mark.parametrize("tool,command", [c[:2] for c in ALLOWED], ids=[c[2] for c in ALLOWED])
def test_a_parse_that_runs_nothing_it_read_is_allowed(tool, command):
    assert refusal(tool, command) is None


def test_the_further_rule_is_not_asked_about_what_the_first_refuses(monkeypatch):
    # Two rounds of changes inside the first rule each allowed a command it refused. Now nothing the
    # further rule does, an error included, can reach the first rule's verdict.
    data = scope_guard.scope_data

    def fail(*_):
        raise AssertionError("asked")

    monkeypatch.setattr(data, "_further_refusal", fail)
    assert data.parsed_text_refusal(f"{_TEXT} | python", "PowerShell")
    with pytest.raises(AssertionError, match="asked"):
        data.parsed_text_refusal(f"{_TEXT} | php", "PowerShell")


def test_the_first_rule_uses_nothing_of_the_further_one(monkeypatch):
    data = scope_guard.scope_data
    for name in ("_FurtherText", "_FurtherCommand", "_FURTHER_RUNNER_RE", "_parse_readings"):
        monkeypatch.delattr(data, name)
    assert data.parsed_text_refusal(f"$a={_TEXT}; foreach($s in $a) {{ python -c $s }}", "PowerShell")


# Bash reads this text in ten ways, more than any other here: 8 to 10 of the 12 units on an idle machine.
_MOST_READ, _MOST_READ_ID = "`pwsh -c '<# x #>` ", "backticks-comments-and-quotes"
SLOW = [
    (_FILE + "; " + "<#" * 50000, "many-open-comments"),
    (_FILE + "; " + "<# x #> " * 12000, "many-comments"),
    (_FILE + "; " + "'<#' " * 20000, "many-comment-marks-in-strings"),
    (_FILE + "; " + "'\"" * 50000, "many-crossed-quotes"),
    (_FILE + "; " + "# x\n" * 25000, "many-line-comments"),
    (_FILE + "; " + "` " * 50000, "many-backticks"),
    (_FILE + "; " + _MOST_READ * 5000, _MOST_READ_ID),
    (_FILE + "; " + "'ParseFile'" * 9000, "many-names"),
    (_FILE + "; " + "::" + " \n" * 50000, "blanks-after-the-colons"),
    (_FILE + "; " + "'" + " " * 100000 + "+", "blanks-before-a-plus"),
    (_FILE + "; " + "function f { $args; python " * 4000, "nested-functions"),
    (_FILE + "; " + "switch (" * 12000, "nested-switches"),
    (_FILE + "; " + "\\p" * 50000, "many-backslashes"),
    (_FILE + "; " + "$a.ForEach({ " * 8000, "nested-methods"),
]


# With so little to spare, a busy machine can put that one over the limit (15.07 on a Windows CI runner), so
# it is timed in the serial set, against the same limit. The test after this one counts its work in any set.
TIMED = [
    pytest.param(tool, command, id=f"{name}-{tool}",
                 marks=[pytest.mark.wallclock] if (name, tool) == (_MOST_READ_ID, "Bash") else [])
    for command, name in SLOW for tool in ("Bash", "PowerShell")]


@pytest.mark.parametrize("tool,command", TIMED)
def test_the_further_readings_are_judged_in_time(tool, command):
    # The rule alone: the hook gives a whole command 9 seconds.
    units = cpu_units(lambda: scope_guard.scope_data.parsed_text_refusal("pwsh; " + command, tool), 12)[1]
    assert units < 12, units


def _lines_for_each_most_read(repeats=1250):
    data = scope_guard.scope_data
    command = "pwsh; " + _FILE + "; " + _MOST_READ * repeats
    return line_events(lambda: data.parsed_text_refusal(command, "Bash"), {data.__file__}) / repeats


def test_the_most_read_text_is_read_no_more_than_it_was():
    # Lines run, not time: 2745 on Python 3.11 to 3.14, whatever else the machine does. One more reading of
    # the text is about 3000. A limit in units alone does not see that.
    assert _lines_for_each_most_read() < 2900


def test_one_more_reading_of_the_most_read_text_is_seen(monkeypatch):
    data = scope_guard.scope_data
    readings = data._parse_readings  # pylint: disable=protected-access
    monkeypatch.setattr(data, "_parse_readings", lambda text, tool: [*readings(text, tool), text.replace("`", "")])
    assert _lines_for_each_most_read() > 2900


_PIECES = [_FILE, "'ParseFile'", "::", "<#", "#>", "#", "`", "\n", "\\", "'", '"', "$'", "|", ";", "&", "(", ")", "{",
           "}", "$(", "<(", ">(", "switch", ".ForEach", ".Invoke", "function", "f", "param", "$args", "$x", "${x[0]}",
           "${!x}", "mapfile", "Set-Variable", "-Name", "variable:x", "Add-Type", "pwsh", "-c", "python", "="]


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_no_mix_of_the_further_pieces_raises(tool):
    # An error here would leave the whole command unjudged.
    pick = random.Random(312)
    for _ in range(3000):
        command = " pwsh ".join(pick.choice(("", " ")).join(pick.choices(_PIECES, k=12)) for _ in range(2))
        reason = scope_guard.scope_data.parsed_text_refusal(command, tool)
        assert reason is None or "parser" in reason
