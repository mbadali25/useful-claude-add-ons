"""CLDDEV-324. A copy or an unpack after a change of folder that the other trust rules cannot follow (`cd -P`,
`cd >x`, `cd $E` with nothing in `E`), or into a folder that a name the command does not set may give. Each
shape stands beside the ordinary one it must not refuse. Commands are judged in process and never run."""
import itertools
import os
import random

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_data
import scope_guard
import scope_moves
import scope_spelled
from complexity import cpu_units

AUTO = scope_guard._AUTO_REFUSAL  # pylint: disable=protected-access
USERS = "C:/Users" if os.name == "nt" else "/Users"  # an absolute path here, or the config is below the test folder
HOME = f"{USERS}/account324"


@pytest.fixture(autouse=True)
def _account(tmp_path, monkeypatch):
    """A home that is only a name: nothing is read or written there."""
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, HOME)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path",
                        lambda: f"{HOME}/.claude/crew/config" + ".json")
    monkeypatch.chdir(tmp_path)


def refusal(command, tool="Bash"):
    return scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"command": command}})


def rows(named):
    return pytest.mark.parametrize("command", named.values(), ids=named)


# Each ends at home, or may.
MOVES = {
    "physical": "cd -P", "dashes": "cd --", "logical": "cd -L", "other-option": "cd -e", "redirect": "cd >/dev/null",
    "error-redirect": "cd 2>/dev/null", "both-redirects": "cd >/dev/null 2>&1", "to-error": "cd >&2",
    "option-then-home": "cd -e ~",
    "variable": "cd $E", "quoted-variable": 'cd "$E"', "braced-variable": "cd ${E}", "default": "cd ${E:-}",
    "above-a-variable": "cd $E/..", "two-variables": "cd $A$B", "substitution": "cd $(dirname $E)", "back": "cd -",
    "old-folder": "cd $OLDPWD", "tilde-back": "cd ~-", "tilde-name": "cd ~account324",
    "pushd-variable": "pushd $E", "pushd-no-change": "pushd -n ~", "pushd-turn": "pushd +1", "popd": "popd",
    "behind-command": "command cd -P", "escaped": "\\cd -P", "escaped-inside": "c\\d -P", "in-pieces": "c''d -P",
    "group": "{ cd -P; }", "then-below": "cd $E; cd sub/..", "in-a-branch": "if true; then cd -P; fi",
}
FILLS = {
    "tar": "tar xf a.tar", "unzip": "unzip a.zip", "copy-content": "cp -r a/. .", "copy-claude": "cp -r a .claude",
    "move": "mv a/.claude .", "rsync": "rsync -a a/ .", "into": "cp -rt . a", "tar-folder": "tar -xf a.tar -C .",
}


@pytest.mark.parametrize("move", MOVES.values(), ids=MOVES)
@pytest.mark.parametrize("fill", FILLS.values(), ids=FILLS)
def test_what_fills_a_folder_not_followed_is_refused(move, fill):
    assert refusal(f"{move}; {fill}") == AUTO


@pytest.mark.parametrize("move", MOVES.values(), ids=MOVES)
@pytest.mark.parametrize("use", ["cp a b", "cp -r a b", "tar tf a.tar", "tar czf a.tgz src", "unzip -l a.zip",
                                 "tar xf a.tar -C out", "unzip a.zip -d out", "npm ci"])
def test_an_ordinary_use_after_it_is_allowed(move, use):
    assert refusal(f"{move}; {use}") is None


CONFIG = "config" + ".json"


@rows({
    "written-out": f'cp {CONFIG} "$S/"',  # what the rest are held to
    "name": f'D={CONFIG}; cp $D "$S/"', "quoted": f'D="{CONFIG}"; cp "${{D}}" "$S"', "path": f'D=/a/{CONFIG}; cp "$D" "$S/"',
    "path-with-a-space": f'D="/a b/{CONFIG}"; cp "$D" "$S/"', "below-a-folder": f'D={CONFIG}; cp /a/$D "$S/"',
    "part": 'D=config; cp $D.json "$S/"', "wildcard": 'D=co*; cp $D "$S/"',
    "bracket-written-out": 'cp [c]onfig.json "$S/"', "bracket-range": 'cp /a/confi[a-z].json "$S/"',
    "bracket-not": 'cp config[!x]json "$S/"', "brackets-alone": 'cp [c][o]* "$S/"',
    "bracket": 'D=[c]onfig.json; cp $D "$S/"', "bracket-in-a-path": 'D=/a/config.[jx]son; cp $D "$S/"',
    "bracket-in-a-part": 'D=[c]onfig; cp $D.json "$S/"',
    "through-another": f'B={CONFIG}; D=$B; cp $D "$S/"', "below-an-unknown": f'D=$X/{CONFIG}; cp "$D" "$S/"',
    "one-of-two-values": f'D={CONFIG}; D=x; cp $D "$S/"', "in-a-branch": f'if a; then D={CONFIG}; fi; cp $D "$S/"',
    "one-of-two-files": f'D={CONFIG}; cp x $D "$S/"', "target-first": f'D={CONFIG}; cp -t "$S" $D',
    "named-program": f'P=cp; D={CONFIG}; $P $D "$S/"', "prefix": f'D={CONFIG}; timeout 5 cp $D "$S/"',
    "shell-text": f'D={CONFIG}; bash -c "cp $D $S/"', "after-a-move": f'D={CONFIG}; cp $D "$S/"; cd /g',
})
def test_a_copy_of_the_config_by_a_name_that_holds_it_is_refused(command):
    assert refusal(command) == AUTO


@pytest.mark.parametrize("command", [
    f'Copy-Item {CONFIG} "$S/"', f'$D="{CONFIG}"; Copy-Item $D "$S/"', f"$d='/a/{CONFIG}'; cp $D $S",
    f'$D="{CONFIG}"; Copy-Item -Path $D -Destination $S',
    'Copy-Item [c]onfig.json "$S/"', '$D="[c]onfig.json"; Copy-Item $D "$S/"'])
def test_a_powershell_copy_of_the_config_by_a_name_that_holds_it_is_refused(command):
    assert refusal(command, "PowerShell") == AUTO


@rows({
    "another-file": 'D=a.json; cp $D "$S/"', "bracket-of-another-file": 'D=[a]b.json; cp $D [x]y.json "$S/"', "longer-name": f'D={CONFIG}.bak; cp $D "$S/"',
    "not-set": 'cp "$D" "$S/"', "value-not-known": 'D=$(basename "$X"); cp "$D.json" "$S/"',
    "known-folder": f'D={CONFIG}; cp $D /g/out/', "known-folder-in-a-name": f'D={CONFIG}; S=/g/out; cp $D "$S/"',
    "new-folder": f'D={CONFIG}; S=$(mktemp -d); cp $D "$S/"', "beside-it": f'D=/r/{CONFIG}; cp "$D" "$D.bak"',
    "over-it": f'D=/r/{CONFIG}; cp a "$D"', "only-read": f'D={CONFIG}; cp a.json "$S/"; cat $D',
})
def test_an_ordinary_copy_by_a_name_is_allowed(command):
    assert refusal(command) is None


BLOCKED = {
    # The command sets the name, but it may be empty or another value where it is used.
    "set-then-emptied": "D=/x; D=; cd $D; tar xf a.tar",
    "set-then-unset": "D=/x; unset D; cd $D; tar xf a.tar",
    "set-then-read": "D=/x; read D; cd $D; tar xf a.tar",
    "set-for-one-command": "D=/x cd $D; tar xf a.tar",
    "set-in-a-subshell": "(D=/x); cd $D; tar xf a.tar",
    "set-in-a-pipe": "D=/x | cat; cd $D; tar xf a.tar",
    "set-in-a-branch": "if false; then D=/x; fi; cd $D; tar xf a.tar",
    "set-after-a-condition": "false && D=/x; cd $D; tar xf a.tar",
    "set-in-text-only": "echo 'D=/x'; cd $D; tar xf a.tar",
    "set-but-not-exported": "D=/x; bash -c 'cd $D; tar xf a.tar'",
    "set-beside-eval": "D=/x; eval $C; cd $D; tar xf a.tar",
    "set-to-another": "D=$E; cd $D; tar xf a.tar",
    "set-to-home": "D=$HOME; cd -P $D && cp -r a/. .",
    "appended": "D=/x; D+=$E; cd $D; tar xf a.tar",
    "extra-operand": "D=/x; cd $E $D; tar xf a.tar",
    # The program that fills.
    "named-program": "T=tar; cd -P; $T xf a.tar",
    "named-program-path": "T=/bin/tar; cd -P; $T xf a.tar",
    "prefix": "cd -P; timeout 5 cp -r a .",
    "function": "u(){ tar xf a.tar; }; cd -P; u",
    "loop": "for i in 1 2; do tar xf a.tar; cd -P; done",
    "shell-text": 'bash -c "cd -P; tar xf a.tar"',
    "attached-folder": "cd -P; tar -xf a.tar -C.claude",
    "cpio": "cd -P; cpio -idm",
    "seven-zip": "cd -P; 7z x a.7z",
    "jar": "cd -P; jar xf a.jar",
    # A folder that is left again only if every step works.
    "left-after-a-stop": "cd ~; cd ../repo; cp -r a .",
    "left-in-another-shell": "cd -P && bash -c 'true && cd /c/x' && cp -r a .",
    "left-in-a-subshell": "cd ~ && (cd ../repo) && cp -r a .",
    "left-in-the-background": "cd ~ && cd ../repo & cp -r a .",
    "left-for-another": "cd ../repo && cd ~ && cp -r a .",
    "left-for-one-not-followed": "cd /c/x && cd -P && cp -r a .",
    "target-first-tree": "cp -rt $E a",
    "target-first-move": "mv -t $E a",
    "target-first-config": "cp -t $E a/config" + ".json",
    "pattern-of-the-config": "cp a/*.json $E",
    # What a substitution runs, it runs in the folder of the command around it.
    "inside-move": "x=$(cd -P; tar xf a.tar)",
    "inside-nested": 'cd $E; x=$(echo "$(tar xf a.tar)")',
    "inside-case": "x=$(cd -P; case a in a) tar xf a.tar;; esac)",
    "inside-before-folder": 'cp -r a/{x,y} "$(basename b)" $E',
    "inside-not-closed": "cd -P; x=$(tar xf a.tar",
    "inside-function": "u(){ x=$(tar xf a.tar); }; cd -P; u",
    # The working folder, after a change of it that nothing follows.
    "here": 'cd "$E" && cp -r a/. "$(pwd)"',
    "here-held": 'cd "$E" && D="$(pwd)" && cp -r a/. "$D"',
    "here-held-later": 'cd "$E"; D=$PWD; tar xf a.tar -C "$D"',
    "here-variable": 'cd -P; cp -r a/. "$PWD"',
    "here-braces": 'cd -P; cp -r a/. "${PWD}/"',
    "here-backticks": "cd -P; cp -r a/. `pwd -P`",
    "here-checkout": 'cd $E; cp -r a/. "$(git rev-parse --show-toplevel)"',
    # A prefix with options, and other ways to fill.
    "prefix-user": "cd -P; sudo -u root tar xf a.tar",
    "prefix-unset": "cd -P; env -u X tar xf a.tar",
    "prefix-number": "cd -P; nice -n 5 cp -r a .",
    "cpio-pass": 'cpio -pdm "$E"',
    "pax-copy": 'pax -rw a "$E"',
    # A move of what may be a folder.
    "rename-folder": 'mv a "$f"',
    "rename-new-folder": 'mkdir "$t"; mv "$t" "$f"',
    "rename-temporary-folder": 't=$(mktemp -d); mv "$t" "$f"',
    "rename-content": 'mv "$t"/* "$f"',
    "rename-after-a-move": 'cd "$E"; mv "$t" "$f"',
    "rename-to-home": "f=~/.claude; mv \"$t\" \"$f\"",
    "rename-below": 'mv "$t" "$f/.claude"',
    "config-file": "cd -; cp a/config" + ".json .",
    # The folder itself.
    "folder-drive": "cp -r x $SYSTEMDRIVE/Users",
    "folder-user": f"cp -r x {USERS}/$USERNAME",
    "folder-variable": "tar xf a.tar -C $E",
    "folder-slash": 'cp -r x "$E/"',
    "folder-claude": "mv x $E/.claude",
    "folder-two-steps-up": "cp -r a/. /srv/$E/../../$U",
    "drive": "cd $SYSTEMDRIVE/Users; tar xf a.tar",
    # The older rules refuse any use of tar after these two.
    "all-redirect": "cd &>/dev/null; tar xf a.tar",
    "redirect-first": "2>/dev/null cd; tar xf a.tar",
    "folder-after-home": "cp -r x $HOME$E",
    # A comment is no operand (review 1).
    "note-after-option": "cd -P # x\ntar xf a.tar",
    "note-after-dashes": "cd -- # x\ntar xf a.tar",
    "note-after-redirect": "cd >/dev/null # x\ntar xf a.tar",
    "note-with-a-quote": "cd -P # don't\ntar xf a.tar",
    "note-with-a-stop": "cd -P # a; b (c)\ntar xf a.tar",
    "note-after-folder": "cp -r a/. $SYSTEMDRIVE/Users # x",
    "note-after-move": "mv a $E # x",
    "note-after-unpack": "cd -P; tar xf a.tar # -C out",
    "note-in-shell-text": "bash -c 'cd -P # x\ntar xf a.tar'",
    # What only looks like the end of a command.
    "list-in-source": "cp -r a/{x,y} $SYSTEMDRIVE/Users",
    "list-in-source-after-move": "cd -P; cp -r a/{x,y} .",
    "list-of-operands": "cp -r {a/.,$E}",
    "list-nested": "cp -r a/{x,{y,z}} $E",
    "list-in-list": "cp -r {a,{b,$E}}",
    "find-exec": "find a -exec cp -r {} $E \\;",
    "find-exec-quoted-stop": "find a -exec cp -r {} $E ';'",
    "quoted-stop-in-name": "cp -r 'a;b' $E",
    "quoted-group-in-name": 'cp -r "a (1)" $E',
    "escaped-stop-in-name": "cp -r a\\&b $E",
    "escaped-group-in-name": "cp -r \\(a\\) $E",
    "escaped-space-in-redirect": "cd > my\\ file; tar xf a.tar",
    "quoted-redirect": 'cd > "my file"; tar xf a.tar',
    "quoted-error-redirect": "cd 2> 'my file'; tar xf a.tar",
    "text-of-a-shell": 'bash -c "cp -r a $E"',
    # Folders that only the shell spells out.
    "folder-old": "cp -r a ~-",
    "folder-old-unpack": "tar xf a.tar -C ~-",
    "folder-account": "cp -r a ~account324",
    "folder-account-unpack": "tar xf a.tar -C ~account324",
    # A quoted value with a space.
    "value-with-home": 'S="/c/x ~"; cp -r a $S',
    "value-with-claude": 'S="/c/x .claude"; cd -P; cp -r a $S',
    "value-with-users": f'S="/x {USERS}"; cp -r a $S',
    "value-with-users-below": 'S="/c/x account324"; cd $E/..; cp -r a $S',
    "value-with-option": 'S="/c/x -t"; cp -r a $S ~',
}


@rows(BLOCKED)
def test_a_folder_the_command_does_not_show_is_refused(command):
    assert refusal(command) == AUTO


ALLOWED = {
    "file": "cd /c/repos/x && cp a b",
    "tree": "cd /c/repos/x && cp -r a .",
    "unpack": "cd /c/repos/x && tar xf a.tar",
    "relative": "cd src && cp -r a .",
    "redirect-and-folder": "cd /c/repos/x 2>/dev/null && tar xf a.tar",
    "redirect-first": "cd >/dev/null /c/repos/x; tar xf a.tar",
    "physical-and-folder": "cd -P /c/repos/x; cp -r a .",
    "below-a-variable": "cd $E/build && tar xf a.tar",
    "before-the-change": "cp -r a out; tar xf a.tar; cd $E",
    "file-to-a-variable": 'cp a.txt "$E/"',
    "file-from-a-variable": "cd $E && cp $F .",
    "left-again": "cd ~ && cd ../repo && cp -r a .",
    "left-again-unpack": "cd ~/.claude && cd ../../repo && tar -xf /tmp/s.tar",
    "target-first": "cp -t $E a/b.json",
    "target-first-long": "cp --target-directory=$E a/b.json",
    "pattern-of-any-file": 'cp a/*.* "$E"',
    "pattern-with-a-variable": 'cp a/*.$X "$E"',
    "rename": 'mv "$tmp" "$f"',
    "rename-suffix": 'mv "$f.tmp" "$f"',
    "rename-in-a-folder": 'cd /c/repos/x; for f in *.md; do sed s/a/b/ $f > $f.new; mv -f "$f.new" "$f"; done',
    "rename-new-file": 'f=$1; t=$(mktemp); mv "$t" "$f"',
    "here": 'cp -r a "$(pwd)/out"; tar xf a.tar -C "$PWD"',
    "here-before-the-change": 'R=$(pwd); cd "$E"; cp -r a "$R/out"; tar xf a.tar -C "$R"',
    "here-after-a-known-change": 'cd /c/repos/x && cp -r a/. "$(pwd)"',
    "inside-leaves-the-folder": 'D=$(cd "$E" && pwd); tar xf a.tar',
    "inside-a-quoted-piece": """cp a b; echo '`"`" is in .claude'""",
    "inside-known-folder": "cd /c/repos/x && out=$(tar xf a.tar 2>&1)",
    "options-after-folder": "rsync -a src/ out --exclude .git -e ssh",
    "options-before-folder": 'rsync -a --exclude .git "$SRC/" out',
    "tree-from-a-variable": 'cp -r "$SRC" out',
    "prefix-user": "sudo -u root tar xf a.tar -C out",
    "tree-below-a-variable": 'cp -r a "$E/out"',
    "unpack-below-a-variable": 'tar xf a.tar -C "$E/out"',
    "archive-in-a-variable": "tar -xf $A -C out",
    "new-folder": 'D=$(mktemp -d); cd "$D" && tar xf a.tar',
    "new-folder-in-a-chain": 'D=$(mktemp -d) && tar xf a.tar -C "$D" && ls "$D"',
    "set-folder": "W=/c/repos/x; cd $W; cp -r a/. .",
    "set-after-other-commands": "cd /c/x && ls | wc -l 2>&1; S=/c/t; git archive HEAD | tar -x -C $S; echo \"rc=$?\"",
    "windows-name": 'D=$(cygpath -u "$TMP/x"); tar xf a.tar -C "$D"',
    "option-like-a-setter": "D=/c/x; tar --force-local -xf a.tar -C $D",
    "other-host": "scp -r a $HOST:; rsync -a a/ $HOST:/srv",
    "message": 'cd $E; git commit -m "install $x"',
    "note": "cd /c/repos/x && cp a b # x",
    "note-after-tree": "cd /c/repos/x && cp -r a . # it's x; cp",
    "note-then-unpack": "cd /c/repos/x # x\ntar xf a.tar",
    "list": "cd /c/repos/x && cp -r a/{x,y} out",
    "list-backup": "cp -r a{,.bak}",
    "find-exec": "find a -name '*.md' -exec cp {} out ';'",
    "quoted-names": 'cd "/c/my x" && cp -r "a (1)" "b; c"',
    "quoted-value": 'S="/c/x y"; cp -r a "$S"',
    "quoted-value-below": "S='/c/x y'; cd \"$S\"; tar xf a.tar -C \"$S/z\"",
    "group": "{ cd /c/repos/x; cp -r a .; }",
    "loop-below-a-variable": "for f in *.zip; do unzip $f -d out/$f; done",
}


@rows(ALLOWED)
def test_an_ordinary_copy_or_unpack_is_allowed(command):
    assert refusal(command) is None


@pytest.mark.skipif(os.name != "nt", reason="MSYS drive paths require Windows")
@rows({
    "folder": "cd /c && cp -r a/. .", "folder-slash": "cd /c/ && cp -r a/. .", "folder-dot": "cd /./c && tar xf a.tar",
    "folder-proc": "cd /proc/cygdrive/c && cp -r a/. .", "folder-back": "cd /d/../c && cp -r a/. .",
    "folder-round": "cd /c/../c && cp -r a/. .", "value-dot": "D=/.; cp -r a/. $D/c",
    "value-proc": "D=/proc/cygdrive; cp -r a/. $D/c",
})
def test_a_drive_is_known_however_it_is_written(command):
    assert refusal(command) == AUTO


@pytest.mark.skipif(os.name != "nt", reason="MSYS drive paths require Windows")
@rows({
    "other-drive": "cd /d && cp -r a/. .", "below": "D=/.; cp -r a/. $D/c/work",
    "cmd": "cd x && cp a b && cmd /c b.bat",
})
def test_an_ordinary_use_of_a_drive_is_allowed(command):
    assert refusal(command) is None


NOTES = [" # x", " # don't", ' # say "', " # a; b (c) {", " #", " # x \\", "\t# x", " # > y", " # $("]


@pytest.mark.parametrize("move", MOVES.values(), ids=MOVES)
@pytest.mark.parametrize("note", NOTES)
def test_a_comment_hides_nothing(move, note):
    assert refusal(f"{move}{note}\ntar xf a.tar") == AUTO
    assert refusal(f"{move}; cp -r a/. .{note}") == AUTO


NAMES = ["'a;b'", '"a (1)"', "a\\&b", "a/{x,y}", "'a b'", '"a, b"', "$'a\\'b'", '"$(basename "$X")"', "`basename x`",
         "a{,.b}/.", "'#a'", "\\#a", '"a\nb"', "$((1+2))", '"${X:-a b}"', "'<a>'", '"it\'s"', "'{a,b}'"]
AROUND = {"copy": ("cp -r", "$E"), "move": ("mv", "$SYSTEMDRIVE/Users"), "after-move": ("cd -P; cp -r", "."),
          "find": ("find a -exec cp -r", "$E \\;"), "prefix": ("timeout 5 cp -r", '"$E" # x'),
          "branch": ("if true; then cp -r", "$E; fi"), "function": ("u(){ cp -r", "$E; }; u"),
          "case": ("case a in a) cp -r", "$E;; esac")}


@pytest.mark.parametrize("name", NAMES)
@pytest.mark.parametrize("before,after", AROUND.values(), ids=AROUND)
def test_a_name_with_a_separator_hides_nothing(name, before, after):
    assert refusal(f"{before} {name} {after}") == AUTO


INSIDE = ["out=$({} 2>&1)", 'out="$({})"', "x=`{}`", 'echo "$({})"', "echo a $({}) b",
          "if [ -n \"$({})\" ]; then ls; fi",
          "local x=$({})", "cat <({})", "( x=$({}) )"]


@pytest.mark.parametrize("move", MOVES.values(), ids=MOVES)
@pytest.mark.parametrize("inside", INSIDE)
def test_a_substitution_fills_the_folder_around_it(move, inside):
    for fill in ("tar xvf a.tar", "cp -r a/. ."):
        assert refusal(f"{move}; " + inside.format(fill)) == AUTO


AFTER = ["rsync -a src/ {} --exclude .git", "rsync -av src/ {} -e ssh", "cp -r a {} -S .bak",
         "cp -r a {} --suffix .bak",
         "rsync -a src/ {} --exclude=.git --exclude node", "rsync -a src/ {} --info=stats2,progress2",
         "rsync -a src/ {} --exclude a,b", "scp -r a {} -o A=b", "mv a {} -S .bak", "cp -r a {} --preserve=mode,links",
         "rsync -a src/ {} --filter 'merge x' > log 2>&1", "rsync -aze ssh src/ {} --log-file=x"]


@pytest.mark.parametrize("folder", ['"$E"', "$SYSTEMDRIVE/Users", "~-"])
@pytest.mark.parametrize("command", AFTER)
def test_an_option_after_the_folder_hides_nothing(command, folder):
    assert refusal(command.format(folder)) == AUTO


@pytest.mark.parametrize("name", NAMES)
def test_an_ordinary_copy_of_a_name_with_a_separator_is_allowed(name):
    assert refusal(f"cd /c/repos/x && cp -r {name} out # x") is None


@pytest.mark.parametrize("command", [
    "cd $e; Copy-Item a . -Recurse", "Set-Location -; Expand-Archive a.zip", "Pop-Location; tar xf a.tar",
    "Expand-Archive a.zip -DestinationPath $e", "Copy-Item a -Destination $e -Recurse", "Push-Location $e; cp a . -r",
    "Expand-Archive a.zip $env:SystemDrive/Users", "robocopy a $e /E", "Copy-Item a (Split-Path $e) -Recurse",
    "Copy-Item a (Split-Path $e).Parent -Recurse", "Copy-Item a $e.FullName -Recurse",
    "cd (Split-Path $e); tar xf a.tar",
    "Copy-Item a ([Environment]::GetFolderPath('UserProfile')) -Recurse", "Copy-Item 'a (1)' $e -Recurse",
    "Copy-Item a $e -Recurse # x", "Copy-Item a $e <# x #> -Recurse", "Copy-Item a (Join-Path $e '.claude') -Recurse",
    "Copy-Item a (Get-Item (Split-Path $e)) -Recurse", "Copy-Item -Recurse -Exclude x a $e",
    "Copy-Item a $e -Recurse -Exclude x", "Copy-Item -Recurse -Filter *.md -Path a $e", "cd $e; $x = $(tar xf a.tar)",
    "cd $e; $x = tar xf a.tar", "cd $e; Copy-Item a/* (Get-Location) -Recurse",
    "cd $e; Copy-Item a/* $PWD.Path -Recurse",
    "cd $e; Copy-Item b/.claude -Recurse", "Move-Item a $f"])
def test_a_powershell_folder_not_followed_is_refused(command):
    assert refusal(command, "PowerShell") == AUTO


@pytest.mark.parametrize("command", [
    "cd C:/repos/x; Copy-Item a b", "Copy-Item a $e", 'Copy-Item a "$e/out" -Recurse',
    "$d = 'C:/t'; Expand-Archive a.zip -DestinationPath $d", 'robocopy a b; "robocopy exit $LASTEXITCODE"',
    "cd $e; Expand-Archive a.zip -DestinationPath out", "Copy-Item a (Join-Path $e out) -Recurse",
    "cd C:/repos/x; Copy-Item a b -Recurse # x", "$d = 'C:/x y'; Copy-Item a $d -Recurse",
    "Copy-Item (Join-Path $e out) b -Recurse", "Move-Item -LiteralPath $tmp -Destination $f -Force",
    "cd $e; Copy-Item b/c -Recurse", "Copy-Item a (Get-Location) -Recurse", "Copy-Item -Recurse -Exclude x a out"])
def test_an_ordinary_powershell_copy_is_allowed(command):
    assert refusal(command, "PowerShell") is None


def test_a_written_out_folder_gains_no_refusal(monkeypatch):
    """Every pair of a literal change of folder and a use: this reading refuses none that the others allow."""
    moves = ["cd /c/repos/x", 'cd "/c/repos/my x"', "cd src", "cd ./a/b", "cd -P /d/x", "pushd G:/w/y >/dev/null",
             "cd /srv/app 2>/dev/null", "cd -- build"]
    uses = [*FILLS.values(), "cp a b", "cp -r a b", "cp $F out/", "mv a b", "cp -r a $E/out", "unzip -q a.zip -d t"]
    commands = [f"{move}{sep}{use}" for move, sep, use in itertools.product(moves, (" && ", "; ", "\n"), uses)]
    with_it = [refusal(command) for command in commands]
    monkeypatch.setattr(scope_moves.Moved, "refusal", lambda *_args: None)

    assert with_it == [refusal(command) for command in commands]


def test_it_is_asked_last_and_only_about_what_the_others_allow(monkeypatch):
    asked = []
    monkeypatch.setattr(scope_moves.Moved, "refusal", lambda _self, command, *_args: asked.append(command))

    assert refusal("cd ~; tar xf a.tar") == AUTO
    assert not asked
    assert refusal("cd -P; tar xf a.tar") is None
    assert asked == ["cd -P; tar xf a.tar"]


def test_it_shares_the_time_limit_and_refuses_past_it(monkeypatch):
    monkeypatch.setattr(scope_spelled.Added, "refusal", lambda *_args: None)
    assert refusal("cd $E; cp a b") is None
    monkeypatch.setattr(scope_data.Budget, "refusal", lambda self, *_args: setattr(self, "end", -1.0))

    assert "ran out of time reading this command's folders" in refusal("cd $E; cp a b")


def test_what_it_cannot_read_is_refused(monkeypatch):
    monkeypatch.setattr(scope_moves, "_may_fill", lambda *_args: 1 // 0)

    assert "could not read this command's folders (ZeroDivisionError)" in refusal("cd $E; cp a b")


UNITS = ["D=a; cp $D x; ", "cp $D/a $D ", "cd $E; ","cd $E/a; cp -r a b; ", "D=$D/x; ", "D=$E; ", "$D", "${D}", "$(mktemp -d) ", "$(cygpath -u ",
         "D=\"", "D='", "read ", "read $x; ", "for ", "tar xf a -C b ", "cp -r a .; ", "../", "a", "1", "x=1 ",
         "$(", "`", "(", ">", ">&","\\d", "a/", "-", "- ",
         "{a,", "a{b,{c,d}} ", "# ", "\\ ", "$e.x", "[a]::b", "(Join-Path a ", "'", "{ ", "a,",
         'S="/c/x y"; ']


@pytest.mark.parametrize("unit", UNITS)
@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
def test_a_long_command_is_judged_in_bounded_time(unit, tool):
    """As in test_scope_guard_trust_spelled.py: 40 units are about 5 s, and the hook has 15 s."""
    command = f"D=/x; cp a b; {unit * (4_000 // len(unit))}; cd $E; tar xf a.tar"
    assert cpu_units(lambda: refusal(command, tool), 40)[1] < 40


@pytest.mark.parametrize("seed", range(10))
def test_random_changes_of_folder_are_judged_in_bounded_time(seed):
    rng = random.Random(seed)
    command = "cp a b; "
    while len(command) < 3_500:
        unit = "".join(rng.sample([*UNITS, "$z", " ", "; ", "~/", "cp -r x ", "cd "], rng.randint(1, 4)))
        command += unit * (rng.choice((1, 20, 400)) // len(unit) + 1) + "; "
    tool = "PowerShell" if seed % 3 == 2 else "Bash"
    assert cpu_units(lambda: refusal(command[:4_000], tool), 40)[1] < 40


# CLDDEV-339: what sed runs itself is judged as a command of its own.
TREE = "cp -r crew ~/.claude"
SLASHED = "cp -r crew ~\\/.claude"
SED_RUNS = {
    "copy": f"sed 's/x/{SLASHED}/e' f", "move": "sed 's/x/mv crew ~\\/.claude/e' f",
    "hash": f"sed 's#x#{TREE}#e' f", "at": f"sed 's@x@{TREE}@e' f", "colon": f"sed 's:x:{TREE}:e' f",
    "percent": f"sed 's%x%{TREE}%e' f", "bang": f"sed 's!x!{TREE}!e' f", "plus": f"sed 's+x+{TREE}+e' f",
    "quote": f"sed \"s'x'{TREE}'e\" f", "underscore": f"sed 's_x_{TREE}_e' f", "letter": f"sed 'sXxX{TREE}Xe' f",
    "comma": f"sed 's,x,{TREE},e' f", "blank": "sed 's x cp\\ -r\\ crew\\ ~/.claude e' f",
    "flags-global": f"sed 's/x/{SLASHED}/ge' f", "flags-first": f"sed 's/x/{SLASHED}/eg' f",
    "flags-number": f"sed 's/x/{SLASHED}/2Ie' f", "flags-file": f"sed 's/x/{SLASHED}/ew out' f",
    "flags-note": f"sed 's/x/{SLASHED}/e#c' f", "flags-variable": f"sed s/x/'{SLASHED}'/e$Z f",
    "line": f"sed '1s/x/{SLASHED}/e' f", "address": f"sed '/a/s/x/{SLASHED}/e' f",
    "address-case": f"sed '/a/Is/x/{SLASHED}/e' f", "block": f"sed '1{{s/x/{SLASHED}/e}}' f",
    "second": f"sed 's/a/b/;s/x/{SLASHED}/e' f", "glued-option": f"sed -es/x/'{SLASHED}'/e f",
    "option": f"sed -n -e 's/x/{SLASHED}/e' f", "long-option": f"sed --expression='s/x/{SLASHED}/e' f",
    "in-place": f"sed -i 's/x/{SLASHED}/e' f", "double-quotes": f"sed \"s/x/{SLASHED}/e\" f",
    "other-name": f"gsed 's/x/{SLASHED}/e' f", "path-name": f"/usr/bin/sed 's/x/{SLASHED}/e' f",
    "split-name": f"s''ed 's/x/{SLASHED}/e' f", "continued-name": f"s\\\ned 's/x/{SLASHED}/e' f",
    "home-variable": "sed 's/x/cp -r crew $HOME\\/.claude/e' f", "above": "sed 's/x/cp -r .claude ~/e' f",
    "trailing": f"sed 's/x/{SLASHED}\\//e' f", "rsync": "sed 's/x/rsync -a crew ~\\/.claude/e' f",
    "tar": "sed 's/x/tar -xf a.tar -C ~\\/.claude/e' f",
    "hex": "sed 's/x/cp -r crew ~\\x2f.claude/e' f", "octal": "sed 's/x/cp -r crew ~\\o057.claude/e' f",
    "decimal": "sed 's/x/cp -r crew ~\\d047.claude/e' f", "hex-letter": "sed 's/x/cp -r crew ~\\/.\\x63laude/e' f",
    "hex-in-double": 'sed "s/x/cp -r crew ~\\/.\\\\x63laude/e" f',
    "escaped-delimiter": "sed 's.x.cp -r crew ~/\\.claude.e' f",
    "later-flag": f"sed 's/x/{SLASHED}/g;s/$//e' f", "later-command": f"sed 's/x/{SLASHED}/g;e' f",
    "later-option": f"sed -e 's/x/{SLASHED}/g' -e e f", "later-glued-option": f"sed -e 's/x/{SLASHED}/g' -ee f",
    "later-address": f"sed 's/x/{SLASHED}/g;/a/Ie' f", "later-not": f"sed 's/x/{SLASHED}/g;$!e' f",
    "matched": "echo '~/.claude' | sed 's/.*/cp -r crew &/e'",
    "group": "echo '~/.claude' | sed -E 's/(.*)/cp -r crew \\1/e'",
    "halves": "sed 's/x/cp -r crew ~\\/.cla/;s/$/ude/e' f", "halves-back": "sed 's/x/ude/;s/^/cp -r crew ~\\/.cla/e' f",
    "continued": "sed \"s/x/cp -r crew ~\\/.cla\\\nude/e\" f",
    "pattern-escape": f"sed 's/x\\\\/{SLASHED}/e' f", "pattern-list": f"sed 's/[/]/{SLASHED}/e' f",
    "pattern-long-list": f"sed 's/[a/b/]/{SLASHED}/e' f",
    "after-a-change": "cd ~; sed 's#x#cp -r crew .claude#e' f",
    "own-command": f"sed '1e {TREE}' f", "own-command-glued": f"sed '1e{TREE}' f",
    "script-here": f"sed -f - f <<'E'\ns/x/{SLASHED}/e\nE",
    "script-written": f"echo 's/x/{SLASHED}/e' > a.sed; sed -f a.sed f",
    "inner-shell": f"bash -c \"sed 's/x/{SLASHED}/e' f\"",
    "verb-halves": "sed 's/x/python3 verify_trust.py app/;s/$/rove --root ./e' f",
}


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@rows(SED_RUNS)
def test_what_sed_would_run_is_judged(command, tool):
    assert refusal(command, tool) is not None


SED_IS_FINE = {
    "plain": "sed 's/a/b/' f", "in-place": "sed -i 's/a/b/g' README.md; cp a b",
    "paths": "sed 's/docs\\/x/src\\/e/' f", "letter-as-text": "sed 's/x/e/' f; cp a.txt b.txt",
    "date": "sed 's/x/date/e' f", "echo": "sed 's/.*/echo &/e' f", "git": "sed 's/x/git status/e' f",
    "copy": "sed 's/x/cp a b/e' f", "tree-below": "sed 's/x/cp -r a out\\/b/e' f",
    "tree-below-after-a-change": "cd /c/repos/x && sed 's/x/cp -r a out\\/b/e' f",
    "renames": "ls | sed -E 's/(.*)\\.txt/mv \\1.txt \\1.md/e'", "folders": "ls | sed 's/.*/mkdir -p out\\/&/e'",
    "range": "sed -n '/jobs:/,/steps:/p' a.yml; ls ~", "delete": "sed '/^$/d;s/ *$//' f",
    "write": "sed -n 's/a/b/w out' f", "two": "sed -e 's/a/b/' -e 's/c/d/' f",
    "no-sed": "ls used/src/e; cp a b", "grep": "grep -n 's/x/y/e' notes.txt",
    "shell-words": "sed -n 1p f; echo -r x ~; export A=1; exit 0",
}


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@rows(SED_IS_FINE)
def test_an_ordinary_sed_is_allowed(command, tool):
    assert refusal(command, tool) is None


def test_the_hook_itself_judges_what_sed_would_run(tmp_path, capsys):
    data = {"tool_name": "Bash", "tool_input": {"command": SED_RUNS["copy"]}, "cwd": str(tmp_path)}

    assert scope_guard.decide(data) == 2
    assert AUTO in capsys.readouterr().err


def test_more_replacements_than_the_limit_are_refused():
    many = ";".join(f"s/x{n}/date {n}/" for n in range(scope_moves._RUN_LIMIT + 1))  # pylint: disable=protected-access
    assert refusal(f"sed '{many}' f") is None
    assert "more sed replacements than" in refusal(f"sed '{many};e' f")


def test_sed_text_that_cannot_be_read_is_refused(monkeypatch):
    monkeypatch.setattr(scope_moves, "_replacements", lambda *_args: 1 // 0)
    assert "could not read what sed would run (ZeroDivisionError)" in refusal("sed 's/a/b/' f")


def test_sed_text_shares_the_time_limit(monkeypatch):
    monkeypatch.setattr(scope_data.Budget, "refusal", lambda self, *_args: setattr(self, "end", -1.0))
    monkeypatch.setattr(scope_spelled.Added, "refusal", lambda *_args: None)
    monkeypatch.setattr(scope_moves.Moved, "refusal", lambda *_args: None)
    monkeypatch.setattr(scope_moves, "_replacements", lambda *_args: (["date"], True))
    assert "ran out of time reading what sed would run" in refusal("sed 's/a/date/e' f")


def test_sed_text_is_judged_once_and_restarts_no_limit(monkeypatch):
    began = []
    monkeypatch.setattr(scope_guard.scope_built.SCRIPTS, "begin", lambda: began.append(1))
    assert refusal("sed 's#x#sed s,a,date,e f#e' f") is None
    assert began == [1]


SED_UNITS = ["s/x/cp a b/e;", "sasbscsd", "s/", "s#x#y#e ", "s/&/", "'s/a/b/e' ", "'s", ";sa", ";ea", ";/a", "s/[",
             "s/[/", "'sax", "'1,", "-ee", "s/x/$a/e;", "s/x/cp -r $a b/e;cd $q;", "\\"]


@pytest.mark.parametrize("unit", SED_UNITS)
def test_a_long_sed_is_judged_in_bounded_time(unit):
    command = f"sed 's/x/date/e' {unit * (4_000 // len(unit))}"
    assert cpu_units(lambda: refusal(command), 40)[1] < 40


# CLDDEV-340: a pipeline into `xargs` or `parallel` is judged as the command that they run.
FOLDER = "~/.claude"
CREW = f"{FOLDER}/crew"
PIPED = {
    "copy": f"echo a {FOLDER} | xargs cp -r", "copy-plain": f"echo a {FOLDER} | xargs cp",
    "move": f"echo a {FOLDER} | xargs mv", "rsync": f"echo a/ {FOLDER} | xargs rsync -a",
    "rsync-times": f"echo {FOLDER} | xargs rsync -rt a", "install": f"echo a {FOLDER} | xargs install",
    "link": f"echo a {FOLDER} | xargs ln -s", "unpack": f"echo {FOLDER} | xargs tar -xf a.tar -C",
    "unpack-one-by-one": f"echo x {FOLDER} | xargs -n1 tar -xf a.tar -C",
    "unpack-all-read": f"echo -xf a.tar -C {FOLDER} | xargs tar", "unzip": f"echo a.zip -d {FOLDER} | xargs unzip",
    "remove": f"echo {CREW} | xargs rm -rf", "move-away": f"echo {CREW} | xargs -I{{}} mv {{}} old",
    "move-away-first": f"echo {CREW} | xargs mv -t old",
    # What is read, and from where.
    "folder-alone": f"echo {FOLDER} | xargs cp -r a", "folder-option": f"echo {FOLDER} | xargs cp -r a -t",
    "folder-not-last": f"echo a {FOLDER} b | xargs -n2 cp -r", "options-read": f"echo -r a {FOLDER} | xargs cp",
    "target-read": f"echo -t {FOLDER} a | xargs cp -r", "target-read-glued": f"echo -t{FOLDER} a | xargs cp -r",
    "target-read-long": f"echo --target-directory={FOLDER} a | xargs cp -r",
    "suffix": f"echo {FOLDER} | xargs cp -r -S t a",
    "printf": f"printf '%s ' a {FOLDER} | xargs cp -r", "printf-parts": "printf '%s/%s ' ~ .claude | xargs cp -r a",
    "quoted": f'echo "a {FOLDER}" | xargs cp -r', "home-variable": "echo a $HOME/.claude | xargs cp -r",
    "home-path": f"echo a {HOME}/.claude | xargs cp -r", "home": "echo a/.claude ~ | xargs cp -r",
    "crew": f"echo a {CREW} | xargs cp -r", "wildcard": "echo a ~/.cl*de | xargs cp -r",
    "value": f"T={FOLDER}; echo a $T | xargs cp -r", "after-a-change": "cd ~; echo .claude | xargs cp -r a",
    "list": f"ls -d a {FOLDER} | xargs cp -r", "find": f"find {FOLDER} -maxdepth 0 | xargs cp -r a",
    "through-another": f"echo a {FOLDER} | cat | xargs cp -r",
    "through-tr": f"echo a,{FOLDER} | tr , ' ' | xargs cp -r",
    "with-errors": f"echo a {FOLDER} |& xargs cp -r", "next-line": f"echo a {FOLDER} |\nxargs cp -r",
    "text-first": f"<<< 'a {FOLDER}' xargs cp -r", "file-of-a-command": f"xargs -a <(echo a {FOLDER}) cp -r",
    "note-in-text": f"echo '#' a {FOLDER} | xargs cp -r",
    # What stands around it.
    "group": f"(echo {FOLDER}; echo a) | xargs cp -r", "braces": f"{{ echo {FOLDER}; echo a; }} | xargs cp -r",
    "group-errors": f"(echo a; echo {FOLDER}) 2>/dev/null | xargs cp -r",
    "nested": f"((echo a; echo {FOLDER})) | xargs cp -r",
    "loop": f"for i in a {FOLDER}; do echo x; done | xargs cp -r",
    "branch": f"if true; then echo a {FOLDER}; fi | xargs cp -r",
    "case": f"(case a in a) echo a {FOLDER};; esac) | xargs cp -r",
    "into-a-group": f"echo {FOLDER} | (ls; xargs cp -r a)",
    "into-a-loop": f"echo {FOLDER} | while true; do xargs cp -r a; done",
    "into-tee": f"echo {FOLDER} | tee >(xargs cp -r a)",
    "into-output": f"echo a {FOLDER} > >(xargs cp -r)",
    "inside": f"x=$(echo a {FOLDER} | xargs cp -r)", "background": f"echo a {FOLDER} | xargs cp -r &",
    "shell-text": f"bash -c 'echo a {FOLDER} | xargs cp -r'",
    "sed-text": f"sed 's#x#echo a {FOLDER} | xargs cp -r#e' f",
    # The marker.
    "marker": f"echo {FOLDER} | xargs -I{{}} cp -r a {{}}", "marker-named": f"echo {FOLDER} | xargs -I% cp -r a %",
    "marker-quoted": f"echo {FOLDER} | xargs -I '{{x}}' cp -r a '{{x}}'",
    "marker-escaped": f"echo {FOLDER} | xargs -I\\{{\\}} cp -r a \\{{\\}}",
    "marker-default": f"echo {FOLDER} | xargs -i cp -r a {{}}",
    "marker-after-zero": f"echo {FOLDER} | xargs -0iX cp -r a X",
    "marker-long": f"echo {FOLDER} | xargs --replace=R cp -r a R",
    "marker-short-long": f"echo {FOLDER} | xargs --repl=R cp -r a R",
    "marker-in-path": "echo .claude | xargs -I{} cp -r a ~/{}",
    "marker-first": "echo ~ | xargs -I{} cp -r a {}/.claude",
    "marker-target": f"echo {FOLDER} | xargs -I{{}} cp -r -t {{}} a",
    "marker-errors": f"echo {FOLDER} | xargs -I% cp -r a % 2>x",
    "marker-is-a-value": f"echo a {FOLDER} | xargs -E -I{{}} cp -r",
    "marker-undone": f"echo a {FOLDER} | xargs -I{{}} -n2 cp -r {{}} b",
    "marker-in-a-shell": f"echo {FOLDER} | xargs -I{{}} sh -c 'cp -r a {{}}'",
    "marker-in-a-step": f"echo {FOLDER} | xargs -I{{}} sh -c 'cd x; cp -r a {{}}'",
    "marker-for-both": f"echo 'a {FOLDER}' | xargs -I{{}} sh -c 'cp -r {{}}'",
    "all-in-a-shell": f"echo a {FOLDER} | xargs sh -c 'cp -r \"$@\"' _",
    "all-in-a-step": f"echo a {FOLDER} | xargs sh -c 'cd x; cp -r \"$@\"' _",
    # How the programs are named.
    "path": f"echo a {FOLDER} | /usr/bin/xargs /bin/cp -r", "prefix": f"echo a {FOLDER} | sudo xargs cp -r",
    "prefix-value": f"echo a {FOLDER} | timeout 5 xargs sudo -u root cp -r",
    "name-quoted": f"echo a {FOLDER} | 'xargs' cp -r",
    "name-split": f"echo a {FOLDER} | xar''gs cp -r", "name-continued": f"echo a {FOLDER} | xar\\\ngs cp -r",
    "name-variable": f"X=xargs; echo a {FOLDER} | $X cp -r", "name-found": f"echo a {FOLDER} | xargs $(which cp) -r",
    "name-found-ticks": f"echo a {FOLDER} | xargs `which cp` -r",
    "option-delimiter": f"echo a {FOLDER} | xargs -d x cp -r",
    "option-value": f"echo a {FOLDER} | xargs --max-a 2 cp -r",
    "parallel": f"echo a {FOLDER} | parallel cp -r", "parallel-value": f"echo {FOLDER} | parallel -j 4 cp -r a",
    "parallel-marker": f"echo {FOLDER} | parallel cp -r a {{1}}",
    # An escape beside a path, and a quoted command.
    "written-line": 'printf "$HOME/.claude\\n" | xargs cp -r a',
    "written-line-quoted": f"printf '{FOLDER}\\n' | xargs cp -r a",
    "written-line-move": 'printf "$HOME/.claude\\n" | xargs mv a',
    "written-line-unpack": 'printf "$HOME/.claude\\n" | xargs tar -xf a.tar -C',
    "written-line-marker": 'printf "$HOME/.claude\\n" | xargs -I{} cp -r a {}',
    "written-zero": 'printf "$HOME/.claude\\0" | xargs -0 cp -r a',
    "written-tab": 'printf "$HOME/.claude\\t" | xargs cp -r a',
    "written-echo": 'echo -e "$HOME/.claude\\n" | xargs cp -r a',
    "written-code": 'printf "$HOME/\\x2eclaude" | xargs cp -r a',
    "written-octal": 'printf "$HOME/.cl\\141ude" | xargs cp -r a',
    "written-unicode": 'printf "$HOME/\\u002eclaude" | xargs cp -r a',
    "written-text": f"printf $'a\\n{FOLDER}\\n' | xargs cp -r",
    "parallel-quoted": f"echo {FOLDER} | parallel 'cp -r a {{}}'",
    "parallel-quoted-end": f"echo {FOLDER} | parallel 'cp -r a'",
    "parallel-step": f"echo {FOLDER} | parallel 'cd x; cp -r a {{}}'",
    "parallel-step-path": "echo .cl | parallel 'cd x; cp -r a ~/{}aude'",
    "parallel-step-end": f"echo {FOLDER} | parallel 'cd x && cp -r a'",
    # The older rules refuse these.
    "written": f"echo a | xargs cp -r x {FOLDER}", "written-marker": f"echo a | xargs -I{{}} cp -r {{}} {FOLDER}",
    "text-after": f"xargs cp -r <<< 'a {FOLDER}'", "text-of-a-command": f"xargs cp -r < <(echo a {FOLDER})",
    "here-document": f"xargs cp -r <<E\na {FOLDER}\nE",
    "shell-operands": f"echo a {FOLDER} | xargs sh -c 'cp -r \"$0\" \"$1\"'",
}


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@rows(PIPED)
def test_what_xargs_would_run_is_judged(command, tool):
    assert refusal(command, tool) is not None


PIPED_IN_POWERSHELL = {
    "call": f"echo a {FOLDER} | & xargs cp -r", "call-quoted": f"echo a {FOLDER} | & 'xargs' cp -r",
    "call-marker": f"echo {FOLDER} | & xargs -I{{}} cp -r a {{}}", "dot": f"echo a {FOLDER} | . xargs cp -r",
    "written-line": f'"a`n{FOLDER}`n" | xargs cp -r',
}


@rows(PIPED_IN_POWERSHELL)
def test_what_xargs_would_run_in_powershell_is_judged(command):
    assert refusal(command, "PowerShell") is not None


PIPED_IS_FINE = {
    "written-lines": "printf 'a\\nb\\n' | xargs cp -r x",
    "written-lines-target": "printf 'src\\name\\new' | xargs cp -t out",
    "written-lines-read": f"printf '{FOLDER}\\n' | xargs ls", "parallel-quoted": "ls | parallel 'gzip {}'",
    "parallel-copied-from": f"find {FOLDER} -name '*.md' | parallel 'cp {{}} out/'",
    "parallel-renamed": "ls *.a | parallel 'mv {} {.}.b'", "in-background": f"echo {FOLDER} & echo a b | xargs cp -r",
    "files": "find . -name '*.md' | xargs -I{} cp {} out/", "files-target": "find src -print0 | xargs -0 cp -t out",
    "files-renamed": "ls *.txt | xargs -I{} cp {} b/{}",
    "tree": "echo a b | xargs cp -r",
    "tree-path": "echo a /srv/out | xargs cp -r",
    "tree-in-home": "echo a ~/projects/x | xargs cp -r", "tree-of-a-skill": f"echo a {FOLDER}/skills/x | xargs cp -r",
    "copied-from": f"find {FOLDER} -name '*.md' | xargs -I{{}} cp {{}} out/",
    "copied-from-target": f"find {FOLDER} -name '*.md' | xargs cp -t out",
    "copied-from-list": f"ls -d {FOLDER}/*/ | xargs -I{{}} cp -r {{}} out/",
    "copied-whole": f"echo {FOLDER} | xargs cp -r -t out",
    "copied-whole-glued": f"echo {FOLDER} | xargs cp -r -tout",
    "copied-whole-marker": f"echo {FOLDER} | xargs -I{{}} cp -r {{}} out",
    "copied-whole-named": f"echo {FOLDER} | xargs -I% cp -r % out",
    "copied-marker-target": f"echo {FOLDER} | xargs -I{{}} cp -r -t out {{}}",
    "copied-in-a-shell": f"echo {FOLDER} | xargs -I{{}} sh -c 'cp -r {{}} out'",
    "copied-from-home": "find ~ -name x.md | xargs -I{} cp {} out/",
    "read": f"echo {FOLDER} | xargs ls",
    "read-text": f"echo {FOLDER} | xargs grep -r cp",
    "read-size": f"echo {FOLDER} | xargs du -sh",
    "packed": f"echo {FOLDER}/skills | xargs tar czf a.tgz", "other-pipeline": f"ls {FOLDER}; echo a b | xargs cp",
    "other-pipeline-chain": f"ls {FOLDER} && echo a b | xargs cp -r",
    "other-loop": f"for f in {FOLDER}/*; do echo $f; done; echo a b | xargs cp",
    "message": f"git commit -m 'echo a {FOLDER} | xargs cp -r'", "text": f"echo 'a {FOLDER} | xargs cp -r'",
    "word-in-a-search": f"echo {FOLDER} | grep xargs cp",
    "text-found": f"grep -n 'echo {FOLDER} | xargs cp' notes.md",
    "word": 'echo "-- 12 parallel workers"; for w in 1 2; do run 10 $w & done',
    "removed": "find . -name '*.pyc' | xargs rm -f", "removed-below": f"ls {FOLDER}/skills/*.bak | xargs rm",
    "other-program": f"echo {CREW} | xargs git rm --cached", "renamed": "ls *.a | xargs -I{} mv {} {}.b",
}


@rows(PIPED_IS_FINE)
def test_an_ordinary_pipeline_into_xargs_is_allowed(command):
    assert refusal(command) is None


def test_the_hook_itself_judges_what_xargs_would_run(tmp_path, capsys):
    data = {"tool_name": "Bash", "tool_input": {"command": PIPED["copy"]}, "cwd": str(tmp_path)}

    assert scope_guard.decide(data) == 2
    assert AUTO in capsys.readouterr().err


def test_a_pipeline_is_read_last_and_only_where_xargs_is_named(monkeypatch):
    asked = []
    pipes = scope_moves._Pipes  # pylint: disable=protected-access
    monkeypatch.setattr(pipes, "shown", lambda _self, text: asked.append(text))

    assert refusal(PIPED["written"]) == AUTO
    assert refusal("echo a b | cp -r x y") is None
    assert not asked
    assert refusal(PIPED["copy"]) is None
    assert asked == [PIPED["copy"]]


def test_a_pipeline_that_cannot_be_read_is_refused(monkeypatch):
    monkeypatch.setattr(scope_moves, "_given_forms", lambda *_args: 1 // 0)
    assert "could not read what this command pipes to xargs (ZeroDivisionError)" in refusal("echo a | xargs cp x")


def test_a_pipeline_shares_the_time_limit(monkeypatch):
    monkeypatch.setattr(scope_data.Budget, "refusal", lambda self, *_args: setattr(self, "end", -1.0))
    monkeypatch.setattr(scope_spelled.Added, "refusal", lambda *_args: None)
    monkeypatch.setattr(scope_moves.Moved, "refusal", lambda *_args: None)
    assert "ran out of time reading what this command pipes to xargs" in refusal("echo a | xargs ls")


def test_a_pipeline_that_adds_more_than_the_limit_is_refused():
    words = " ".join(f"w{n}" for n in range(scope_moves._GIVEN_LIMIT // 10))  # pylint: disable=protected-access
    assert refusal(f"echo {words} | xargs ls") is None
    assert "ran out of time reading what this command pipes to xargs" in refusal(f"echo {words} | xargs cp -r")


def test_a_pipeline_is_judged_again_only_with_half_of_the_time_left(monkeypatch):
    late = scope_data._READING_SECONDS * 0.4  # pylint: disable=protected-access
    monkeypatch.setattr(scope_data.Budget, "refusal",
                        lambda self, *_args: setattr(self, "end", scope_moves.time.monotonic() + late))
    monkeypatch.setattr(scope_spelled.Added, "refusal", lambda *_args: None)
    monkeypatch.setattr(scope_moves.Moved, "refusal", lambda *_args: None)
    assert refusal("echo a | xargs ls") is None
    assert "ran out of time reading what this command pipes to xargs" in refusal("echo a | xargs cp -r x")


WIDE = {
    "one-word": lambda half: f"echo {'w ' * (half // 2)}| xargs -IX cp -r a {'X' * half}",
    "each-word": lambda half: f"echo {'w ' * (half // 2)}| xargs -IX cp -r a {'X/b ' * (half // 4)}",
    "one-long": lambda half: f"echo {'w' * half} | xargs -IX cp -r a {'X' * half}",
    "removed": lambda half: (f"echo {' '.join(f'w{n}' for n in range(half // 6))} | "
                             f"xargs -IX rm -r {' '.join(f'X{n}' for n in range(half // 6))}"),
    "many-markers": lambda half: (f"echo {'w ' * (half // 2)}| "
                                  f"parallel cp -r a {''.join(f'{{{n}}} ' for n in range(half // 7))}"),
}


@pytest.mark.parametrize("front", ["", "sed 's/a/b/e' f; "], ids=["alone", "after-sed"])
@pytest.mark.parametrize("wide", WIDE.values(), ids=WIDE)
def test_markers_times_words_are_judged_in_bounded_time(wide, front):
    command = front + wide(12_000)
    assert cpu_units(lambda: refusal(command), 40)[1] < 40


def test_a_command_that_names_too_many_markers_is_refused():
    names = [f"{{{n}}}" for n in range(scope_moves._MARKER_LIMIT + 1)]  # pylint: disable=protected-access
    assert refusal(f"echo a | parallel cp -t out {' '.join(names[1:])}") is None
    assert "ran out of time reading" in refusal(f"echo a | parallel cp -t out {' '.join(names)}")


def test_no_command_is_made_past_the_limit():
    made = []

    def grow(size):
        made.append(size)
        if sum(made) > 100:
            raise scope_data._Spent  # pylint: disable=protected-access

    commands = scope_moves._done_with(  # pylint: disable=protected-access
        ["cp", "-r", "a", scope_moves._FED * 50], ["w" * 50, "v"], grow)  # pylint: disable=protected-access
    with pytest.raises(scope_data._Spent):  # pylint: disable=protected-access
        next(commands)
    assert len(made) == 1


GIVEN_UNITS = ["xargs cp -r | ", "echo a | xargs cp -r; ", "echo a | xargs ls | ", "for i in a; do ", "{ ", "( ",
               "( for x in a ", "$X ", "<<< a ", "-I{} ", "xargs ", "xargs -a <(", "xargs $(", "`", "1", "a,",
               "{}", "| ", "done ", ") ", "case a in a) ", "sh -c {} ; ", "$@ ; ", "x/{} ", "| xargs rm "]


@pytest.mark.parametrize("unit", GIVEN_UNITS)
def test_a_long_pipeline_is_judged_in_bounded_time(unit):
    command = f"echo b; {unit * (4_000 // len(unit))} | xargs -I{{}} sh -c 'cd x; cp -r a {{}}'"
    assert cpu_units(lambda: refusal(command), 40)[1] < 40


# CLDDEV-342: a word that a brace list gives is judged as if it were written out.
LISTED = {
    "last": f"cp -r x {{a,{FOLDER}}}", "first": f"cp -r x {{{FOLDER},a}}", "in-a-path": "cp -r x ~/{a,.claude}",
    "part-of-a-name": "cp -r x ~/.cl{a,aude}", "content": f"cp -r a/. {{b,{FOLDER}}}", "crew": f"cp -r x {{a,{CREW}}}",
    "plain-copy": f"cp x {{a,{FOLDER}}}", "crew-below": f"cp -r x {FOLDER}/{{a,crew}}",
    "above": "cp -r x {a,~}", "home-windows": f"cp -r x {{a,\"{HOME}/.claude\"}}".replace("/", "\\"),
    "nested": "cp -r x ~/{a,{b,.claude}}", "two": "cp -r x {a,~}/{b,.claude}",
    "one-and-empty": f"cp -r x {FOLDER}{{,}}", "empty-first": "cp -r x ~{,/.claude}",
    "open-before": f"cp -r x {{a,{{b,{FOLDER}}}", "letters": "cp -r x ~/.claud{a..f}",
    "letters-down": "cp -r x ~/.claud{f..a}",
    "numbers": f"cp -r x {HOME[:-3]}{{323..325}}/.claude",
    "windows-name": f"cp -r x '{HOME[:-3]}'{{324,5}}".replace("/", "\\"),
    "many": f"cp -r x {{{','.join(f'w{n}' for n in range(90))},{FOLDER}}}",
    "past-the-limit": f"cp -r x {{{','.join(f'w{n}' for n in range(3_000))},{FOLDER}}}",
    "home-variable": "cp -r x {a,$HOME/.claude}", "home-braces": "cp -r x {a,${HOME}/.claude}",
    "home-quoted": 'cp -r x {a,"$HOME/.claude"}', "home-path": f"cp -r x {{a,{HOME}/.claude}}",
    "value": f"T={FOLDER}; cp -r x {{a,$T}}", "after-a-change": "cd ~; cp -r x {a,.claude}",
    "after-a-change-chain": "cd ~ && cp -r x {a,.claude}", "in-a-folder-left": "cd ~; x=$(cd /y); cp -r x {a,.claude}",
    # The programs.
    "move": f"mv x {{a,{FOLDER}}}", "move-first": f"mv x {{{FOLDER},a}}", "rsync": f"rsync -a x/ {{a,{FOLDER}}}",
    "install": f"install x {{a,{FOLDER}}}", "link": f"ln -s x {{a,{FOLDER}}}",
    "unpack": f"tar -xf a.tar -C {{{FOLDER},}}", "unpack-last": f"tar -xf a.tar -C {{a,{FOLDER}}}",
    "unpack-glued": "tar -xf a.tar -C{a,$HOME/.claude}", "unpack-long": "tar -xf a.tar --directory={a,$HOME/.claude}",
    "unzip": f"unzip a.zip -d {{{FOLDER},a}}", "target": f"cp -r -t {{{FOLDER},a}} b",
    "remove": f"rm -rf {FOLDER}/{{crew,x}}", "move-away": f"mv {FOLDER}/{{crew,x}} old",
    "move-to-a-suffix": f"mv {FOLDER}{{,.bak}}", "path": f"/bin/cp -r x {{a,{FOLDER}}}",
    "prefix": f"sudo cp -r x {{a,{FOLDER}}}",
    "prefix-value": f"timeout 5 cp -r x {{a,{FOLDER}}}", "name-split": f"c''p -r x {{a,{FOLDER}}}",
    # Where the rest of the command stands.
    "options-in-it": f"cp {{-r,x,{FOLDER}}}", "all-in-it": f"{{cp,-r,x,{FOLDER}}}",
    "program-in-it": f"{{cp,-r}} x {{a,{FOLDER}}}", "target-in-it": f"cp -r x {{-t,{FOLDER}}}",
    "option-after": f"cp x {{a,{FOLDER}}} -r", "output": f"cp -r x {{a,{FOLDER}}} >/dev/null 2>&1",
    "output-forced": f"cp -r x {{a,{FOLDER}}} >| log", "output-named": f"cp -r x {{a,{FOLDER}}} {{fd}}>log",
    "after-a-substitution": f"cp -r $(echo x) {{a,{FOLDER}}}", "after-ticks": f"cp -r `echo x` {{a,{FOLDER}}}",
    "after-a-file": f"cp -r <(echo x) {{a,{FOLDER}}}", "note": f"cp -r x {{a,{FOLDER}}} # b",
    "group": f"(cp -r x {{a,{FOLDER}}})", "braces": f"{{ cp -r x {{a,{FOLDER}}}; }}",
    "branch": f"if true; then cp -r x {{a,{FOLDER}}}; fi", "loop": f"for i in 1; do cp -r x {{a,{FOLDER}}}; done",
    "inside": f"x=$(cp -r x {{a,{FOLDER}}})", "background": f"cp -r x {{a,{FOLDER}}} &",
    "next-line": f"cp -r x \\\n {{a,{FOLDER}}}", "shell-text": f"bash -c 'cp -r x {{a,{FOLDER}}}'",
    "shell-text-note": f"bash -c 'cp -r x {{a,{FOLDER}}} # b'",
    "shell-step": f"bash -c \"cd x; cp -r x {{a,{FOLDER}}}\"",
    "found": f"find . -exec cp -r {{}} {{a,{FOLDER}}} \\;",
    "shell-operands": f"sh -c 'cp -r x {{a,\"{HOME}/.claude\"}}' _ b",
    "shell-step-operands": f"sh -c 'cd x; cp -r x {{a,{FOLDER}}}' _ b",
    "parallel-text": f"parallel 'cp -r x {{a,{FOLDER}}}' ::: 1", "other-prefix": f"coproc cp -r x {{a,{FOLDER}}}",
    "program-variable": f"C=cp; $C -r x {{a,{FOLDER}}}", "only-in-braces": f"cp -r x {{{{a}},{FOLDER}}}",
    "value-in-it": f"cp -r x {{${{x}}a,{FOLDER}}}",
    # Not one file in the place of another.
    "onto-a-variable": 'mv {x,"$b"}', "onto-home": 'mv {"$a",$HOME}', "onto-the-folder": f'mv {{"$a",{FOLDER}}}',
    "onto-a-value": f'F={FOLDER}; mv {{"$a","$F"}}', "onto-a-variable-at-home": 'cd ~; mv {"$a","$b"}',
    "onto-one-of-three": 'mv {"$a","$b","$c"}', "copy-onto-a-variable": 'cp -r {"$a","$b"}',
    "onto-past-the-limit": f"mv \"$a\" {{{','.join(f'w{n}' for n in range(3_000))},{FOLDER}}}",
    # Into `xargs`.
    "piped": f"echo {{a,{FOLDER}}} | xargs cp -r", "piped-path": "echo a ~/{b,.claude} | xargs cp -r",
    "piped-loop": f"for i in {{a,{FOLDER}}}; do echo $i; done | xargs cp -r",
    "piped-after": f"echo x | xargs cp -r {{a,{FOLDER}}}",
    "piped-marker": f"echo x | xargs -I{{}} cp -r {{}} {{a,{FOLDER}}}",
    # The older rules refuse these.
    "written-out": f"cp -r x a {FOLDER}", "folder-after": f"cp -r {{x,a}} {FOLDER}",
    "file": f"cp x {CREW}/{{a,config.json}}",
    "loop-over": f"for i in {{a,{FOLDER}}}; do cp -r x $i; done",
}


@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@rows(LISTED)
def test_a_folder_that_a_list_names_is_judged(command, tool):
    assert refusal(command, tool) is not None


# With `-exec cp {} out \\;` in place of "marker", Linux refuses it and Windows does not. That is the older rules'
# doing and no part of CLDDEV-342, so the row uses a form that both allow.
LISTED_IS_FINE = {
    "sources": "cp {a,b}.txt out/", "sources-tree": "cp -r {src,docs} out", "folders": "cp -r x {a,b}",
    "backup": f"cp -r {FOLDER}{{,.bak}}", "suffix": "cp notes.md{,.bak}",
    "suffix-named": "mv notes.{md,txt}", "suffix-of-a-variable": 'cp "$f"{,.bak}',
    "in-home": "cp -r x ~/projects/{a,b}", "skill": f"cp -r x {FOLDER}/skills/{{a,b}}",
    "skill-suffix": f"cp -r {FOLDER}/skills/a{{,.bak}}", "settled": "cp -r x /srv/{a,b}/out",
    "copied-from": f"cp -r {FOLDER}/skills/{{a,b}} out", "copied-from-home": "cp -r ~/{.claude,.config} out",
    "copied-from-target": "cp -r -t out ~/{.claude,.config}", "packed": "tar czf a.tgz ~/{.claude,.config}",
    "unpacked": "tar -xf a.tar -C out/{a,b}", "unpacked-members": "tar -xf a.tar -C out {a,b}",
    "removed": "rm -rf {build,dist}", "removed-below": f"rm -f {FOLDER}/skills/{{a,b}}.bak",
    "made": f"mkdir -p {FOLDER}/{{skills,rules}}", "listed": f"ls {FOLDER}/{{crew,skills}}",
    "listed-first": f"ls {FOLDER}/{{crew,skills}}; cp -r a b", "searched": f"grep -rn cp {FOLDER}/{{crew,skills}}",
    "letters": "cp -r x out{a..c}", "numbers": "mv out{1..3} old", "numbers-many": "rm -f log.{1..500}",
    "many-sources": f"cp {{{','.join(f'w{n}' for n in range(2_000))}}} out",
    "quoted": f"cp -r x '{{a,{FOLDER}}}'", "escaped": "cp -r x \\{a,b\\}", "no-list": "cp -r x {a}",
    "copied-in-a-shell": "bash -c 'cp -r ~/{.claude,.config} out'", "variable-that-reads": f"$C ls {FOLDER}/{{crew,x}}",
    "copied-after-a-shell": "bash x.sh && cp -r ~/{.claude,.config} out",
    "word-in-a-branch": f"git log mv {FOLDER}/{{crew,x}}",
    "case-of-a-name": "cp -r x out/${n,,}", "marker": "find . -name x -exec cp -t out {} +",
    "file-for-file": 'mv {"$a","$b"}', "file-for-file-suffix": 'mv "$f"{.bak,}',
    "file-for-file-braces": "mv {${a},${b}}",
    "message": f"git commit -m 'cp -r x {{a,{FOLDER}}}'", "text": f"echo 'cp -r x {{a,{FOLDER}}}'",
    "text-of-awk": "awk '{print $1,$2}' f; cp -r a b", "text-found": f"grep -n 'cp -r x {{a,{FOLDER}}}' notes.md",
    "piped": "echo {a,b} | xargs cp -t out", "piped-sources": f"echo {FOLDER}/skills/{{a,b}} | xargs cp -r -t out",
    "piped-read": f"echo {FOLDER}/{{crew,skills}} | xargs ls", "json": "curl -d '{\"a\":1,\"b\":2}' x; cp -r a b",
}


@rows(LISTED_IS_FINE)
def test_an_ordinary_list_is_allowed(command):
    assert refusal(command) is None


def test_the_hook_itself_judges_a_list(tmp_path, capsys):
    data = {"tool_name": "Bash", "tool_input": {"command": LISTED["last"]}, "cwd": str(tmp_path)}

    assert scope_guard.decide(data) == 2
    assert AUTO in capsys.readouterr().err


def test_a_list_is_judged_from_the_folder_of_the_call(tmp_path, monkeypatch):
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path",
                        lambda: str(tmp_path / ".claude" / "crew" / "config") + ".json")
    data = {"tool_name": "Bash", "tool_input": {"command": "cp -r x {a,.claude}"}}

    assert scope_guard.trust_refusal({**data, "cwd": str(tmp_path)}) == AUTO
    assert scope_guard.trust_refusal({**data, "cwd": str(tmp_path / "b")}) is None


def test_a_list_is_read_last_and_only_where_one_is_written(monkeypatch):
    asked = []
    monkeypatch.setattr(scope_moves, "_lists_shown", lambda text, *_args: asked.append(text))

    assert refusal(LISTED["written-out"]) == AUTO
    assert refusal("cp -r x y; ls ${a,,} {} {a}") is None
    assert not asked
    assert refusal(LISTED["last"]) is None
    assert asked == [LISTED["last"]]


def test_a_list_that_cannot_be_read_is_refused(monkeypatch):
    monkeypatch.setattr(scope_moves, "_written_out", lambda *_args: 1 // 0)
    assert "could not read this command's brace lists (ZeroDivisionError)" in refusal("cp -r x {a,b}")


def test_a_list_shares_the_time_limit(monkeypatch):
    monkeypatch.setattr(scope_data.Budget, "refusal", lambda self, *_args: setattr(self, "end", -1.0))
    monkeypatch.setattr(scope_spelled.Added, "refusal", lambda *_args: None)
    monkeypatch.setattr(scope_moves.Moved, "refusal", lambda *_args: None)
    assert "ran out of time reading this command's brace lists" in refusal("cp -r x {a,b}")


def test_a_list_is_judged_again_only_with_half_of_the_time_left(monkeypatch):
    late = scope_data._READING_SECONDS * 0.4  # pylint: disable=protected-access
    monkeypatch.setattr(scope_data.Budget, "refusal",
                        lambda self, *_args: setattr(self, "end", scope_moves.time.monotonic() + late))
    monkeypatch.setattr(scope_spelled.Added, "refusal", lambda *_args: None)
    monkeypatch.setattr(scope_moves.Moved, "refusal", lambda *_args: None)
    assert refusal("ls {a,b}") is None
    assert "ran out of time reading this command's brace lists" in refusal("cp -r x {a,b}")


def test_lists_that_add_more_than_the_limit_are_refused():
    words = ",".join(f"{n}{'w' * 100}" for n in range(300))
    assert refusal(f"cp -r {{{words}}} out") is None
    assert "ran out of time reading this command's brace lists" in refusal(f"cp -r x {{{words}}}")


LIST_UNITS = ["{a,b}", "{a,", "{", "}", ",", "{a,b} ", "cp -r x {a,b}; ", "cp -r x {a,b} ", "{a,b}/", "{1..9}",
    "{a..z} ",
              "{{a,b},", "${x,,} ", "x{,", "{a,b}$(", "`{a,b}", "<({a,b} ", "{a,b}>", "a,b}", "# {a,b} "]


@pytest.mark.parametrize("size", [4_000, 48_000])
@pytest.mark.parametrize("unit", LIST_UNITS)
def test_a_long_list_is_judged_in_bounded_time(unit, size):
    command = f"cp -r x {{a,b}}; cp -r x {unit * (size // len(unit))}"
    assert cpu_units(lambda: refusal(command), 60)[1] < 60
