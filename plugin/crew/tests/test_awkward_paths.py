"""CLDDEV-418. Hook launches from folders with punctuation in their names."""
# pylint: disable=protected-access
import json
import os
from pathlib import Path
import re
import shlex
import subprocess

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_fixtures
import crew_hook
import crew_hook_harness as h
import record_golden_hooks as rgh
from test_crew_hook_launch import CASES, LONG, ROUTES, SCRIPTS, Seen, _bash, _copied_plugin, _launch

WINDOWS = pytest.mark.skipif(not h.WINDOWS or not h.BASH, reason="Linux cannot show Git Bash's Windows path handling")
NAME = "O'Brien"
EVENTS = [
    ("write-in-touch", "role_write_guard.py"), ("read", "crew_context.py"),
    ("startup", "crew_platform.py"), ("approve-ticket", "approval_hook.py"),
    ("reviewer", "crew_context.py"), ("manual", "crew_handoff_write.py"), ("idle", "crew_notify.py"),
]


def _posix(path):
    return "/" + path.drive[0].lower() + path.as_posix()[2:]


def _writes(base, scripts, direct, armed=True, powershell=False):
    root, home = rgh.build_repo(str(base), armed)
    seen = Seen(base)
    env = dict(seen.env, CREW_HOOK_DIRECT=direct, CLAUDE_PLUGIN_ROOT=str(scripts.parents[1]))

    def launch(payload):
        if not powershell:
            return _launch("PreToolUse", payload, root, home, env, scripts)
        done = subprocess.run([h.PWSH, "-NoProfile", "-File", str(scripts / "crew-hook.ps1"), "PreToolUse"],
                              input=rgh._encode(payload, "", root), capture_output=True, cwd=root,
                              env=dict(rgh.env_for(root, home), XDG_CACHE_HOME=os.environ["XDG_CACHE_HOME"], **env),
                              timeout=180, check=False)
        return done.returncode, (done.stderr + done.stdout).decode("utf-8", "replace")

    write = rgh._tool("Write", file_path="{ROOT}/src/app.py", content="pass")
    assert crew_hook.armed(root, home) == armed
    code, output = launch(write)
    assert code == 0 and "role_write_guard.py" in seen.started, output
    if not armed:
        # The block setting itself arms the repo.
        config = Path(root) / ".crew" / "config.json"
        config.parent.mkdir(exist_ok=True)
        config.write_bytes(b'{"guards":{"roleWrites":"block"}}')
    code, output = launch(dict(write, agent_type="crew:explorer"))
    assert code == 2 and "ROLE WRITE BLOCKED: role `explorer` may not write" in output, output


@WINDOWS
@ROUTES
@pytest.mark.parametrize("armed", [True, False])
def test_writes_from_apostrophe_folder(tmp_path, direct, armed):
    scripts = _copied_plugin(tmp_path / NAME)
    assert " " not in str(scripts)
    _writes(tmp_path, scripts, direct, armed)


@WINDOWS
@pytest.mark.parametrize("folder", ["Pat O'Brien", "a[b]", "a;b", "a{b}", "plain"])
def test_wrapper_writes(tmp_path, folder):
    _writes(tmp_path, _copied_plugin(tmp_path / folder), "0")


@WINDOWS
@pytest.mark.skipif(not h.PWSH, reason="needs pwsh")
def test_powershell_writes(tmp_path):
    _writes(tmp_path, _copied_plugin(tmp_path / NAME), "0", powershell=True)


@WINDOWS
@pytest.mark.parametrize("name,child", EVENTS)
@pytest.mark.parametrize("conversion", [None, "", "1"], ids=["apostrophe", "empty", "one"])
def test_non_stop_events(tmp_path, name, child, conversion):
    scripts = _copied_plugin(tmp_path / NAME) if conversion is None else SCRIPTS
    root, home = rgh.build_repo(str(tmp_path), True)
    seen = Seen(tmp_path)
    event, payload = CASES[name]
    code, output = _launch(event, payload, root, home, dict(seen.env, MSYS_NO_PATHCONV=conversion), scripts)
    assert code == 0 and child in seen.started, output


def _stop(base, scripts, armed, fails):
    # No active ticket, so the completion audit has no separate verdict on the map.
    root, home = rgh.build_repo(str(base), False)
    folder = Path(root) / ".crew"
    folder.mkdir(exist_ok=True)
    if armed:
        (folder / "config.json").write_bytes(b'{"guards":{"roleWrites":"block"}}')
    mark = base / "ran"
    command = f"echo ran > {shlex.quote(mark.as_posix())} && " + ("false" if fails else "true")
    rule = {"paths": ["src/**"], "reach": "local", "seconds": 1, "why": "fixture", "run": [command]}
    (folder / "verify.json").write_bytes(json.dumps({"version": 1, "rules": [rule], "default": [],
                                                     "unmapped": "ignore"}).encode())
    (Path(root) / "src" / "app.py").write_bytes(b"x = 418\n")
    assert crew_hook.armed(root, home) == armed
    argv = [h.BASH, (scripts / "crew-hook.sh").as_posix(), "Stop"]
    done = crew_fixtures.run_gate(crew_fixtures.bash_command(argv), timeout=180,
                                  input=rgh._encode(CASES["clean-tree"][1], "", root), cwd=root,
                                  env=rgh.env_for(root, home, plugin=str(scripts.parents[1])), capture_output=True)
    assert mark.is_file(), done.stderr
    assert done.returncode == (2 if fails else 0), done.stderr


@WINDOWS
@pytest.mark.parametrize("armed", [False, True])
@pytest.mark.parametrize("fails", [False, True])
def test_stop_runs_rule(tmp_path, armed, fails):
    _stop(tmp_path, _copied_plugin(tmp_path / NAME), armed, fails)


@WINDOWS
def test_plugin_project_and_home(tmp_path):
    base = tmp_path / NAME
    scripts = _copied_plugin(base / "plugin")
    _writes(base / "writes", scripts, "0")
    _stop(base / "stop", scripts, True, False)


@WINDOWS
@pytest.mark.parametrize("script,payload,child", [
    ("approval-hook.sh", CASES["approve-ticket"][1], "approval_hook.py"),
    ("completion-audit.sh", CASES["clean-tree"][1], "completion_audit.py"),
    ("scope-guard.sh", _bash(LONG), "scope_guard.py")], ids=["approval", "audit", "scope"])
def test_wrapper_by_hand(tmp_path, script, payload, child):
    scripts = _copied_plugin(tmp_path / NAME)
    root, home = rgh.build_repo(str(tmp_path), True)
    seen = Seen(tmp_path)
    done = subprocess.run(crew_fixtures.bash_command([h.BASH, _posix(scripts / script)]),
                          input=rgh._encode(payload, "", root), cwd=root, env=dict(rgh.env_for(root, home), **seen.env),
                          capture_output=True, timeout=180, check=False)
    assert done.returncode == 0 and child in seen.started, done.stderr
    assert any(Path(word) == scripts / child for argv in seen.starts for word in argv if word.endswith(child))


BASH = "C:/Program Files/Git/bin/bash.exe"
ARGS = [BASH, "G:/O'Brien/notify.sh", "hook"]


def test_command_line():
    assert crew_hook._command_line(ARGS, windows=True) == f'"{BASH}" "G:/O\'Brien/notify.sh" "hook"'
    assert crew_hook._command_line(ARGS + ["x\\"], windows=True).endswith(' "x\\\\"')
    with pytest.raises(ValueError):
        crew_hook._command_line(ARGS + ['a"b'], windows=True)
    assert crew_hook._command_line(ARGS, windows=False) is ARGS
    for row in (["pwsh", "hook.ps1"], ["python", "-E", "hook.py"]):
        assert crew_hook._command_line(row, windows=True) is row


def test_start_error_names_program(monkeypatch):
    def missing(command, **_kwargs):
        assert command == crew_hook._command_line(ARGS, windows=True)
        raise OSError("missing")

    monkeypatch.setattr(crew_hook, "_windows", lambda: True)
    monkeypatch.setattr(subprocess, "Popen", missing)
    assert crew_hook.run_child(ARGS, b"", 1, {})["error"] == f"could not start {BASH}: missing"
    invalid = crew_hook.run_child(ARGS + ['a"b'], b"", 1, {})
    assert invalid["error"].startswith(f"could not start {BASH}: ")


@pytest.mark.parametrize("script", ["crew-hook", "approval-hook", "completion-audit", "scope-guard", "verify-gate"])
def test_native_paths_in_source(script):
    source = (SCRIPTS / (script + ".sh")).read_bytes().decode("utf-8")
    if script == "scope-guard":
        assert 'crew_py_script "$DIR/scope_guard.py" GUARD_PY' in source
        assert re.search(r'"\$PY" .*"\$GUARD_PY"', source)
    elif script != "verify-gate":
        dirs = re.findall(r'^\s*(?:\S+\)\s+)?DIR=(.*)', source, re.M)
        assert len(dirs) == (2 if script == "crew-hook" else 1)
        assert all("pwd -W 2>/dev/null || pwd" in line for line in dirs)
    else:
        for name in ("PRICE", "REPORT", "FP", "SCOPE"):
            assert f'{name}_DIR="$GATE_SCRIPT_DIR"' in source
        assert re.search(r'GATE_PROJECT_DIR=\s*"?\$\([^)]*pwd -W[^)]*\|\| pwd', source)
        for call in ("check --expect-target --root", 'verify_fingerprint.py"', 'scope_report.py"'):
            assert call + ' "$GATE_PROJECT_DIR"' in source
        for name in ("CHANGED_FILE", "PROGRESS_EXTRAS", "EXTRAS_FILE", "CREW_REPO_CONFIG", "PRICE_TARGET"):
            assert source.count(f'_crew_native_path_into {name} "${name}"') == 1
