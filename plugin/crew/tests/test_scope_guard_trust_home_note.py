"""The text of a note under home, beside a copy word or a `/`. Commands are judged in process and never run."""
import os

import pytest

import context  # noqa: F401  pylint: disable=unused-import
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


@pytest.mark.parametrize("command", [
    pytest.param(note("~/.claude/rules/x.md", PROSE), id="rule"),
    pytest.param(note("~/.claude/CLAUDE.md", PROSE), id="claude-md"),
    pytest.param(note('"$HOME/.claude/rules/x.md"', PROSE), id="rule-home-variable"),
    pytest.param(note("${HOME}/.claude/rules/x.md", PROSE), id="rule-home-braced"),
    pytest.param(note("~/.claude/rules/x.md", PROSE, before="mkdir -p ~/.claude/rules && ",
                      after="wc -l ~/.claude/rules/x.md"), id="rule-beside-readers"),
    pytest.param(f"cat <<'EOF' > ~/.claude/rules/x.md\n{PROSE}EOF\n", id="rule-redirect-last"),
])
def test_prose_in_a_note_is_allowed(command):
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


def test_a_note_that_names_the_trust_script_stays_judged():
    assert refusal(note("~/x.md", f"{NOTE}python {SCRIPT} approve\n")) is not None
