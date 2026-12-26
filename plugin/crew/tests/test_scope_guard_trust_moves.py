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


UNITS = ["cd $E; ", "cd $E/a; cp -r a b; ", "D=$D/x; ", "D=$E; ", "$D", "${D}", "$(mktemp -d) ", "$(cygpath -u ",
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
