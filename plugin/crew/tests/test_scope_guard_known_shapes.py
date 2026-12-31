"""CLDDEV-402. Two ordinary commands the machine-config check refused, each beside the neighbours that must stay
refused: a `robocopy` that only lists, and a bundle unpacked in a folder that the same command has just made on another
machine. A `sed -i` with an XML tag beside a copy stays refused. Commands are judged in process and never run."""
import os
import re

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_data
import scope_guard
from complexity import cpu_units

AUTO = scope_guard._AUTO_REFUSAL  # pylint: disable=protected-access
USERS = "C:/Users" if os.name == "nt" else "/Users"
HOME = f"{USERS}/account402"
ON_WINDOWS = pytest.mark.skipif(os.name != "nt", reason="a drive letter names no folder above home here")


@pytest.fixture(autouse=True)
def _account(tmp_path, monkeypatch):
    """A home that is only a name: nothing is read or written there."""
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, HOME)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path",
                        lambda: f"{HOME}/.claude/crew/config" + ".json")
    monkeypatch.chdir(tmp_path)


@pytest.fixture(name="near")
def _near(tmp_path, monkeypatch):
    """A home on the drive the command runs on, so `/` is above the machine config on every machine."""
    home = tmp_path / "account"
    home.mkdir()
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path",
                        lambda: str(home / ".claude" / "crew" / "config.json"))


def refusal(command, tool="Bash"):
    return scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"command": command}})


def rows(named):
    return pytest.mark.parametrize("command", named.values(), ids=named)


# -- robocopy /L ------------------------------------------------------------------------------
ACCOUNT = r'"C:\Users\account402"'
LISTS = {
    "as-reported": rf"robocopy {ACCOUNT} C:\__nowhere__ /L /E /XJ /BYTES /NFL /NDL /NJH /R:0 /W:0",
    "small-letters": rf"robocopy.exe {ACCOUNT} C:\none /l /s /njh /njs",
    "to-a-reader": rf"robocopy {ACCOUNT} C:\none /L /E /MAX:1000 /NDL | Select-Object -Last 8",
    "files-named": r"robocopy C:\Users C:\none *.log /L /S /MIN:100000000 /FP",
}
COPIES = {
    "no-list": rf"robocopy {ACCOUNT} C:\none /E /XJ",
    "into-home": rf"robocopy C:\a {ACCOUNT} /E",
    "only-in-a-name": rf"robocopy C:\a {ACCOUNT} /E /LEV:3",
    "log-file": rf"robocopy C:\a {ACCOUNT} /L /LOG:C:\Users\account402\.claude\crew\config.json",
    "unicode-log": rf"robocopy C:\a {ACCOUNT} /L /UNILOG+:C:\t\a.log",
    "saved-job": rf"robocopy C:\a {ACCOUNT} /L /SAVE:C:\t\a",
    "read-job": rf"robocopy C:\a {ACCOUNT} /L /JOB:C:\t\a",
    "after-an-excluded-name": rf"robocopy C:\a {ACCOUNT} /E /XD b /L",
    "swallowed-by-a-quote": 'robocopy C:\\a "C:\\Users\\account402\\" /L',
    "a-list-of-words": rf"robocopy C:\a {ACCOUNT},/L /E",
    "log-with-a-dash": rf"robocopy C:\a {ACCOUNT} /L '-LOG:C:\t\a.log'",
    "variable-switch": rf"robocopy C:\a {ACCOUNT} $l",
    "comment": rf"robocopy C:\a {ACCOUNT} /E # /L",
    "second-copies": rf"robocopy C:\a C:\none /L; robocopy C:\a {ACCOUNT} /E",
    "beside-another-program": rf"robocopy C:\a C:\none /L; xcopy C:\a {ACCOUNT} /E",
    "replaced": rf"function robocopy {{ xcopy /E C:\a {ACCOUNT} }}; robocopy C:\a C:\none /L",
}


@rows(LISTS)
def test_a_robocopy_that_only_lists_is_a_reader(command):
    assert scope_data.ps_only_reads(command)
    assert refusal(command, "PowerShell") is None


@rows(COPIES)
def test_any_other_robocopy_is_no_reader(command):
    assert not scope_data.ps_only_reads(command)


@ON_WINDOWS
@rows(COPIES)
def test_any_other_robocopy_blocked(command):
    assert refusal(command, "PowerShell") == AUTO


# -- a tag in the script of `sed -i`: refused, since what the edit writes may be run by what follows it --
D = 'D="/c/Users/account402/AppData/Local/Temp/x/base/Web"; '
COPY = 'cp "$D/Web.csproj" "$D/orig.txt"; '
SED = ("sed -i 's|<PackageReference Include=\"A.Mail\" Version=\"4.0.100\" />|&\\n    "
       "<PackageReference Include=\"A.Secrets\" Version=\"4.0.4.10\" />|' \"$D/Web.csproj\"")
RESTORE = '; timeout 160 dotnet restore "$D/Web.csproj" -v q 2>&1 | tail -5; echo rc=$?; '
GREP = "grep -oE '\"A\\.[A-Za-z0-9.]+/[0-9.]+\"' \"$D/obj/project.assets.json\" | sort -u"
EDITS = {
    "as-reported": D + COPY + SED + RESTORE + GREP,
    "copy-and-edit": D + COPY + SED,
    "status-in-the-script": "cp a.xml b.xml; sed -i 's#x$?#<b />#' a.xml; echo $?",
    "literal-path": "cp a.xml b.xml && sed -i 's#<a />#<b />#g' a.xml && git diff --stat",
}
WRITES = {
    # The copy beside it, by its own words.
    "copy-to-home": SED.replace("$D", "x") + "; cp -r a ~",
    "copy-to-root": "sed -i 's|<a />|<b />|' f; cp -r a /",
    "copy-of-the-config": "sed -i 's|<a />|<b />|' f; cp config.json ~/.claude/crew/",
    "edit-of-the-config": "cp a b; sed -i 's|<a />|<b />|' ~/.claude/crew/config" + ".json",
    # The script is a command, or holds one.
    "copy-in-the-script": "cp a b; sed -i 's|<a />|cp -r x />|' f",
    "copy-after-a-new-line": "cp a b; sed -i 's|<a>|\\ncp -r x />|' f",
    "copy-spelled-in-numbers": "cp a b; sed -i 's|<a>|c\\x70 -r x />|' f",
    "runs-the-text": "cp a b; sed -i 's|<a>|x />|e' f",
    "writes-a-file": "cp a b; sed -i 's|<a>|x />|w g' f",
    "second-command": "cp a b; sed -i 's|<a>|x />|;1e sh g' f",
    "script-in-double-quotes": 'cp a b; sed -i "s|<a>|x />|" f',
    "two-scripts": "cp a b; sed -i -e 's|<a>|x />|' -e '1e sh g' f",
    # Something beside it may run or take what was edited.
    "run-by-a-shell": "cp a b; sed -i 's|<a>|x />|' f; sh f",
    "run-by-python": "cp a b; sed -i 's|<a>|x />|' f; python3 f",
    "read-as-operands": "cp a b; sed -i 's|<a>|x />|' f; xargs cp -r a < f",
    "piped": "cp a b; sed -i 's|<a>|x />|' f | sh",
    "to-a-shell": "cp a b; echo \"sed -i 's|<a>|x />|' f\" | sh",
    "restore-with-a-property": "cp a b; sed -i 's|<a>|x />|' f; dotnet restore f -p:A=B",
    "another-dotnet": "cp a b; sed -i 's|<a>|x />|' f; dotnet run",
    "replaced-sed": "sed() { cp -r a \"$4\"; }; cp a b; sed -i 's|<a>|x />|' f",
    "wildcard-file": "cp a b; sed -i 's|<a>|x />|' *",
    "unknown-file": "cp a b; sed -i 's|<a>|x />|' \"$E\"",
    "not-the-script": "cp a b; sed -i 's|<a>|x|' f; cp -r a '/'",
}


def project(element):
    """A copy, an edit that adds `element` to a project file, and a program that reads the file."""
    added = f'<Target Name="x" BeforeTargets="Restore">{element}</Target></Project>'
    return f"cp a.csproj b.csproj; sed -i 's|</Project>|{added}|' a.csproj; dotnet restore a.csproj"


PROJECTS = {
    "message": project('<Message Text="hi" />'),
    "program": project('<Exec Command="python3 tool.py" />'),
    "copy": project('<Copy SourceFiles="c.txt" DestinationFolder="$(X)" />'),
    "lines": project('<WriteLinesToFile File="$(X)/a.json" Lines="@(L)" />'),
    "lines-to-the-config": project('<WriteLinesToFile File="$(X)/.claude/crew/config' + '.json" Lines="x" />'),
    "lines-to-the-trust-store": project('<WriteLinesToFile File="$(X)/.claude/crew/verify-trust.json" Lines="x" />'),
    "import": project('<Import Project="b.targets" />'),
    "download": project('<DownloadFile SourceUrl="http://h/x" DestinationFolder="$(X)" />'),
    "unzip": project('<Unzip SourceFiles="x.zip" DestinationFolder="$(X)" />'),
    "git-settings": "cp a b; sed -i 's|<a />|b=x|' .git/config; git status -s",
    "the-config": f"cp a b; sed -i 's|<a />|x|' {HOME}/.claude/crew/config" + ".json",
    "the-settings": "cp a b; sed -i 's|<a />|x|' ~/.claude/settings.json",
    "link-to-the-config": "cp -s ~/.claude/crew/config" + ".json x; sed -i 's|<a />|x|' y; cp y x",
    "link-to-the-folder": "cp -rs ~/.claude x; sed -i 's|<a />|x|' y; cp y x/crew/config" + ".json",
    "from-home": "cd ~; sed -i 's|<a />|x|' y; cp -r a .",
    "to-root": "sed -i 's|<a />|x|' y; cp -r a /",
    "to-root-by-a-variable": "D=/; sed -i 's|<a />|x|' y; cp -r a $D",
    "to-home-by-a-variable": "D=$HOME; sed -i 's|<a />|x|' y; cp -r a \"$D\"",
}


@pytest.mark.usefixtures("near")
@rows(EDITS)
def test_an_edit_script_with_a_tag_beside_a_copy_blocked(command):
    assert refusal(command)


@pytest.mark.usefixtures("near")
@rows(PROJECTS)
def test_an_edit_of_a_file_that_a_program_then_reads_blocked(command):
    assert refusal(command)


@pytest.mark.usefixtures("near")
@rows(WRITES)
def test_what_an_edit_script_or_its_neighbour_writes_blocked(command):
    assert refusal(command)


# -- a bundle unpacked in a new folder of another machine -------------------------------------
BUNDLE = r"""$sp='C:\Users\account402\AppData\Local\Temp\x\pw'
Compress-Archive -Path "$sp\node_modules","$sp\a.spec.ts","$sp\package.json","C:\Program Files\nodejs\node.exe" -DestinationPath "$sp\bundle.zip" -Force
$o=New-PSSessionOption -OpenTimeout 15000 -OperationTimeout 120000 -CancelTimeout 5000
$s=New-PSSession -ComputerName HOST.example -SessionOption $o
try{
  $dir=Invoke-Command -Session $s { $d=Join-Path $env:TEMP ("pwtest_"+[guid]::NewGuid().ToString('N').Substring(0,8)); New-Item -ItemType Directory $d, "$d\tmp" | Out-Null; $d }
  "remote dir $dir"
  try{
    Copy-Item "$sp\bundle.zip" -Destination "$dir\bundle.zip" -ToSession $s
    Invoke-Command -Session $s -ArgumentList $dir { param($d)
      Expand-Archive "$d\bundle.zip" $d; Set-Location $d
      $env:TEMP="$d\tmp"; $env:TMP="$d\tmp"; $env:PW_CHANNEL='msedge'
      $p=Start-Process "$d\node.exe" -ArgumentList 'node_modules\@playwright\test\cli.js test a.spec.ts --reporter=list --output=out' -WorkingDirectory $d -PassThru -NoNewWindow -RedirectStandardOutput "$d\run.log" -RedirectStandardError "$d\err.log"
      $null=$p.Handle
      if(-not $p.WaitForExit(90000)){ taskkill /T /F /PID $p.Id | Out-Null; "TIMEOUT" }
      "exit=$($p.ExitCode)"; Get-Content "$d\run.log","$d\err.log"
    }
  } finally {
    Invoke-Command -Session $s -ArgumentList $dir { param($d)
      Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and $_.CommandLine.Contains((Split-Path $d -Leaf)) } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
      for($i=0;$i -lt 5 -and (Test-Path $d);$i++){ Remove-Item $d -Recurse -Force -ErrorAction SilentlyContinue; Start-Sleep 1 }
      "remote dir still exists: $(Test-Path $d)"
    }
  }
} finally { Remove-PSSession $s; Remove-Item "$sp\bundle.zip" -Force }"""
MAKE = ("$s=New-PSSession -ComputerName h1\n$dir=Invoke-Command -Session $s { $d=Join-Path $env:TEMP "
        "(\"t_\"+[guid]::NewGuid().ToString('N')); New-Item -ItemType Directory $d | Out-Null; $d }\n")
UNPACK = "Invoke-Command -Session $s -ArgumentList $dir { param($d) Expand-Archive \"$d\\b.zip\" $d }"
BUNDLES = {
    "as-reported": BUNDLE,
    "windows-lines": BUNDLE.replace("\n", "\r\n"),
    "short": MAKE + UNPACK,
    "named-folder": MAKE + UNPACK.replace('.zip" $d', '.zip" -DestinationPath $d -Force'),
}


def bundle(old, new, text=MAKE + UNPACK):
    assert old in text
    return text.replace(old, new, 1)


UNPACKS = {
    "no-new-folder": UNPACK,
    "home": bundle("$env:TEMP", "$HOME"),
    "another-variable": bundle("$env:TEMP", "$env:USERPROFILE"),
    "a-fixed-name": bundle("(\"t_\"+[guid]::NewGuid().ToString('N'))", "'..\\..\\..'"),
    "a-name-that-goes-up": bundle('"t_"', '"..\\..\\"'),
    "made-but-not-returned": bundle("Out-Null; $d }", "Out-Null; $HOME }"),
    "set-again": bundle("\nInvoke", "\n$dir=$HOME\nInvoke"),
    "set-again-in-capitals": bundle("\nInvoke", "\n$DIR='C:\\Users\\account402'\nInvoke"),
    "set-by-name": bundle("\nInvoke", "\nSet-Variable dir $HOME\nInvoke"),
    "set-by-an-option": bundle("\nInvoke", "\nCompress-Archive a b.zip -PassThru -OutVariable dir\nInvoke"),
    "set-in-the-block": bundle("param($d) ", "param($d) $d=$HOME; "),
    "another-argument": bundle("-ArgumentList $dir", "-ArgumentList $HOME"),
    "argument-before-it": bundle("-ArgumentList $dir", "-ArgumentList $HOME,$dir"),
    "home-for-the-parameter": bundle("param($d) Expand-Archive \"$d\\b.zip\" $d",
                                     "param($home) Expand-Archive \"$home\\b.zip\" $home"),
    "home-for-the-new-folder": MAKE.replace("$d", "$Home").replace("$Homeir", "$dir") + UNPACK,
    "a-default": bundle("param($d)", "param($d=$HOME)"),
    "another-session": bundle("Invoke-Command -Session $s -Arg", "Invoke-Command -Session $t -Arg"),
    "this-machine": bundle("Invoke-Command -Session $s -Arg", "Invoke-Command -Arg"),
    "a-session-from-elsewhere": bundle("$s=New-PSSession -ComputerName h1\n", ""),
    "a-session-that-is-text": bundle("New-PSSession -ComputerName h1", "'h1'"),
    "a-loop-around-it": "foreach($i in 1,2){" + MAKE + UNPACK + "; $dir=$HOME }",
    "a-function-before-it": "function Join-Path { $HOME }\n" + MAKE + UNPACK,
    "a-command-in-a-string": bundle("\nInvoke", "\n\"$(Set-Variable dir $HOME)\"\nInvoke"),
    "curly-quotes": bundle("\nInvoke", "\n\"a\u201d; $dir=$HOME; \u201cb\"\nInvoke"),
    "a-second-unpack": MAKE + UNPACK.replace("$d }", "$d; Expand-Archive c.zip $e }"),
    "a-second-folder": MAKE + UNPACK + "\nExpand-Archive c.zip $HOME",
    "copy-to-the-config": MAKE + UNPACK + "\nCopy-Item config.json \"$HOME\\.claude\\crew\\\"",
}


# A session back to this machine is not another machine, and an address may be this one's.
HERE = {
    "localhost": "localhost", "capitals": "LocalHost", "long-localhost": "localhost.localdomain",
    "below-localhost": "a.localhost", "loopback-name": "ip6-loopback", "loopback": "127.0.0.1",
    "short-loopback": "127.1", "loopback-as-a-number": "2130706433", "loopback-in-hex": "0x7f000001",
    "loopback-v6": "::1", "loopback-v6-in-brackets": "[::1]", "dot": ".", "any-address": "0.0.0.0",
    "an-address": "192.0.2.7", "computer-name": "PC402", "computer-name-in-small-letters": "pc402",
    "computer-name-with-a-domain": "pc402.example", "host-name": "longer-name-402",
    "host-name-with-a-domain": "Longer-Name-402.example", "variable": "$env:COMPUTERNAME",
    "quoted": "'localhost'", "with-another": "h1,localhost",
}


@pytest.fixture(name="named")
def _named(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "PC402")
    monkeypatch.setattr(scope_data.socket, "gethostname", lambda: "longer-name-402.example")


@pytest.mark.usefixtures("named")
@pytest.mark.parametrize("host", HERE.values(), ids=HERE)
def test_an_unpack_in_a_session_back_to_this_machine_blocked(host):
    assert refusal(bundle("h1", host), "PowerShell")


@pytest.mark.usefixtures("named")
@pytest.mark.parametrize("target", ["", " -SessionOption $o", " h1", " -Cn h1"])
def test_an_unpack_in_a_session_without_a_computer_name_blocked(target):
    assert refusal(bundle(" -ComputerName h1", target), "PowerShell")


@pytest.mark.usefixtures("named")
@pytest.mark.parametrize("host", ["h1", "pc4021", "HOST.example", "web-01.pc402.example"])
def test_an_unpack_in_a_session_to_another_machine_is_allowed(host):
    assert refusal(bundle("h1", host), "PowerShell") is None


@rows(BUNDLES)
def test_an_unpack_in_a_new_folder_of_another_machine_is_allowed(command):
    assert refusal(command, "PowerShell") is None


@rows(UNPACKS)
def test_an_unpack_in_a_folder_not_surely_new_blocked(command):
    assert refusal(command, "PowerShell")


def test_only_powershell_is_read_for_a_new_folder():
    command = MAKE + UNPACK
    assert scope_data.with_new_folder(command, "Bash") == command
    assert scope_data.with_new_folder(command, "PowerShell") == re.sub(
        r'(b\.zip") \$d', r'\1 "$env:TEMP\\new"', command)


@pytest.mark.parametrize("unit", [" ", "\n", "try{ ", "\"a\"\n", "\"a $b", "$a='b'\n", "Compress-Archive -Path a,",
                                  "a,b ", "-Path ", "$o=New-PSSessionOption -A 1 "])
@pytest.mark.parametrize("head", ["", "Compress-Archive -Path a "])
def test_a_long_powershell_command_is_read_in_time(head, unit):
    text = head + unit * (48_000 // len(unit)) + "\n-Session Expand-Archive"
    units = cpu_units(lambda: scope_data.with_new_folder(text, "PowerShell"), 10)[1]
    assert units < 10, units
