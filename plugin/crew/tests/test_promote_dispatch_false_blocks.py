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
        'for p in python python3; do echo "=== $p"; "$p" -I -c "import sys; print(sys.version)"; done',
    "a loop list whose entries start with an environment directory":
        'for p in /c/Python313/python.exe "$LOCALAPPDATA/Programs/Python/Python313/python.exe"; '
        'do "$p" -c "import pytest; print(1)"; done',
    "a program path assigned before use":
        "P=bin/php; $P -v | head -1; $P -r 'die(\"x\\n\");'",
    "a program path assigned after a cd":
        "cd /repo && P=bin/php; $P -r 'echo 1;'",
    "a literal dispatch of an undeclared workflow, then an echo of $?":
        "gh workflow run site-lambda.yaml --ref main -f site=a -f environment=dev-mig; "
        'echo "exit=$?"; gh auth status 2>&1 | grep -B1 "Active account: true"',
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


PS_BLOCK = {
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
}


@pytest.mark.parametrize("name", PS_BLOCK)
def test_an_unreadable_powershell_dispatch_target_stays_could_not_tell(name):
    assert _verdict(PS_BLOCK[name], "powershell").startswith("block:")


# --- unit cases for the pieces ----------------------------------------------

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
])
def test_gate_an_unreadable_dispatch_target_blocks_before_any_precondition(repo, command):
    repo.dirty_main()
    code, err = gate(repo, command, "sh")
    assert code == 2, err
    assert CNT in err
    assert "dirty" not in err
    assert repo.in_flight() is None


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
