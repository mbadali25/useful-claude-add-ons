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
    "prefix": "cd -P; timeout 5 cp -r a .",
    "function": "u(){ tar xf a.tar; }; cd -P; u",
    "loop": "for i in 1 2; do tar xf a.tar; cd -P; done",
    "shell-text": 'bash -c "cd -P; tar xf a.tar"',
    "attached-folder": "cd -P; tar -xf a.tar -C.claude",
    "cpio": "cd -P; cpio -idm",
    "seven-zip": "cd -P; 7z x a.7z",
    "jar": "cd -P; jar xf a.jar",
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
    "loop-below-a-variable": "for f in *.zip; do unzip $f -d out/$f; done",
}


@rows(ALLOWED)
def test_an_ordinary_copy_or_unpack_is_allowed(command):
    assert refusal(command) is None


@pytest.mark.parametrize("command", [
    "cd $e; Copy-Item a . -Recurse", "Set-Location -; Expand-Archive a.zip", "Pop-Location; tar xf a.tar",
    "Expand-Archive a.zip -DestinationPath $e", "Copy-Item a -Destination $e -Recurse", "Push-Location $e; cp a . -r",
    "Expand-Archive a.zip $env:SystemDrive/Users", "robocopy a $e /E"])
def test_a_powershell_folder_not_followed_is_refused(command):
    assert refusal(command, "PowerShell") == AUTO


@pytest.mark.parametrize("command", [
    "cd C:/repos/x; Copy-Item a b", "Copy-Item a $e", 'Copy-Item a "$e/out" -Recurse',
    "$d = 'C:/t'; Expand-Archive a.zip -DestinationPath $d", 'robocopy a b; "robocopy exit $LASTEXITCODE"',
    "cd $e; Expand-Archive a.zip -DestinationPath out"])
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
         "$(", "`", "(", ">", ">&","\\d", "a/", "-", "- "]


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
