"""`%ci` in a quoted git format is a date, not `Copy-Item` (#931).

Every command is judged as text and never run."""
import os
import subprocess
import sys

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_data
import scope_guard
import verify_trust

CREW = "~/.claude/crew"
LOG = "git log -1 --format='%h %ci'"


def refusal(command):
    return scope_guard.trust_refusal({"tool_name": "Bash", "tool_input": {"command": command}})


@pytest.fixture(autouse=True)
def _one_home(monkeypatch):
    """The guard finds the machine config under the account home the OS names, and `~` is HOME. Make them one folder,
    as they are for a session: a write into `~/` is then a write over that config."""
    home = os.path.expanduser("~")  # conftest's `_isolated_home`, never the operator's
    monkeypatch.setattr(verify_trust, "_account_home", lambda: home)


@pytest.mark.parametrize("command", [
    pytest.param(f"{LOG}; pwd; ls /", id="beside-a-printer"),
    pytest.param("git -C /g/repo log -1 --format='%h %ci %s'; date -u +%F; awk '{print}' f; ls /", id="elsewhere"),
    pytest.param("git show -s --pretty='%cI' HEAD; du -s /", id="show-pretty"),
])
def test_a_date_format_is_allowed(command):
    assert refusal(command) is None


@pytest.mark.parametrize("command", [
    pytest.param("ci -r a /", id="copy-item-alias"),
    pytest.param(f"{LOG}; cp -r a /", id="copy-beside-the-format"),
    pytest.param(f"{LOG}; ci -r a /", id="alias-after-the-format"),
    pytest.param(f"{LOG} > {CREW}/config.json", id="redirected-to-the-config"),
    pytest.param(f"{LOG}; cp a.json {CREW}/config.json", id="copy-onto-the-config"),
    pytest.param(f"{LOG}; git -C \"$HOME/.claude/crew\" apply /c/tmp/p.diff", id="patch-into-the-folder"),
])
def test_look_alike_is_still_refused(command):
    assert refusal(command) is not None


@pytest.mark.parametrize("command", [
    # Beside a program that is not on the list of readers, the format is judged as before: each of these can fill
    # the home folder, and with it crew's.
    pytest.param(f"{LOG}; python -m tarfile -e a.tar ~/", id="tar-into-home"),
    pytest.param(f"{LOG}; python -m zipfile -e a.zip ~/", id="zip-into-home"),
    pytest.param(f"{LOG}; git init --template=d ~/", id="template-into-home"),
    pytest.param(f"{LOG}; wget -P ~/ u", id="download-into-home"),
    pytest.param(f"{LOG}; python x.py /", id="any-other-program"),
    pytest.param(f"{LOG}; date -s 2020-01-01; ls /", id="date-that-sets"),
    # The word list, each word on a line that is otherwise only reading.
    pytest.param(f"{LOG}; pwd; ls ~/.claude", id="names-the-claude-folder"),
    pytest.param(f"{LOG}; pwd; echo am /", id="names-am"),
    # Past the size limit nothing is rewritten, however short the line is without its comment.
    pytest.param(f"{LOG}; pwd; ls /\n# " + "x" * scope_data.TEXT_ONLY_LIMIT, id="past-the-size-limit"),
])
def test_a_format_beside_anything_else_is_refused(command):
    assert refusal(command) is not None
    assert scope_data.without_date_formats(command) == command


@pytest.mark.parametrize("command", [
    # The quoted-variable spelling is left refused: a shell can set the variable in ways a list cannot hold.
    'S=/c/tmp/x; cp a.json "$S"/',
    'S=/c/tmp/x; printf "-vS" %s "$(printenv HOME)"; cp -r /c/tmp/p/.claude "$S"/',
])
def test_a_slash_after_a_quoted_variable_stays_refused(command):
    assert refusal(command) is not None


@pytest.mark.parametrize("command", [
    pytest.param("'git log" + " -a" * 600 + " %ci'", id="dash-words"),
    pytest.param("'git log' + ' -a=' * 600 + ' --format=x %ci'", id="dash-words-with-equals"),
    pytest.param("'git log -1' + ' a' * 20000 + ' %ci'", id="long-word-list"),
    pytest.param("'git log ' * 6000 + ' %ci'", id="many-git-logs"),
    pytest.param("'x-git log ' * 4900 + ' %ci'", id="many-git-logs-inside-words"),
    pytest.param("'git -C git log ' * 3000 + ' %ci'", id="many-git-logs-behind-a-folder"),
    pytest.param("'git log -1 --format=\\'' + '%a ' * 15000 + '\\nx %ci'", id="unclosed-format"),
])
def test_a_long_line_is_read_in_time(command):
    # In a child process with a deadline: a pattern that backtracks without end fails here and hangs nothing.
    code = f"import context, scope_data; scope_data.without_date_formats({command})"
    subprocess.run([sys.executable, "-B", "-c", code], cwd=os.path.dirname(__file__), check=True, timeout=6)


@pytest.mark.parametrize("command", [
    "git log -1 --format='%h ci -r a /'",
    "echo --format='%ci'",
    'git log -1 --format="%ci"',
    "git log -1 --format='%ci; x'",
    f"{LOG}; git -C d apply p.diff",
    f"{LOG}; patch -d d -i p.diff",
    f"{LOG}; ls /g/cr'ew'",
    f"{LOG}; git clone -q r /c/tmp/c",
    f"{LOG}; git checkout -q b",
    f"{LOG}; git submodule update",
])
def test_nothing_else_is_rewritten(command):
    assert scope_data.without_date_formats(command) == command
