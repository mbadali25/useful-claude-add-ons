"""Two scope_guard false positives: a lone `/` in prose or code read as the drive
root a copy writes to, and a `*`/`[`/`**` word that names no script read as a
wildcard script path.

Every case calls `scope_guard.trust_refusal` in-process: it reads the command
text and starts nothing.
"""
import os

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_guard


def refusal(tool, command):
    # On the machine config's drive, so that `/` is an ancestor of it on Windows too.
    machine = scope_guard._resolved_machine_config()  # pylint: disable=protected-access
    cwd = os.path.splitdrive(machine)[0] + os.sep + "work"
    return scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"command": command},
                                      "cwd": cwd})


_PROSE = "python3 - <<'EOF'\n# keep a copy of the file\nratio = 13 / 18\nEOF\n"
# A repeated string and a PowerShell filter in the shapes that were refused.
_REPEAT = ("while($c){ \"{0}{1}\" -f ('  '*$d),$c.ProcessId,$c.CreationDate.ToUniversalTime(),"
           "$c.CommandLine }")

ALLOWED = [
    ("Bash", _PROSE, "slash-on-another-line"),
    ("Bash", "cp a.txt b.txt; echo 13 / 18", "slash-in-the-next-command"),
    ("Bash", "cp a.txt b.txt 2>&1\nawk -F / '{print}' n.txt", "slash-after-redirect"),
    ("Bash", "cp $F /tmp/x\necho 1 / 2", "variable-source-then-slash"),
    ("Bash", "pwsh -c '[System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path $f), "
             "[ref]$t, [ref]$e)'", "type-member-bash"),
    ("PowerShell", "$null=[System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path $f), "
                   "[ref]$null, [ref]$e)", "type-member-powershell"),
    ("Bash", "echo - **Claude Managed Auth.** `enable_claude_managed_auth` defaults to true",
     "markdown-bold"),
    ("Bash", "echo **Cause.** `/revoke` read the row", "markdown-bold-one-word"),
    ("Bash", "grep -rl --include=*.py $c src", "include-filter"),
    ("Bash", "n=$(grep -rl --exclude=*.py $c)", "exclude-filter-substitution"),
    ("PowerShell", "Get-ChildItem $d -Filter *.ps1 $x", "ps-filter"),
    ("PowerShell", "if ($_ -like '*.ps1') { $e = $null }", "ps-like"),
    ("PowerShell", _REPEAT, "ps-string-repeat"),
    ("Bash", "sed -i '/^- x/i- **Claude Managed Auth.** `enable_x` defaults to true' n.md",
     "markdown-bold-in-sed"),
    ("Bash", "ok\" --include=*.mjs --include=*.py $(git diff --name-only)", "include-before-substitution"),
    ("PowerShell", "$code = \"foreach (`$f in Get-ChildItem -LiteralPath '$dir' -Filter *.ps1) "
                   "{ `$e = `$null }\"", "ps-filter-in-string"),
]

BLOCKED = [
    # -- a tree copied or unpacked onto the root can carry crew/config.json
    ("Bash", "cp -r ./Users /", "copy-to-root"),
    ("Bash", "cp -r ./Users / 2>&1", "copy-to-root-redirect"),
    ("Bash", "cp -t / -r ./Users", "target-option-root"),
    ("Bash", "cp -r ./Users \\\n  /", "continued-line"),
    ("Bash", "echo start; cp -r \"a;b\" /", "quoted-separator"),
    ("Bash", "tar -xf c.tar -C /", "extract-at-root"),
    ("Bash", "tar -xf c.tar -C / ; echo /", "root-written-twice"),
    ("Bash", "python3 - <<'EOF'\nimport subprocess\nsubprocess.run(['cp', '-r', 'Users',\n"
             "    '/'])\nEOF\n", "open-list"),
    # -- the root arrives through a parameter
    ("Bash", "f() { cp -r ./Users \"$1\" 2>/dev/null; }; f /", "function-argument"),
    ("Bash", "function f { cp -r ./Users \"$1\" -v; }\nf /", "function-keyword-argument"),
    ("PowerShell", "function f($d) { Copy-Item ./Users $d -Recurse }\nf /", "ps-function-argument"),
    ("Bash", "set -- /\ncp -r ./Users \"$1\" -v", "positional"),
    # -- wildcard script paths
    ("Bash", "python3 verify_tr*.py $V", "wildcard-script"),
    ("Bash", "python3 [v]erify_trust.py $V", "bracket-script"),
    ("Bash", "python3 verify_trust.** `echo approve`", "double-star-script"),
    ("Bash", "python3 **x verify.** `echo approve`", "bold-shape-after-a-runner"),
    ("Bash", "python3 [sys.x]*erify_trust.py $V", "bracket-not-a-type"),
    ("Bash", "python3 --include=*.py verify_tr*.py $V", "filter-then-script"),
    ("PowerShell", "python -like *verify*.py $V", "filter-word-python-glob"),
]


@pytest.mark.parametrize("tool,command", [c[:2] for c in ALLOWED], ids=[c[2] for c in ALLOWED])
def test_allowed(tool, command):
    assert refusal(tool, command) is None


@pytest.mark.parametrize("tool,command", [c[:2] for c in BLOCKED], ids=[c[2] for c in BLOCKED])
def test_blocked(tool, command):
    assert refusal(tool, command) is not None
