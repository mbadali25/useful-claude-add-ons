"""CLDDEV-335: the direct route for the Notification hook and platform sync.

`crew_hook.dispatch` runs `crew_notify.py entry` and `crew_platform.py` without
their Git Bash wrappers on Windows. These hold that neither is rerun once its
python has started, that the exit code is the one the wrapper would have given,
and that both routes leave the same output, files and messages. The route is
forced with `direct=`, so the comparison runs on Windows and Linux alike.
"""
import json
import os
import pathlib
import re
import shutil
import sys

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_fixtures
import crew_hook
import crew_hook_harness as h
from review_fixtures import init_repo
from test_notify_port import _Telegram, _TOKEN, _base, _state  # noqa: F401  pylint: disable=unused-import

FAKE_BASH = "C:/fake/bash.exe"
ROWS = {"Notification": "notify.sh", "SessionStart": "platform-sync.sh"}
MODULES = {"notify.sh": "crew_notify.py", "platform-sync.sh": "crew_platform.py"}
needs_bash = pytest.mark.skipif(crew_fixtures.resolve_bash() is None, reason="needs bash")


def _payload(event, **extra):
    return json.dumps({"hook_event_name": event, "session_id": "s-1", **extra}).encode()


def _result(code=0, out=b"", err=b"", error=""):
    return {"exit": None if error else code, "stdout": out, "stderr": err, "timed_out": False, "error": error,
            "pid": 1}


def _dispatch(monkeypatch, tmp_path, event, decide, env_extra=None, bash=FAKE_BASH):
    """One Windows dispatch with every child faked; returns (exit, stdout, stderr, calls, bash asks)."""
    calls, asked = [], []
    project = tmp_path / "project"
    (project / ".crew").mkdir(parents=True, exist_ok=True)

    def child(argv, raw, timeout, env, cwd=None):
        calls.append({"argv": list(argv), "cwd": cwd, "raw": raw})
        return decide(list(argv))

    def resolver(strict=True):
        asked.append(strict)
        return (bash, "stub") if bash else (None, "Git Bash not found (strict)")

    monkeypatch.setattr(crew_hook, "run_child", child)
    env = {"CLAUDE_PROJECT_DIR": str(project), "MSYSTEM": "MINGW64", **(env_extra or {})}
    code, out, err = crew_hook.dispatch(event, "claude", _payload(event), crew_hook.now_ms() + 30000, env,
                                        str(project), windows=True, resolve_bash=resolver,
                                        resolve_pwsh=lambda: (None, ""), armed_fn=lambda _root: True)
    return code, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"), calls, asked


def _module_calls(calls, module):
    return [c for c in calls if any(os.path.basename(str(a)) == module for a in c["argv"])]


def _wrapper_calls(calls, script):
    return [c for c in calls if any(os.path.basename(str(a)) == script for a in c["argv"])]


def test_a_notification_on_windows_starts_python_only_and_needs_no_git_bash(monkeypatch, tmp_path):
    code, _, _, calls, asked = _dispatch(monkeypatch, tmp_path, "Notification", lambda _argv: _result(), bash=None)

    assert code == 0 and asked == [] and len(calls) == 1
    assert calls[0]["argv"][0] == sys.executable
    assert [os.path.basename(calls[0]["argv"][1])] + calls[0]["argv"][2:] == ["crew_notify.py", "entry", "hook"]
    assert calls[0]["cwd"] == str(tmp_path / "project")
    assert calls[0]["raw"] == _payload("Notification")


@pytest.mark.parametrize("code", [1, 2, 3, 127, 137])
def test_a_notify_python_that_fails_is_exit_0_and_is_never_run_twice(code, monkeypatch, tmp_path):
    got, _, err, calls, asked = _dispatch(monkeypatch, tmp_path, "Notification",
                                          lambda _argv: _result(code, err=b"notify said this\n"))

    assert got == 0 and asked == [] and len(calls) == 1
    assert "notify said this" in err and "without a decision" not in err


@pytest.mark.parametrize("code", [1, 3, 137])
def test_a_platform_sync_that_fails_is_reported_as_the_wrapper_reported_it_and_not_rerun(
        code, monkeypatch, tmp_path):
    def decide(argv):
        failing = any(os.path.basename(str(a)) == "crew_platform.py" for a in argv)
        return _result(code, err=b"platform said this\n") if failing else _result()

    got, _, err, calls, _ = _dispatch(monkeypatch, tmp_path, "SessionStart", decide)

    assert got == 0 and len(_module_calls(calls, "crew_platform.py")) == 1
    assert _wrapper_calls(calls, "platform-sync.sh") == []
    assert f"platform-sync.sh exited {code} without a decision" in err and "platform said this" in err


@pytest.mark.parametrize("event", sorted(ROWS))
def test_a_launch_that_fails_runs_the_wrapper(event, monkeypatch, tmp_path):
    script = ROWS[event]

    def decide(argv):
        if argv[0] == sys.executable and os.path.basename(argv[1]) == MODULES[script]:
            return _result(error="could not start python: [WinError 5]")
        return _result()

    got, _, _, calls, asked = _dispatch(monkeypatch, tmp_path, event, decide)

    assert got == 0 and asked == [True] and len(_wrapper_calls(calls, script)) == 1


def test_platform_sync_without_msystem_is_left_to_the_wrapper(monkeypatch, tmp_path):
    _, _, _, calls, _ = _dispatch(monkeypatch, tmp_path, "SessionStart", lambda _argv: _result(),
                                  env_extra={"MSYSTEM": ""})

    assert _module_calls(calls, "crew_platform.py") == []
    assert len(_wrapper_calls(calls, "platform-sync.sh")) == 1


def test_a_project_directory_notify_cannot_enter_is_left_to_the_wrapper(tmp_path):
    env = {"CLAUDE_PROJECT_DIR": str(tmp_path / "gone")}

    assert crew_hook.direct_plan(["notify.sh", "hook"], {}, b"{}", env, h.SCRIPTS) is None


@pytest.mark.parametrize("event", sorted(ROWS))
def test_crew_hook_direct_zero_keeps_the_wrapper(event, monkeypatch, tmp_path):
    _, _, _, calls, _ = _dispatch(monkeypatch, tmp_path, event, lambda _argv: _result(),
                                  env_extra={"CREW_HOOK_DIRECT": "0"})

    assert len(_wrapper_calls(calls, ROWS[event])) == 1 and _module_calls(calls, MODULES[ROWS[event]]) == []


# --- both routes, really run --------------------------------------------------------------------

def _build(parent, provider_base):
    root = pathlib.Path(init_repo(parent / "repo"))
    (root / ".crew").mkdir()
    (root / ".crew" / "config.json").write_text(json.dumps({"notify": {
        "provider": "telegram", "chatId": "4242", "events": ["blocker", "deploy", "question"]}}), encoding="utf-8")
    home = parent / "home"
    (home / ".claude" / "crew").mkdir(parents=True)
    (home / ".claude" / "crew" / "config.json").write_text(
        json.dumps({"notify": {"tokenEnv": "CREW_TEST_TG_TOKEN"}}), encoding="utf-8")
    env = dict(crew_fixtures.isolated_home_env(home), CLAUDE_PROJECT_DIR=str(root),
               CREW_TEST_TG_TOKEN=_TOKEN, CREW_NOTIFY_TELEGRAM_BASE=provider_base,
               PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    if h.WINDOWS:
        env.setdefault("MSYSTEM", "MINGW64")
    else:
        env["MSYSTEM"] = ""
    return root, env


def _only(monkeypatch, script):
    """The event's other rows are answered without running: only `script` is compared."""
    real = crew_hook.run_child
    names = {script, MODULES[script]}

    def child(argv, raw, timeout, env, cwd=None):
        if names & {os.path.basename(str(a)) for a in argv}:
            return real(argv, raw, timeout, env, cwd=cwd)
        return _result()

    monkeypatch.setattr(crew_hook, "run_child", child)


def _run(event, root, env, direct):
    bash = crew_fixtures.resolve_bash()
    code, out, err = crew_hook.dispatch(
        event, "claude", _payload(event, cwd=str(root), source="startup", notification_type="permission_prompt",
                                  message="Claude needs your permission", prompt_id="p-1"),
        crew_hook.now_ms() + 120000, env, str(root), windows=h.WINDOWS, direct=direct,
        resolve_bash=lambda strict=True: (bash, ""), resolve_pwsh=lambda: (None, ""))

    def tidy(raw):
        text = raw.decode("utf-8", "replace").replace("\r\n", "\n")
        return text.replace(str(root), "ROOT").replace(root.as_posix(), "ROOT")

    return code, tidy(out), tidy(err)


def _names(root):
    """The files the run left, with the payload hash in a claim name blanked (the payload holds the repo path)."""
    return sorted(re.sub(r"-[0-9a-f]{32}", "-HASH", name) for name in _state(root))


@needs_bash
@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_a_notification_sends_the_same_ping_once_by_either_route(base, tmp_path, monkeypatch):
    _only(monkeypatch, "notify.sh")
    seen = []
    for direct in (False, True):
        root, env = _build(tmp_path / str(direct), base)
        if not h.WINDOWS:
            env.pop("MSYSTEM")
        del _Telegram.sent[:]
        outcome = _run("Notification", root, env, direct)
        seen.append((outcome, list(_Telegram.sent), _names(root)))

    assert len(seen[0][1]) == 1, "the wrapper route sent no ping, so there is nothing to compare"
    assert seen[1] == seen[0]


@needs_bash
@pytest.mark.skipif(not h.WINDOWS, reason="platform-sync goes direct only under Git Bash, which sets MSYSTEM")
def test_platform_sync_writes_the_same_config_by_either_route(tmp_path, monkeypatch):
    _only(monkeypatch, "platform-sync.sh")
    seen = []
    for direct in (False, True):
        root, env = _build(tmp_path / str(direct), "http://127.0.0.1:9")
        code, out, err = _run("SessionStart", root, env, direct)
        config = (root / ".crew" / "config.json").read_text(encoding="utf-8")
        seen.append((code, out, err, config))

    assert '"os": "windows-bash"' in seen[0][3], "the wrapper route detected nothing, so there is nothing to compare"
    assert seen[1] == seen[0]
