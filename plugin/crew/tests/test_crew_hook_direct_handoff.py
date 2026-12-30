"""CLDDEV-335: the direct route for the two handoff hooks.

`crew_hook.dispatch` runs `crew_handoff_read.py` and `crew_handoff_write.py`
without their Git Bash wrappers on Windows. These hold that the module is
believed only on exit 0, that anything else reaches the wrapper and so its
no-python shell route, and that both routes leave the same output and files.
The route is forced with `direct=`, so the comparison runs on Windows and Linux.
The repo path holds a space, an apostrophe and a non-ASCII letter.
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

FAKE_BASH = "C:/fake/bash.exe"
ROWS = {"SessionStart": ("handoff-read.sh", "crew_handoff_read.py"),
        "PreCompact": ("handoff-write.sh", "crew_handoff_write.py")}
ODD = "a b o'neil caf\u00e9"
needs_tools = pytest.mark.skipif(crew_fixtures.resolve_bash() is None or shutil.which("git") is None,
                                 reason="needs bash and git: the routes were NOT compared")


def _result(code=0, error=""):
    return {"exit": None if error else code, "stdout": b"", "stderr": b"", "timed_out": False, "error": error,
            "pid": 1}


def _faked(monkeypatch, tmp_path, event, decide=lambda _argv: _result(), env_extra=None, bash=FAKE_BASH):
    """One Windows dispatch with every child faked; returns (exit, calls, bash asks)."""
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
    raw = json.dumps({"hook_event_name": event, "session_id": "s-1"}).encode()
    code = crew_hook.dispatch(event, "claude", raw, crew_hook.now_ms() + 30000, env, str(project), windows=True,
                              resolve_bash=resolver, resolve_pwsh=lambda: (None, ""),
                              armed_fn=lambda _root: True)[0]
    return code, calls, asked


def _named(calls, name):
    return [c for c in calls if any(os.path.basename(str(a)) == name for a in c["argv"])]


@pytest.mark.parametrize("event", sorted(ROWS))
def test_a_handoff_hook_on_windows_starts_its_module_as_its_wrapper_did(event, monkeypatch, tmp_path):
    script, module = ROWS[event]

    code, calls, _ = _faked(monkeypatch, tmp_path, event)

    assert code == 0 and _named(calls, script) == []
    [call] = _named(calls, module)
    assert call["argv"] == [sys.executable, "-I", "-X", "utf8", os.path.join(h.SCRIPTS, module)]
    assert call["cwd"] is None


def test_a_compaction_on_windows_needs_no_git_bash(monkeypatch, tmp_path):
    code, calls, asked = _faked(monkeypatch, tmp_path, "PreCompact", bash=None)

    assert code == 0 and asked == [] and len(calls) == 1


@pytest.mark.parametrize("event", sorted(ROWS))
@pytest.mark.parametrize("failure", [_result(1), _result(2), _result(49), _result(127),
                                     _result(error="could not start python: [WinError 5]")],
                         ids=["1", "2", "49", "127", "launch"])
def test_a_module_that_did_not_run_through_reaches_the_wrapper(event, failure, monkeypatch, tmp_path):
    script, module = ROWS[event]

    def decide(argv):
        return failure if any(os.path.basename(str(a)) == module for a in argv) else _result()

    code, calls, asked = _faked(monkeypatch, tmp_path, event, decide)

    assert code == 0 and asked == [True]
    [wrapper] = _named(calls, script)
    assert wrapper["argv"][0] == FAKE_BASH


@pytest.mark.parametrize("event", sorted(ROWS))
def test_crew_hook_direct_zero_keeps_the_handoff_wrapper(event, monkeypatch, tmp_path):
    script, module = ROWS[event]

    _, calls, _ = _faked(monkeypatch, tmp_path, event, env_extra={"CREW_HOOK_DIRECT": "0"})

    assert len(_named(calls, script)) == 1 and _named(calls, module) == []


# --- both routes, really run --------------------------------------------------------------------

def _build(parent):
    parent.mkdir()
    root = pathlib.Path(init_repo(parent / ODD))
    crew = root / ".crew"
    crew.mkdir()
    (crew / "config.json").write_text("{}", encoding="utf-8")
    for name in (".handoff-requested-s-1", ".autoclear-sent-s-1", ".wrapup-escalated-s-1",
                 ".handoff-requested-other", ".deploy-in-flight"):
        (crew / name).write_text("x", encoding="utf-8")
    transcript = parent / "trans cript's \u00e9.jsonl"
    transcript.write_bytes(b'{"type":"user"}\n')
    home = parent / "home"
    (home / ".claude").mkdir(parents=True)
    env = dict(crew_fixtures.isolated_home_env(home), CLAUDE_PROJECT_DIR=str(root), PYTHONDONTWRITEBYTECODE="1",
               PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    return root, transcript, env


def _only(monkeypatch, event):
    """The event's other rows are answered without running: only the handoff row is compared."""
    real = crew_hook.run_child
    names = set(ROWS[event])
    ran = []

    def child(argv, raw, timeout, env, cwd=None):
        hit = names & {os.path.basename(str(a)) for a in argv}
        if hit:
            ran.extend(hit)
            return real(argv, raw, timeout, env, cwd=cwd)
        return _result()

    monkeypatch.setattr(crew_hook, "run_child", child)
    return ran


def _state(root):
    """Every file under .crew/ and .work/, with the times and hashes in names and text blanked."""
    found = {}
    for top in (".crew", ".work"):
        for path in sorted((root / top).rglob("*")):
            if not path.is_file():
                continue
            name = re.sub(r"\d{8}-\d{6}", "STAMP", path.relative_to(root).as_posix())
            text = path.read_bytes() if path.name in ("HANDOFF.md",) or path.suffix == ".jsonl" else b""
            text = re.sub(rb"head: [0-9a-f]+", b"head: SHA", text.replace(b"\r\n", b"\n"))  # the builds differ
            text = re.sub(rb"\d{8}-\d{6}", b"STAMP", text)  # the skeleton lists the transcript copy
            found[name] = re.sub(rb"\d{4}-\d\d-\d\dT[\d:]+Z", b"TIME", text)
    return found


def _run(event, root, transcript, env, direct, scripts=h.SCRIPTS):
    bash = crew_fixtures.resolve_bash()
    raw = json.dumps({"hook_event_name": event, "session_id": "s-1", "cwd": str(root), "trigger": "manual",
                      "source": "startup", "transcript_path": str(transcript)}, ensure_ascii=False).encode("utf-8")
    code, out, err = crew_hook.dispatch(
        event, "claude", raw, crew_hook.now_ms() + 120000, env, str(root), windows=h.WINDOWS, direct=direct,
        scripts=scripts, resolve_bash=lambda strict=True: (bash, ""), resolve_pwsh=lambda: (None, ""))
    return code, out.replace(b"\r\n", b"\n"), err.replace(b"\r\n", b"\n")


@needs_tools
@pytest.mark.parametrize("event", sorted(ROWS))
def test_both_routes_leave_the_same_output_and_files(event, tmp_path, monkeypatch):
    ran = _only(monkeypatch, event)
    seen = []
    for direct in (False, True):
        root, transcript, env = _build(tmp_path / str(direct))
        del ran[:]
        outcome = _run(event, root, transcript, env, direct)
        assert ran == [ROWS[event][1 if direct else 0]]
        seen.append((outcome, _state(root)))

    assert seen[1] == seen[0]
    if event == "SessionStart":
        assert ".crew/.handoff-requested-s-1" not in seen[1][1] and ".crew/.handoff-requested-other" in seen[1][1]
    else:
        assert ".work/HANDOFF.md" in seen[1][1] and ".crew/transcripts/STAMP-manual.jsonl" in seen[1][1]


@needs_tools
def test_a_handoff_module_that_dies_still_leaves_a_handoff_by_the_shell_route(tmp_path, monkeypatch):
    """The real wrapper and its own route, from a copy of the scripts whose writer exits 1."""
    scripts = tmp_path / "scripts"
    shutil.copytree(h.SCRIPTS, scripts, ignore=shutil.ignore_patterns("__pycache__", "_test"))
    (scripts / "crew_handoff_write.py").write_text("raise SystemExit(1)\n", encoding="utf-8")
    ran = _only(monkeypatch, "PreCompact")
    root, transcript, env = _build(tmp_path / "run")

    code = _run("PreCompact", root, transcript, env, True, scripts=str(scripts))[0]

    assert code == 0 and ran == ["crew_handoff_write.py", "handoff-write.sh"]
    state = _state(root)
    assert ".work/HANDOFF.md" in state and ".crew/transcripts/STAMP-manual.jsonl" in state
