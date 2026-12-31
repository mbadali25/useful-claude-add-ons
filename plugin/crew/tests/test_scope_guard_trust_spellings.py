"""`%ci` in a quoted git format is a date, not `Copy-Item` (#931).

Every command is judged as text and never run."""
import os
import subprocess
import sys

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import scope_data
import scope_guard

CREW = "~/.claude/crew"
LOG = "git log -1 --format='%h %ci'"


def refusal(command):
    return scope_guard.trust_refusal({"tool_name": "Bash", "tool_input": {"command": command}})


@pytest.mark.parametrize("command", [
    pytest.param(f"{LOG}; python x.py /", id="beside-a-program"),
    pytest.param("git -C /g/repo log -1 --format='%h %ci %s'; awk '{print}' f; ls /", id="elsewhere"),
    pytest.param("git show -s --pretty='%cI' HEAD; python x.py /", id="show-pretty"),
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
