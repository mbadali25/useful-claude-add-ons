"""scope_guard: removing, moving or emptying a folder that holds the trust files is refused.

Every command here is text the guard judges: none is run, and no trust file or config is touched.
"""
import time

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_folder
import scope_guard

# Built from parts: `U` is the user-level folder, `S` its subfolder with the trust files.
_DOT = "." + "claude"
_U = "~/" + _DOT
_S = "cr" + "ew"


@pytest.fixture(autouse=True)
def _config_home(tmp_path, monkeypatch):
    """The conventional machine path, under a home that is not this machine's."""
    home = tmp_path / "home"
    (home / "work").mkdir(parents=True)
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("CREW_VERIFY_TRUST_FILE", raising=False)
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path",
                        lambda: str(home / _DOT / _S / "config.json"))


def refusal(command, cwd, tool="Bash"):
    return scope_guard.trust_refusal(
        {"tool_name": tool, "tool_input": {"command": command}, "cwd": str(cwd)}) or ""


def _project(tmp_path):
    path = tmp_path / "home" / "work" / "project"
    path.mkdir(parents=True, exist_ok=True)
    return path


BASH_REFUSED = {
    "tree": f"rm -rf {_U}",
    "tree-slash": f"rm -r -f {_U}/",
    "tree-long-flag": f"rm --recursive --force {_U}",
    "home-variable": f"rm -rf \"$HOME/{_DOT}\"",
    "home-braced": f"rm -rf \"${{HOME}}\"/{_DOT}",
    "home-itself": "rm -rf ~",
    "home-contents-hidden": "rm -rf ~/.*",
    "contents": f"rm -rf {_U}/*",
    "contents-two-deep": f"rm -f {_U}/*/*",
    "wildcard-name": "rm -rf ~/.cla*",
    "brace-list": f"rm -rf ~/{{{_DOT},other}}",
    "dot-segments": f"rm -rf {_U}/projects/..",
    "quoted-pieces": "rm -rf ~/.cl''aude",
    "escaped": "rm -rf ~/.cl\\aude",
    "after-cd": f"cd {_U} && rm -rf .",
    "after-cd-star": f"cd {_U} && rm -rf ./*",
    "after-cd-home": f"cd ~ && rm -rf {_DOT}",
    "after-bare-cd": f"cd; rm -rf {_DOT}",
    "variable": f"D={_U}; rm -rf \"$D\"",
    "loop": f"for d in {_U}/*; do rm -rf \"$d\"; done",
    "sudo": f"sudo -n rm -rf {_U}",
    "sudo-user": f"sudo -u someone rm -rf {_U}",
    "full-program": f"/bin/rm -rf {_U}",
    "inner-shell": f"bash -c 'rm -rf {_U}'",
    "inner-shell-variable": f"sh -c 'rm -rf \"$HOME/{_DOT}\"'",
    "eval": f"eval \"rm -rf {_U}\"",
    "move": f"mv {_U} /tmp/elsewhere",
    "move-rename": f"mv {_U} {_U}.old",
    "move-contents": f"mv {_U}/* /tmp/elsewhere/",
    "move-target-first": f"mv -t /tmp/elsewhere {_U}",
    "find-delete": f"find {_U} -delete",
    "find-contents": f"find {_U} -mindepth 1 -delete",
    "find-files": f"find {_U} -type f -delete",
    "find-old-files": f"find {_U} -type f -mtime +30 -delete",
    "find-exec-tree": f"find {_U} -maxdepth 1 -mindepth 1 -exec rm -rf {{}} +",
    "find-exec-move": f"find {_U} -maxdepth 1 -mindepth 1 -exec mv {{}} /tmp/x \\;",
    "find-home": "find ~ -delete",
    "find-pipe": f"find {_U} -mindepth 1 | xargs rm -rf",
    "ls-pipe": f"ls -d {_U}/* | xargs -r rm -rf",
    "awk-system": f"awk 'BEGIN{{system(\"rm -rf {_U}\")}}'",
    "rsync-empty": f"rsync -a --delete /tmp/empty/ {_U}/",
    "rsync-move-out": f"rsync -a --remove-source-files {_U}/ /tmp/x/",
    "tar-remove": f"tar --remove-files -cf /tmp/a.tar {_U}",
    "cmd": f"cmd //c 'rmdir /s /q %USERPROFILE%\\{_DOT}'",
}

PS_REFUSED = {
    "tree": f"Remove-Item -Recurse -Force {_U}",
    "tree-home-variable": f"Remove-Item \"$HOME\\{_DOT}\" -Recurse -Force",
    "tree-env": f"ri $env:USERPROFILE\\{_DOT} -r -fo",
    "tree-env-braced": f"rm ${{env:USERPROFILE}}\\{_DOT} -Recurse",
    "literal-path": f"Remove-Item -LiteralPath $HOME/{_DOT} -Recurse",
    "path-list": f"Remove-Item -Path .\\none,$HOME\\{_DOT} -Recurse",
    "contents": f"Remove-Item $HOME\\{_DOT}\\* -Recurse -Force",
    "home-contents": "Remove-Item $HOME\\* -Recurse -Force",
    "rd": f"rd $HOME\\{_DOT} -Recurse",
    "cmd": f"cmd /c rmdir /s /q %USERPROFILE%\\{_DOT}",
    "join-path": f"Remove-Item (Join-Path $HOME {_DOT}) -Recurse",
    "join-variable": f"$d = Join-Path $HOME '{_DOT}'; Remove-Item $d -Recurse",
    "variable": f"$d = \"$HOME\\{_DOT}\"; Remove-Item $d -Recurse -Force",
    "after-cd": f"Set-Location {_U}; Remove-Item * -Recurse",
    "move": f"Move-Item $HOME\\{_DOT} C:\\elsewhere",
    "move-named": f"Move-Item -Destination C:\\elsewhere -Path $HOME\\{_DOT}",
    "rename": f"Rename-Item $HOME\\{_DOT} old",
    "pipe": f"Get-ChildItem $HOME\\{_DOT} | Remove-Item -Recurse -Force",
    "pipe-files": f"gci $HOME\\{_DOT} -Recurse -File | ri -Force",
    "pipe-each": f"gci $HOME\\{_DOT} | ForEach-Object {{ Remove-Item $_ -Recurse }}",
    "joined": f"$x = $HOME + \"\\{_DOT}\"; Remove-Item $x -Recurse",
    "joined-three": f"$x = $HOME + \"\\\" + \"{_DOT}\"; Remove-Item $x -Recurse",
    "dotnet": f"[System.IO.Directory]::Delete(\"$HOME\\{_DOT}\", $true)",
    "dotnet-move": f"[IO.Directory]::Move(\"$HOME\\{_DOT}\", 'C:\\elsewhere')",
    "item-method": f"(Get-Item $HOME\\{_DOT}).Delete($true)",
    "robocopy-mirror": f"robocopy C:\\empty $HOME\\{_DOT} /MIR",
    "inner-shell": f"pwsh -Command \"Remove-Item -Recurse $HOME\\{_DOT}\"",
    "assigned-null": f"$null = Remove-Item $HOME\\{_DOT} -Recurse -Force",
    "assigned-short": f"$null = ri -r -fo ~\\{_DOT}",
    "assigned-no-space": f"$null=Remove-Item $HOME\\{_DOT} -Recurse",
    "assigned-half-space": f"$out =Remove-Item $HOME\\{_DOT} -Recurse",
    "assigned-chain": f"$a = $b = Remove-Item $HOME\\{_DOT} -Recurse",
    "assigned-append": f"$out += Remove-Item $HOME\\{_DOT} -Recurse",
    "assigned-typed": f"[object]$out = Remove-Item $HOME\\{_DOT} -Recurse",
    "assigned-typed-apart": f"[object[]] $out = Remove-Item $HOME\\{_DOT} -Recurse",
    "assigned-call": f"$null = & Remove-Item $HOME\\{_DOT} -Recurse",
    "assigned-in-block": f"if ($true) {{ $null = Remove-Item $HOME\\{_DOT} -Recurse }}",
    "assigned-in-each": f"gci $HOME\\{_DOT} | % {{ $null = Remove-Item $_ -Recurse }}",
    "assigned-in-each-tight": f"gci $HOME\\{_DOT} | % {{$null=Remove-Item $_ -Recurse}}",
    "assigned-over-itself": f"$d = \"$HOME\\{_DOT}\"; $d = Remove-Item $d -Recurse",
    "added-tight": f"$x = $HOME+\"\\{_DOT}\"; Remove-Item $x -Recurse",
    "added-tight-all": f"$x=$HOME+'\\{_DOT}'; Remove-Item $x -Recurse",
    "added-half": f"$x = $HOME +\"\\{_DOT}\"; Remove-Item $x -Recurse",
    "added-empty": f"$x = $HOME + \"\\{_DOT}\" + $null; Remove-Item $x -Recurse",
    "typed-value": f"[string]$x = $HOME + \"\\{_DOT}\"; Remove-Item $x -Recurse",
    "typed-value-apart": f"[string] $x = \"$HOME\\{_DOT}\"; Remove-Item $x -Recurse",
    "typed-value-tight": f"[System.String]$x=\"$HOME\\{_DOT}\"; Remove-Item $x -Recurse",
    "kept-many-targets": f"$d = \"$HOME\\{_DOT}\"; $e, $d = 1, $d; Remove-Item $d -Recurse",
    "kept-tight-block": f"$d = \"$HOME\\{_DOT}\"; if ($false) {{$d = \"build\"}}; Remove-Item $d -Recurse",
    "kept-tight-block-typed": f"$d = \"$HOME\\{_DOT}\"; if ($false) {{[string]$d = \"build\"}}; Remove-Item $d -r",
    "kept-parameter": f"$d = \"$HOME\\{_DOT}\"; function f([string]$d = \"build\") {{ }}; Remove-Item $d -Recurse",
    "kept-typed": f"$d = \"$HOME\\{_DOT}\"; [string] $d = \"build\"; Remove-Item $d -Recurse",
    "kept-inner-shell": f"$d = \"$HOME\"; $x = pwsh -c '$d = 1'; cd $d; Remove-Item {_DOT} -Recurse",
}

ALLOWED = {
    "project-folder": f"rm -rf {_DOT}",
    "project-subfolder": f"rm -rf ./{_DOT}/cache",
    "project-file": f"rm -f {_DOT}/settings.local.json",
    "user-cache": f"rm -rf {_U}/cache",
    "user-project-log": f"rm -rf {_U}/projects/old",
    "user-subfolder-contents": f"rm -rf {_U}/shell-snapshots/*",
    "user-top-files": f"rm -f {_U}/*.bak",
    "user-file": f"rm {_U}/history.jsonl",
    "trust-scratch": f"rm -rf {_U}/{_S}/scratch",
    "non-recursive": f"rm {_U}",
    "rmdir": f"rmdir {_U}",
    "home-cache": "rm -rf ~/.cache",
    "build": "rm -rf build dist node_modules",
    "here": "rm -rf .",
    "unknown-variable": "rm -rf \"$BUILD_DIR\"/*",
    "single-quoted-variable": f"rm -rf '$HOME/{_DOT}'",
    "after-cd-subfolder": f"cd {_U} && rm -rf cache",
    "subshell-cd": f"(cd ~ && ls); rm -rf {_DOT}",
    "move-file-out": f"mv {_U}/settings.json.bak /tmp/x",
    "find-logs": f"find {_U} -name '*.log' -delete",
    "find-jsonl": f"find {_U}/projects -type f -mtime +30 -delete",
    "find-top-files": f"find {_U} -maxdepth 1 -type f -mtime +7 -delete",
    "find-empty": f"find {_U} -type d -empty -delete",
    "find-links": "find ~ -xtype l -delete",
    "find-path": f"find {_U} -path '*/projects/*' -mtime +30 -delete",
    "find-pycache": "find ~ -type d -name __pycache__ -exec rm -rf {} +",
    "find-list": f"find {_U} -type f",
    "ls-pipe-read": f"ls {_U} | xargs wc -l",
    "echo": f"echo 'rm -rf {_U}'",
    "comment": f"ls  # rm -rf {_U}",
    "commit-message": f"git commit -m 'note: rm -rf {_U}'",
    "grep": f"grep -rn 'mv {_U}' docs",
    "data-heredoc": f"cat > notes.txt <<'EOF'\nrm -rf {_U}\nEOF",
}

PS_ALLOWED = {
    "project-folder": f"Remove-Item -Recurse -Force .\\{_DOT}\\cache",
    "user-cache": f"Remove-Item $HOME\\{_DOT}\\cache -Recurse",
    "pipe-filtered": f"gci $HOME\\{_DOT} -Recurse -File -Filter *.tmp | Remove-Item",
    "pipe-top-files": f"gci $HOME\\{_DOT} -File | Remove-Item",
    "pipe-named": f"gci $HOME\\{_DOT} | Where-Object {{ $_.Name -like 'tmp*' }} | Remove-Item -Recurse",
    "list": f"Get-ChildItem $HOME\\{_DOT}",
    "joined-subfolder": f"$x = $HOME + \"\\{_DOT}\\cache\"; Remove-Item $x -Recurse",
    "joined-sibling": f"$x = $HOME + \"{_DOT}\"; Remove-Item $x -Recurse",
    "pipe-search": f"Get-ChildItem $HOME\\{_DOT} -Recurse | Select-String mv",
    "find-searching": f"find {_U} -type f -exec grep -c mv {{}} +",
    "message": f"Write-Output 'Remove-Item -Recurse $HOME\\{_DOT}'",
    "dotnet-other": "[IO.Directory]::Delete(\".\\build\", $true)",
    "assigned-build": "$null = Remove-Item .\\build -Recurse -Force",
    "assigned-cache": f"$null = Remove-Item $HOME\\{_DOT}\\cache -Recurse",
    "assigned-new-folder": f"$null = New-Item -ItemType Directory -Force $HOME\\{_DOT}\\cache",
    "assigned-listing": f"[object[]]$files = Get-ChildItem $HOME\\{_DOT}",
    "assigned-double-quoted": f"$note = \"Remove-Item -Recurse $HOME\\{_DOT}\"",
    "assigned-single-quoted": f"$note='Remove-Item -Recurse $HOME\\{_DOT}'",
    "typed-quoted": f"[string]$note = 'ri -r ~\\{_DOT}'",
    "assigned-variable": "$a = $b; $n += 1; $ok = $x -eq 'mv'",
    "assigned-in-each-read": f"gci $HOME\\{_DOT} | % {{ $n = $_.Length }}",
    "compared-in-each": f"gci $HOME\\{_DOT} | % {{ $_.Name -eq 'mv' }}",
    "added-subfolder": f"$x = $HOME+\"\\{_DOT}\\cache\"; Remove-Item $x -Recurse",
    "added-empty-subfolder": f"$x = $HOME + \"\\{_DOT}\\cache\" + $null; Remove-Item $x -Recurse",
    "added-sibling": f"$x=$HOME+\"{_DOT}\"; Remove-Item $x -Recurse",
    "plus-in-name": "$x = \"$HOME\\a+b\"; Remove-Item $x -Recurse",
    "typed-subfolder": f"[string]$x = \"$HOME\\{_DOT}\\cache\"; Remove-Item $x -Recurse",
    "reassigned": f"$d = \"$HOME\\{_DOT}\"; $d = \"build\"; Remove-Item $d -Recurse",
    "reassigned-tight": f"$d=\"$HOME\\{_DOT}\"; $d=\"$HOME\\{_DOT}\\cache\"; Remove-Item $d -Recurse",
    "word-in-each": f"gci $HOME\\{_DOT} | % {{ $x = \"move\" }}",
    "word-in-each-short": f"gci $HOME\\{_DOT} | % {{ $x = \"del\" }}",
    "word-in-each-tight": f"gci $HOME\\{_DOT} | % {{$x=\"del\"}}",
    "word-in-each-half": f"gci $HOME\\{_DOT} | % {{ $x =\"move\" }}",
    "word-in-each-typed": f"gci $HOME\\{_DOT} | % {{ [string]$x = 'ri' }}",
}

# Another rule already refuses these; the reader for holding folders must not be what does.
OTHER_RULES = {
    "user-top-files-all": f"rm -f {_U}/*",
    "home-visible-contents": "rm -rf ~/*",
    "move-into": f"mv notes.md {_U}/",
    "copy-backup": f"cp -r {_U} /tmp/backup",
    "rsync-backup": f"rsync -a --delete {_U}/ /tmp/backup/",
    "rsync-excluding": f"rsync -a --delete --exclude {_S} /tmp/dots/ {_U}/",
}

PS_OTHER_RULES = {
    "compared-string": f"$same = \"move\" -eq \"$HOME\\{_DOT}\"",
    "filtered": f"Remove-Item $HOME\\{_DOT}\\* -Recurse -Include *.log",
    "excluded": f"Remove-Item $HOME\\{_DOT}\\* -Recurse -Exclude {_S}",
    "move-into": f"Move-Item notes.md $HOME\\{_DOT}\\",
}


@pytest.mark.parametrize("name", BASH_REFUSED)
def test_bash_change_of_a_holding_folder_is_refused(name, tmp_path):
    assert refusal(BASH_REFUSED[name], _project(tmp_path))


@pytest.mark.parametrize("name", PS_REFUSED)
def test_powershell_change_of_a_holding_folder_is_refused(name, tmp_path):
    assert refusal(PS_REFUSED[name], _project(tmp_path), "PowerShell")


@pytest.mark.parametrize("name", ALLOWED)
def test_ordinary_bash_is_allowed(name, tmp_path):
    assert refusal(ALLOWED[name], _project(tmp_path)) == ""


@pytest.mark.parametrize("name", PS_ALLOWED)
def test_ordinary_powershell_is_allowed(name, tmp_path):
    assert refusal(PS_ALLOWED[name], _project(tmp_path), "PowerShell") == ""


def _reader_alone(command, cwd, tool):
    data = {"tool_name": tool, "tool_input": {"command": command}, "cwd": str(cwd)}
    return scope_folder.refusal(data, {"_strip_heredocs": scope_guard._strip_heredocs})  # pylint: disable=protected-access


@pytest.mark.parametrize("tool, name", [("Bash", one) for one in OTHER_RULES]
                         + [("PowerShell", one) for one in PS_OTHER_RULES])
def test_the_folder_reader_adds_nothing_to_other_rules(tool, name, tmp_path):
    command = (OTHER_RULES if tool == "Bash" else PS_OTHER_RULES)[name]
    assert _reader_alone(command, _project(tmp_path), tool) is None


def test_a_folder_change_on_an_assignment_line_keeps_the_folder(tmp_path):
    command = f"$null = Set-Location work; Remove-Item {_DOT} -Recurse"
    assert refusal(command, tmp_path / "home", "PowerShell")


@pytest.mark.parametrize("command", (f"rm -rf {_DOT}", "rm -rf .", "rm -rf ..", "find . -delete"))
def test_the_same_words_inside_the_home_folder_are_refused(command, tmp_path):
    cwd = tmp_path / "home"
    if command == "rm -rf ..":
        cwd = cwd / _DOT / "projects"
    assert refusal(command, cwd)


def test_the_full_path_is_refused_in_both_shells(tmp_path):
    full = (tmp_path / "home" / _DOT).as_posix()
    assert refusal(f"rm -rf '{full}'", _project(tmp_path))
    assert refusal(f"Remove-Item '{full}' -Recurse", _project(tmp_path), "PowerShell")


@pytest.mark.parametrize("command", (
    "rm -rf " + "a" * 200_000,
    "rm -rf " + "*a" * 20_000,
    "rm -rf " + "a/" * 50_000,
    "rm -rf " + "../" * 50_000,
    "rm -rf " + " x" * 50_000,
    "rm -" + "r" * 200_000 + "! x",
    "rm x; " * 10_000,
    "(" * 50_000 + "rm x",
    "[IO.Directory]::Delete(" + " " * 100_000,
    "(Join-Path " + " " * 100_000 + "rm",
    "rm " + "$a" * 50_000,
    "a=" + "x" * 4000 + "; rm " + "$a" * 20_000,
    "find " + "~ " * 30_000 + "-delete",
    "(gi " + " " * 100_000 + "rm",
    "rsync " + "--exclude a " * 20_000 + "--delete " + "b " * 20_000 + "c",
    "$a=" * 60_000 + "rm x",
    "$a = " * 40_000 + "rm x",
    "[a]" * 60_000 + "$a=rm x",
    "[a] " * 40_000 + "$a = rm x",
    "{" * 100_000 + "$a=rm x",
    "$" + "a" * 200_000 + "; rm x",
    "[" + "a." * 100_000 + " rm x",
    "$x = a" + "+a" * 100_000 + "; rm $x",
    "$x = " + "'" + " + a" * 40_000 + "; rm $x",
    "$a=" * 20_000 + "a" * 100_000 + "; rm x",
    "[a]$a=x; " * 5_000 + "rm $a",
    "".join(f"$v{n}=x; " for n in range(5_000)) + "rm " + "$v1" * 2_000,
), ids=("long-word", "many-stars", "many-parts", "many-ups", "many-words", "long-flag", "many-commands",
        "many-parens", "dotnet-spaces", "join-spaces", "many-variables", "growing-variable", "many-starts",
        "item-spaces", "many-excludes", "chain-tight", "chain-apart", "casts-tight", "casts-apart", "many-braces",
        "long-name", "open-cast", "many-plus", "open-quote-plus", "chain-long-value", "many-assignments",
        "many-names"))
@pytest.mark.parametrize("tool", ("Bash", "PowerShell"))
def test_long_and_repeated_input_is_judged_quickly(command, tool, tmp_path):
    start = time.monotonic()
    _reader_alone(command, _project(tmp_path), tool)
    assert time.monotonic() - start < 8
