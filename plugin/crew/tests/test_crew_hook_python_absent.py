"""CLDDEV-338: the launchers allow, and ask for Python, only when no Python is installed.

Not installed means: no file named like a Python on PATH or in a standard install directory, or nothing but
the Windows Store placeholder. Every installed Python that fails is judged as it was before, so the cases here
that matter most are the refusals. The tests run a copy of the launcher whose standard directories are named by
the test, because the host running them has Python in one of the real ones.
"""
import json
import os

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_hook_harness as h
import record_golden_hooks as rgh
import test_crew_hook_faults as faults

REQUIRED = "crew: Python 3.8 or later is required and none is installed"
CONTEXT_EVENTS = ("SessionStart", "UserPromptSubmit", "SubagentStart")
EVENTS = ("PreToolUse", "UserPromptSubmit", "Stop", "SessionStart", "PostToolUse", "SubagentStart", "PreCompact",
          "Notification")
FLAVOURS = (pytest.param("sh", marks=pytest.mark.skipif(h.BASH is None, reason="no bash - crew-hook.sh was NOT run")),
            pytest.param("ps1", marks=h.needs_pwsh))
# refused by role-write-guard.sh's own fallback and by both launchers in an armed repo when python cannot be used
RESTRICTED_WRITE = {"hook_event_name": "PreToolUse", "tool_name": "Write", "agent_type": "crew:reviewer",
                    "session_id": "s-1", "tool_input": {"file_path": "x.py", "content": "x"}}


def _path(tmp_path):
    """The tools and no python. Git for Windows keeps python out of its own directories."""
    if not h.WINDOWS:
        return rgh.no_python_path(str(tmp_path))
    if h.BASH is None:
        return ""
    bin_dir = os.path.dirname(h.BASH)
    return os.pathsep.join([bin_dir, os.path.join(os.path.dirname(bin_dir), "usr", "bin")])


def _copied(tmp_path):
    """With forward slashes to the end, as the hook command names it: the launcher finds its directory by them."""
    return faults._copy_scripts(tmp_path).replace("\\", "/") + "/"  # pylint: disable=protected-access


def _launch(flavour, scripts, event, payload, root, home, path=None):
    root_env = {"CLAUDE_PLUGIN_ROOT": scripts.removesuffix("/hooks/scripts/")}
    return faults._run(flavour, scripts, event, json.dumps(payload).encode(),  # pylint: disable=protected-access
                       root, home, root_env, path=path)


def _scripts(tmp_path, *places):
    """A copy of the hook scripts whose standard install directories are `places`."""
    scripts = _copied(tmp_path)
    shown = [str(p).replace("\\", "/") for p in places]
    quoted = " ".join(f'"{p}"' for p in shown)
    faults._edit(scripts, "crew-hook.sh", "# END CREW_PY_ABSENT\n",  # pylint: disable=protected-access
                 f"crew_py_places() {{ CREW_PY_PLACES=({quoted}); }}\n# END CREW_PY_ABSENT\n")
    listed = "; ".join(f"'{p}'" for p in shown)
    faults._edit(scripts, "crew-hook.ps1", "$py = Resolve-CrewPython\n",  # pylint: disable=protected-access
                 f"function Get-CrewPythonPlace {{ {listed} }}\n$py = Resolve-CrewPython\n")
    return scripts


def _run(flavour, scripts, tmp_path, *, event="PreToolUse", payload=None, config="own", first=()):
    root, home = faults._repo(tmp_path, config)  # pylint: disable=protected-access
    payload = payload or {"hook_event_name": event, "session_id": "s-1"}
    path = os.pathsep.join([*map(str, first), _path(tmp_path)])
    return _launch(flavour, scripts, event, payload, root, home, path)


def _assert_asks(event, got):
    code, out, err = got
    assert code == 0, (code, err)
    answer = json.loads(out)
    text = answer.pop("systemMessage")
    assert text.startswith(REQUIRED) and "Install it now with" in text and "| sh" not in text, text
    want = {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}} \
        if event in CONTEXT_EVENTS else {}
    assert answer == want


def _assert_refused(got):
    code, out, err = got
    assert code == 2, (code, out, err)
    assert REQUIRED not in out + err and err.strip() and "is missing" not in err, (out, err)


def _program(folder, name, sh_body, status):
    """A program named `name`: a shell script, and on Windows a .cmd beside it for PowerShell."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(sh_body, encoding="utf-8", newline="\n")
    (folder / name).chmod(0o755)
    if h.WINDOWS:
        (folder / f"{name}.cmd").write_text(f"@echo off\nexit /b {status}\n", encoding="utf-8")
    return folder


def _placeholder(tmp_path):
    """The Store's app alias: a link to AppInstallerPythonRedirector.exe under a WindowsApps directory."""
    store = _program(tmp_path / "Program Files" / "WindowsApps" / "Microsoft.DesktopAppInstaller",
                     "AppInstallerPythonRedirector.exe", "#!/bin/sh\nexit 49\n", 49)
    apps = tmp_path / "Microsoft" / "WindowsApps"
    apps.mkdir(parents=True)
    for name in ("python", "python3"):
        try:
            os.symlink(store / "AppInstallerPythonRedirector.exe", apps / (f"{name}.exe" if h.WINDOWS else name))
        except OSError as exc:
            pytest.skip(f"this Windows account may not create symbolic links: {exc}")
    return apps


@pytest.mark.parametrize("config", ["own", "none"])
@pytest.mark.parametrize("event", EVENTS)
@pytest.mark.parametrize("flavour", FLAVOURS)
def test_with_no_python_installed_every_event_is_allowed_and_python_is_asked_for(flavour, event, config, tmp_path):
    payload = RESTRICTED_WRITE if event == "PreToolUse" else None

    got = _run(flavour, _scripts(tmp_path, tmp_path / "nowhere"), tmp_path, event=event, payload=payload,
               config=config)

    _assert_asks(event, got)


@pytest.mark.parametrize("where", ["on-path", "standard-place"])
@pytest.mark.parametrize("flavour", FLAVOURS)
def test_the_store_placeholder_alone_is_no_python(flavour, where, tmp_path):
    apps = _placeholder(tmp_path)

    got = _run(flavour, _scripts(tmp_path, apps), tmp_path, payload=RESTRICTED_WRITE,
               first=[apps] if where == "on-path" else [])

    _assert_asks("PreToolUse", got)


INSTALLED = {
    "exits-1": ("python3", "#!/bin/sh\nexit 1\n", 1),
    "exits-103": ("python3", "#!/bin/sh\nexit 103\n", 103),
    "exits-127": ("python3", "#!/bin/sh\nexit 127\n", 127),
    "answers-like-the-store-stub": ("python3", "#!/bin/sh\nexit 49\n", 9009),
    "too-old": ("python", "#!/bin/sh\nexit 72\n", 72),
    "interpreter-gone": ("python3", "#!/no/such/interpreter\n", 1),
    "only-a-versioned-name": ("python3.14", "#!/bin/sh\nexit 1\n", 1),
    "only-the-launcher": ("py", "#!/bin/sh\nexit 1\n", 1),
}


@pytest.mark.parametrize("state", sorted(INSTALLED))
@pytest.mark.parametrize("flavour", FLAVOURS)
def test_an_installed_python_that_does_not_work_is_still_a_refusal(flavour, state, tmp_path):
    name, body, status = INSTALLED[state]
    bad = _program(tmp_path / "bad", name, body, status)

    _assert_refused(_run(flavour, _scripts(tmp_path, tmp_path / "nowhere"), tmp_path, payload=RESTRICTED_WRITE,
                         first=[bad]))


@pytest.mark.parametrize("flavour", FLAVOURS)
def test_an_installed_python_behind_the_placeholder_is_still_a_refusal(flavour, tmp_path):
    apps = _placeholder(tmp_path)
    bad = _program(tmp_path / "bad", "python3", "#!/bin/sh\nexit 1\n", 1)

    _assert_refused(_run(flavour, _scripts(tmp_path, tmp_path / "nowhere"), tmp_path, payload=RESTRICTED_WRITE,
                         first=[apps, bad]))


@pytest.mark.parametrize("flavour", FLAVOURS)
def test_a_program_in_windowsapps_that_is_not_the_placeholder_is_installed(flavour, tmp_path):
    apps = _program(tmp_path / "Microsoft" / "WindowsApps", "python3", "#!/bin/sh\nexit 49\n", 9009)

    _assert_refused(_run(flavour, _scripts(tmp_path, tmp_path / "nowhere"), tmp_path, payload=RESTRICTED_WRITE,
                         first=[apps]))


@pytest.mark.parametrize("flavour", FLAVOURS)
def test_a_file_that_cannot_run_is_an_installed_python(flavour, tmp_path):
    """Nothing starts it, and on POSIX PATH lookup skips it; the file is there, so Python is installed."""
    place = tmp_path / "bad"
    place.mkdir()
    (place / ("python3.exe" if h.WINDOWS else "python3")).write_bytes(b"\0\0not a program\0")

    _assert_refused(_run(flavour, _scripts(tmp_path, tmp_path / "nowhere"), tmp_path, payload=RESTRICTED_WRITE,
                         first=[place]))


@pytest.mark.parametrize("flavour", FLAVOURS)
def test_a_python_in_a_standard_place_and_not_on_path_is_installed(flavour, tmp_path):
    """The shipped list of places, not the test's: ~/.local/bin is one of them."""
    scripts = _copied(tmp_path)
    root, home = faults._repo(tmp_path, "own")  # pylint: disable=protected-access
    place = os.path.join(home, ".local", "bin")
    os.makedirs(place)
    with open(os.path.join(place, "python3.exe" if h.WINDOWS else "python3"), "wb"):
        pass

    _assert_refused(_launch(flavour, scripts, "PreToolUse", RESTRICTED_WRITE, root, home, _path(tmp_path)))


@pytest.mark.parametrize("command", ["winget install -e --id Python.Python.3.13", "sudo apt-get install -y python3",
                                     "sudo dnf install -y python3", "brew install python3"])
@pytest.mark.parametrize("flavour", FLAVOURS)
def test_no_guard_refuses_the_command_the_message_gives(flavour, command, tmp_path):
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "session_id": "s-1",
               "tool_input": {"command": command}}
    root, home = faults._repo(tmp_path, "own")  # pylint: disable=protected-access

    code, _, err = _launch(flavour, _copied(tmp_path), "PreToolUse", payload, root, home)

    assert code == 0, err
