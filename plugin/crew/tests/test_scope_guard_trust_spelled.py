"""CLDDEV-321. The machine config's path in a spelling only the shell reads: a wildcard, a brace list,
`$'..'`, curly quotes, an `xargs` marker, a PowerShell join, a writer behind a prefix. Each shape stands
beside the harmless one it must not refuse. Commands are judged in process and never run."""
import random

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_built
import scope_data
import scope_fold
import scope_guard
import scope_spelled
from complexity import cpu_units

N = "config" + ".json"
R = "~/.claude"
P = "$HOME/.claude"
VARS = "D=~/.claude; C=crew; "
HELD = f"$D/$C/{N}"
SPACED = f"/c/Users/John Smith/.claude/$C/{N}"
PS_VARS = f'$D="{P}"; $C="crew"; '
AUTO = scope_guard._AUTO_REFUSAL  # pylint: disable=protected-access


@pytest.fixture(autouse=True)
def _account(tmp_path, monkeypatch):
    """A home of this test's own, so `~` is above the machine config on every machine."""
    home = tmp_path / "account"
    home.mkdir()
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path",
                        lambda: str(home / ".claude" / "crew" / "config.json"))
    monkeypatch.chdir(tmp_path)


def refusal(command, tool="Bash"):
    """What the hook says of the trust names: the guard's own rules, then the further reading."""
    data = {"tool_name": tool, "tool_input": {"command": command}}
    return (scope_guard.trust_refusal(data)
            or scope_built.may_build(command, tool) and scope_fold.refusal(data) or None)


def rows(named):
    return pytest.mark.parametrize("command", named.values(), ids=named)


BLOCKED = {
    "dotted-folder-kept-wildcard": f"cp {N} ~/.claude./.claude/cre*",
    "list-outside-home": f"cp x /srv/me/.cl{{aude,x}}/cr{{ew,x}}/{N}",
    # A wildcard in a folder's or the file's name.
    "glob-redirect": f"echo x > {R}/cre*/{N}",
    "glob-cp": f"cp x {R}/cre*/{N}",
    "glob-tee": f"tee {R}/c*/{N}",
    "glob-sed": f"sed -i s/a/b/ {R}/cre*/{N}",
    "glob-rm": f"rm {R}/cre*/{N}",
    "glob-one": f"cp x {R}/cr?w/{N}",
    "glob-set": f"cp x {R}/[c]rew/{N}",
    "glob-not": f"cp x {R}/[!x]rew/{N}",
    "glob-class": f"cp x {R}/[[:alpha:]]rew/{N}",
    "glob-set-with-a-comma": f"cp x {R}/[c,d]rew/{N}",
    "glob-group": f"cp x {R}/@(crew)/{N}",
    "glob-group-in-a-group": f"cp x {R}/@(a|cr@(e|o)w)/{N}",
    "glob-whole-folder": f"cp x {R}/*/{N}",
    "glob-claude": f"cp x ~/.cl*/crew/{N}",
    "glob-two-folders": f"cp x ~/.cl*/cre*/{N}",
    "glob-then-a-comment": f"cp x ~/.cl*/cre*/{N} # note",
    "glob-file": f"cp x {R}/cre*/conf*",
    "glob-into-the-folder": f"cp {N} {R}/cre*",
    "glob-cd": f"cd {R}/cre* && cp x {N}",
    "glob-tar": f"tar -xf a.tar -C {R}/cre*",
    "glob-tar-into-claude": "tar -xf a.tar -C ~/.cl*",
    "glob-rm-folder": f"rm -r {R}/cre*",
    "glob-after-an-escape": f"cp x {R}/c\\r*/{N}",
    "glob-in-shell-text": f"bash -c 'cp x {R}/cre*/{N}'",
    "glob-in-powershell-text": f"pwsh -c 'Set-Content \"{P}/cre*/{N}\" x'",
    # A brace list.
    "list": f"cp x {R}/{{crew,a}}/{N}",
    "list-empty-word": f"cp x {R}/{{crew,}}/{N}",
    "list-last": f"tee {R}/{{a,crew}}/{N}",
    "list-quoted-word": f'cp x {R}/{{"crew",a}}/{N}',
    "list-quoted-space": f'cp x {R}/{{"a b",crew}}/{N}',
    "list-in-a-name": f"cp x {R}/cr{{e,a}}w/{N}",
    "list-range": f"cp x {R}/cr{{d..f}}w/{N}",
    "list-in-a-list": f"cp x {R}/{{a,cr{{e,o}}w}}/{N}",
    "list-claude": f"cp x ~/{{.claude,x}}/crew/{N}",
    "list-claude-in-pieces": f"cp x ~/.cl{{aude,x}}/cr{{ew,x}}/{N}",
    "list-starts-the-path": f"cp x {{~/.claude,/tmp}}/crew/{N}",
    "list-over-a-slash": f"cp x {R}/{{crew/config,a/b}}.json",
    "list-of-whole-paths": f"cp {{x,{R}/cre*/{N}}}",
    "list-tar": f"tar -xf a.tar -C {R}/{{crew,}}",
    "list-cd": f"cd {R}/{{crew,}} && cp x {N}",
    "list-in-the-file-name": f"cp x {R}/$C/conf{{ig,}}.json",
    "list-too-long-to-read": f"cp x {R}/{{{','.join(f'a{i}' for i in range(80))},crew}}/{N}",
    # `$'..'`.
    "ansi-hex": f"cp x {R}/$'\\x63rew'/{N}",
    "ansi-redirect": f"echo x > {R}/$'\\x63rew'/{N}",
    "ansi-octal": f"cp x {R}/$'\\143rew'/{N}",
    "ansi-u": f"cp x {R}/$'\\u0063rew'/{N}",
    "ansi-long-u": f"cp x {R}/$'\\U00000063rew'/{N}",
    "ansi-hex-in-braces": f"cp x {R}/$'\\x{{63}}rew'/{N}",
    "ansi-ends-at-nul": f"cp x {R}/$'crew\\0x\\'y'/{N}",
    "ansi-low-byte": f"cp x {R}/$'\\x{{163}}rew'/{N}",
    "ansi-ends-at-empty-braces": f"cp x {R}/$'crew\\x{{}}zz'/{N}",
    "ansi-ends-at-a-low-byte-of-nul": f"cp x {R}/$'crew\\x{{100}}zz'/{N}",
    "ansi-in-a-name": f"cp x {R}/c$'\\x72'ew/{N}",
    "ansi-everywhere": "cp x ~/$'\\x2eclaude'/$'\\x63rew'/$'\\x63onfig.json'",
    "ansi-cd": f"cd {R}/$'\\x63rew' && cp x {N}",
    "ansi-after-a-quoted-one": f"echo \"a$'b\"; cp x {R}/$'\\x63rew'/{N}",
    "ansi-in-shell-text": f"bash -c \"cp x {R}/$'\\x63rew'/{N}\"",
    "ansi-with-an-apostrophe": f"cat x > $'/c/Users/John\\'s x/.claude/'$C/{N}",
    # Shell text in shell text.
    "text-in-text": f"bash -c \"bash -c 'cat x > \\\"{SPACED}\\\"'\"",
    "text-in-text-in-text": f"bash -c \"bash -c \\\"bash -c 'cat x > \\\\\\\"{SPACED}\\\\\\\"'\\\"\"",
    "text-for-su": f"su me -c 'cat x > \"{SPACED}\"'",
    # A marker of `xargs`.
    "marker": f"echo crew | xargs -I{{}} cp x {R}/{{}}/{N}",
    "marker-apart": f"echo crew | xargs -I {{}} cp x {R}/{{}}/{N}",
    "marker-default": f"echo crew | xargs -i cp x {R}/{{}}/{N}",
    "marker-long-option": f"echo crew | xargs --replace={{}} cp x {R}/{{}}/{N}",
    "marker-after-an-option": f"echo crew | xargs -n1 -I{{}} cp x {R}/{{}}/{N}",
    "marker-quoted": f"echo crew | xargs -I '{{}}' cp x '{R}/{{}}/{N}'",
    "marker-percent": f"echo crew | xargs -I% cp x {R}/%/{N}",
    "marker-letter-in-shell-text": f"echo crew | xargs -IC sh -c 'cp x {R}/C/{N}'",
    "marker-starts-the-path": f"echo {R} | xargs -I{{}} cp x {{}}/crew/{N}",
    "marker-ends-in-a-name": f"echo {R}/cre | xargs -I{{}} cp x {{}}w/{N}",
    "marker-parallel": f"parallel cp x {R}/{{}}/{N} ::: crew",
    # A writer behind a prefix.
    **{f"prefix-{name}": f"{VARS}{prefix} cp x {HELD}" for name, prefix in {
        "timeout": "timeout 5", "nice": "nice", "sudo-option": "sudo -E", "sudo-user": "sudo -u me",
        "env-option": "env -i", "env-folder": "env -C /tmp", "command-option": "command -p", "xargs": "echo | xargs",
        "busybox": "busybox", "variable": "$SUDO", "redirect": "2>/dev/null"}.items()},
    "prefix-shell-options": f"{VARS}bash -e -c 'cp x {HELD}'",
    # More writers.
    **{f"writer-{name}": f"{VARS}{command}" for name, command in {
        "sponge": f"echo x | sponge {HELD}", "sort": f"sort -o {HELD} x", "patch": f"patch {HELD} x",
        "ex": f"ex {HELD}",
        "perl": f"perl -pi -e s/a/b/ {HELD}", "gsed": f"gsed -i s/a/b/ {HELD}", "sed-cluster": f"sed -Ei s/a/b/ {HELD}",
        "rm": f"rm {HELD}"}.items()},
    # The folder above, and Windows' other names of the file.
    "claude-held-tar": "C=.claude; tar -xf a.tar -C ~/$C",
    "claude-held-cp": "C=.claude; cp -r crew ~/$C/",
    "file-trailing-dot": f"cp x {R}/$C/{N}.",
    # A dot that ends a name is dropped on Windows only, so the name with it is another folder too.
    "cd-in-steps": "cd; cd .cl*; cp x cre*",
    "xcopy-switch-wildcard": f"xcopy {N} ~/.claude/cre* /Y",
    "xcopy-switch": f"C=crew; xcopy {N} $HOME/.claude/$C //Y",
    "dotted-folder-kept": f"C=../crew; cp {N} ~/.claude./.claude/$C",
    "dotted-folder-kept-file": f"C=../crew; cp x ~/.claude./.claude/$C/{N}",
    "dotted-folder-kept-dots": f"C=../crew; mv {N} ~/.claude../.claude/$C",
    "file-trailing-dot-written-out": f"cp x {R}/crew/{N}.",
    "file-stream": f"cp x {R}/$C/{N}::$DATA",
}


@rows(BLOCKED)
def test_a_spelling_that_may_be_the_config_is_refused(command):
    assert refusal(command) == AUTO


ALLOWED = {
    "glob-read": f"cat {R}/cre*/{N}",
    "glob-list": f"ls {R}/*/{N}",
    "glob-search": f"grep x {R}/*/{N}",
    "glob-read-in-shell-text": f"bash -c 'cat {R}/cre*/{N}'",
    "glob-other-folder": f"cp x {R}/plug*/{N}",
    "glob-deeper-folder": f"cp x {R}/skills/*/{N}",
    "glob-repo-folder": f"cp x plugin/cre*/{N}",
    "glob-relative-folder": f"cp x */{N}; ls plugin/crew",
    "glob-copied-from": f"cp *.md {R}/skills/",
    "glob-other-file": f"cp x {R}/cre*/notes.md",
    "glob-backup": f"cp x {R}/cre*/{N}.bak",
    "glob-quoted": f"cp x '{R}/cre*/{N}'",
    "glob-stops-at-a-slash": f"sed -i s/a/b/ {R}/*.json",
    "glob-other-program": f"python x.py {R}/*.json",
    "glob-removed": f"rm {R}/cache/*.tmp; rm -rf build/*",
    "glob-find": "find . -name '*.json'",
    "list-other-folders": f"cp x {R}/{{a,b}}/{N}",
    "list-read": f"cat {R}/{{crew,a}}/{N}",
    "list-other-file": f"cp x {R}/{{crew,a}}/notes.md",
    "list-repo-folder": f"cp x plugin/{{crew,notify}}/{N}",
    "list-quoted": f"cp x '{R}/{{crew,a}}/{N}'",
    "list-folders-made": "mkdir -p src/{a,b}/{c,d}",
    "list-range": "cp a{1..9}.txt out; cp a{1..999}.txt out",
    "list-revision": "git diff HEAD@{1} -- plugin/crew",
    "ansi-read": f"cat {R}/$'\\x63rew'/{N}",
    "ansi-repo-folder": f"cp x plugin/$'\\x63rew'/{N}",
    "ansi-other-folder": f"cp x {R}/$'\\x61bc'/{N}",
    "ansi-control-character": f"cp x {R}/$'\\cc'rew/{N}",
    "ansi-quoted": f"cp x \"{R}/$'\\x63rew'/{N}\"",
    "ansi-printed": "printf $'a\\tb\\n'; IFS=$'\\n' read -r a",
    "ansi-message": f"git commit -m $'crew\\n{N}'",
    "message": f"git commit -m 'cp x {R}/cre*/{N}'",
    "marker-read": f"echo crew | xargs -I{{}} cat {R}/{{}}/{N}",
    "marker-other-folder": f"ls | xargs -I{{}} cp x {R}/skills/{{}}/{N}",
    "marker-other-file": f"ls | xargs -I{{}} cp x {R}/{{}}/notes.md",
    "marker-repo-folder": f"ls | xargs -I{{}} cp x plugin/{{}}/{N}",
    "marker-copied-from": "ls | xargs -I{} cp {} out/{}",
    "marker-find": f"find . -name crew -exec cat {{}}/{N} \\;",
    "marker-search": "git ls-files plugin/crew | xargs grep -l x",
    "prefix-read": f"timeout 5 cat plugin/crew/{N}",
    "windows-file-with-spaces":
        f'cp "/c/Users/John Smith/My Documents/a.json" "/c/Users/John Smith/repo/plugin/crew/{N}"',
    "windows-glob-with-spaces": 'cp "/c/Program Files (x86)/App"/a*.dll "/c/Users/John Smith/out dir/"',
    "windows-backslashes":
        f'cp "C:\\\\Users\\\\John Smith\\\\a b.json" "C:\\\\Users\\\\John Smith\\\\repo\\\\{N}"; ls crew',
    "folder-and-back": "ls crew; python x.py *.md sub/..",
    "folder-listed-in-shell-text": f"wsl -e sh -c 'date; ls -la {R}/crew/'",
    "folder-given-to-a-program": f"python x.py {R}/crew *.md",
    "awk": f"awk '{{print $1,$2}}' plugin/crew/{N}",
}


@rows(ALLOWED)
def test_an_ordinary_spelling_is_allowed(command):
    assert refusal(command) is None


POWERSHELL_BLOCKED = {
    "glob": f"Set-Content {P}/cre*/{N} x",
    "glob-in-quotes": f'Set-Content "{P}/cr?w/{N}" x',
    "glob-piped": f"Get-Item {P}/cre*/{N} | Set-Content -Value x",
    "glob-copy": f"Copy-Item x {P}/cre*/{N}",
    "glob-in-a-group": f"Copy-Item x ({P}/cre*/{N} | Resolve-Path)",
    "curly-quotes": f"Get-Content a > \u201c{SPACED}\u201d",
    "curly-quotes-backslashes": f"Write-Output x > \u201cC:\\Users\\John Smith\\.claude\\$C\\{N}\u201d",
    "curly-single-quotes": f"Get-Content a > \u2018/c/Users/John Smith/.claude/\u2019$C/{N}",
    "curly-quotes-set-content": f"Set-Content \u201c{SPACED}\u201d x",
    "join-bare-words": f"Set-Content (Join-Path {P} crew {N}) x",
    "join-unknown": f'Set-Content (Join-Path "{P}" $C {N}) x',
    "join-unknown-quoted": f"Set-Content (Join-Path '{P}' $C '{N}') x",
    "join-names": f"Set-Content (Join-Path -Path {P} -ChildPath crew/{N}) x",
    "join-names-swapped": f"Set-Content (Join-Path -ChildPath crew/{N} -Path {P}) x",
    "join-method-then-config": f"Set-Content (Join-Path ($HOME + '/.cla' + 'ude').TrimEnd('x') crew/{N}) x",
    "join-in-steps": f"$d = Join-Path $HOME .claude; Set-Content (Join-Path $d crew/{N}) x",
    "join-piped": f"Join-Path {P} crew/{N} | Set-Content -Value x",
    "join-file-unknown": "Set-Content (Join-Path $HOME '.claude' $C $F) x",
    "join-folder-unknown": f"Set-Content (Join-Path $D crew/{N}) x",
    "plus-unknown": f"Set-Content ($HOME + '/.claude/' + $C + '/{N}') x",
    "format-unknown": f'Set-Content ("{P}/{{0}}/{N}" -f $C) x',
    "format-width": f"Set-Content (\"{P}/{{0,4}}/{N}\" -f 'crew') x",
    "format-static": f"Set-Content ([string]::Format(\"{P}/{{0}}/{N}\",'crew')) x",
    "concat-static": f"Set-Content ([string]::Concat(\"{P}/\",'crew','/{N}')) x",
    "join-operator-unknown": f"Set-Content ('{P}', $C, '{N}' -join '/') x",
    "trailing-dot-home-sign": f"Set-Content ~\\.claude\\crew\\{N}. x",
    "trailing-dot-home": f"Set-Content $HOME\\.claude\\crew\\{N}. x",
    "trailing-dots-quoted": f'Copy-Item x "$HOME/.claude/crew/{N}.."',
    "array-dot": f"Set-Content ~/.claude/crew/{N}.,b x",
    "array-dot-second": f"Set-Content b,~/.claude/crew/{N}. x",
    "array-dot-spaced": f"Set-Content ~/.claude/crew/{N}. , b x",
    "array-dot-quoted": f"Set-Content '~/.claude/crew/{N}.',b x",
    "array-dot-double-quoted": f'Set-Content "~/.claude/crew/{N}.",b x',
    "array-dot-backslashes": f"Set-Content ~\\.claude\\crew\\{N}.,b x",
    "array-dot-folder": f"Set-Content ~/.claude/crew./{N},b x",
    "array-dot-claude": f"Set-Content ~/.claude./crew/{N},b x",
    "array-dot-remove": f"Remove-Item ~/.claude/crew/{N}.,b",
    "array-dot-home": f"Set-Content $HOME/.claude/crew/{N}.,b x",
    "array-wildcard": f"Set-Content ~/.claude/cre*/{N},b x",
    # A native program is handed the comma as part of the name, and `a,b/..` is no folder.
    "native-comma": f"curl.exe -o ~/.claude/a,b/../crew/{N}. http://x",
    "native-comma-claude": f"curl.exe -o ~/.claude./a,b/../crew/{N} http://x",
    "native-comma-below": f"curl.exe -o ~/.claude/crew/a,b/../{N}. http://x",
    "native-comma-wildcard": f"curl.exe -o ~/.claude/a,b/../cre*/{N} http://x",
    "dotted-folder-kept": f"$C='../crew'; Copy-Item {N} ~/.claude./.claude/$C",
    "xcopy": f'$C="crew"; xcopy {N} "$HOME/.claude/$C"',
    "xcopy-switch": f'$C="crew"; xcopy {N} "$HOME/.claude/$C" /Y',
    "xcopy-exe-switches": f'$C="crew"; xcopy.exe {N} "$HOME/.claude/$C" /Q /Y',
    "xcopy-backslashes": f'$C="crew"; xcopy {N} "$HOME\\.claude\\$C" /Y',
    "array-variable": f"Set-Content ~/.claude/$C/{N},b x",
    "trailing-dot-folder": f"Set-Content ~\\.claude\\crew.\\{N} x",
    **{f"{writer}-{name}": f"{command} ({built})" for writer, command in {
        "outfile": "iwr http://x -OutFile", "csv": "1 | Export-Csv", "clixml": "1 | Export-Clixml"}.items()
       for name, built in {"join": f"Join-Path $HOME .claude/crew/{N}", "plus": f"$HOME + '/.claude/' + 'crew/{N}'",
                           "format": f"'{P}/{{0}}/{N}' -f 'crew'"}.items()},
    "join-known": f"Set-Content (Join-Path \"{P}\" \"crew/{N}\") x",
    "plus-known": f"Set-Content ($HOME + '/.claude/' + 'crew' + '/{N}') x",
    "format-known": f"Set-Content (\"{P}/{{0}}/{N}\" -f 'crew') x",
    **{f"writer-{name}": PS_VARS + command for name, command in {
        "null": f'$null = Copy-Item x "$D/$C/{N}"', "result": f'$r = Copy-Item x "$D/$C/{N}"',
        "download": f'iwr http://x -OutFile "$D/$C/{N}"', "attached": f'Set-Content -LiteralPath:"$D/$C/{N}" x',
        "clear": f'Clear-Content "$D/$C/{N}"', "export": f'1 | Export-Clixml "$D/$C/{N}"',
        "rename": f'Rename-Item "$D/$C/{N}" b', "cmd": f'cmd /c copy x "$D/$C/{N}"'}.items()},
}


@rows(POWERSHELL_BLOCKED)
def test_a_powershell_spelling_that_may_be_the_config_is_refused(command):
    assert refusal(command, "PowerShell") == AUTO


# The reviewer's shapes on `3d477bd5`: what the first fold reads has to stand, whatever the further one makes of it.
_PARTS = {"plus": ("('~/.cla'+'ude/crew')", "('config'+'.json')"),
          "join": ("(-join ('~/.cla','ude/crew'))", "('config','.json' -join '')")}
_FORMS = {"child-first": "-ChildPath {f} -Path {d}", "path-first": "-Path {d} -ChildPath {f}",
          "literal": "-ChildPath {f} -LiteralPath {d}", "resolve": "-Resolve -ChildPath {f} -Path {d}",
          "resolve-false": "-Resolve:$false -ChildPath {f} -Path {d}",
          "resolve-false-last": "-ChildPath {f} -Path {d} -Resolve:$false"}
_USES = {"piped": "{j} | Remove-Item", "assigned": "$p = {j}; Remove-Item $p",
         "assigned-set": "$p = {j}\nSet-Content $p x", "group": "Set-Content ({j}) x"}
BUILT_JOINS = {f"{parts}-{form}-{use}": command.format(j="Join-Path " + given.format(d=folder, f=name))
               for parts, (folder, name) in _PARTS.items() for form, given in _FORMS.items()
               for use, command in _USES.items()}


@rows(BUILT_JOINS)
def test_a_built_join_in_any_order_is_refused(command):
    assert refusal(command, "PowerShell") == AUTO


def test_what_the_first_reading_refuses_is_not_judged_again(monkeypatch):
    """The added passes come last and only add: neither is asked about what the pass before it refuses."""
    asked = []
    monkeypatch.setattr(scope_spelled.Added, "refusal", lambda *_args: asked.append("spelled"))
    monkeypatch.setattr(scope_fold, "further_refusal", lambda *_args: asked.append("fold"))

    assert refusal(f"D=~/.claude; C=crew; cp x {HELD}") == AUTO
    assert refusal(BUILT_JOINS["plus-child-first-piped"], "PowerShell") == AUTO
    assert asked == ["spelled"]     # for the join, whose own refusal comes after it, from the first fold


POWERSHELL_ALLOWED = {
    "glob-read": f"Get-Content {P}/cre*/{N}",
    "glob-other-folder": f"Set-Content {P}/plug*/{N} x",
    "join-read": f"Get-Content (Join-Path {P} $C {N})",
    "join-other-folder": f"Set-Content (Join-Path {P} notes/{N}) x",
    "join-repo-folder": f"Set-Content (Join-Path plugin crew/{N}) x",
    "join-backup": f"Set-Content (Join-Path {P} crew/{N}.bak) x",
    "join-temp-folder": f"Set-Content (Join-Path $env:TEMP {N}) x; ls plugin/crew",
    "join-other-file": f"Set-Content (Join-Path {P} $C notes.md) x",
    "plus-other-folder": f"Set-Content ($HOME + '/.claude/' + 'notes' + '/{N}') x",
    "plus-names-nothing": "Set-Content ('out/' + $n + '.txt') x",
    "format-repo-folder": f"Set-Content (\"plugin/{{0}}/{N}\" -f 'crew') x",
    "format-printed": f"Write-Host (\"{{0}} crew\" -f '{N}')",
    "windows-file-with-spaces":
        f'Copy-Item "C:\\Users\\John Smith\\a.json" "C:\\Users\\John Smith\\repo\\plugin\\crew\\{N}"',
    "windows-curly-quotes":
        "Copy-Item \u201cC:\\Users\\John Smith\\a b\\*.md\u201d \u201cC:\\Program Files (x86)\\out\u201d",
    "native-comma-other-file": f"curl.exe -o ~/.claude/a,b/../notes/{N}. http://x 'crew.'",
    "xcopy-other-folder": f'$C="crew"; xcopy {N} "$HOME/notes/$C" /Y',
    "array-dot-read": f"Get-Content ~/.claude/crew/{N}.,b",
    "array-dot-other-folder": f"Set-Content ~/.claude/notes/{N}.,b 'crew.'",
    "array-dot-other-files": "Remove-Item ~/notes/a.,~/notes/crew.,b",
    "comma-in-a-quoted-name": f"Set-Content '~/.claude/crew/{N}.,b' x",
    "trailing-dot-read": f"Get-Content ~\\.claude\\crew\\{N}.",
    "trailing-dot-other-folder": f"Set-Content ~\\.claude\\notes\\{N}. 'crew.'",
    "outfile-repo-folder": f"iwr http://x -OutFile (Join-Path plugin crew/{N})",
    "csv-other-file": "1 | Export-Csv (Join-Path $HOME .claude/crew.csv)",
    "join-longer-name-with-a-method": f"Set-Content (Join-Path '{P}' ('crew/{N}xx').ToString()) x",
    "join-with-a-method": "$log = Join-Path $env:TEMP (Get-Date).ToString('yyyyMMdd'); Add-Content $log 'crew done'",
    "join-with-a-method-in-a-group": "Copy-Item $f (Join-Path $out ($f.Name).ToLower()); ls crew",
    "join-with-a-word-and-a-group": "Copy-Item $f (Join-Path $out b(1)); ls crew",
    "block": "Get-ChildItem | Where-Object { $_.Name -like 'crew*' } | Select-Object Name,Length",
}


@rows(POWERSHELL_ALLOWED)
def test_an_ordinary_powershell_spelling_is_allowed(command):
    assert refusal(command, "PowerShell") is None


@pytest.mark.parametrize("command", [
    pytest.param(f"sudo -E cat {R}/$C/{N}", id="reader-behind-a-prefix"),
    pytest.param(f"sudo -E cp {R}/$C /tmp", id="copied-from-behind-a-prefix"),
])
def test_a_prefix_makes_nothing_allowed_that_was_refused(command):
    assert refusal(command) == AUTO


def test_a_wildcard_matches_as_the_shell_matches_it():
    """`_may_match` beside a plain matcher: a wildcard holds no `/`, an unknown value may."""
    # pylint: disable=protected-access
    def matches(shown, target):
        if not shown:
            return not target
        if shown[0] in "\1\2":
            stop = target.find("/") if shown[0] == "\2" and "/" in target else len(target)
            return any(matches(shown[1:], target[at:]) for at in range(stop + 1))
        return target[:1] == shown[0] and matches(shown[1:], target[1:])

    rng = random.Random(321)
    for _ in range(4000):
        target = "/" + "".join(rng.choice("ab/") for _ in range(rng.randint(1, 6)))
        shown = "".join(rng.choice("ab/\1\2") for _ in range(rng.randint(1, 6)))
        assert scope_spelled._may_match(shown, target) == matches(shown, target), (shown, target)


OVER = "ran out of time reading this command's"


def test_the_spelled_reading_shares_the_time_limit(monkeypatch):
    assert refusal("cp x {a,b}/c") is None
    monkeypatch.setattr(scope_data, "_READING_SECONDS", -1.0)
    assert OVER in refusal("cp x {a,b}/c")


UNITS = ["*", "?/", "[a]", "[", "@(a)", "@(", "{a,b}", "{a,b} ", "{a,", "{", "}", "$'\\x61'", "$'", "\\", "-I{} ",
         "-I$a ", "xargs -I{} ", "~/.claude/a*/ ", "~/.claude/{a,b}/ ", "cd {a,b}*; ", "bash -c '", "bash -c \"",
         "\u201c", "timeout 5 ", "/*", "{a..z}", "a:", "."]


@pytest.mark.parametrize("unit", UNITS)
@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_a_long_command_is_judged_in_bounded_time(unit, tool):
    """At the longest a command is judged in the hook's own process, with nothing refusing it early. 40
    units are about 5 s, and the hook has 15 s."""
    command = f"ls crew; cp x {unit * (4_000 // len(unit))}"
    assert cpu_units(lambda: refusal(command, tool), 40)[1] < 40


@pytest.mark.parametrize("seed", range(20))
def test_random_spellings_are_judged_in_bounded_time(seed):
    rng = random.Random(seed)
    command = "read z; ls crew; "
    while len(command) < 3_500:
        unit = "".join(rng.sample([*UNITS, "$z", "a", " ", "; ", "~/.claude/", "cp x ", "cd "], rng.randint(1, 4)))
        command += unit * (rng.choice((1, 20, 400)) // len(unit) + 1) + "; "
    tool = "PowerShell" if seed % 3 == 2 else "Bash"
    assert cpu_units(lambda: refusal(command[:4_000], tool), 40)[1] < 40


@pytest.mark.parametrize("tool,command,read", {
    "json": ("Bash", 'curl -d "[{\\"id\\":1,\\"v\\":{\\"k\\":[1]}}]" $URL', False),
    "json-single": ("Bash", "curl -d '[{\"id\":1}]' $URL", False),
    "json-powershell": ("PowerShell", "Invoke-RestMethod -Body '[{\"id\":1}]' $u", False),
    "slash": ("Bash", "cp x ~/.cl*", True),
    "escape": ("Bash", "cp x $'\\x7e\\x2f'*", True),
    "escaped-backslash": ("Bash", 'cp x "a\\\\"*', True),
    "folder-in-pieces": ("Bash", "cd; c''d .cl*; cp x cre*", True),
    "name-in-pieces": ("Bash", 'cp x {a,cr""ew}', True),
    "powershell-backslash": ("PowerShell", 'rm "~\\"*', True),
    "powershell-in-bash": ("Bash", "pw''sh -c 'rm ~\\\".cl*\"'", True),
}.values(), ids=lambda one: None)
def test_only_a_command_that_no_spelling_makes_the_config_is_not_read_again(tool, command, read, monkeypatch):
    """The reading of a large JSON body took as long again as half of the other rules (CLDDEV-322)."""
    asked = []
    monkeypatch.setattr(scope_spelled, "spelled", lambda *_args: asked.append(1) or ())
    scope_spelled.Added(scope_data.Budget(), vars(scope_guard)).refusal(command, tool, False, "no")

    assert bool(asked) is read
