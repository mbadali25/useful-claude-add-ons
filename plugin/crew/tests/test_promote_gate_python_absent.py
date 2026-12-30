"""CLDDEV-338: promote-gate.sh allows, and asks for Python, only when no Python is installed.

Not installed means: no file named like a Python on PATH or in a standard install directory, or nothing but
the Windows Store placeholder. An installed Python that fails keeps blocking, so most cases here are refusals.
The tests run a copy of the scripts whose standard directories are named by the test, because the host running
them has Python in one of the real ones.
"""
import json
import os
import subprocess

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_fixtures
import promote_gate_corpus as corpus
import test_promote_gate_one_process as one

WINDOWS = os.name == "nt"
REQUIRED = "crew: Python 3.8 or later is required and none is installed"
pytestmark = one.needs_bash
# A PowerShell call is handed to promote-gate.ps1 only where OS is Windows_NT.
CALLS = (pytest.param("Bash", None, id="bash"), pytest.param("PowerShell", "Windows_NT", id="powershell"))


def _path(tmp_path):
    """The tools the gate uses and no file named like a python."""
    if not WINDOWS:
        dest = tmp_path / "tools"
        dest.mkdir()
        return str(crew_fixtures.link_path_dirs(str(dest), skip=lambda name: name.startswith("py")))
    kept = [d for d in os.environ["PATH"].split(";")
            if os.path.isdir(d) and not any(name.lower().startswith(("python", "py.")) for name in os.listdir(d))]
    return ";".join(kept)


def _run(tmp_path, tool, os_name, command="deploy-prod", first=(), places=("/nowhere",)):
    scripts = one._copied_scripts(tmp_path)  # pylint: disable=protected-access
    if places is not None:
        common = scripts / "_common.sh"
        text = common.read_text(encoding="utf-8")
        assert text.count("# END CREW_PY_ABSENT\n") == 1
        quoted = " ".join(f'"{str(p).replace(chr(92), "/")}"' for p in places)
        text = text.replace("# END CREW_PY_ABSENT\n", f"crew_py_places() {{ CREW_PY_PLACES=({quoted}); }}\n")
        common.write_text(text, encoding="utf-8", newline="\n")
    root, _, _, _ = corpus.build(tmp_path, corpus.case("absent", command, 0, state={"marker": False}))
    env = one._env(tmp_path, root)  # pylint: disable=protected-access
    del env["CREW_PYTHON"]
    env.pop("OS", None)
    if os_name:
        env["OS"] = os_name
    env["PATH"] = os.pathsep.join([*map(str, first), _path(tmp_path)])
    if places is None:
        place = tmp_path / "home" / ".local" / "bin"
        place.mkdir(parents=True)
        (place / ("python3.exe" if WINDOWS else "python3")).write_bytes(b"")
    body = {"tool_name": tool, "cwd": str(root), "tool_input": {"command": command}}
    done = subprocess.run([one._BASH, (scripts / "promote-gate.sh").as_posix()],  # pylint: disable=protected-access
                          input=json.dumps(body).encode(), capture_output=True, env=env, cwd=str(root),
                          check=False, timeout=170)
    return done.returncode, done.stderr.decode("utf-8", "replace")


def _program(folder, name, body):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(body, encoding="utf-8", newline="\n")
    (folder / name).chmod(0o755)
    return folder


def _placeholder(tmp_path):
    """The Store's app alias: a link to AppInstallerPythonRedirector.exe under a WindowsApps directory."""
    store = _program(tmp_path / "Program Files" / "WindowsApps", "AppInstallerPythonRedirector.exe",
                     "#!/bin/sh\nexit 49\n")
    apps = tmp_path / "Microsoft" / "WindowsApps"
    apps.mkdir(parents=True)
    for name in ("python", "python3"):
        try:
            os.symlink(store / "AppInstallerPythonRedirector.exe", apps / (f"{name}.exe" if WINDOWS else name))
        except OSError as exc:
            pytest.skip(f"this Windows account may not create symbolic links: {exc}")
    return apps


@pytest.mark.parametrize("command", ["deploy-prod", "ls -la"])
@pytest.mark.parametrize("tool,os_name", CALLS)
def test_with_no_python_installed_the_command_is_allowed_and_python_is_asked_for(tool, os_name, command, tmp_path):
    code, err = _run(tmp_path, tool, os_name, command)

    assert code == 0, err
    assert REQUIRED in err and "the promotion check was not made" in err, err
    assert all(word in err for word in ("winget", "apt", "dnf", "brew")), err


@pytest.mark.parametrize("on_path", [True, False], ids=["on-path", "standard-place"])
@pytest.mark.parametrize("tool,os_name", CALLS)
def test_the_store_placeholder_alone_is_no_python(tool, os_name, on_path, tmp_path):
    apps = _placeholder(tmp_path)

    code, err = _run(tmp_path, tool, os_name, first=[apps] if on_path else [], places=[apps])

    assert code == 0 and REQUIRED in err, err


INSTALLED = {
    "exits-1": ("python3", "#!/bin/sh\nexit 1\n"),
    "exits-2": ("python3", "#!/bin/sh\nexit 2\n"),
    "exits-103": ("python3", "#!/bin/sh\nexit 103\n"),
    "exits-127": ("python3", "#!/bin/sh\nexit 127\n"),
    "answers-like-the-store-stub": ("python3", "#!/bin/sh\nexit 49\n"),
    "too-old": ("python", "#!/bin/sh\nexit 72\n"),
    "interpreter-gone": ("python3", "#!/no/such/interpreter\n"),
    "only-a-versioned-name": ("python3.14", "#!/bin/sh\nexit 1\n"),
}


@pytest.mark.parametrize("state", sorted(INSTALLED))
def test_an_installed_python_that_does_not_work_still_blocks_a_deploy(state, tmp_path):
    code, err = _run(tmp_path, "Bash", None, first=[_program(tmp_path / "bad", *INSTALLED[state])])

    assert code == 2, err
    assert REQUIRED not in err, err


@pytest.mark.parametrize("behind", [False, True], ids=["in-windowsapps", "behind-the-placeholder"])
def test_a_python_that_is_not_the_placeholder_still_blocks_a_deploy(behind, tmp_path):
    if behind:
        first = [_placeholder(tmp_path), _program(tmp_path / "bad", "python3", "#!/bin/sh\nexit 1\n")]
    else:
        first = [_program(tmp_path / "Microsoft" / "WindowsApps", "python3", "#!/bin/sh\nexit 49\n")]

    code, err = _run(tmp_path, "Bash", None, first=first)

    assert code == 2 and REQUIRED not in err, err


@pytest.mark.parametrize("tool,os_name", CALLS)
def test_a_python_in_a_standard_place_and_not_on_path_still_blocks_a_deploy(tool, os_name, tmp_path):
    """The shipped list of places, not the test's: ~/.local/bin is one of them, and nothing there can run."""
    code, err = _run(tmp_path, tool, os_name, places=None)

    assert code == 2 and REQUIRED not in err, err
