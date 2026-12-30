"""scope_guard false refusals seen in the field on 2026-12-28 and 2026-12-29, and what stays refused beside them.

Three spellings are read as what the shell makes of them: a PowerShell property or the AWS CLI's
`--query` that holds `.P...`, and the `\\(` of a `find`. Each relief has
neighbours here that must stay refused. Every case calls `scope_guard.trust_refusal` in-process: it
reads the command text and starts nothing.
"""
import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_data
import scope_guard
from complexity import cpu_units

DRIVE = "C:" if scope_guard.os.name == "nt" else ""  # one drive, so that `/` is above the config on Windows too
HOME = f"{DRIVE}/Users/account"


@pytest.fixture(autouse=True)
def _account(monkeypatch):
    """A home that is only a name: nothing is read or written there."""
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, HOME)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path",
                        lambda: f"{HOME}/.claude/crew/config" + ".json")


def refusal(tool, command, cwd=f"{DRIVE}/work"):
    return scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"command": command}, "cwd": cwd})


_FIND = ("for d in certs install Install; do [ -d \"$H/$d\" ] && { find \"$H/$d\" \\( -ipath '*/node_modules/*' "
         "-o -ipath '*/lib/*' \\) -prune -o -type f \\( -iname '*.pfx' -o -iname '*.key' \\) -print; }; done")

ALLOWED = [
    # -- `.P...` in a property or a query is no `.py`
    ("PowerShell", "Get-WinEvent -ComputerName DC04 -LogName Security -MaxEvents 15 | ForEach-Object { "
                   "'{0:s} user={1} status={2}' -f $_.TimeCreated, $_.Properties[0].Value, $_.Properties[6].Value, "
                   "$_.Properties[11].Value }", "event-properties"),
    ("PowerShell", "Get-ADUser -Filter $f | ForEach-Object { '{0} {1}' -f $_.Properties['mail'], $t }",
     "property-by-name"),
    ("Bash", "aws ec2 describe-vpcs --query 'Vpcs[].[VpcId,Tags.Purpose]' $q", "aws-by-name"),
    ("Bash", "A=\"/c/Program Files/Amazon/AWSCLIV2/aws.exe\"; q='--output text'\n"
             "Z=$(\"$A\" route53 list-hosted-zones --query 'Zones[0].Id' $q)\n\"$A\" route53 list-hosted-zones "
             "--max-items 2 --query 'HostedZones[].[Id,Name,Config.PrivateZone]' $q 2>&1", "aws-query"),
    # -- the groups of a `find`
    ("Bash", _FIND, "find-groups-beside-the-word-install"),
    ("Bash", "echo install; find src \\( -name a -o -name b \\) -print", "find-group"),
]

_SCRIPT = "/t/[v]erify_trust.py"
BLOCKED = [
    # -- a real wildcard script, beside or inside the shapes above
    ("PowerShell", "python3 /t/v*.py $_.Properties[0].Value", "script-then-property"),
    ("PowerShell", "'x' -f $_.Properties[0].Value; python3 /t/v*.py $v", "property-then-script"),
    ("PowerShell", "& $py $_.Properties[0].Value $v", "called-program-property"),
    ("PowerShell", ". $_.Properties[0].Value $v", "sourced-property"),
    ("PowerShell", "python $_.Properties[0].Value $v", "python-property"),
    ("PowerShell", "$x = 1; iex \"$py $_.Properties[0].Value $v\"", "evaluated-property"),
    ("PowerShell", "$s.Invoke($_.Properties[0].Value, $v)", "invoked-property"),
    ("PowerShell", "Write-Output $a.Properties[0]*.py $v", "property-then-glob"),
    ("PowerShell", "Write-Output $a.Properties[0].py $v", "property-named-py"),
    ("PowerShell", "Write-Output /t/v$a.Properties[0].p[y] $v", "property-inside-a-path"),
    ("PowerShell", "Write-Output $a.Properties[v]erify.py $v", "property-with-a-class"),
    ("Bash", "echo $a.Properties[0] $v", "property-in-bash"),
    ("Bash", f"\"$PY\" --query '{_SCRIPT}' $V", "query-names-a-script"),
    ("Bash", "\"$PY\" 'Z[].[Id,Config.PrivateZone]' $V", "no-query-option"),
    ("Bash", "\"$PY\" --query Z[].[Id,Config.PrivateZone] $V", "query-without-quotes"),
    ("Bash", "\"$PY\" --query 'Z[].[Id,Config.PrivateZone]'* $V", "query-then-glob"),
    ("Bash", "\"$PY\" --query 'Z[].[Id,Config.PrivateZone].p[y]' $V", "query-ends-in-a-script"),
    ("Bash", "\"$PY\" --query 'verify_trust.[p]y' $V", "query-with-a-class"),
    ("Bash", "\"$PY\" --query 'verify_trust.[p][y]' $V", "query-with-two-classes"),
    ("Bash", "\"$PY\" --query 'verify_trust.[.private]y' $V", "query-with-a-long-class"),
    ("Bash", "alias f=$PY; f --query 'x[v,b.private]' $V", "query-to-an-alias"),
    ("Bash", "f(){ $PY $2 $3; }; f --query 'x[v,b.private]' $V", "query-to-a-function"),
    ("Bash", "function f { $PY $2 $3; }; f --query 'x[v,b.private]' $V", "query-to-a-named-function"),
    ("Bash", "eval \"$PY\" --query 'x[v,b.private]' $V", "query-evaluated"),
    ("Bash", "python3 --query 'x[v,b.private]' $V", "query-to-python"),
    ("Bash", "\"$A\" x --query 'Z[].[Config.PrivateZone]' $q; \"$PY\" /t/v*.py $V", "query-then-script"),
    # -- a program that is not known to be the AWS CLI, or not known to read
    ("Bash", "\"$A\" x --query 'Z[].[Id,Config.PrivateZone]' $q", "query-to-an-unknown-program"),
    ("Bash", "A=aws; A=$PY; \"$A\" x --query 'Z[].[Id,Config.PrivateZone]' $q", "aws-set-again"),
    ("Bash", "A=aws; read -r A < r; \"$A\" x --query 'Z[].[Id,Config.PrivateZone]' $q", "aws-read-again"),
    ("Bash", "A=/t/aws\n\"$A\" x --query 'Z[].[Id,Config.PrivateZone]' $q", "another-aws"),
    ("Bash", "PATH=/t; aws x --query 'Z[].[Id,Config.PrivateZone]' $q", "aws-on-another-path"),
    ("Bash", "aws() { $PY $2 $3; }; aws x --query 'x[v,b.private]' $V", "aws-as-a-function"),
    ("Bash", "cd /t; X=$(cat r); $X x --query 'a[b].private' $V", "query-to-a-read-name"),
    ("Bash", "b''ash -c \"$PY x --query 'x[v].private' $V\"", "query-in-a-split-shell"),
    ("Bash", "e''val \"$PY\" --query 'verify_trus[t].private' $V", "query-to-a-split-eval"),
    *(("PowerShell", "$a = @{Paths=@((gci C:/t/v*)[0].FullName)}; $v = gc C:/t/w; " + run, name) for run, name in (
        ("$p = (gcm p*n3)[0].Source; Set-Alias q $p; q $a.Paths[0] $v", "property-to-an-alias"),
        ("$p = (gcm p*n3)[0].Source; if(1){}. $p $a.Paths[0] $v", "property-sourced-after-a-block"),
        ("$p = (gcm p*n3)[0].Source; <##>. $p $a.Paths[0] $v", "property-sourced-after-a-comment"),
        ("pyth`on $a.Paths[0] $v", "property-to-an-escaped-name"),
        ("pyth''on $a.Paths[0] $v", "property-to-a-split-name"),
        ("i`ex \"pyth`on $($a.Paths[0]) $v\"", "property-evaluated-escaped"),
        ("cmd /c $a.Paths[0] $v", "property-to-cmd"), ("wsl $a.Paths[0] $v", "property-to-wsl"))),
    ("PowerShell", "Get-Item x | ForEach-Object { q $_.Paths[0] $v }", "property-to-a-program-in-a-block"),
    ("PowerShell", "Get-Item x\nq $_.Paths[0] $v", "property-to-a-program-on-a-line"),
    ("PowerShell", "$s.Run($_.Paths[0], $v)", "property-to-a-method"),
    # -- the root is still the root
    ("Bash", "cp -r ./Users / \\( x \\)", "root-beside-a-group"),
    ("Bash", "cp -r ./Users /\\(/..", "group-inside-a-path"),
    ("Bash", "cat <<'EOF' | pwsh -c -\n(Copy-Item -Recurse ./Users \\)\nEOF", "backslash-root-in-a-body"),
    ("Bash", "echo $'it\\'s'; pwsh -c '(Copy-Item -Recurse ./Users \\)'", "after-an-ansi-string"),
    ("Bash", "echo a # it's\npwsh -c '(Copy-Item -Recurse ./Users \\)'", "after-a-comment"),
    ("PowerShell", "(Copy-Item -Recurse ./Users \\)", "powershell-root"),
    ("Bash", "cp /t/x ~/.claude/crew/config.json; find . \\( -name a \\)", "config-beside-a-group"),
    ("Bash", "eval \\(cd ~/.claude/crew\\; cp /t/x config.json\\)", "evaluated-group"),
    # -- a string that ends sooner or later than it looks
    ("PowerShell", "$t | ForEach-Object { \"$x '\"; cmd /c $_.Paths[0] $v; \"' $x\" }", "command-between-mixed-quotes"),
    ("PowerShell", "$t | ForEach-Object { 'a\u2019; cmd /c $_.Paths[0] $v; \u2018b' }", "command-between-curly-quotes"),
    ("Bash", "ln -s $PY /usr/bin/aws; aws -W x --query 'a[b].private' $V", "aws-as-a-link"),
    ("Bash", "ha\"s\"h -p $PY aws; aws -W x --query 'a[b].private' $V", "aws-as-a-hashed-name"),
    ("Bash", "$X -W '\naws x --query 'a[b].private' $V", "query-in-an-open-string"),
]

# From a folder below home, a folder whose name holds a parenthesis leads to `~/.claude`.
CLIMBS = ["mkdir -p \\(x\\); mv /t/crew \\(x\\)/../../.claude/",
          "mkdir -p \\(x\\); cp -r /t/tree/. \\(x\\)/../../.claude",
          "mkdir -p \\(x\\); tar xf /t/a.tar -C \\(x\\)/../../.claude",
          "mkdir -p \\(x\\); cp -r /t/.claude \\(x\\)/../../../account",
          "cd \\(x\\)/../../.claude && cp -r /t/tree/* .", "mkdir \\( ; cp -r /t/tree/. \\( /../../.claude"]


@pytest.mark.parametrize("command", CLIMBS)
def test_a_climb_through_a_parenthesis_is_blocked(command):
    assert refusal("Bash", command, f"{HOME}/proj") is not None


@pytest.mark.parametrize("tool,command", [c[:2] for c in ALLOWED], ids=[c[2] for c in ALLOWED])
def test_allowed(tool, command):
    assert refusal(tool, command) is None


@pytest.mark.parametrize("tool,command", [c[:2] for c in BLOCKED], ids=[c[2] for c in BLOCKED])
def test_blocked(tool, command):
    assert refusal(tool, command) is not None


# Text in which `\(` is not surely the group of a `find` that runs nothing: read as it was.
LEFT = ["pwsh -c '(cp -r ./Users \\)'", 'pwsh -c "(cp -r ./Users \\)"', 'echo "$(echo "a")"; find . \\( -name a',
        "find $'it\\'s' \\( a", "find a # it's\nfind \\( a", "cat <<'E'\nfind \\( a\nE", "find a \\\\ \\( b",
        "find `echo '` \\(", "find ' \\(", "echo \\'; pwsh -c '(cp a \\)'; find \\( a; echo \\'",
        "cp -r a \\( b", "find a \\(b",
        "find a \\( -name b \\) -exec cp -r c {} +",
        "find() { cp -r \"$@\"; }; find a \\( b", "find . \\( -name a \\); cp -r x \\( y"]


# A `find` with a word outside the plain list may run something: its groups are left, so the verdict stands.
UNFIXED = [head + "find . " + word + " cp -r ./Users '{}' + -o \\( -name b \\)" for head, word in (
    ("x=-exec; ", "$x"), ("x=-exec; ", "\"$x\""), ("", "-e'x'ec"), ("", "-ex\"\"ec"), ("", "-e{x,}ec"),
    ("", "-e?ec"), ("", "\"$@\""), ("", "-e\rxec"), ("", "\r-exec"), ("HOME=-exec; ", "~"),
    ("PWD=-exec; ", "~+"), ("OLDPWD=-exec; ", "~-"), ("", "@(-exec)"), ("", "+(-exec)"), ("", "'-exec'"),
    ("", "\"-execdir\""))]

# A name `aws` that the line may give to another program, spelled so that no list of bad words would see it.
SHADOWED = [head + "; aws x --query 'x[v,b.private]' $V" for head in (
    "PA\rTH=/t", "ali\rAS aws=$PY", "ha{s,}h -p /t/x aws", "$E$F -p /t/x aws", "readonly ${h}H=/t",
    ": ${A:=x}")]


@pytest.mark.parametrize("command", UNFIXED)
def test_a_find_with_a_word_off_the_plain_list_is_blocked(command):
    assert scope_data.without_find_groups(command) == command
    assert refusal("Bash", command) is not None


@pytest.mark.parametrize("command", SHADOWED)
def test_a_query_beside_a_word_off_the_plain_list_is_blocked(command):
    assert refusal("Bash", command) is not None


@pytest.mark.parametrize("command", LEFT)
def test_a_group_that_may_be_other_text_is_left(command):
    assert scope_data.without_find_groups(command) == command


def test_the_groups_of_a_find_are_dropped():
    got = scope_data.without_find_groups("echo '\\('; find a \\( -name 'b\\)' \\) -print | head")
    assert got == "echo '\\('; find a  -name 'b\\)'  -print | head"


SLOW = [
    ("Bash", "find . \\( -name a \\) \"" + "$abcdefgh" * 14 + "\" -print", "many-names-in-a-quoted-word"),
    ("Bash", "find . \\( -name a \\) \"" + "$a/" * 2000 + "$", "many-slashes-in-a-quoted-word"),
    ("Bash", "find . \\( -name a \\) " + "a" * 40000 + "~", "long-word"),
    ("Bash", "A=aws; aws " + "a " * 20000 + "--query 'x'~", "many-aws-words"),
    ("PowerShell", "$a" + ".Properties[0]" * 4000 + "x $v", "long-property"),
    ("PowerShell", "$a.Properties[0] " * 4000 + "$v", "many-properties"),
    ("Bash", "x --query '" + "a.b[" * 8000 + " $q", "open-query"),
    ("Bash", "x --query 'a.private' " * 2000 + "$q", "many-queries"),
    ("Bash", "echo install " + "\\( " * 10000, "many-groups"),
    ("Bash", "find " + "\\( " * 10000, "many-find-groups"),
    ("Bash", "A=aws;" + " \"$A\" x --query 'a[].private' $q;" * 2000, "many-aws-queries"),
    ("PowerShell", "Get-Item " + "-a Get-Item " * 4000 + "$a.Paths[0] ? $v", "many-readers"),
    ("PowerShell", "Get-Item " + "\n" * 40000 + " $a.Paths[0] $v", "many-lines"),
    ("Bash", "".join(f"A{i}=aws\n\"$A{i}\" x --query 'a[].private' $q\n" for i in range(2000)), "many-aws-names"),
]


@pytest.mark.parametrize("tool,command", [c[:2] for c in SLOW], ids=[c[2] for c in SLOW])
def test_judged_in_time(tool, command):
    units = cpu_units(lambda: refusal(tool, command), 10)[1]
    assert units < 10, units
