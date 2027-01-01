"""CLDDEV-338: when no python works, promote-gate.sh lets through the commands that install one.

Exactly those commands, compared whole, and only then. Anything else is judged as it was, and a refusal for want
of python names the command, so most cases here are refusals. The map declares `deploy-prod`, or a command that
installs python, as the deploy.
"""
import json
import os
import subprocess
import sys
import time

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_fixtures
import promote_gate_corpus as corpus
import test_promote_gate_one_process as one

WINDOWS = os.name == "nt"
REQUIRED = "crew: Python 3.8 or later is required and none works here. Install it now"
WINGET = "winget install -e --id Python.Python.3.13"
COMMANDS = (WINGET, "brew install python3", "sudo apt-get install -y python3", "apt-get install -y python3",
            "sudo dnf install -y python3", "dnf install -y python3")
pytestmark = one.needs_bash
# A PowerShell call as Claude Code on Windows sends it: OS is Windows_NT there.
CALLS = (pytest.param("Bash", None, id="bash"), pytest.param("PowerShell", "Windows_NT", id="powershell"))
STATES = {"absent": None, "exits-1": 1, "exits-2": 2, "exits-49": 49, "exits-103": 103, "exits-127": 127}


def _path(tmp_path, state):
    """The tools the gate uses, and a python3 that starts nothing, or none."""
    if WINDOWS:
        tools = ";".join(d for d in os.environ["PATH"].split(";") if os.path.isdir(d) and not any(
            name.lower().startswith(("python", "py.")) for name in os.listdir(d)))
    else:
        (tmp_path / "tools").mkdir()
        tools = str(crew_fixtures.link_path_dirs(str(tmp_path / "tools"), skip=lambda name: name.startswith("py")))
    if STATES[state] is None:
        return tools
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "python3").write_text(f"#!/bin/sh\nexit {STATES[state]}\n", encoding="utf-8", newline="\n")
    (bad / "python3").chmod(0o755)
    return os.pathsep.join([str(bad), tools])


def _run(tmp_path, command, *, tool="Bash", os_name=None, state="absent", deploy="deploy-prod", payload=None):
    """The gate on `command` in a repository whose map declares `deploy`; state None is a working python."""
    spec = corpus.case("install", command, 2, envs={"prod": {**corpus.PROD, "deploy": [deploy]}})
    root = corpus.build(tmp_path, spec)[0]
    env = one._env(tmp_path, root)  # pylint: disable=protected-access
    env.pop("OS", None)
    if os_name:
        env["OS"] = os_name
    if state is not None:
        del env["CREW_PYTHON"]
        env["PATH"] = _path(tmp_path, state)
    body = payload or json.dumps({"tool_name": tool, "cwd": str(root), "tool_input": {"command": command}})
    script = (one._SCRIPTS / "promote-gate.sh").as_posix()  # pylint: disable=protected-access
    done = subprocess.run([one._BASH, script],  # pylint: disable=protected-access
                          input=body.encode(), capture_output=True, env=env, cwd=str(root), check=False, timeout=170)
    return done.returncode, done.stderr.decode("utf-8", "replace")


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("tool,os_name", CALLS)
def test_a_command_that_installs_python_is_let_through(tool, os_name, command, tmp_path):
    code, err = _run(tmp_path, command, tool=tool, os_name=os_name, deploy=command)

    assert (code, err) == (0, "")


@pytest.mark.parametrize("state", sorted(set(STATES) - {"absent"}))
def test_a_python_that_runs_nothing_lets_the_install_through_and_no_deploy(state, tmp_path):
    (tmp_path / "other").mkdir()

    code, err = _run(tmp_path, WINGET, state=state, deploy=WINGET)

    assert code == 0, err
    code, err = _run(tmp_path / "other", "deploy-prod", state=state)
    assert code == 2, err
    # exit 2 is also the gate's own refusal, so it is passed on as it is
    assert REQUIRED in err or state == "exits-2", err


def test_with_a_working_python_an_install_command_is_judged_like_any_other(tmp_path):
    assert sys.version_info >= (3, 8)

    code, err = _run(tmp_path, WINGET, state=None, deploy=WINGET)

    assert code == 2 and REQUIRED not in err, err


NOT_LISTED = {
    "then": "; ls",
    "and": " && ls",
    "pipe": " | tee log",
    "newline": "\nls",
    "trailing-newline": "\n",
    "redirect": " > out.txt",
    "substitution": " $(ls)",
    "extra-argument": " --override x",
    "longer-name": "x",
    "trailing-space": " ",
    "zero-width": "\u200b",
}


@pytest.mark.parametrize("name", sorted(NOT_LISTED))
def test_a_command_that_is_more_than_the_install_is_refused(name, tmp_path):
    command = "brew install python3" + NOT_LISTED[name]

    code, err = _run(tmp_path, command, deploy=command)

    assert code == 2 and REQUIRED in err, err


@pytest.mark.parametrize("command", ["ls; brew install python3", " brew install python3", "Brew install python3",
                                     "sudo apt-get install -y python3 curl", "pip install python3"])
def test_a_command_that_only_resembles_an_install_is_refused(command, tmp_path):
    code, err = _run(tmp_path, command, deploy=command)

    assert code == 2 and REQUIRED in err, err


def _long(command, before):
    return json.dumps({"tool_name": "Bash", "tool_input": {"description": "install python3 " + "a" * before,
                                                           "command": command}})


def test_a_payload_over_the_limit_is_refused(tmp_path):
    """A payload longer than any install call is not read as one, whatever it holds."""
    code, err = _run(tmp_path, "", deploy=WINGET, payload=_long(WINGET, 16384))

    assert code == 2 and REQUIRED in err, err


def test_an_install_under_the_limit_is_let_through(tmp_path):
    code, err = _run(tmp_path, "", deploy=WINGET, payload=_long(WINGET, 16000))

    assert code == 0, err


def test_a_deploy_in_a_long_payload_is_refused_well_inside_the_hook_timeout(tmp_path):
    started = time.monotonic()

    code, err = _run(tmp_path, "", payload=_long("deploy-prod", 1_000_000))

    assert time.monotonic() - started < 15
    assert code == 2 and REQUIRED in err, err


_INPUT = f'"tool_input": {{"command": "{WINGET}"}}'
UNREADABLE = {
    "another-tool": f'{{"tool_name": "Write", {_INPUT}}}',
    "two-tools": f'{{"tool_name": "Bash", "tool_name": "Write", {_INPUT}}}',
    "two-commands": f'{{"tool_name": "Bash", "tool_input": {{"command": "{WINGET}", "command": "deploy-prod"}}}}',
    "escaped-key": f'{{"tool_name": "Bash", "tool_input": {{"command": "{WINGET}", "comm\\u0061nd": "deploy-prod"}}}}',
    "in-another-field": f'{{"tool_name": "Bash", "tool_input": {{"command": "deploy-prod", "x": "{WINGET}"}}}}',
    "cut-short": f'{{"tool_name": "Bash", "tool_input": {{"command": "{WINGET}"',
}


@pytest.mark.parametrize("name", sorted(UNREADABLE))
def test_a_payload_that_is_not_plainly_an_install_is_refused(name, tmp_path):
    deploy = WINGET if name in ("another-tool", "two-tools") else "deploy-prod"

    code, err = _run(tmp_path, "", deploy=deploy, payload=UNREADABLE[name])

    assert code == 2 and REQUIRED in err, err
