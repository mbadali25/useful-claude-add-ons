"""CLDDEV-335: the direct route for the session hooks, on every system.

`crew_hook.dispatch` runs `crew_notify.py entry`, `crew_platform.py` and
`crew_context_watch.py entry` without their shell wrappers. These hold that
notify and platform sync are not rerun once their python has started, that
context-watch's exit 2 blocks a fresh Stop and never a continuing one, that
anything else it says reaches its wrapper, that the exit code is the one the
wrapper would have given, and that both routes leave the same output, files and
messages. They also hold which rows are routed (`SESSION_DIRECT`) and what turns
the route off. Another system is asked for with `windows=`, never by a skip.
test_crew_hook_direct_handoff.py covers the two handoff hooks.
"""
import json
import os
import pathlib
import re
import shutil
import sys
import time

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_fixtures
import crew_hook
import crew_hook_harness as h
import test_context_watch_entry as cw
from review_fixtures import init_repo
from test_notify_port import _Telegram, _TOKEN, _base, _state  # noqa: F401  pylint: disable=unused-import

FAKE_BASH = "C:/fake/bash.exe"
ROWS = {"Notification": "notify.sh", "SessionStart": "platform-sync.sh"}
MODULES = {"notify.sh": "crew_notify.py", "platform-sync.sh": "crew_platform.py",
           "handoff-read.sh": "crew_handoff_read.py", "handoff-write.sh": "crew_handoff_write.py",
           "context-watch.sh": "crew_context_watch.py"}
EVENTS = {"notify.sh": "Notification", "platform-sync.sh": "SessionStart", "handoff-read.sh": "SessionStart",
          "handoff-write.sh": "PreCompact", "context-watch.sh": "Stop"}
WATCH = "context-watch.sh"
both_systems = pytest.mark.parametrize("windows", [True, False], ids=["windows", "posix"])
needs_bash = pytest.mark.skipif(crew_fixtures.resolve_bash() is None, reason="needs bash")


def _payload(event, **extra):
    return json.dumps({"hook_event_name": event, "session_id": "s-1", **extra}).encode()


def _result(code=0, out=b"", err=b"", error=""):
    return {"exit": None if error else code, "stdout": out, "stderr": err, "timed_out": False, "error": error,
            "pid": 1}


def _dispatch(monkeypatch, tmp_path, event, decide, env_extra=None, bash=FAKE_BASH, windows=True, raw=None,
              direct=None):
    """One dispatch with every child faked; returns (exit, stdout, stderr, calls, bash asks)."""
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
    env = {"CLAUDE_PROJECT_DIR": str(project), **({"MSYSTEM": "MINGW64"} if windows else {}), **(env_extra or {})}
    code, out, err = crew_hook.dispatch(event, "claude", _payload(event) if raw is None else raw,
                                        crew_hook.now_ms() + 30000, env, str(project), windows=windows,
                                        resolve_bash=resolver, resolve_pwsh=lambda: (None, ""),
                                        armed_fn=lambda _root: True, direct=direct, stop_state=str(tmp_path))
    return code, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"), calls, asked


def _module_calls(calls, module):
    return [c for c in calls if any(os.path.basename(str(a)) == module for a in c["argv"])]


def _wrapper_calls(calls, script):
    return [c for c in calls if any(os.path.basename(str(a)) == script for a in c["argv"])]


@both_systems
def test_a_notification_starts_python_only_and_needs_no_git_bash(windows, monkeypatch, tmp_path):
    code, _, _, calls, asked = _dispatch(monkeypatch, tmp_path, "Notification", lambda _argv: _result(), bash=None,
                                         windows=windows)

    assert code == 0 and asked == [] and len(calls) == 1
    assert calls[0]["argv"][0] == sys.executable
    assert [os.path.basename(calls[0]["argv"][1])] + calls[0]["argv"][2:] == ["crew_notify.py", "entry", "hook"]
    assert calls[0]["cwd"] == str(tmp_path / "project")
    assert calls[0]["raw"] == _payload("Notification")


@both_systems
@pytest.mark.parametrize("code", [1, 2, 3, 127, 137])
def test_a_notify_python_that_fails_is_exit_0_and_is_never_run_twice(code, windows, monkeypatch, tmp_path):
    got, _, err, calls, asked = _dispatch(monkeypatch, tmp_path, "Notification",
                                          lambda _argv: _result(code, err=b"notify said this\n"), windows=windows)

    assert got == 0 and asked == [] and len(calls) == 1
    assert "notify said this" in err and "without a decision" not in err


@both_systems
@pytest.mark.parametrize("code", [1, 3, 137])
def test_a_platform_sync_that_fails_is_reported_as_the_wrapper_reported_it_and_not_rerun(
        code, windows, monkeypatch, tmp_path):
    def decide(argv):
        failing = any(os.path.basename(str(a)) == "crew_platform.py" for a in argv)
        return _result(code, err=b"platform said this\n") if failing else _result()

    got, _, err, calls, _ = _dispatch(monkeypatch, tmp_path, "SessionStart", decide, windows=windows)

    assert got == 0 and len(_module_calls(calls, "crew_platform.py")) == 1
    assert _wrapper_calls(calls, "platform-sync.sh") == []
    assert f"platform-sync.sh exited {code} without a decision" in err and "platform said this" in err


@both_systems
@pytest.mark.parametrize("event", sorted(ROWS))
def test_a_launch_that_fails_runs_the_wrapper(event, windows, monkeypatch, tmp_path):
    script = ROWS[event]

    def decide(argv):
        if argv[0] == sys.executable and os.path.basename(argv[1]) == MODULES[script]:
            return _result(error="could not start python: [WinError 5]")
        return _result()

    got, _, _, calls, asked = _dispatch(monkeypatch, tmp_path, event, decide, windows=windows)

    assert got == 0 and asked == ([True] if windows else []) and len(_wrapper_calls(calls, script)) == 1


def test_platform_sync_without_msystem_on_windows_is_left_to_the_wrapper(monkeypatch, tmp_path):
    _, _, _, calls, _ = _dispatch(monkeypatch, tmp_path, "SessionStart", lambda _argv: _result(),
                                  env_extra={"MSYSTEM": ""})

    assert _module_calls(calls, "crew_platform.py") == []
    assert len(_wrapper_calls(calls, "platform-sync.sh")) == 1


def test_a_project_directory_notify_cannot_enter_is_left_to_the_wrapper(tmp_path):
    env = {"CLAUDE_PROJECT_DIR": str(tmp_path / "gone")}

    assert crew_hook.direct_plan(["notify.sh", "hook"], {}, b"{}", env, h.SCRIPTS) is None


# --- which rows are routed, and what turns the route off -----------------------------------------

def test_the_session_rows_are_exactly_these_five_and_none_is_a_guard():
    assert crew_hook.SESSION_DIRECT == set(MODULES)
    rows = [row for row in crew_hook.TABLE if row.script in crew_hook.SESSION_DIRECT]
    assert len(rows) == 5 and not any(row.guard for row in rows)
    assert crew_hook.SESSION_DIRECT <= set(crew_hook.DIRECT)


@both_systems
@pytest.mark.parametrize("script", sorted(MODULES))
def test_a_session_hook_goes_direct_on_every_system(script, windows, monkeypatch, tmp_path):
    code, _, _, calls, _ = _dispatch(monkeypatch, tmp_path, EVENTS[script], lambda _argv: _result(), windows=windows)

    assert code == 0
    assert len(_module_calls(calls, MODULES[script])) == 1 and _wrapper_calls(calls, script) == []


def test_off_windows_every_other_row_of_those_events_keeps_its_wrapper(monkeypatch, tmp_path):
    for event, others in (("SessionStart", ["crew-context.sh"]), ("Stop", ["completion-audit.sh", "verify-gate.sh"])):
        calls = _dispatch(monkeypatch, tmp_path, event, lambda _argv: _result(), windows=False)[3]

        ran = sorted(os.path.basename(str(a)) for c in calls for a in c["argv"] if str(a).endswith(".sh"))
        assert ran == others
        assert all(c["argv"][0] == "bash" for c in calls if any(str(a).endswith(".sh") for a in c["argv"]))


@both_systems
@pytest.mark.parametrize("script", sorted(MODULES))
@pytest.mark.parametrize("off", [{"env_extra": {"CREW_HOOK_DIRECT": "0"}}, {"direct": False}],
                         ids=["variable", "argument"])
def test_a_session_hook_keeps_its_wrapper_when_the_route_is_off(off, script, windows, monkeypatch, tmp_path):
    calls = _dispatch(monkeypatch, tmp_path, EVENTS[script], lambda _argv: _result(), windows=windows, **off)[3]

    assert len(_wrapper_calls(calls, script)) == 1 and _module_calls(calls, MODULES[script]) == []


@both_systems
@pytest.mark.parametrize("script", sorted(MODULES))
def test_an_explicit_direct_wins_over_the_variable(script, windows, monkeypatch, tmp_path):
    calls = _dispatch(monkeypatch, tmp_path, EVENTS[script], lambda _argv: _result(), windows=windows, direct=True,
                      env_extra={"CREW_HOOK_DIRECT": "0"})[3]

    assert len(_module_calls(calls, MODULES[script])) == 1 and _wrapper_calls(calls, script) == []


@both_systems
@pytest.mark.parametrize("script", sorted(MODULES))
def test_a_python_older_than_3_8_leaves_a_session_hook_to_its_wrapper(script, windows, monkeypatch, tmp_path):
    monkeypatch.setattr(crew_hook, "_SESSION_PYTHON", False)

    calls = _dispatch(monkeypatch, tmp_path, EVENTS[script], lambda _argv: _result(), windows=windows)[3]

    assert len(_wrapper_calls(calls, script)) == 1 and _module_calls(calls, MODULES[script]) == []


_TOOL = json.dumps({"hook_event_name": "PreToolUse", "tool_name": "Write", "tool_input": {"file_path": "a"}}).encode()


@both_systems
def test_a_python_older_than_3_8_changes_no_guards_route(windows, monkeypatch, tmp_path):
    monkeypatch.setattr(crew_hook, "_SESSION_PYTHON", False)

    calls = _dispatch(monkeypatch, tmp_path, "PreToolUse", lambda _argv: _result(), windows=windows, raw=_TOOL)[3]

    assert len(_module_calls(calls, "scope_guard.py")) == (1 if windows else 0)
    assert len(_wrapper_calls(calls, "scope-guard.sh")) == (0 if windows else 1)


def test_a_guard_put_in_the_session_set_by_mistake_still_runs_its_wrapper_off_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(crew_hook, "SESSION_DIRECT", crew_hook.SESSION_DIRECT | {"scope-guard.sh"})

    calls = _dispatch(monkeypatch, tmp_path, "PreToolUse", lambda _argv: _result(), windows=False, raw=_TOOL)[3]

    assert len(_wrapper_calls(calls, "scope-guard.sh")) == 1 and _module_calls(calls, "scope_guard.py") == []


# --- context-watch: how its exit is read ----------------------------------------------------------

# A Stop the dispatcher reads as continuing. Only the first two are spellings the wrapper itself knows.
CONTINUING = {
    "space": b'{"session_id":"s-1","stop_hook_active": true}',
    "nospace": b'{"session_id":"s-1","stop_hook_active":true}',
    "space-before-colon": b'{"session_id":"s-1","stop_hook_active" : true}',
    "tab": b'{"session_id":"s-1","stop_hook_active":\ttrue}',
    "newline": b'{"session_id":"s-1","stop_hook_active":\ntrue}',
}
continuing = pytest.mark.parametrize("raw", list(CONTINUING.values()), ids=list(CONTINUING))
ASKED = b"You are at roughly 90% of the context budget.\n"


def _named(argv, name):
    return any(os.path.basename(str(a)) == name for a in argv)


def _answers(**by_script):
    """decide() for `_dispatch`: `module=` answers context-watch's python, `wrapper=` its .sh, `gate=` verify-gate."""
    names = {"module": MODULES[WATCH], "wrapper": WATCH, "gate": "verify-gate.sh"}

    def decide(argv):
        for key, answer in by_script.items():
            if _named(argv, names[key]):
                return dict(answer)
        return _result()
    return decide


@both_systems
def test_context_watch_starts_its_module_as_its_wrapper_did(windows, monkeypatch, tmp_path):
    code, _, _, calls, _ = _dispatch(monkeypatch, tmp_path, "Stop", _answers(), windows=windows)

    [call] = _module_calls(calls, MODULES[WATCH])
    assert code == 0 and _wrapper_calls(calls, WATCH) == []
    assert call["argv"] == [sys.executable, "-I", "-X", "utf8", os.path.join(h.SCRIPTS, MODULES[WATCH]), "entry"]
    assert call["raw"] == _payload("Stop") and call["cwd"] is None


@both_systems
def test_exit_2_from_context_watch_blocks_a_fresh_stop_and_starts_no_wrapper(windows, monkeypatch, tmp_path):
    code, _, err, calls, _ = _dispatch(monkeypatch, tmp_path, "Stop", _answers(module=_result(2, err=ASKED)),
                                       windows=windows)

    assert code == 2 and err == ASKED.decode()
    assert len(_module_calls(calls, MODULES[WATCH])) == 1 and _wrapper_calls(calls, WATCH) == []


@both_systems
@continuing
@pytest.mark.parametrize("wrapper", [0, 2])
def test_a_continuing_stop_is_never_blocked_by_context_watch(wrapper, raw, windows, monkeypatch, tmp_path):
    decide = _answers(module=_result(2, err=b"STALE\n"), wrapper=_result(wrapper, err=b"the wrapper said this\n"))

    code, _, err, calls, _ = _dispatch(monkeypatch, tmp_path, "Stop", decide, windows=windows, raw=raw)

    assert code == 0 and len(_wrapper_calls(calls, WATCH)) == 1
    assert "the wrapper said this" in err and "STALE" not in err
    assert ("does not block a continuing Stop" in err) == (wrapper == 2)


@both_systems
@continuing
def test_the_wrappers_exit_2_on_a_continuing_stop_is_a_note_with_the_route_off_too(
        raw, windows, monkeypatch, tmp_path):
    code, _, err, calls, _ = _dispatch(monkeypatch, tmp_path, "Stop", _answers(wrapper=_result(2, err=ASKED)),
                                       windows=windows, raw=raw, env_extra={"CREW_HOOK_DIRECT": "0"})

    assert code == 0 and "does not block a continuing Stop" in err
    assert _module_calls(calls, MODULES[WATCH]) == []


@both_systems
def test_the_wrappers_exit_2_still_blocks_a_fresh_stop(windows, monkeypatch, tmp_path):
    for extra in ({"CREW_HOOK_DIRECT": "0"}, {}):
        decide = _answers(module=_result(1), wrapper=_result(2, err=ASKED))
        code, _, err, _, _ = _dispatch(monkeypatch, tmp_path, "Stop", decide, windows=windows, env_extra=extra)

        assert code == 2 and err == ASKED.decode()


@both_systems
@continuing
def test_verify_gates_exit_2_still_blocks_when_context_watchs_is_a_note(raw, windows, monkeypatch, tmp_path):
    decide = _answers(module=_result(2), wrapper=_result(2, err=ASKED), gate=_result(2, err=b"VERIFY GATE: red\n"))

    code, _, err, _, _ = _dispatch(monkeypatch, tmp_path, "Stop", decide, windows=windows, raw=raw)

    assert code == 2 and "VERIFY GATE: red" in err


@both_systems
@pytest.mark.parametrize("failure", [_result(1), _result(49), _result(127), _result(137), _result(-9),
                                     _result(error="could not start python: [WinError 5]")],
                         ids=["1", "49", "127", "137", "signal", "launch"])
def test_a_context_watch_that_gave_no_answer_runs_the_wrapper(failure, windows, monkeypatch, tmp_path):
    code, _, err, calls, _ = _dispatch(monkeypatch, tmp_path, "Stop",
                                       _answers(module=dict(failure, stderr=b"STALE\n")), windows=windows)

    assert code == 0 and "STALE" not in err and len(_wrapper_calls(calls, WATCH)) == 1


@both_systems
def test_a_context_watch_that_times_out_is_a_note_and_is_not_rerun(windows, monkeypatch, tmp_path):
    decide = _answers(module=dict(_result(), exit=None, timed_out=True))

    code, _, err, calls, _ = _dispatch(monkeypatch, tmp_path, "Stop", decide, windows=windows)

    assert code == 0 and "context-watch.sh timed out" in err and _wrapper_calls(calls, WATCH) == []


@both_systems
def test_a_context_watch_that_fails_with_no_time_left_is_a_note_and_not_a_block(windows, monkeypatch, tmp_path):
    """The wrapper gets a fresh 20 s of what is left of the whole dispatch, so only the dispatch deadline ends it."""
    late = {"by": 0.0}

    class Clock:
        monotonic = staticmethod(lambda: time.monotonic() + late["by"])
        time = staticmethod(time.time)

    def decide(argv):
        assert _named(argv, MODULES[WATCH]), argv
        late["by"] = 3600.0
        return _result(1)

    monkeypatch.setattr(crew_hook, "TABLE", tuple(row for row in crew_hook.TABLE if row.script == WATCH))
    monkeypatch.setattr(crew_hook, "time", Clock)

    code, _, err, calls, _ = _dispatch(monkeypatch, tmp_path, "Stop", decide, windows=windows)

    assert code == 0 and "the dispatch deadline had passed" in err and len(calls) == 1


def _unreadable(monkeypatch, module):
    """`module` is there and cannot be opened. Faked: chmod stops neither Windows nor root."""
    def refuse(path, *args, **kwargs):
        if os.path.basename(str(path)) == module:
            raise PermissionError(13, "Permission denied", str(path))
        return open(path, *args, **kwargs)  # pylint: disable=unspecified-encoding,consider-using-with

    monkeypatch.setattr(crew_hook, "open", refuse, raising=False)


@both_systems
def test_a_context_watch_module_that_cannot_be_opened_is_left_to_the_wrapper(windows, monkeypatch, tmp_path):
    """Python answers 2 when it cannot open its script, which would read as a block on every fresh Stop."""
    _unreadable(monkeypatch, MODULES[WATCH])

    code, _, _, calls, _ = _dispatch(monkeypatch, tmp_path, "Stop", _answers(module=_result(2)), windows=windows)

    assert code == 0 and len(_wrapper_calls(calls, WATCH)) == 1 and _module_calls(calls, MODULES[WATCH]) == []


def test_a_guard_module_that_cannot_be_opened_keeps_its_route(monkeypatch, tmp_path):
    _unreadable(monkeypatch, "scope_guard.py")

    calls = _dispatch(monkeypatch, tmp_path, "PreToolUse", lambda _argv: _result(), raw=_TOOL)[3]

    assert len(_module_calls(calls, "scope_guard.py")) == 1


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
    ran = []

    def child(argv, raw, timeout, env, cwd=None):
        hit = names & {os.path.basename(str(a)) for a in argv}
        if hit:
            ran.extend(hit)
            return real(argv, raw, timeout, env, cwd=cwd)
        return _result()

    monkeypatch.setattr(crew_hook, "run_child", child)
    return ran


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
def test_platform_sync_writes_the_same_config_by_either_route(tmp_path, monkeypatch):
    _only(monkeypatch, "platform-sync.sh")
    seen = []
    for direct in (False, True):
        root, env = _build(tmp_path / str(direct), "http://127.0.0.1:9")
        code, out, err = _run("SessionStart", root, env, direct)
        config = (root / ".crew" / "config.json").read_text(encoding="utf-8")
        seen.append((code, out, err, config))

    here = {"win32": "windows-bash", "darwin": "macos"}.get(sys.platform, "linux")
    assert f'"os": "{here}"' in seen[0][3], "the wrapper route detected nothing, so there is nothing to compare"
    assert seen[1] == seen[0]


# --- context-watch, both routes really run --------------------------------------------------------

# auto-clear's sender, replaced: one line per call, so a second ask shows
_SENDER = """import json
with open(".crew/asked", "a", encoding="utf-8") as out:
    out.write("asked\\n")
print(json.dumps({"systemMessage": "note"}))
"""
# Where a run is made to fail, once: as the request is worked out, and as it is said.
_FAILS = {"working-it-out": '    message = autocycle("wrapup-message"', "saying-it": "        say(text)\n"}


def _watched(base, case="over"):
    """(repo root, scripts copy, env, payload) for one of test_context_watch_entry's CASES."""
    repo, payload, files = cw.CASES[case]
    root = cw._repo(base, **repo)  # pylint: disable=protected-access
    cw._arrange(files)(root)  # pylint: disable=protected-access
    scripts = cw._scripts(base, _SENDER)  # pylint: disable=protected-access
    env = cw._env(base, root)  # pylint: disable=protected-access
    return root, scripts, env, cw._payload(root, **payload)  # pylint: disable=protected-access


def _stop(root, scripts, env, raw, direct):
    bash = crew_fixtures.resolve_bash()
    code, out, err = crew_hook.dispatch(
        "Stop", "claude", raw, crew_hook.now_ms() + 120000, env, str(root), windows=h.WINDOWS, direct=direct,
        scripts=str(scripts), resolve_bash=lambda strict=True: (bash, ""), resolve_pwsh=lambda: (None, ""),
        stop_state=str(root.parent))
    state = cw._state(root)  # pylint: disable=protected-access
    asked = state.pop("asked", b"").count(b"asked")
    return code, out.replace(b"\r\n", b"\n"), err.replace(b"\r\n", b"\n"), asked, state


@needs_bash
@pytest.mark.parametrize("case", sorted(cw.CASES))
def test_a_stop_leaves_the_same_result_by_either_route_and_asks_auto_clear_once(case, tmp_path, monkeypatch):
    ran = _only(monkeypatch, WATCH)
    seen = []
    for direct in (False, True):
        del ran[:]
        root, scripts, env, raw = _watched(tmp_path / str(direct), case)
        seen.append(_stop(root, scripts, env, raw, direct))
        assert ran == [MODULES[WATCH] if direct else WATCH]

    assert seen[1] == seen[0]
    assert seen[1][0] == (2 if case == "over" else 0)
    assert seen[1][3] == (1 if case in ("asked-already", "continuation") else 0)


def _fails_once(base, where, armed, how='raise RuntimeError("planted")'):
    """A watcher whose first run fails at `where`; every later run of the same file is whole."""
    root, scripts, env, raw = _watched(base)
    module = scripts / MODULES[WATCH]
    text = module.read_text(encoding="utf-8")
    line = _FAILS[where]
    assert text.count(line) == 1
    pad = line[:len(line) - len(line.lstrip())]
    planted = (f'{pad}if not os.path.exists("../failed-once"):\n'
               f'{pad}    open("../failed-once", "w").close()\n'
               f"{pad}    {how}\n")
    module.write_text(text.replace(line, planted + line), encoding="utf-8", newline="\n")
    if armed:
        machine = base / "home" / ".claude" / "crew"
        machine.mkdir(parents=True)
        (machine / "config.json").write_text(
            '{"context": {"autoClear": {"enabled": true, "wrapUp": true}}}', encoding="utf-8")
    return root, scripts, env, raw


@needs_bash
@pytest.mark.parametrize("armed", [False, True], ids=["wrap-up-off", "wrap-up-armed"])
@pytest.mark.parametrize("where", sorted(_FAILS))
def test_a_failed_run_does_not_lose_the_handoff_request(where, armed, tmp_path, monkeypatch):
    """The marker says "already asked". A run that wrote it and then failed used to leave it behind, so the wrapper
    asked for nothing and handed over to auto-clear. Now the wrapper's run asks, in the same Stop (CLDDEV-338)."""
    ran = _only(monkeypatch, WATCH)

    code, _, err, asked, state = _stop(*_fails_once(tmp_path, where, armed), True)

    assert ran == [MODULES[WATCH], WATCH] and (tmp_path / cw.ODD / "failed-once").exists()
    assert (code, asked, cw.MARKER in state) == (2, 0, True), err
    assert (b"crew wrap-up (context.autoClear.wrapUp)" if armed else b"of the context budget") in err


@needs_bash
def test_a_run_killed_while_it_works_out_the_request_asks_on_the_next_stop(tmp_path, monkeypatch):
    """A killed process cannot give a claim back and a timeout is never rerun, so the marker is written only once
    the slow part, the request's text, is ready."""
    ran = _only(monkeypatch, WATCH)
    real = crew_hook.run_child
    killed = []

    def run_child(argv, raw, timeout, env, cwd=None):
        res = real(argv, raw, timeout, env, cwd=cwd)
        if res["exit"] == 9:
            killed.append(argv)
            return dict(res, exit=None, timed_out=True)
        return res

    monkeypatch.setattr(crew_hook, "run_child", run_child)
    watched = _fails_once(tmp_path, "working-it-out", False, how="os._exit(9)")

    code, _, err, asked, state = _stop(*watched, True)

    assert len(killed) == 1 and code == 0 and b"context-watch.sh timed out" in err
    assert ran == [MODULES[WATCH]] and cw.MARKER not in state and asked == 0

    code, _, err, asked, state = _stop(*watched, True)

    assert (code, asked, cw.MARKER in state) == (2, 0, True) and b"of the context budget" in err
