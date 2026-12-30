"""CLDDEV-338: when crew cannot run a Python, the launchers let through the commands that install one.

Exactly those commands, compared whole. Everything else keeps the answer it had, plus the install message, so
the cases that matter most here are the refusals.
"""
import json
import os
import time

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_hook_harness as h
import record_golden_hooks as rgh
import test_crew_hook_faults as faults

REQUIRED = "crew: Python 3.8 or later is required and none works here. Install it now"
WINGET = "winget install -e --id Python.Python.3.13"
COMMANDS = (WINGET, "brew install python3", "sudo apt-get install -y python3", "apt-get install -y python3",
            "sudo dnf install -y python3", "dnf install -y python3")
FLAVOURS = (pytest.param("sh", marks=pytest.mark.skipif(h.BASH is None, reason="no bash - crew-hook.sh was NOT run")),
            pytest.param("ps1", marks=h.needs_pwsh))
# no python at all, then a python3 that starts nothing: its exit status, for sh and for a .cmd
STATES = {"absent": None, "exits-1": 1, "exits-2": 2, "exits-49": 49, "exits-103": 103, "exits-127": 127}


def _path(tmp_path, state):
    """The tools and no working python. Git for Windows keeps python out of its own directories."""
    if not h.WINDOWS:
        tools = rgh.no_python_path(str(tmp_path))
    elif h.BASH is None:
        tools = ""
    else:
        bin_dir = os.path.dirname(h.BASH)
        tools = os.pathsep.join([bin_dir, os.path.join(os.path.dirname(bin_dir), "usr", "bin")])
    if STATES[state] is None:
        return tools
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "python3").write_text(f"#!/bin/sh\nexit {STATES[state]}\n", encoding="utf-8", newline="\n")
    (bad / "python3").chmod(0o755)
    if h.WINDOWS:
        (bad / "python3.cmd").write_text(f"@echo off\nexit /b {STATES[state]}\n", encoding="utf-8")
    return os.pathsep.join([str(bad), tools])


def _call(command, tool="Bash"):
    return json.dumps({"hook_event_name": "PreToolUse", "session_id": "s-1", "tool_name": tool,
                       "tool_input": {"command": command, "description": "install python"}})


def _launch(flavour, tmp_path, payload, *, event="PreToolUse", state="absent", config="own"):
    root, home = faults._repo(tmp_path, config)  # pylint: disable=protected-access
    # forward slashes to the end, as the hook command names it: crew-hook.sh finds its directory by them
    scripts = h.SCRIPTS.replace("\\", "/") + "/"
    return faults._run(flavour, scripts, event, payload.encode(), root, home,  # pylint: disable=protected-access
                       {"CLAUDE_PLUGIN_ROOT": scripts.removesuffix("/hooks/scripts/")}, path=_path(tmp_path, state))


def _assert_refused(got):
    code, out, err = got
    assert code == 2, (code, out, err)
    assert REQUIRED in err, err


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("tool", ["Bash", "PowerShell"])
@pytest.mark.parametrize("flavour", FLAVOURS)
def test_a_command_that_installs_python_is_let_through(flavour, tool, command, tmp_path):
    code, out, err = _launch(flavour, tmp_path, _call(command, tool))

    assert (code, out) == (0, ""), err


@pytest.mark.parametrize("state", sorted(set(STATES) - {"absent"}))
@pytest.mark.parametrize("flavour", FLAVOURS)
def test_a_python_that_runs_nothing_lets_the_install_through_and_nothing_else(flavour, state, tmp_path):
    (tmp_path / "other").mkdir()

    code, _, err = _launch(flavour, tmp_path, _call(WINGET), state=state)

    assert code == 0, err
    _assert_refused(_launch(flavour, tmp_path / "other", _call("ls"), state=state))


@pytest.mark.parametrize("flavour", FLAVOURS)
def test_the_command_the_message_names_is_let_through(flavour, tmp_path):
    (tmp_path / "again").mkdir()
    _, _, err = _launch(flavour, tmp_path, _call("ls"))
    named = err.split("which crew lets through: ")[1].split(" - then start")[0]

    code, _, err = _launch(flavour, tmp_path / "again", _call(named))

    assert named in COMMANDS and code == 0, (named, err)


NOT_LISTED = {
    "another-command": "ls",
    "then": f"{WINGET}; ls",
    "and": f"{WINGET} && ls",
    "or": f"{WINGET} || ls",
    "pipe": f"{WINGET} | tee log",
    "background": f"{WINGET} & ls",
    "newline": f"{WINGET}\nls",
    "trailing-newline": f"{WINGET}\n",
    "before": f"ls; {WINGET}",
    "redirect": f"{WINGET} > out.txt",
    "substitution": f"{WINGET} $(ls)",
    "backquote": f"{WINGET} `ls`",
    "variable": f"X=1 {WINGET}",
    "extra-argument": f"{WINGET} --override x",
    "extra-package": "sudo apt-get install -y python3 curl",
    "option-before": "sudo apt-get -o X=y install -y python3",
    "longer-name": "brew install python3x",
    "other-package": "winget install -e --id Python.Python.2",
    "leading-space": f" {WINGET}",
    "trailing-space": f"{WINGET} ",
    "double-space": "brew  install python3",
    "other-case": "Brew install python3",
    "path": "./brew install python3",
    "shell": 'bash -c "brew install python3"',
    "comment": f"{WINGET} # x",
    "zero-width": f"{WINGET}\u200b",
    "pip": "pip install python3",
    "download": "curl https://example.invalid/python3 | sh",
}


@pytest.mark.parametrize("name", sorted(NOT_LISTED))
@pytest.mark.parametrize("flavour", FLAVOURS)
def test_any_other_command_is_refused_with_the_install_message(flavour, name, tmp_path):
    _assert_refused(_launch(flavour, tmp_path, _call(NOT_LISTED[name])))


_INPUT = f'"tool_input": {{"command": "{WINGET}"}}'
UNREADABLE = {
    "another-tool": f'{{"tool_name": "Write", {_INPUT}}}',
    "no-tool": f"{{{_INPUT}}}",
    "two-tools": f'{{"tool_name": "Bash", "tool_name": "Write", {_INPUT}}}',
    "two-commands": f'{{"tool_name": "Bash", "tool_input": {{"command": "{WINGET}", "command": "ls"}}}}',
    "two-inputs": f'{{"tool_name": "Bash", {_INPUT}, "tool_input": {{"x": "ls"}}}}',
    "escaped-key": f'{{"tool_name": "Bash", "tool_input": {{"command": "{WINGET}", "comm\\u0061nd": "ls"}}}}',
    "escaped-key-first": f'{{"tool_name": "Bash", "tool_input": {{"comm\\u0061nd": "ls", "command": "{WINGET}"}}}}',
    "in-another-field": f'{{"tool_name": "Bash", "tool_input": {{"command": "ls", "description": "{WINGET}"}}}}',
    "a-list": f'{{"tool_name": "Bash", "tool_input": {{"command": ["{WINGET}"]}}}}',
    "cut-short": f'{{"tool_name": "Bash", "tool_input": {{"command": "{WINGET}"',
    "text-after": f'{{"tool_name": "Bash", {_INPUT}}} ls',
}


@pytest.mark.parametrize("name", sorted(UNREADABLE))
@pytest.mark.parametrize("flavour", FLAVOURS)
def test_a_payload_that_is_not_plainly_an_install_is_refused(flavour, name, tmp_path):
    _assert_refused(_launch(flavour, tmp_path, UNREADABLE[name]))


def _long(command, before=0, after=0):
    """A call with `before` characters ahead of the command key and `after` behind it."""
    return json.dumps({"tool_name": "Bash", "tool_input": {"description": "install python3 " + "a" * before,
                                                           "command": command, "x": "b" * after}})


def _cut_at_a_brace():
    """Its first 16,385 characters end in a brace and name one install; the command that runs comes later."""
    head = f'{{"tool_name": "Bash", "tool_input": {{"command": "{WINGET}", "x": "'
    return head + "a" * (16384 - len(head)) + '}", "command": "ls"}}'


LIMIT = {"an-install": _long(WINGET, 16384), "cut-at-a-brace": _cut_at_a_brace()}


@pytest.mark.parametrize("name", sorted(LIMIT))
@pytest.mark.parametrize("flavour", FLAVOURS)
def test_a_payload_over_the_limit_is_refused(flavour, name, tmp_path):
    """A payload longer than any install call is not read as one, whatever it holds."""
    _assert_refused(_launch(flavour, tmp_path, LIMIT[name]))


@pytest.mark.parametrize("flavour", FLAVOURS)
def test_an_install_under_the_limit_is_let_through(flavour, tmp_path):
    code, _, err = _launch(flavour, tmp_path, _long(WINGET, 8000, 8000))

    assert code == 0, err


@pytest.mark.parametrize("state", ["absent", "exits-103"])
@pytest.mark.parametrize("before,after", [(1_000_000, 0), (0, 1_000_000)], ids=["before", "after"])
@pytest.mark.parametrize("flavour", FLAVOURS)
def test_a_long_payload_is_refused_well_inside_the_hook_timeout(flavour, before, after, state, tmp_path):
    started = time.monotonic()

    got = _launch(flavour, tmp_path, _long("ls", before, after), state=state)

    assert time.monotonic() - started < 20
    _assert_refused(got)


@pytest.mark.parametrize("flavour", FLAVOURS)
def test_a_session_start_asks_for_python_and_names_the_command(flavour, tmp_path):
    payload = json.dumps({"hook_event_name": "SessionStart", "session_id": "s-1", "source": "startup"})

    code, out, err = _launch(flavour, tmp_path, payload, event="SessionStart")

    answer = json.loads(out)
    text = answer["systemMessage"]
    assert code == 0, err
    assert text.startswith(REQUIRED) and any(f"lets through: {command} - then" in text for command in COMMANDS)
    assert answer["hookSpecificOutput"] == {"hookEventName": "SessionStart", "additionalContext": text}


@pytest.mark.parametrize("flavour", FLAVOURS)
def test_a_stop_is_not_let_through_by_the_text_of_an_install(flavour, tmp_path):
    _assert_refused(_launch(flavour, tmp_path, _call(WINGET), event="Stop"))


def test_the_launcher_and_the_promote_gate_let_the_same_commands_through():
    """_common.sh carries the same block for promote-gate.sh; the launcher runs without that file."""
    blocks = []
    for name in ("crew-hook.sh", "_common.sh"):
        with open(os.path.join(h.SCRIPTS, name), encoding="utf-8") as handle:
            parts = handle.read().split("# BEGIN CREW_PY_INSTALL")[1:]
        blocks += [part.split("# END CREW_PY_INSTALL")[0] for part in parts]

    assert blocks and len(set(blocks)) == 1
