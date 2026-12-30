"""CLDDEV-402. A commit or pull request message given as `"$(cat <<'EOF' ... EOF)"` at the end of a command is data,
each shape beside the neighbour that must stay judged. Commands are judged in process and never run."""
import re

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_data
import scope_guard
import scope_spelled
from complexity import cpu_units

AUTO = scope_guard._AUTO_REFUSAL  # pylint: disable=protected-access
CFG = "~/.claude/crew/config" + ".json"
TOKEN = 'GH_TOKEN="$(gh auth token --user me)" '
# A copy word and, later, a slash alone: the reading that refuses these messages.
TEXT = "Copy the file, then install it.\n\nIt was read / parsed as a folder, and `cp a b` isn't one."


@pytest.fixture(autouse=True)
def _account(tmp_path, monkeypatch, request):
    """A home of this test's own, so `/` is above the machine config on every machine."""
    home = tmp_path / "account"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr(scope_guard.verify_trust, "machine_config_path",
                        lambda: str(home / ".claude" / "crew" / "config.json"))
    monkeypatch.chdir(tmp_path)
    if re.search("blocked", request.node.name.partition("[")[0]):
        # What must be refused has to be by the first readings alone: the added one would hide a hole.
        monkeypatch.setattr(scope_spelled.Added, "refusal", lambda *_args: None)


def refusal(command, tool="Bash"):
    return scope_guard.trust_refusal({"tool_name": tool, "tool_input": {"command": command}})


def document(body=TEXT, word="EOF", opener=None, tail=""):
    return f"\"$(cat <<{opener or repr(word)}\n{body}\n{word}\n)\"{tail}"


@pytest.mark.parametrize("command", [
    pytest.param("git commit -m " + document(), id="commit"),
    pytest.param("git add a.py && git commit -q -m " + document(), id="add-and-commit"),
    pytest.param("gh pr create --title 'a / b' --body " + document(), id="pull-request"),
    pytest.param("cd /g/wt/a && " + TOKEN + "gh pr create --base main --head fix/a --title \"x (Y-1)\" --body "
                 + document(tail=" 2>&1"), id="token-and-messages"),
    pytest.param(TOKEN + "gh pr edit 35 --repo o/r --body " + document(tail=" 2>&1"), id="edit"),
    pytest.param("gh pr comment 7 --body " + document(word="BODY", tail="\n"), id="another-word"),
    pytest.param("git commit -m " + document(TEXT + " See (`docs/a.md`) and [x](https://e.com/y)."), id="groups"),
    pytest.param("git commit -m 'a' -m " + document(), id="second-message"),
])
def test_a_message_document_is_data(command):
    assert refusal(command) is None


@pytest.mark.parametrize("command", [
    # The document may be run or saved, or its text is not what the reader takes it for.
    pytest.param("git commit -m " + document(tail=" | sh"), id="piped-to-a-shell"),
    pytest.param("git commit -m " + document(tail=" 2>&1 | sh"), id="messages-piped-to-a-shell"),
    pytest.param("git commit -m " + document(tail=" > w"), id="saved"),
    pytest.param("git commit -m " + document(tail=" && git push"), id="command-after"),
    pytest.param("git commit -m " + document(tail=f"\necho x > {CFG}"), id="write-after"),
    pytest.param(f"echo x > {CFG}; git commit -m " + document(), id="write-before"),
    pytest.param("cp a /; git commit -m " + document(), id="copy-before"),
    pytest.param("cat() { sh; }; git commit -m " + document(), id="function-before"),
    pytest.param("bash -c " + document(), id="not-a-message"),
    pytest.param("eval " + document(), id="eval"),
    pytest.param("git -c alias.commit='!sh' commit -m " + document(), id="alias"),
    pytest.param("git commit --author " + document(), id="another-option"),
    pytest.param("git commit -- -m " + document(), id="after-the-options"),
    pytest.param("git commit -m x" + document(), id="glued"),
    pytest.param("git commit -m " + document(tail="x"), id="glued-after"),
    pytest.param("git commit -m " + document(opener="EOF"), id="unquoted-word"),
    pytest.param("git commit -m " + document(opener='"EOF"'), id="double-quoted-word"),
    pytest.param("git commit -m " + document(opener="'EOF' | sh"), id="piped-inside"),
    pytest.param("git commit -m " + document(opener="'EOF' > w"), id="saved-inside"),
    pytest.param("git commit -m " + document().replace("cat ", "sh "), id="another-reader"),
    pytest.param("git commit -m " + document() + " -m " + document(), id="two-documents"),
    pytest.param("git commit -m " + document(TEXT + f"\nEOF\ncp a /\n: <<'EOF'\n{TEXT}"), id="word-in-the-body"),
    pytest.param("git commit -m " + document(TEXT + "\nEOF)"), id="word-and-a-parenthesis"),
    pytest.param("git commit -m " + document(TEXT + "\n)\"; cp a /; echo \"("), id="ends-early"),
    pytest.param("git commit -m " + document(TEXT + "\n(a ' b)"), id="quote-in-a-group"),
    pytest.param("git commit -m " + document(TEXT + "\n('( ) ' )"), id="quoted-parenthesis-in-a-group"),
    pytest.param("git commit -m " + document(TEXT + "\n(a ` b)"), id="one-backtick-in-a-group"),
    pytest.param("git commit -m " + document(TEXT + "\n(a \" b)"), id="one-double-quote-in-a-group"),
    pytest.param("git commit -m " + document(TEXT + "\n(\"a ` b\" `)"), id="crossed-pairs-in-a-group"),
    pytest.param("git commit -m " + document(TEXT + "\n\\(a)"), id="escaped-group"),
    pytest.param("git commit -m " + document(TEXT + "\r"), id="carriage-return"),
    pytest.param("PATH=. git commit -m " + document(), id="another-assignment"),
    pytest.param('GH_TOKEN="$(cat t)" gh pr create --body ' + document(), id="another-token"),
    pytest.param(TOKEN + "sh a; gh pr create --body " + document(), id="token-for-another-program"),
    pytest.param('cd "/a$(sh b)" && git commit -m ' + document(), id="folder-that-runs"),
])
def test_what_is_beside_a_message_document_blocked(command):
    assert refusal(command) == AUTO


def test_a_message_document_blocked_in_powershell():
    assert refusal("git commit -m " + document(), "PowerShell") == AUTO


def test_only_the_document_and_the_token_leave_the_text():
    text = f'cd /g/a && {TOKEN}gh pr edit 3 --body {document(tail=" 2>&1")}'
    assert scope_data.blank_message_literals(text) == "cd /g/a && gh pr edit 3 --body ''"


def test_a_token_leaves_the_text_only_before_gh():
    text = f"{TOKEN}git commit -m {document()}"
    assert scope_data.blank_message_literals(text) == text


@pytest.mark.parametrize("body", [
    "(", "()", "('", "(\"", "(\"\"", "\\(", "`", "EO", "\n", "\nEO\n)\"", "\"$(cat <<'EOF'\n", " \"$(cat <<'A'\n",
])
def test_a_long_message_document_is_read_in_time(body):
    text = "git commit -m " + document(body * 20000)
    units = cpu_units(lambda: scope_data.blank_message_literals(text), 10)[1]
    assert units < 10, units
