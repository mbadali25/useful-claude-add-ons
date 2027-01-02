"""CLDDEV-332: `resolve-tools.sh` with `resolve_tools.py` answers as it did before.

`tests/data/resolve_tools_frozen.sh` is `resolve-tools.sh` as it was before its
reader and its report moved to Python. Each case builds one repo, runs the
frozen script and today's in it, and compares the exit code, stdout and stderr,
and that neither changed the repo. The expected answer always comes from the
frozen script. Do not edit the frozen copy to make a case pass.

Stub `uname` and `wsl.exe` first on PATH decide the WSL branch on every OS.
"""
import json
import os
import shutil
import subprocess

import pytest

import context
import crew_fixtures
import test_resolve_tools_lookup as lookup

_ROOT = context._ROOT  # pylint: disable=protected-access
_DIR = os.path.join(_ROOT, "skills", "crew-setup", "scripts")
_NEW = os.path.join(_DIR, "resolve-tools.sh").replace("\\", "/")
_OLD = os.path.join(_ROOT, "tests", "data", "resolve_tools_frozen.sh").replace("\\", "/")

_BASH = (crew_fixtures.resolve_bash_no_prepend() if os.name == "nt"
         else crew_fixtures.resolve_bash())
pytestmark = pytest.mark.skipif(_BASH is None, reason="needs bash")

_LONG = "crew-a-tool-name-longer-than-the-column"
_SCAN = ("crew-here -q && crew-only-in-wsl | crew-missing; true",
         "bash _verify/smoke.sh", 'bash -x "_verify/has space.sh"', "sh absent.sh",
         "./local/tool", "/usr/bin/x", "$HOME/y", "A=1 cmd", "echo hi", "cd x", "npx z",
         "unbalanced 'quote here", f"{_LONG} -v", "工具 --flag", "'x*' y", "'-x' y")


def _box(tmp_path, kernel):
    """The stubs, and a repo that both scripts run in."""
    box = lookup.Box(tmp_path)
    # pylint: disable-next=protected-access
    lookup._program(box.bin, "uname", f"#!/bin/sh\necho {kernel}\n")
    # pylint: disable-next=protected-access
    lookup._program(box.bin, "crew-here")
    (box.repo / "_verify").mkdir()
    (box.repo / "_verify" / "smoke.sh").write_text(
        "#!/bin/sh\nterraform validate # ruff\ntflint\n", encoding="utf-8", newline="\n")
    (box.repo / "_verify" / "has space.sh").write_text(
        'sqlcmd -Q "select 1"\nbash _verify/smoke.sh\n', encoding="utf-8", newline="\n")
    return box


def _snapshot(repo):
    return {p.relative_to(repo).as_posix(): p.read_bytes() if p.is_file() else None
            for p in repo.rglob("*")}


def _run(box, script, args, path=None):
    inner = str(box.wsl_bin)
    if os.name == "nt":
        inner = crew_fixtures.windows_to_posix(inner)
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(box.repo),
               CREW_TEST_WSL_LOG=box.log.as_posix(), CREW_TEST_WSL_BIN=inner,
               PATH=path or crew_fixtures.shell_path("sh", [box.bin]))
    env.pop("WSL_DISTRO_NAME", None)
    proc = subprocess.run([_BASH, script, *args], capture_output=True, check=False,
                          stdin=subprocess.DEVNULL, env=env, cwd=str(box.repo), timeout=120)
    return proc.returncode, proc.stdout, proc.stderr


def _same(box, args=()):
    before = _snapshot(box.repo)
    old = _run(box, _OLD, args)
    new = _run(box, _NEW, args)
    assert new == old
    assert _snapshot(box.repo) == before
    return new


def _map(box, text):
    (box.repo / ".crew" / "verify.json").write_text(text, encoding="utf-8")


@pytest.mark.parametrize("launcher", ["python3", "python", "py -3", "py"])
def test_python_runner_tools(tmp_path, launcher):
    box = _box(tmp_path, "Linux")
    script = "_verify/custom.py"
    (box.repo / script).write_bytes(b'    # run("unused", "commented")\n    run("unit", "crew-unit", "-q")\n'
                                    b"    run('lint', 'crew-lint')\n")
    for path in ("other.py", "_verify/helper.py", "_verify/cases/nested.py"):
        (box.repo / path).parent.mkdir(exist_ok=True)
        (box.repo / path).write_bytes(b'run("outside", "crew-outside")\n')
    cmd = f"{launcher} {script} --env dev"
    _map(box, json.dumps({"always": [cmd, cmd, f"{launcher} other.py", f"{launcher} _verify/cases/nested.py"]}))
    code, out, err = _run(box, _NEW, ())
    assert code == 0, err
    names = [line.split()[0] for line in out.splitlines() if line.strip()]
    assert launcher.split()[0].encode() in names
    assert names.count(b"crew-unit") == names.count(b"crew-lint") == 1
    assert b"commented" not in out and b"crew-outside" not in out


_KERNELS = ("MINGW64_NT-10.0", "Linux")


@pytest.mark.parametrize("kernel", _KERNELS)
def test_a_map_with_every_call_shape(tmp_path, kernel):
    box = _box(tmp_path, kernel)
    _map(box, json.dumps({"rules": [{"paths": ["**"], "run": list(_SCAN)}],
                          "always": ["crew-always"], "default": ["crew-default"],
                          "environments": {"dev": {"deploy": ["crew-deploy"],
                                                   "verify": ["crew-verify"]}}}))

    code, out, _ = _same(box)

    assert code == 0
    for name in (b"terraform", b"sqlcmd", b"crew-deploy", "工具".encode("utf-8")):
        assert name in out


@pytest.mark.parametrize("kernel", _KERNELS)
def test_names_given_as_arguments(tmp_path, kernel):
    box = _box(tmp_path, kernel)

    code, out, _ = _same(box, ("crew-here", "crew-only-in-wsl", "crew-missing", "x;made",
                               "/usr/bin/crew-nothing", "工具", "echo", _LONG))

    assert code == 0
    assert b"/usr/bin/crew-nothing" in out


def test_every_tool_found_prints_no_missing_note(tmp_path):
    box = _box(tmp_path, "Linux")

    assert b"MISSING" not in _same(box, ("crew-here",))[1]


@pytest.mark.parametrize("text", [
    None,
    "{",
    "[]",
    '{"rules": []}',
    '{"rules": [{"run": ["echo hi"]}]}',
    '{"rules": [{"run": ["a\\nb"]}]}',
    '{"always": ["a\\rb"]}',
    '{"default": ["a\\u001db"]}',
    '{"environments": {"q\'a": {"smoke": ["a\\u001eb"]}}}',
], ids=["no-map", "not-json", "not-an-object", "empty", "nothing-to-look-up",
        "newline", "return", "group-separator", "record-separator"])
def test_maps_with_nothing_to_look_up_or_refused(tmp_path, text):
    box = _box(tmp_path, "Linux")
    if text is not None:
        _map(box, text)
    code, out, err = _run(box, _OLD, ())
    new = _run(box, _NEW, ())

    assert (new[0], new[1]) == (code, out)
    # A traceback names the file it came from; its last line is what is kept.
    if b"Traceback" in err:
        assert new[2].splitlines()[-1] == err.splitlines()[-1]
    else:
        assert new[2] == err


def test_no_python_is_said_and_nothing_is_looked_up(tmp_path):
    box = _box(tmp_path, "Linux")
    empty = tmp_path / "empty"
    empty.mkdir()
    bare = crew_fixtures.shell_path("sh", [box.bin, empty], base="")

    code, out, err = _run(box, _NEW, ("crew-here",), path=bare)

    assert (code, out) == (1, b"")
    assert b"no working python" in err


def test_a_missing_python_file_is_said(tmp_path):
    box = _box(tmp_path, "Linux")
    alone = tmp_path / "alone"
    alone.mkdir()
    shutil.copy(_NEW, alone / "resolve-tools.sh")

    code, out, err = _run(box, (alone / "resolve-tools.sh").as_posix(), ("crew-here",))

    assert (code, out) == (1, b"")
    assert b"resolve_tools.py is not beside this script" in err
