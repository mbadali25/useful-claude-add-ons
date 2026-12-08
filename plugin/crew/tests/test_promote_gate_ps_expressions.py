"""crew 1.3.230: PowerShell expression statements are not run-time commands.

`$c=$c -replace ...` and `$c=$c.Substring(0,9)` reached the dispatch reader's
`hole` as command words made at run time, so a read-only process listing
(`$now=Get-Date; ...`) was refused as a dispatch crew could not read. The
must-allow table is cut from that refusal and its neighbours. The must-block
table is everything the exemption must not reach: a call operator, a method
that runs something, a command built from variables, quoting the walker does
not follow, and a line naming a dispatch.
"""
import json

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import _promote_dispatch as helper
import test_promote_gate_effective_tree as tree
from test_promote_gate_dispatch import _write_map, gate

DEV = "gh workflow run deploy.yml -f environment=development"
PROD = "gh workflow run deploy.yml -f environment=production"


@pytest.fixture(name="flavour", params=tree.FLAVOURS_DEFAULT)
def _flavour(request):
    return request.param


@pytest.fixture(name="project", autouse=True)
def _project(tmp_path, monkeypatch):
    (tmp_path / ".crew").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CREW_MAP_DIRTY", raising=False)
    (tmp_path / ".crew" / "verify.json").write_text(json.dumps(
        {"environments": {"dev": {"deploy": DEV}, "prod": {"deploy": PROD}}}),
        encoding="utf-8")


LISTING = """$now=Get-Date; $all=Get-CimInstance Win32_Process; $ids=@{}
foreach($p in $all){$ids[[int]$p.ProcessId]=$p}
$all | Where-Object { $_.Name -match '^(bash|gh|git)\\.exe$' -and $_.Name -ne 'conhost.exe' } | ForEach-Object {
 $c=[string]$_.CommandLine
 $c=$c -replace '(?i)(token|pwd)([=:\\s]+)\\S+','$1$2***' -replace '://[^/\\s:]+:[^@\\s]+@','://***@'
 if($c.Length -gt 260){$c=$c.Substring(0,260)}
 "{0}|{1:N1}h|{2}" -f $_.ProcessId,($now-$_.CreationDate).TotalHours,($c -replace '\\s+',' ')
}"""

ALLOWED = [
    LISTING,
    "$c=$c -replace 'a','b'",
    "$c = $c -replace 'a','b'",
    "$c=$c.Substring(0,260)",
    "Get-Process | Where-Object { $_.ProcessName -match '^wsl' }",
    "$_.Message -replace '<[^>]+>','#'",
    "$deadline=(Get-Date).AddMinutes(9)",
    "$n=[math]::Round($x.Length/1MB,1)",
    "$p=Get-Process -Id $id -ErrorAction SilentlyContinue",
    "foreach($x in $all){ if($x.Name -match 'wsl'){ $x.Id } }",
]


@pytest.mark.parametrize("command", ALLOWED)
def test_expressions_pass(command):
    assert helper.decide(command, "powershell") == []


REFUSED = [
    # A call operator runs the variable's value.
    "& $c -replace 'a','b'",
    "$out = & $c -match $y",
    "$out=& $tool $verb run $wf",
    "if($a){ & $c -match $b }",
    "$c=$c -replace 'a','b'; & $tool $args",
    # Built from variables.
    "$a='gh'; $b='work'+'flow'; & $a $b run deploy.yml -f environment=production",
    "& $cmd $args",
    # A method that can run something, in any position.
    "$x -match [Diagnostics.Process]::Start($exe,$line)",
    "$c=[Diagnostics.Process]::Start($exe,$line)",
    "$c=$psi.Start($exe,$line)",
    "$r=$ExecutionContext.InvokeCommand.InvokeScript($line)",
    "$c=$x.Substring(0,$sb.Invoke($line))",
    "$c=$x.('Sta'+'rt')($exe,$line)",
    "$c=$x.$m($exe,$line)",
    "$c=$x -match 'a'; [scriptblock]::Create($line).Invoke()",
    # A string run as PowerShell, and quoting the walker does not follow.
    "$c=$c -replace 'a','b'; iex $line",
    "$c -match \"$(\"'\")\"; [Diagnostics.Process]::Start($exe,$line); '",
    "$c -match 'x' # it's\n[Diagnostics.Process]::Start($exe,$line) # '",
    # An attached assignment of a command that is not a Get- cmdlet.
    "$x=Start-Process $exe $args",
    "$x=Invoke-Thing $a $b",
]


@pytest.mark.parametrize("command", REFUSED)
def test_hazards_stay_blocked(command):
    with pytest.raises(helper.Block):
        helper.decide(command, "powershell")


@pytest.mark.parametrize("command", [
    "$x=gh workflow run deploy.yml -f environment=$e",
    "$c=$c -replace 'a','b'; gh workflow run $wf",
    "$c=$c -match 'x'; gh $sub run $wf -f environment=production",
    "$c=$c -replace 'a','b'; gh workflow run deploy.yml -f ref=main -f environment=production",
])
def test_an_unreadable_dispatch_beside_an_expression_blocks(command):
    with pytest.raises(helper.Block):
        helper.decide(command, "powershell")


@pytest.mark.parametrize("line", [
    "$c=$x.'Start'($exe,$line)",
    "$c=$x.St`art($exe,$line)",
    "$c=$x.Start($exe,$line)",
    "$c=$c -replace 'a','b'; Start-Process $exe",
    "$c=$c -replace 'a','b'; iex $line",
    "$c=$c -match 'x' <# #>",
    "$c=$c -match @'\nx\n'@",
    "$c=$c -match \u2018x\u2019",
    "$c=$c -match 'x",
    "$c=$c -match 'x'; $v='workflow'",
    "$c=$c -match 'x'; $v='work`flow'",
    "$c=$c -match 'x'; $v='dispatches'",
])
def test_the_line_check_refuses(line):
    assert not helper._ps_inert_line(line)  # pylint: disable=protected-access


def test_bash_reading_is_unchanged():
    with pytest.raises(helper.Block):
        helper.decide("$c -replace $x", "bash")


# --- the whole gate, both flavours' entry points -----------------------------

def test_the_whole_gate_still_gates_a_deploy_after_an_expression(tmp_path, flavour):
    """The containment match owns a declared deploy; the exemption must not
    let one through when an expression statement comes first."""
    repo = tree.Repo(tmp_path)
    _write_map(repo, {"environments": {"prod": {
        "deploy": PROD, "requires": ["dev"], "rollback": "none",
        "rollbackReason": "fixture", "requireReview": False,
        "reviewReason": "fixture"}}})
    code, err = gate(repo, "$c=$c -replace 'a','b'; " + PROD, flavour)
    assert code == 2, err
    assert "PROMOTION BLOCKED" in err


@pytest.mark.parametrize("flavour", [tree.FLAVOURS_DEFAULT[1]])
def test_the_powershell_gate_passes_the_refused_listing(tmp_path, flavour):
    repo = tree.Repo(tmp_path)
    _write_map(repo, {"environments": {"prod": {
        "deploy": PROD, "rollback": "none", "rollbackReason": "fixture"}}})
    code, err = gate(repo, LISTING, flavour)
    assert code == 0, err
