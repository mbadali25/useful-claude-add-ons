"""The promote gate's emergency lane for a PowerShell tool call.

An open incident stands the gate down and leaves a row that says what was
skipped. An expired incident, `standDown: false` or an incident file that cannot
be read does not. The verify gate's own cases are in test_verify_gate_incident_sh.py.

These cases drove promote-gate.ps1 until CLDDEV-334 deleted it. They need neither
Windows nor PowerShell now.
"""
import json
import os
import subprocess
import time

import pytest

import context
import crew_fixtures

_SCRIPTS = os.path.join(context._ROOT, "hooks", "scripts")  # pylint: disable=protected-access

_VERIFY_JSON = {
    "version": 1, "rules": [], "always": [], "default": [], "unmapped": "warn",
    "environments": {
        # No rollback key at all, so this environment blocks unless an incident
        # is standing the gate down - the fail-closed case from ANEWINF-720.
        "production": {"deploy": ["./deploy.sh prod"], "requires": ["qa"]},
    },
}


def _git(root, *args):
    subprocess.run(("git",) + args, cwd=root, check=True,
                   capture_output=True, text=True, stdin=subprocess.DEVNULL)


def _repo(tmp_path, config=None):
    root = tmp_path / "repo"
    (root / ".crew").mkdir(parents=True)
    (root / ".work").mkdir(parents=True)
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "t")
    # .crew/ and .work/ are gitignored in a real crew repo, and must be: the
    # gate's own marker file would otherwise dirty the tree it is judging.
    (root / ".gitignore").write_text(".crew/\n.work/\n", encoding="utf-8")
    (root / "deploy.sh").write_text("#!/bin/sh\necho deployed\n", encoding="utf-8")
    (root / ".crew" / "verify.json").write_text(json.dumps(_VERIFY_JSON),
                                                encoding="utf-8")
    (root / ".crew" / "config.json").write_text(json.dumps(config or {}),
                                                encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "fixture")
    return root


def test_git_helper_never_inherits_the_parent_stdin(tmp_path, monkeypatch):
    """This file's own _git() must pin stdin, same as crew_fixtures._git.

    An inherited stdin handle is torn down and rebuilt by pytest's fd
    capturing on every test, and on Windows that makes subprocess.Popen fail
    intermittently with "OSError: [WinError 6] The handle is invalid" (the
    exact failure ANEWINF-758 chased through crew_fixtures.py). This module
    has its own local _git() helper instead of reusing crew_fixtures, so it
    needs the same fix independently.
    """
    calls = []
    real_run = subprocess.run

    def recording_run(*args, **kwargs):
        calls.append(kwargs)
        return real_run(*args, **kwargs)  # pylint: disable=subprocess-run-check

    monkeypatch.setattr(subprocess, "run", recording_run)

    _repo(tmp_path)

    assert calls, "expected _repo to have called subprocess.run via _git"
    for kwargs in calls:
        assert kwargs.get("stdin") == subprocess.DEVNULL, (
            "a git subprocess.run call is missing stdin=subprocess.DEVNULL "
            f"-- kwargs were: {kwargs}"
        )


def _incident(root, seconds_from_now):
    """An incident expiring `seconds_from_now`. Negative = already expired."""
    (root / ".crew" / "incident.json").write_text(json.dumps({
        "id": "INC-TEST",
        "summary": "suite",
        "expiresAtEpoch": int(time.time()) + seconds_from_now,
    }), encoding="utf-8")


def _promote(root):
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root), OS="Windows_NT")
    return subprocess.run(
        crew_fixtures.python_gate_argv(_SCRIPTS),
        input=json.dumps({"tool_name": "PowerShell", "tool_input": {"command": "./deploy.sh prod"}}),
        cwd=str(root), env=env, capture_output=True, text=True, check=False, timeout=120)


def _skips(root):
    path = root / ".crew" / "incident-skips.log"
    if not path.exists():
        return []
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line]


def test_python_route_blocks_with_no_incident(tmp_path):
    result = _promote(_repo(tmp_path))
    assert result.returncode == 2, result.stderr
    assert "PROMOTION BLOCKED" in result.stderr


def test_python_route_stands_down_and_records_during_an_incident(tmp_path):
    root = _repo(tmp_path)
    _incident(root, 3600)
    result = _promote(root)
    assert result.returncode == 0, result.stderr
    rows = _skips(root)
    assert rows, "an ungated deploy must be recorded"
    joined = "\n".join(rows)
    assert "promote" in joined
    assert "rollback" in joined or "all-pass row" in joined


@pytest.mark.parametrize("seconds,config", [(-60, None), (3600, {"emergency": {"standDown": False}})],
                         ids=["expired", "stand-down-false"])
def test_python_route_blocks_an_incident_that_does_not_stand_down(tmp_path, seconds, config):
    root = _repo(tmp_path, config=config)
    _incident(root, seconds)
    result = _promote(root)
    assert result.returncode == 2, result.stderr


def test_python_route_fails_closed_on_an_unparseable_incident(tmp_path):
    root = _repo(tmp_path)
    (root / ".crew" / "incident.json").write_text("{ not json", encoding="utf-8")
    result = _promote(root)
    assert result.returncode == 2, result.stderr
