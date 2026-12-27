"""A copy word beside a `/` that is no folder: a continued line's backslash, and the text of a note under home.
Each stands beside the copies to the drive's root that must stay refused. Commands are judged in process and
never run."""
import os

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_data
import scope_guard

AUTO = scope_guard._AUTO_REFUSAL  # pylint: disable=protected-access
USERS = "C:/Users" if os.name == "nt" else "/Users"
HOME = f"{USERS}/account-f1"
# Built from pieces so that reading this file does not trip an installed guard.
KEY = "verify" + "Trust"
SCRIPT = "verify" + "_trust.py"
PROSE = "# Rule\n\nCopy / move files by hand.\n"
NOTE = "# Rule\n\nCopy / move files by hand.\ncp -r notes /\n"


@pytest.fixture(autouse=True)
def _account(tmp_path, monkeypatch):
    """A home that is only a name, on the drive that `/` is read as."""
    for name in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(name, HOME)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path",
                        lambda: f"{HOME}/.claude/crew/config" + ".json")
    if os.name == "nt":
        monkeypatch.chdir("C:/")
    else:
        monkeypatch.chdir(tmp_path)


def refusal(command, tool="Bash"):
    return scope_guard.trust_refusal(
        {"tool_name": tool, "tool_input": {"command": command}, "cwd": f"{USERS}/account-f1/repo"})


def note(dest, body=NOTE, before="", after="", delimiter="'EOF'"):
    return f"{before}cat > {dest} <<{delimiter}\n{body}EOF\n{after}"


# From a refused command, its paths shortened: the backslash that continues the `sed` line was read as `/`.
REFUSED = """cd /g/work/smoke || exit 1
cat /tmp/smoke.lock; echo; cat run.log
if grep -q . run.log || grep -q job7 /tmp/smoke.lock 2>/dev/null; then echo "old run holds it"; exit 3; fi
cp run.sh run.sh.bak-12h
sed -e 's/-ge 90/-ge 180/' \\
    -e 's/wait 6h/wait 12h/' run.sh.bak-12h > run.sh
diff run.sh.bak-12h run.sh"""


@pytest.mark.parametrize("command", [
    pytest.param(REFUSED, id="refused-continued-sed"),
    pytest.param("cp a b \\\n  && ls", id="continued"),
    pytest.param("tar -xf a.tar -C out \\\n  --strip-components 1", id="continued-unpack"),
    pytest.param(note("~/.claude/rules/x.md", PROSE), id="rule"),
    pytest.param(note("~/.claude/CLAUDE.md", PROSE), id="claude-md"),
    pytest.param(note('"$HOME/.claude/rules/x.md"', PROSE), id="rule-home-variable"),
    pytest.param(note("${HOME}/.claude/rules/x.md", PROSE), id="rule-home-braced"),
    pytest.param(note("~/.claude/rules/x.md", PROSE, before="mkdir -p ~/.claude/rules && ",
                      after="wc -l ~/.claude/rules/x.md"), id="rule-beside-readers"),
    pytest.param(f"cat <<'EOF' > ~/.claude/rules/x.md\n{PROSE}EOF\n", id="rule-redirect-last"),
])
def test_a_slash_that_is_no_folder_is_allowed(command):
    assert refusal(command) is None


@pytest.mark.parametrize("command", [
    # A real copy to the root, plain and beside each allowed shape.
    "cp -r p /", "cp -r p / ; echo a / b", "echo a / b; cp -r p /", "cp -r p \\\n /", "cp -r p \\\n  / \\\n  -v",
    'cp -r p "/"; echo a / b', "tar -xf a.tar -C / ; echo a / b", "mv p /; echo done / next",
    # `echo` is not the program, or what it prints is used.
    "alias echo='cp -r p'; echo /", "alias echo='cp -r p'\necho /",
    "hash -p /usr/bin/cp echo; echo -r p /", "eval cp -r p; echo /", "echo() { cp -r p \"$1\"; }; echo /",
    "trap 'cp -r p $BASH_COMMAND' DEBUG; echo /", "enable -n echo; cp a b; echo /", "source f; cp a b; echo /",
    ". f; cp a b; echo /", "cp -r p $(echo /)", 'echo /; cp -r p "$_"',
    "bash -c 'cp -r p /'; echo a / b", "for d in /; do cp -r p $d; echo a / b; done",
    # A backslash that does not continue the line.
    "bash -c 'cp -r p /' \\\n  x",
    # A note that is run, that names what is protected, or that is no note.
    note("~/x.md", after="bash ~/x.md"), note("~/x.md", after=". ~/x.md"), note("~/x.md", after="sh < ~/x.md"),
    note("~/x.md", after="cat ~/x.md | sh"), note("~/x.md", after="bash $HOME/*.md"),
    note("~/x.md", after=f"bash {HOME}/*.md"), note("~/x.md", after="cp ~/x.md y.sh; sh y.sh"),
    note("~/x.md", after="cp -r p /"), note("~/x.sh"), note("~/.bashrc"), note("'~/x.md'"), note("~/../x.md"),
    note("~/x.md", delimiter="EOF"), note("~/x.md", before="HOME=/tmp; "),
    note("~/x.md", f"{NOTE}{KEY}\n"),
    note("~/.claude/crew/config" + ".json", "{}\n"), note("~/.claude/settings.json"),
])
def test_what_may_fill_the_root_stays_refused(command):
    assert refusal(command) is not None


def fed(reader, code="cp -r p \\; ls", after=""):
    return f"{reader} <<'EOF'\n{code}\nEOF\n{after}"


# Escapes that Bash or a pattern reads, in the shapes of refused commands (shortened).
@pytest.mark.parametrize("command", [
    pytest.param(r'cp a b; echo "{\"x\":\"one (two)\",\"y\":1}"', id="json-in-quotes"),
    pytest.param(r'cp a b; gh run view 1 --jq ".jobs[] | .name + \"=\" + (.conclusion)"', id="jq-in-quotes"),
    pytest.param(r'tar -xf a.tar -C out; echo "first (one)\", \"second"', id="quoted-list"),
    pytest.param(r"cp a b; find . -type f \( -name x -o -name y \) -print", id="find-group"),
    pytest.param(r"cp a b; find src -name x -exec ls -l {} \;; git status", id="find-exec"),
    pytest.param(r'cd ~/work && cp a b; echo "say (one)\", \"two"', id="cd-below-home"),
    pytest.param("cat > n.py <<'EOF'\n# copy the row, then match \\| (x)\nrun()\nEOF\n", id="comment-in-a-body"),
])
def test_an_escaped_mark_is_no_folder(command):
    assert refusal(command) is None


@pytest.mark.parametrize("command", [
    # A real copy to the root beside an escape, and an escape inside the copy.
    r'cp -r p /; grep "a\|b" f', r'grep "a\|b" f; cp -r p /', r"cp -r \(p\) /", r'bash -c "cp -r p \"/\""',
    r"find p -exec cp -r {} / \;", r"cp -r p '\'; grep 'a\|b' f", r"tar -xf a.tar -C / \"x\"",
    f"cp -r p {USERS}\\; ls", 'cp -r p "C:\\"', f'bash -c "cp -r p \\"{HOME}/.claude\\"/crew"',
    # Fed to a Windows shell, saved as a script for one, or a copy command that only they have.
    fed("pwsh -"), fed("powershell.exe -Command -"), fed('pw""sh -'), fed("p\\wsh -"), fed("cmd //q"),
    fed("c^md /q"), fed("$COMSPEC /q"), fed("cat > x.ps1"), fed("cat > x.bat"), fed("cat > x.cmd"),
    fed("bash", after="./x.bat"), fed("$X -", "Copy-Item -Recurse p \\; ls"), fed("$X", "robocopy p \\& dir"),
    fed("$X", "xcopy p \\& dir"),
    # After going home a bare name may be a folder above the config.
    r'cd; cp -r a b; echo \"x\"', r'cd ~; cp -r a b; echo \"x\"', r'cd "$HOME/"; cp -r a b; echo \"x\"',
    r"cd -P ~ && cp -r a b; echo \"x\"", r"cd -- ~ && cp -r a b; echo \"x\"",
    r"cd -; cp -r a b; echo \"x\"", r'c"d"; cp -r a b; echo \"x\"',
])
def test_an_escape_hides_no_copy_to_the_root(command):
    assert refusal(command) is not None


def test_powershell_itself_keeps_reading_an_escape_as_a_folder():
    assert refusal(r"cp -r p \; ls", "PowerShell") == AUTO


@pytest.mark.parametrize("text", ["C:\\\"", "a/\\(", "a\\\\(", "a\\b", "a \\ b", "a\\'"])
def test_a_backslash_that_may_end_a_path_stays(text):
    assert scope_data.without_escapes(text) == text


def test_a_note_that_names_the_trust_script_stays_judged():
    assert refusal(note("~/x.md", f"{NOTE}python {SCRIPT} approve\n")) is not None


@pytest.mark.parametrize("command", ["Copy-Item -Recurse p /", "Copy-Item -Recurse p \\", "Move-Item p \\"])
def test_powershell_is_judged_as_before(command):
    assert refusal(command, "PowerShell") == AUTO


@pytest.mark.parametrize("text", [
    "grep 'a \\\n b' f", 'echo "it" # don\'t \\\n x', "cat <<'E'\na \\\nb\nE\n", "echo `a \\\n b`", "cp x\\ \\\n y",
    "echo a\\\nb", "cp a b \\\r\n c",
])
def test_only_a_continuation_that_bash_removes_is_blanked(text):
    assert scope_data.without_continuations(text) == text


def test_every_continuation_of_a_command_is_blanked():
    assert scope_data.without_continuations("a 'b' \\\n c \\\n d") == "a 'b'  \n c  \n d"
