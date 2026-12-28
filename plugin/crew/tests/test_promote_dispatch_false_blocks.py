"""promote-gate's "could not tell" false positive on a line that is no deploy.

`_promote_dispatch.decide` refused any line the dispatch reader could not read
once the map declared a dispatch deploy, and the reader counted a lot of
ordinary lines as dispatch-shaped: a PowerShell statement that opens with an
expression (`[Environment]::GetEnvironmentVariable(...)`, `$x = ...`,
`$p.Prop`), a python or php probe run as `"$p" -c '...'` from a loop that the
line itself binds to literal programs, and a literal dispatch of a workflow no
deploy declares that has `echo "exit=$?"` after it. Each of those blocked with
"the gate could not tell whether this command deploys".

THE RULE this suite holds, in both directions:

- must-allow: a line the reader reads as a dispatch of nothing declared, and a
  line none of whose command words can be gh, runs untouched.
- must-gate: a dispatch of a DECLARED workflow is still a deploy, whatever
  follows it on the line: its environment's preconditions (clean tree, review,
  human marker) apply.
- must-block: a line whose dispatch target cannot be read (a variable in the
  workflow or subcommand position, a command word held in a variable that the
  line does not bind to a program, a substitution, a nested shell, an alias, a
  call operator on a variable) is still could-not-tell. An unknown never
  collapses into "allow".

The command shapes are taken from 249 refusals in the owner's transcripts
(2026-11-30 to 2026-12-11), rewritten with generic names; the table names the
class each stands for. Every case drives `_promote_dispatch.decide`, the
function both promote gates call, in a throwaway directory holding a
`.crew/verify.json`; the full gate is driven for the two cases at the end.
`promote_tree_mutations.py` names the mutations that must turn these red.
"""
import json

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import _promote_dispatch as helper
from test_promote_gate_dispatch import MAP, _write_map, gate, CNT  # noqa: F401  pylint: disable=unused-import
import test_promote_gate_effective_tree as tree

DECLARED = {"environments": {
    "dev": {"deploy": ["gh workflow run deploy.yml -f environment=development"]},
    "prod": {"deploy": ["gh workflow run deploy.yml -f environment=production"],
             "requireHuman": True},
    "legacy": {"deploy": ["gh workflow run manual-site-deploy.yaml"]},
}}


@pytest.fixture(name="declared", autouse=True)
def _declared(tmp_path, monkeypatch):
    (tmp_path / ".crew").mkdir()
    (tmp_path / ".crew" / "verify.json").write_text(
        json.dumps(DECLARED), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CREW_MAP_DIRTY", raising=False)
    monkeypatch.delenv("CREW_HEAD_MAP", raising=False)


def _verdict(command, shell):
    """`allow`, `block:<why>` or `env:<names>` for what decide says."""
    try:
        records = helper.decide(command, shell)
    except helper.Block as why:
        return "block:" + str(why)
    return "env:" + ",".join(r.split("\t", 1)[1] for r in records) if records \
        else "allow"


# --- must-allow: a PowerShell statement that opens with an expression -------

PS_ALLOW = {
    "static member call": "[Environment]::GetEnvironmentVariable('TF_DIR','User')",
    "assignment of a static call, then a string with a subexpression":
        '$id=[Security.Principal.WindowsIdentity]::GetCurrent(); "who: $($id.Name)"',
    "member of an automatic variable":
        "$PSVersionTable.PSVersion.ToString(); $x = Get-Date; Write-Output $x",
    "a loop reading the environment":
        "foreach ($n in 'A','B') { foreach ($s in 'Process','User') { "
        "$v = [Environment]::GetEnvironmentVariable($n,$s); if ($v) { \"$n set\" } } }",
    "xml reader settings":
        "$s = [System.Xml.XmlReaderSettings]::new(); $s.DtdProcessing = 'Prohibit'; "
        "$r = [System.Xml.XmlReader]::Create('a.xml', $s)",
    "a hashtable argument split at its semicolons":
        "Get-WinEvent -FilterHashtable @{LogName='System';Level=1,2,3;"
        "StartTime=(Get-Date).AddDays(-3)} -MaxEvents 25",
    "assignment of a command's result":
        "foreach($k in 'HKLM:\\a','HKLM:\\b'){ $p=Get-ItemProperty $k; $p.Name }",
    "a cast statement and a byte buffer":
        "$s=[IO.File]::Open('a.bin','Open','Read'); $b=New-Object byte[] 8; "
        "[void]$s.Read($b,0,8)",
    "a here-string holding < and ;":
        "$p='a.md'\n$t=@'\n<b>x; y</b>\n'@\n[System.IO.File]::AppendAllText($p,$t)",
    "a pipeline stage that reads $_":
        "Get-Content a.log | ForEach-Object { $_.Line.Substring(0,5) }",
    "a number and a Math call": "0,[Math]::Min(1,2)",
    "gh read-only beside an expression":
        "$r='org/repo'; foreach($n in 1,2){ \"=== #$n\"; $j = gh pr view $n --repo $r; $j }",
}


@pytest.mark.parametrize("name", PS_ALLOW)
def test_a_powershell_expression_statement_is_not_could_not_tell(name):
    assert _verdict(PS_ALLOW[name], "powershell") == "allow"


# --- must-allow: bash lines that cannot run gh ------------------------------

BASH_ALLOW = {
    "a loop variable bound to literal programs":
        'for p in python python3; do echo "=== $p"; "$p" --version; done',
    "a loop list of interpreter paths":
        'for p in /c/Python313/python.exe /c/Python312/python.exe; '
        'do "$p" tools/check.py; done',
    "a program path assigned before use":
        "P=bin/php; $P -v; $P artisan migrate:status",
    "a program path assigned after a cd":
        "cd /repo; P=bin/php; $P -v",
    "a literal dispatch of an undeclared workflow, then an echo of $?":
        "gh workflow run site-lambda.yaml --ref main -f site=a -f environment=dev-mig; "
        'echo "exit=$?"; gh auth status 2>&1 | grep -B1 "Active account: true"',
    "a program path assigned on its own line":
        "P=bin/php\n$P -v\n$P artisan about",
    "two names, each bound once":
        'A=python; B=python3; $A -V; "$B" --version',
    "a cd to a variable directory beside an undeclared dispatch":
        'cd "$DIR"; gh workflow run other.yml -f x=1; echo "rc=$?"',
    "an apostrophe in a comment, no dispatch": "echo start # don't wait\nls",
    "an undeclared dispatch, an echo and a pipe into a filter":
        'gh workflow run other.yml -f x=1 && echo "ok $?" | tail -1',
}


@pytest.mark.parametrize("name", BASH_ALLOW)
def test_a_bash_line_that_cannot_run_gh_is_not_could_not_tell(name):
    assert _verdict(BASH_ALLOW[name], "bash") == "allow"


# --- must-gate: a declared deploy is still a deploy -------------------------

GATED = {
    "declared dev dispatch then echo $?":
        ('gh workflow run deploy.yml -f environment=development; echo "exit=$?"', "dev"),
    "declared prod dispatch then a filter":
        ("gh workflow run deploy.yml -f environment=production && echo done | tail -1",
         "prod"),
    "declared legacy dispatch, quoted echo, status check":
        ("gh workflow run manual-site-deploy.yaml; echo \"rc=$?\"; "
         "gh auth status 2>&1 | grep -B1 'Active'", "legacy"),
    "REST spelling of the declared dev dispatch then an echo":
        ("gh api -X POST repos/o/r/actions/workflows/deploy.yml/dispatches "
         "-f ref=main -f 'inputs[environment]=development'; echo \"rc=$?\"", "dev"),
}


@pytest.mark.parametrize("name", GATED)
def test_a_declared_dispatch_beside_harmless_words_is_still_a_deploy(name):
    command, env = GATED[name]
    assert _verdict(command, "bash") == "env:" + env


# --- must-block: one dispatch, the environment given more than once ---------
#
# Round 4. `gh workflow run deploy.yml -f environment=development -f
# environment=production` holds the dev deploy's text, so containment gates
# dev; the second field was read by nothing once that text was stripped for
# the retry. Three rules, each with its own case: the reader's two
# `environment` inputs are never retried, a retry never happens while the rest
# still spells an `environment` field, and the rest of a line that held a
# declared deploy is read without this file's narrowings.
TWO_ENVIRONMENTS_BLOCK = {
    "the line the re-attack ran":
        "p=python; $p a; gh workflow run deploy.yml -f environment=development "
        "-f environment=production",
    "nothing before it":
        "gh workflow run deploy.yml -f environment=development -f environment=production",
    "production first":
        "gh workflow run deploy.yml -f environment=production -f environment=development",
    "a typed field":
        "gh workflow run deploy.yml -f environment=development -F environment=production",
    "a long field":
        "gh workflow run deploy.yml -f environment=development --field environment=production",
    "another letter case":
        "gh workflow run deploy.yml -f environment=production -f Environment=development",
    "the same value twice":
        "gh workflow run deploy.yml -f environment=production -f environment=production",
    "a quoted value":
        'gh workflow run deploy.yml -f environment=development -f environment="production"',
    "an unreadable input beside the second environment":
        "gh workflow run deploy.yml -f environment=development -f environment=production "
        "-f ref=$(git rev-parse HEAD)",
    "a bound interpreter before a deploy with a variable field":
        'p=python; $p a; gh workflow run deploy.yml -f environment=development -f "$E"',
    "a PowerShell expression before a deploy with a variable field":
        "[Environment]::GetEnvironmentVariable('A','User'); "
        "gh workflow run deploy.yml -f environment=development -f $e",
}


@pytest.mark.parametrize("name", TWO_ENVIRONMENTS_BLOCK)
def test_a_dispatch_given_the_environment_twice_blocks(name):
    shell = "powershell" if "PowerShell" in name else "bash"
    assert _verdict(TWO_ENVIRONMENTS_BLOCK[name], shell).startswith("block:")


def test_two_environments_on_an_undeclared_workflow_are_not_judged():
    assert _verdict("gh workflow run other.yml -f environment=a -f environment=b",
                    "bash") == "allow"


def test_one_environment_beside_another_input_is_still_the_declared_deploy():
    assert _verdict("gh workflow run deploy.yml -f environment=production "
                    "-f version=1", "bash") == "env:prod"


# --- must-block: an unreadable dispatch target stays could-not-tell ---------

BASH_BLOCK = {
    "a workflow name held in a variable": "W=workflow; gh $W run deploy.yml -f environment=production",
    "gh held in a variable": "G=gh; $G workflow run deploy.yml -f environment=production",
    "a loop that includes gh": 'for p in python gh; do "$p" -r main; done',
    "a loop over gh with a dispatch": 'for p in gh; do "$p" workflow run deploy.yml; done',
    "two assignments, one is gh": "P=python; P=gh; $P -r main",
    "an assignment guarded by &&": '[ -n "$x" ] && P=python; $P -r main',
    "an assignment in a branch": "if true; then P=python; fi; $P -r main",
    "a variable read from input": "P=python; read P; $P -r main",
    "a wrapper bound to the variable": "P=timeout; $P -r main",
    "a shell bound to the variable": 'P=bash; $P -c "$CMD"',
    "an unbound variable program": 'echo "x"; $CMD',
    "an unbound variable with a flag gh has": 'echo ok; $X -r main',
    "a subcommand held in a variable": 'echo "x"; gh $SUB run deploy.yml -f environment=production',
    "a substitution as the subcommand": 'echo "x"; gh $(echo workflow) run deploy.yml',
    "a nested shell fed by a pipe": 'echo "gh workflow run deploy.yml" | bash; echo "$?"',
    "a dispatch with a variable input": 'echo "x"; gh workflow run deploy.yml -f environment=$E',
    "a variable program fed an echo": "echo 'x' | $SH -s",
    "a dispatch of a workflow named by id": 'gh workflow run 12345; echo "$?"',
    "an api dispatch to a variable workflow":
        'gh api -X POST repos/o/r/actions/workflows/$WF/dispatches -f ref=main; echo "$?"',
}


@pytest.mark.parametrize("name", BASH_BLOCK)
def test_an_unreadable_bash_dispatch_target_stays_could_not_tell(name):
    # `main` adds "could not tell" to any Block that lacks the words.
    assert _verdict(BASH_BLOCK[name], "bash").startswith("block:")


# A command word that is a variable is credited only when the WHOLE command
# reads in the whitelist grammar (`_bound_grammar`): it binds the name once to
# a listed interpreter and holds nothing else but safe commands. `workflow`
# and `dispatches` are off these lines, so only the grammar stands in the way.
# The full corpus, and the real-bash oracle, are test_promote_bound_grammar.py.
#
# Three harmless shapes the first drafts credited are could-not-tell again,
# as on main, because the grammar has no pipe, no `&&` and no expansion in a
# bound value: the price of a rule that fails closed.
REOPENED_BLOCK = {
    "a pipe into a filter beside a bound program":
        "P=bin/php; $P -v | head -1; $P -r 'die(\"x\\n\");'",
    "a program path assigned after cd &&":
        "cd /repo && P=bin/php; $P -r 'echo 1;'",
    "a loop list whose entries start with an environment directory":
        'for p in /c/Python313/python.exe "$LOCALAPPDATA/Programs/Python/Python313/python.exe"; '
        'do "$p" -c "import pytest; print(1)"; done',
}


@pytest.mark.parametrize("name", REOPENED_BLOCK)
def test_a_shape_outside_the_grammar_is_could_not_tell_again(name):
    assert _verdict(REOPENED_BLOCK[name], "bash").startswith("block:")


# A bound program is an interpreter, and an interpreter handed code runs it:
# `p=python; $p -c 'import os; os.system("g"+"h wor"+"kflow run ...")'` sent
# a production dispatch to a stub gh in real bash (fifth review round). Each
# of these was must-allow until then; all are could-not-tell again, as on
# main. The option spellings are in test_promote_bound_grammar.py.
CODE_BLOCK = {
    "the line the fifth review ran":
        "p=python; $p -c 'import os; os.system(\"g\"+\"h wor\"+\"kflow run "
        "deploy.yml -f environ\"+\"ment=production\")'",
    "a loop variable bound to literal programs, given -c":
        'for p in python python3; do echo "=== $p"; "$p" -I -c "import sys; print(sys.version)"; done',
    "a loop list of interpreter paths, given -c":
        'for p in /c/Python313/python.exe /c/Python312/python.exe; '
        'do "$p" -c "import pytest; print(1)"; done',
    "a program path assigned before use, given -r":
        "P=bin/php; $P -v; $P -r 'die(\"x\\n\");'",
    "a program path assigned after a cd, given -r":
        "cd /repo; P=bin/php; $P -r 'echo 1;'",
    "a program path assigned on its own line, given -r":
        "P=bin/php\n$P -v\n$P -r 'echo 1;'",
    "two names, the second given -c":
        'A=python; B=python3; $A -V; "$B" -c "print(1)"',
}


@pytest.mark.parametrize("name", CODE_BLOCK)
def test_a_bound_interpreter_handed_code_is_could_not_tell_again(name):
    assert _verdict(CODE_BLOCK[name], "bash").startswith("block:")



BOUND_BLOCK = {
    "a prefix assignment rebinds": "p=python; A=1 p=gh; $p $a $b",
    "a || branch rebinds": "p=python; false || p=gh; $p $a $b",
    "an if branch rebinds": "p=python; if true; then p=gh; fi; $p $a $b",
    "a comment hides nothing: the next line uses the rebound name":
        "p=python; p=gh # c\n$p $a $b",
    "an append rebinds": "p=g; p+=h; $p $a $b",
    "a brace group rebinds": "p=python; { p=gh; }; $p $a $b",
    "a substitution binds": "p=$(echo gh); $p $a $b",
    "an array element rebinds": "p=python; p[0]=gh; $p $a $b",
    "export rebinds": "p=python; export A=1 p=gh; $p $a $b",
    "declare of a computed name rebinds": 'p=python; declare "$r=gh"; $p $a $b',
    "a nameref rebinds": "p=python; declare -n q=p; q=gh; $p $a $b",
    "a sourced file rebinds": "p=python; . ./s; $p $a $b",
    "a while condition rebinds": "p=python; while p=gh; do break; done; $p $a $b",
    "a binding read from a comment": ": # ;p=python\n$p $a $b",
    "a binding read from a quoted string": "echo ';p=python;'; $p $a $b",
    "a loop body rebinds the loop variable":
        "for p in python python3; do p=gh; $p $a; done",
    "a binding that comes after the use": "$p $a $b; p=python",
    "a binding backgrounded": "p=python & $p $a $b",
    "a binding on a pipe": "p=python | cat; $p $a $b",
    "a here-document line": "p=python; cat <<EOF\np=gh\nEOF\n$p $a $b",
    # one bound variable does not clear a different, unbound command word
    "another variable after a prefix assignment": "p=python; $p -V; X=1 $q $a $b",
    "another variable after if": "p=python; $p -V; if $q $a $b; then :; fi",
    "another variable after !": "p=python; $p -V; ! $q $a $b",
    "another variable after while": "p=python; $p -V; while $q $a $b; do break; done",
    "another variable after time": "p=python; $p -V; time $q $a $b",
    "another variable after env": "p=python; $p -V; env $q $a $b",
    "another variable after nohup": "p=python; $p -V; nohup $q $a $b",
    "another variable after sudo": "p=python; $p -V; sudo $q $a $b",
    "another variable after timeout": "p=python; $p -V; timeout 5 $q $a $b",
    "another variable in a brace group": "p=python; $p -V; { $q $a $b; }",
    "another variable after a wrapper not on any list": "p=python; $p -V; nice $q $a $b",
    "the same name used as a different word": "p=python; $p -V; $p$q $a $b",
}


@pytest.mark.parametrize("name", BOUND_BLOCK)
def test_a_binding_the_line_cannot_prove_stays_could_not_tell(name):
    assert _verdict(BOUND_BLOCK[name], "bash").startswith("block:")


# A `#` comment may hold an apostrophe: it must not open a quote that swallows
# the next lines into one inert statement. A line with a comment is not tidied.
COMMENT_BLOCK = {
    "an apostrophe in a comment before a dispatch of a declared workflow":
        'echo "start" # don\'t wait\n'
        'gh workflow run deploy.yml --ref main -f environment=production\n'
        'echo "done" # that\'s it',
    "an apostrophe in a comment after a cd":
        'cd repo # don\'t forget\n'
        'gh workflow run deploy.yml --ref main -f environment=production\n'
        "ls # that's all",
    "an apostrophe in a comment before a variable workflow":
        'echo "start" # don\'t wait\n'
        'gh workflow run $W -f environment=production\n'
        'echo "done" # that\'s it',
}


@pytest.mark.parametrize("name", COMMENT_BLOCK)
def test_a_comment_apostrophe_never_hides_a_dispatch_from_the_gate(name):
    assert _verdict(COMMENT_BLOCK[name], "bash").startswith("block:")


PS_BLOCK = {
    "a variable list assigned from a shell": "$a, $b = bash -c $c",
    "a variable list assigned from a program": "$a, $b = & $c",
    "a variable assigned from a shell": "$a = bash -c $c",
    "a call on a variable program": "& $cmd $args",
    "a call operator inside an assignment": "$x = & $g $a",
    "a call operator in a parenthesis": "[void](& $g $a)",
    "a launcher fed variables": "$g = 'x'; Start-Process $g -ArgumentList $a",
    "a process started from a type": "[System.Diagnostics.Process]::Start($g, $a)",
    "a program started by the VisualBasic shell":
        "[Microsoft.VisualBasic.Interaction]::Shell($c)",
    "a scriptblock invoked from a variable": "$sb = Get-Command $x; $sb.Invoke()",
    "a scriptblock built from text": "$sb = [scriptblock]::Create($c); $sb.Invoke()",
    "gh with a variable subcommand": "$x = gh $sub run deploy.yml",
    "gh in a parenthesis": "$p = (gh api $e)",
    "gh named through a variable alias": "Set-Alias g $x; g workflow run deploy.yml",
    "a workflow spelled out": "$g='gh'; & $g workflow run deploy.yml",
    "a COM shell": "$sh = New-Object -ComObject WScript.Shell; $sh.Run($c)",
    # The expression rule holds the WHOLE line to a whitelist
    # (`_ps_line_runs_nothing`). Each line below was let through by the list of
    # known launchers alone; the ones marked ran gh in real pwsh 7 beside a
    # stub gh (the author's oracle run of 2026-12-12; not repeated by CI).
    "a call operator on a parenthesis": "& ($g) $a",                      # ran gh
    "a cast variable list assigned from a shell": "[string]$a, $b = bash -c $c",  # ran gh
    "a scoped variable list assigned from a shell": "$script:a, $b = bash -c $c",  # ran gh
    "a braced variable list assigned from a shell": "$a, ${b} = bash -c $c",  # ran gh
    "a static call on a type held in a variable":
        "$t = [powershell]; $t::Create().AddScript($c).BeginInvoke()",    # ran gh
    "a static call on a type cast from a variable": "$t = [type]$n; $t::Shell($c)",
    "a method the list does not hold": "$x.Create($c)",
    "a COM object opened by a method no launcher list names":
        "$sh = New-Object -Com $n; $sh.Open($g)",
    "an unlisted type behind an assignment with no blanks":
        "$r=[Microsoft.VisualBasic.Interaction]::Shell($c)",
    "a process started inside a chained assignment":
        "$a = $b = [Diagnostics.Process]::Start($g, $a)",
    "a shell behind a cast": "[void](cmd /c $c)",                         # ran gh
    "a shell in a list": "1, (pwsh -c $c)",                               # ran gh
    "a script written and run": "[IO.File]::WriteAllText('z.ps1', $c); .\\z.ps1",  # ran gh
    "a variable list assigned from a program no list names": "$a, $b = mytool $c",
    # Round 4: what an expression statement DEFINES for a literal command word
    # elsewhere on the line. Each sent a production dispatch to a stub gh in
    # real pwsh 7 (the independent re-attack of 2026-12-12).
    "an alias provider variable with a parenthesised value":
        "$alias:h=('g'+'h'); h ('wor'+'kflow') run deploy.yml --ref main "
        "-f environment=production",                                      # ran gh
    "an alias provider variable, the dispatch behind a cast":
        "$g='g'+'h'; $w='wor'+'kflow'; $alias:h=$g; "
        "[void](h $w run deploy.yml --ref main -f environment=production)",  # ran gh
    "a file written and run, its extension split":
        "$c='g'+'h wor'+'kflow run deploy.yml --ref main -f environment=production'; "
        "$n='x.c'+'md'; [IO.File]::WriteAllText($n,'@'+$c); .\\x",        # ran gh
    "a function provider variable":
        "$function:h={ & ('g'+'h') @args }; $v.Name.Trim(); h ('wor'+'kflow') run deploy.yml",
    "a braced alias provider variable":
        "${alias:h}=('g'+'h'); h ('wor'+'kflow') run deploy.yml",
    "a command the safe list does not hold, after an assignment in an index":
        "$v.Name.Trim(); $q=@(0,0); $q[(1)]=.\\x",
    "a written file run from a string subexpression":
        "$n='x.c'+'md'; [IO.File]::WriteAllText($n,$c); \"$(.\\x)\"",
}

# What `_ps_line_runs_nothing` refuses on its own, whatever else stands in the
# way of the same line.
PS_LINE_REFUSES = {
    "a launcher spelled with a backtick": "$x = 1; i`ex $c",
    "a member named by a variable": "$x.$m($c)",
    "a static member named by a variable": "[Environment]::$m($c)",
    "a member named by a string": '$x."Create"($c)',
    "a call operator": "$x = 1; & $g",
    "a dot-source": "$x = 1; . $g",
    "a launcher inside a string subexpression": '"$(iex $c)"',
    "a type in a parenthesis": "([type]$n)::Start($g)",
    "a static call on a variable": "$t::Shell($c)",
    "a generic type": "[System.Collections.Generic.List[string]]::new()",
    "an interpreter": "$v = python -c $c",
    "a wrapper": "$v = env $g",
    "a program file": "$v = .\\tool.exe $a",
    "a method that takes a script block": "$x.ForEach($sb)",
    "ExpandString": "$ExecutionContext.InvokeCommand.ExpandString($e)",
    # Round 4, one line per rule of `_ps_commands_listed`: each is refused by
    # that rule and by no other.
    "a backtick": "$v.Name; Write-Output a`tb",
    "a hash": "$v.Name; Write-Output a#b",
    "a character outside ASCII": "$v.Name; Write-Output caf\u00e9",
    "a quote glued to a word": "$v.Name; Write-Output a'b'",
    "a word glued to a closing quote": "$v.Name; Write-Output 'a'b",
    "a doubled quote": "$v.Name; Write-Output 'a''b'",
    "a quote left open": "$v.Name; Write-Output 'a",
    "a here-string with text after its opener": "$t=@' \nx\n'@\n$v.Name",
    "a here-string holding a quote": "$t=@'\nit's\n'@\n$v.Name",
    "a quote inside a string subexpression": "$v.Name; \"a $('b') c\"",
    "a command inside a string subexpression": "$v.Name; \"a $(h one) c\"",
    "an alias drive variable": "$v.Name; $alias:h",
    "a braced drive variable": "$v.Name; ${alias:h}",
    "an environment variable assigned": "$v.Name; $env:PATH = $p",
    "a provider path": "$v.Name; Get-Content alias:h",
    "a name after an equals sign the lexer does not split": "$v.Name; $q[(1)]=h",
    "a command the safe list does not hold": "$v.Name; h one",
    "a path as a command": "$v.Name; ./x",
    "a member name handed to ForEach-Object": "$v.Name; $f | ForEach-Object Invoke",
    "New-Object of a type": "$v.Name; New-Object Text.StringBuilder",
    "a keyword the list does not hold": "$v.Name; try { 1 } finally { 2 }",
    "a word after a keyword": "$v.Name; foreach ($i in 1) { 2 } h",
    "a name where an operand stands": "$v.Name; $a -eq h",
    "a command after an assignment": "$v.Name; $a = h one",
    "a command in a parenthesis": "$v.Name; Write-Output (h one)",
    "a static member the type's list does not hold":
        "[Environment]::SetEnvironmentVariable($n, $p)",
    "a command named with a digit": "$v.Name; 7h one",
    "ForEach-Object with no script block": "$v.Name | ForEach-Object",
    "Where-Object with its block on the next line": "$v.Name | Where-Object\n{ 1 }",
    "a provider path inside a string": "$v.Name; Get-Item 'alias:h'",
    "a cast to a type the lists do not hold": "[Windows.Markup.XamlReader]$x",
    "an attribute": "[ValidateScript({ $true })]$z = 1",
    "a command after in": "foreach ($i in zq) { 1 }",
    "a script block assigned": "$v.Name; $f = { 1 }",
    "a script block as a hashtable value":
        "$v.Name; 1 | Select-Object @{n='a';e={ 1 }}",
    "a script block handed to a method with no parenthesis": "(1,2).ForEach{ 1 }",
    "a script block as an operand": "$v.Name; 'a' -replace 'a', { 1 }",
    "a script block as an argument": "$v.Name; 1 | Sort-Object { 1 }",
    "a file written beside a cmdlet":
        "[IO.File]::WriteAllText($n, $t); Get-Date",
    "a directory made beside a cmdlet":
        "[IO.Directory]::CreateDirectory($d); Get-WinEvent -ListLog $l",
    "a redirection": "$v.Name.Trim() > out.txt",
    "an environment variable in a list assignment": "$env:PSModulePath, $b = $p, 1",
    "an environment variable as a foreach variable":
        "foreach ($env:PSModulePath in $p) { 1 }",
    "an environment variable incremented": "$v.Name; $env:N++",
    "an environment variable in an assigned parenthesis": "($env:PATH) = $p",
}

# `_ps_commands_listed` reads the command words twice, with the lexer and
# without it, and both must pass. Each reading is held on its own here, so
# neither can lean on the other.
PS_LEXED_REFUSES = {
    "a command the safe list does not hold": "$v.Name; h one",
    "a path": "$v.Name; ./x",
    "a call operator": "& $f",
    "a member name handed to ForEach-Object": "$f | ForEach-Object Invoke",
    "New-Object of a type": "New-Object Text.StringBuilder 8",
    "New-Object of an array with a word after it": "New-Object byte[] 8 h",
    "foreach with no parenthesis": "$f | foreach",
    "a word after a keyword": "if ($a) h",
    "the percent alias": "$f | %",
    "a name where an operand stands": "$a -eq h",
    "a command after an assignment": "$a = h one",
    "a command glued to an assignment": "$a=h",
    "a command after a second assignment": "$a, $b=h",
    "a hashtable value that is a command": "$u = @{a=h}",
    "a command in a parenthesis": "Write-Output (h one)",
    "a command in a script block": "$f = { h one }",
    "a command named with a digit": "7h one",
}
PS_SEGMENT_REFUSES = {
    "a command the safe list does not hold": "$v.Name; h one",
    "the percent alias after a pipe": "$f | % { 1 }",
    "a path after a group": "Write-Output (1) .\\x",
    "a command after a block": "if ($a) { 1 } h",
    "a command in a parenthesis": "Write-Output (h one)",
    "a dot-source": "$v.Name; . x",
    "a command on the next line": "$v.Name\nh one",
}


def _masked(line):
    masked = helper._ps_mask(line)[0]  # pylint: disable=protected-access
    return masked, "@{" in masked


@pytest.mark.parametrize("name", PS_LEXED_REFUSES)
def test_the_lexer_reading_refuses_a_command_word_off_the_list(name):
    masked, hashed = _masked(PS_LEXED_REFUSES[name])
    assert not helper._ps_lexed_listed(masked, hashed, 0)  # pylint: disable=protected-access


@pytest.mark.parametrize("name", PS_SEGMENT_REFUSES)
def test_the_lexer_free_reading_refuses_a_command_word_off_the_list(name):
    masked, hashed = _masked(PS_SEGMENT_REFUSES[name])
    assert not helper._ps_segments_listed(masked, hashed)  # pylint: disable=protected-access


@pytest.mark.parametrize("name", [
    n for n in PS_ALLOW if n != "gh read-only beside an expression"])
def test_both_readings_take_every_must_allow_powershell_line(name):
    masked, hashed = _masked(PS_ALLOW[name])
    assert helper._ps_lexed_listed(masked, hashed, 0)  # pylint: disable=protected-access
    assert helper._ps_segments_listed(masked, hashed)  # pylint: disable=protected-access


def test_the_lexer_free_reading_is_part_of_the_whitelist():
    """A line only the lexer-free reading refuses: to the lexer `.\\x` is an
    argument of Write-Output."""
    line = "Write-Output (1) .\\x"
    masked, hashed = _masked(line)
    assert helper._ps_lexed_listed(masked, hashed, 0)  # pylint: disable=protected-access
    assert not helper._ps_commands_listed(line)  # pylint: disable=protected-access


def test_the_lexer_reading_is_part_of_the_whitelist():
    """A line only the lexer reading refuses: its first word is a variable."""
    line = "$a -eq h"
    masked, hashed = _masked(line)
    assert helper._ps_segments_listed(masked, hashed)  # pylint: disable=protected-access
    assert not helper._ps_commands_listed(line)  # pylint: disable=protected-access


@pytest.mark.parametrize("line", [
    "$x = $env:TEMP", "Write-Output $env:PATH", "if ($env:CI) { 1 }",
    "$a = $env:A + $env:B", "$u = @{a=$env:X; b=1}", '"$env:TEMP\\a".Trim()',
    "foreach ($i in 1)\n{ if ($i) { 1 } elseif ($a) { 2 } else { 3 } }",
    "1 | ForEach-Object { $_.ToString() } | Where-Object { $_ }",
    "[IO.File]::WriteAllText($n, $t); $n.Trim()",
])
def test_an_environment_read_and_a_write_beside_no_cmdlet_pass(line):
    assert helper._ps_commands_listed(line)  # pylint: disable=protected-access


def test_the_lexer_reading_fails_closed_past_its_depth():
    assert helper._ps_lexed_listed("Get-Date", False, 0)  # pylint: disable=protected-access
    assert not helper._ps_lexed_listed("Get-Date", False, helper._PS_DEPTH)  # pylint: disable=protected-access
    deep = "(" * 30 + "1" + ")" * 30
    assert not helper._ps_commands_listed("$v = " + deep)  # pylint: disable=protected-access


@pytest.mark.parametrize("name", PS_LINE_REFUSES)
def test_a_powershell_line_outside_the_whitelist_is_refused(name):
    assert not helper._ps_line_runs_nothing(PS_LINE_REFUSES[name])  # pylint: disable=protected-access


@pytest.mark.parametrize("name", [
    n for n in PS_ALLOW if n != "gh read-only beside an expression"])  # the reader's own case
def test_every_must_allow_powershell_line_is_inside_the_whitelist(name):
    assert helper._ps_line_runs_nothing(PS_ALLOW[name])  # pylint: disable=protected-access


@pytest.mark.parametrize("text,expect", [
    ("'a' + \"b\"", ("$_Q + $_Q", [])),
    ("$t=@'\n<b>x; y</b>\n'@\n$t", ("$t=$_Q\n$t", [])),
    ('"who: $($id.Name) $(Get-Date)"', ("$_Q", ["$id.Name", "Get-Date"])),
    ("@{a='b';c=1}", ("@{a=$_Q;c=1}", [])),
    ("Write-Output a'b'", None), ("'a'b", None), ("'a''b'", None), ("'a", None),
    ("h`x", None), ("a#b", None), ("${v}", None), ("caf\u00e9", None), ("a\x0cb", None),
    ("$t=@'x\n'@", None), ("$t=@'\nit's\n'@", None), ('"$(\'a\')"', None),
    ('"$(a"', None),
])
def test_the_powershell_mask_takes_only_quotes_that_read_one_way(text, expect):
    assert helper._ps_mask(text) == expect  # pylint: disable=protected-access


@pytest.mark.parametrize("kind,member,ok", [
    ("[Environment]", "GetEnvironmentVariable", True),
    ("[System.Environment]", "NewLine", True),
    ("[Environment]", "SetEnvironmentVariable", False),
    ("[Environment]", "Exit", False), ("[Math]", "Min", True),
    ("[IO.File]", "AppendAllText", True), ("[IO.File]", "Open", True),
    ("[System.IO.File]", "Replace", False), ("[IO.Directory]", "Delete", False),
    ("[Security.Principal.WindowsIdentity]", "GetCurrent", True),
    ("[System.Xml.XmlReader]", "Create", True), ("[xml]", "new", False),
    ("[Diagnostics.Process]", "Start", False), ("[powershell]", "Create", False),
    ("[scriptblock]", "Create", False), ("[IO.File]", "", False),
])
def test_a_static_member_is_cleared_by_type_and_by_name(kind, member, ok):
    assert helper._ps_static_listed(kind, member) is ok  # pylint: disable=protected-access


@pytest.mark.parametrize("statement,expect", [
    ("$a, $b = bash -c $c", True), ("$a,$b=bash -c $c", True),
    ("[string]$a, $b = cmd /c $c", True), ("$script:a, ${b} = sh -c $c", True),
    ("$a, $b = .\\gh.cmd", True), ("$a, $b = 1, 2", False),
    ("$a, $b = $x", False), ("$a = bash -c $c", False),
    ("$v = [Environment]::GetEnvironmentVariable($n,$s)", False),
    ("Level=1,2,3", False), ("$h = @{a=1,2}", False),
])
def test_a_list_assigned_from_a_command_is_told_from_a_list_of_values(statement, expect):
    assert helper._ps_list_from_command(statement) is expect  # pylint: disable=protected-access


@pytest.mark.parametrize("name", PS_BLOCK)
def test_an_unreadable_powershell_dispatch_target_stays_could_not_tell(name):
    assert _verdict(PS_BLOCK[name], "powershell").startswith("block:")


# --- the administrator check (CLDDEV-365) -----------------------------------
# One expression, cleared as a whole and only on a line the whitelist passes
# with a number in its place.

ADMIN = ("([Security.Principal.WindowsPrincipal]"
         "[Security.Principal.WindowsIdentity]::GetCurrent())"
         ".IsInRole('Administrators')")
ADMIN_ALLOW = {
    "the reported line":
        '"now=$(Get-Date -Format o); tz=$((Get-TimeZone).Id); '
        'elevated=$(' + ADMIN + '); user=$(whoami)"',
    "alone": ADMIN,
    "assigned": "$a = " + ADMIN + "; $a",
    "in a condition": "if (" + ADMIN + ") { 'yes' } else { 'no' }",
    "negated": "if (-not " + ADMIN + ") { 'no' }",
    "the enum role": ADMIN.replace(
        "'Administrators'", "[Security.Principal.WindowsBuiltInRole]::Administrator"),
    "the System prefix and another letter case": ADMIN.replace(
        "[Security", "[system.security").replace("IsInRole", "isinrole"),
    "a double-quoted role": ADMIN.replace("'", '"'),
}
ADMIN_BLOCK = {
    # another command on the line
    "a call operator beside it": ADMIN + "; & $g $a",
    "a shell beside it": ADMIN + "; $x = bash -c $c",
    "a launcher beside it": ADMIN + "; $x = 1; iex $c",
    "a call operator in the same string":
        '"elevated=$(' + ADMIN + '); $(& $g $a)"',
    "an unlisted command in the same string":
        '"elevated=$(' + ADMIN + '); $(h one)"',
    "an alias defined beside it":
        "$alias:h=('g'+'h'); " + ADMIN + "; h ('wor'+'kflow') run deploy.yml",
    "a type defined beside it": "Add-Type $c; " + ADMIN,
    "a file named like the user name program written beside it":
        "[IO.File]::WriteAllText('whoami', $c); " + ADMIN + "; whoami",
    "a dispatch beside it": ADMIN + "; gh workflow run $w",
    "a dispatch in the body it guards":
        "if (" + ADMIN + ") { gh workflow run $w }",
    # what stands around the expression
    "the argument of a method the list does not hold":
        "$x.Create" + ADMIN,
    "the argument of a static launcher":
        "[Diagnostics.Process]::Start(" + ADMIN + ", $a)",
    "called": "& " + ADMIN,
    "a member called on the result": ADMIN + ".Foo($c)",
    "a word glued behind it": ADMIN + "h",
    # an expression that only looks like it
    "a role held in a variable": ADMIN.replace("'Administrators'", "$r"),
    "a role made by a call": ADMIN.replace("'Administrators'", "(& $g $a)"),
    "another member of the principal": ADMIN.replace("IsInRole", "Foo"),
    "another type": ADMIN.replace("WindowsPrincipal", "Other"),
}


@pytest.mark.parametrize("name", ADMIN_ALLOW)
def test_an_administrator_check_is_not_could_not_tell(name):
    assert _verdict(ADMIN_ALLOW[name], "powershell") == "allow"


@pytest.mark.parametrize("name", ADMIN_BLOCK)
def test_an_administrator_check_vouches_for_nothing_else(name):
    assert _verdict(ADMIN_BLOCK[name], "powershell").startswith("block:")


def test_a_declared_deploy_beside_an_administrator_check_is_still_a_deploy():
    line = "gh workflow run manual-site-deploy.yaml; " + ADMIN
    assert _verdict(line, "powershell") != "allow"


def test_an_administrator_check_a_lone_carriage_return_split_is_not_cleared():
    text, plain = helper.as_read(ADMIN + "\r.\\x")
    with pytest.raises(helper.Block):
        helper.decide(text, "powershell", plain)


# --- unit cases for the pieces ----------------------------------------------


@pytest.mark.parametrize("line,expect", [
    (ADMIN, "1"), ("$a = " + ADMIN, "$a = 1"), ("$(" + ADMIN + ")", "$(1)"),
    (ADMIN + "h", None), (ADMIN + ".Foo", None), (ADMIN + ".5", None),
    ("Write-Output " + ADMIN, None),
    ("$x.Trim" + ADMIN, None), ("[void]" + ADMIN, None), ("`" + ADMIN, None),
])
def test_the_administrator_check_is_taken_out_only_where_it_stands_alone(line, expect):
    out = helper._ps_admin_check_out(line)  # pylint: disable=protected-access
    assert out == (line if expect is None else expect)


def test_the_administrator_check_stays_on_a_line_off_the_whitelist():
    line = ADMIN + "; h one"
    assert helper._ps_admin_check_out(line) == line  # pylint: disable=protected-access


def test_an_administrator_check_is_not_taken_out_of_a_plain_reading():
    could = helper._could_send_a_dispatch  # pylint: disable=protected-access
    assert not could(ADMIN, "powershell")
    assert could(ADMIN, "powershell", True)

@pytest.mark.parametrize("text,expect", [
    ('echo "it\'s"; $G -r main; echo \'x $G\'', 'echo "it\'s"; $G -r main; echo \'    \''),
    ("echo 'a b'", "echo '   '"),
])
def test_the_single_quote_mask_reads_quotes_as_bash_does(text, expect):
    assert helper._mask_single_quotes(text) == expect  # pylint: disable=protected-access


@pytest.mark.parametrize("text,expect", [
    ('echo "a b"; gh pr view 1', " true ; gh pr view 1"),
    ('gh auth status 2>&1 | grep -B1 "A b"', "gh auth status 2>&1 ; true "),
    ('gh pr view 1; grep x "a b"', "gh pr view 1; true "),
    ('gh x --comment "a b"', 'gh x --comment "a b"'),
    ('gh pr view 1; cat "a $B"', 'gh pr view 1; true '),
])
def test_tidy_rewrites_only_what_cannot_change_what_runs(text, expect):
    assert helper._tidy(text) == expect  # pylint: disable=protected-access


@pytest.mark.parametrize("text", [
    'echo "$(gh x)"', "echo `x`", "a() { b; }", 'alias g=x; echo "$?"',
    "echo x <<EOF\nEOF", 'eval "$C"; echo ok', "echo 'unterminated",
])
def test_tidy_gives_up_on_a_construct_that_could_change_a_statement(text):
    assert helper._tidy(text) is None  # pylint: disable=protected-access


# --- the full gate ----------------------------------------------------------
#
# bash syntax runs on the sh gate; PowerShell syntax on the ps1 gate (slow, and
# skipped where PowerShell 7 does not resolve, like every .ps1 case).

@pytest.fixture(name="repo")
def _repo(tmp_path):
    made = tree.Repo(tmp_path)
    _write_map(made, MAP)
    return made


def test_gate_a_declared_dispatch_beside_an_echo_still_blocks_as_dirty(repo):
    """The tree is dirty: the declared deploy's own precondition fires, not
    could-not-tell and not allow."""
    repo.dirty_main()
    code, err = gate(repo, "gh api -X POST repos/o/r/actions/workflows/deploy.yml"
                     "/dispatches -f ref=main -f 'inputs[environment]=development'"
                     '; echo "rc=$?"', "sh")
    assert code == 2, err
    assert "dirty" in err and "(dev" in err
    assert CNT not in err


def test_gate_an_undeclared_dispatch_beside_an_echo_runs_from_a_dirty_tree(repo):
    repo.dirty_main()
    code, err = gate(repo, "gh workflow run ci.yml -f environment=anything; "
                     'echo "rc=$?"; gh auth status 2>&1 | grep -B1 "Active account"',
                     "sh")
    assert code == 0, err
    assert err == ""
    assert repo.in_flight() is None


@pytest.mark.parametrize("command", [
    "echo \"gh workflow run deploy.yml -f environment=production\" | bash; echo \"$?\"",
    "G=gh; $G workflow run deploy.yml -f environment=production",
    "W=workflow; gh $W run deploy.yml -f environment=production",
    "for p in python gh; do \"$p\" -r main; done",
    "echo ok; $CMD",
    # fifth review round: a bound interpreter handed code that runs gh
    "p=python; $p -c 'import os; os.system(\"g\"+\"h wor\"+\"kflow run "
    "deploy.yml -f environ\"+\"ment=production\")'",
])
def test_gate_an_unreadable_dispatch_target_blocks_before_any_precondition(repo, command):
    repo.dirty_main()
    code, err = gate(repo, command, "sh")
    assert code == 2, err
    assert CNT in err
    assert "dirty" not in err
    assert repo.in_flight() is None


def test_gate_a_dispatch_given_two_environments_blocks_before_any_precondition(repo):
    """The re-attack's line: the clean tree lets the dev deploy run, so
    nothing but could-not-tell stands between the line and the second,
    production, environment."""
    code, err = gate(repo, "p=python; $p a; gh workflow run deploy.yml "
                     "-f environment=development -f environment=production", "sh")
    assert code == 2, err
    assert CNT in err
    assert repo.in_flight() is None


@pytest.mark.parametrize("flavour", tree.FLAVOURS[1:])
def test_gate_a_command_defined_by_a_powershell_expression_blocks(flavour, repo):
    code, err = gate(repo, "$alias:h=('g'+'h'); h ('wor'+'kflow') run deploy.yml "
                     "--ref main -f environment=production", flavour)
    assert code == 2, err
    assert CNT in err


@pytest.mark.parametrize("flavour", tree.FLAVOURS[1:])
def test_gate_a_powershell_expression_line_runs_and_a_call_on_a_variable_blocks(
        flavour, repo):
    repo.dirty_main()
    code, err = gate(repo, "[Environment]::GetEnvironmentVariable('X','User'); "
                     "$id = [Security.Principal.WindowsIdentity]::GetCurrent(); "
                     '"who: $($id.Name)"', flavour)
    assert code == 0, err
    assert err == ""
    code, err = gate(repo, "[Environment]::GetEnvironmentVariable('X','User'); "
                     "& $cmd $args", flavour)
    assert code == 2, err
    assert CNT in err
