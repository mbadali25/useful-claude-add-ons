"""Compare diagram rendering against the frozen case with a local mmdc."""
import ast
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import sys
import time

import pytest

import test_run_all_port as runner

OLD = "_verify/cases/diagrams-render.sh"
NEW = "_verify/cases/diagrams-render.py"
PORT = runner.TEMPLATES / "cases/diagrams-render.py"
DEFAULT = "docs/diagrams"
MMDC = rb"""#!/usr/bin/env bash
[[ $1 == -i && $3 == -o && $5 == -p ]] || exit 42
cat "$6" >> config
read -r mode < "$2" || exit 43
case "$mode" in
  ok) echo svg > "$4" ;;
  ignore) trap '' INT TERM HUP QUIT
          (for ((i=0;i<300;i++)); do
             echo "$i" >> count
             ((i == 0)) && touch started
             sleep .1
           done) &
          wait ;;
  wait) trap 'touch trapped; exit 0' TERM
        touch started
        for ((i=0;i<200;i++)); do sleep .05; done ;;
  fail) printf '1\n2\n3\n4\n5\n6\n7'; exit 1 ;;
  nothing) exit 0 ;;
  partial) echo part > "$4"; echo oops >&2; exit 3 ;;
  *) exit 44 ;;
esac
"""


def without_mmdc(root, path):
    for index, folder in enumerate(path.split(os.pathsep)):
        if not folder:
            continue
        if not shutil.which("mmdc", path=folder) and not (Path(folder) / "mmdc").exists():
            yield folder
        elif not runner.WIN and (bash := shutil.which("bash", path=folder)):
            # Only Bash is needed for command -v. Keep links outside the compared tree.
            tools = root.with_name(f"{root.name}-bin-{index}")
            tools.mkdir()
            (tools / "bash").symlink_to(Path(bash).absolute())
            yield str(tools)


def prepare(root, modes, directory="", tool=True):
    files = {OLD: (runner.TESTS / "data/diagrams_case_frozen.sh").read_bytes(), NEW: PORT.read_bytes()}
    files.update({f"{directory or DEFAULT}/{name}.mmd": mode.encode() + b"\n" for name, mode in modes.items()})
    if tool:
        files["bin/mmdc"] = MMDC
    runner.build(root, files)
    env = runner.environment(root, DIAGRAMS_DIR=directory)
    if not tool:
        env["PATH"] = os.pathsep.join(without_mmdc(root, env["PATH"]))
    return env


def same(tmp, modes, args=(), directory="", tool=True, locale=None, allowed=()):
    results = []
    for script, exe in ((OLD, runner.BASH), (NEW, sys.executable)):
        root = tmp / script[-2:]
        env = prepare(root, modes, directory, tool)
        if locale:
            env["LC_ALL"] = locale
        results.append(runner.execute(root, [exe, script, *args], env))
    return runner.differences(list(results[0]), results[1], allowed)


def test_syntax():
    assert PORT.read_bytes().startswith(b"#!/usr/bin/env python3\n")
    ast.parse(PORT.read_bytes(), feature_version=(3, 8))
    assert b"# readonly: yes" in PORT.read_bytes().split(b"\n")


@pytest.mark.parametrize("args", [[], ["--env"], ["--env=qa"], ["--env", ""], ["--env", "--env"], ["unknown"]])
def test_args(tmp_path, args):
    same(tmp_path, {"a": "ok"}, args)


@pytest.mark.parametrize("tool,sources,code", [(False, True, 77), (True, False, 1), (False, False, 1)])
def test_missing(tmp_path, tool, sources, code):
    assert same(tmp_path, {"a" if sources else ".hidden": "ok"}, tool=tool)[0] == code


@pytest.mark.parametrize("mode", ["ok", "fail", "nothing", "partial"])
def test_mixed(tmp_path, mode):
    result = same(tmp_path, {"a": mode, "é té": "ok", "x": "partial", "z": "ok", ".hide": "fail"},
                  directory="with space")
    assert result[0] == 1 and result[3]["config"] == b'{"args":["--no-sandbox","--disable-dev-shm-usage"]}' * 4


def test_order(tmp_path):
    locale = runner.locale_name()
    modes = {"Z": "ok", "a": "ok"}
    if locale:
        same(tmp_path, modes, locale=locale, allowed=[(1, b"PASS a\nPASS Z", b"PASS Z\nPASS a")])
    else:
        env = prepare(tmp_path, modes)
        assert runner.execute(tmp_path, [sys.executable, NEW], env)[1].startswith(b"PASS Z\nPASS a\n")


def test_missing_tmp(tmp_path):
    results = []
    for script, exe in ((OLD, runner.BASH), (NEW, sys.executable)):
        root = tmp_path / script[-2:]
        env = prepare(root, {"a": "ok"})
        env.update(TMPDIR="absent", LC_ALL="C")
        results.append(runner.execute(root, [exe, script], env))
    folder = "absent"
    if runner.WIN:
        path = (tmp_path / "sh/absent").as_posix()
        folder = "/" + path[0].lower() + path[2:]
    expected = f"mktemp: failed to create directory via template '{folder}/tmp.XXXXXXXXXX': No such file or directory\n"
    if sys.platform == "darwin":
        expected = "mktemp: mkdtemp failed on absent/tmp.XXXXXXXX: No such file or directory\n"
    result = runner.differences(list(results[0]), results[1], [(2, expected.encode(), b"")])  # D6
    assert result[:3] == (1, b"FAIL cannot create a temp directory\n", b"")


@runner.WINDOWS
def test_real_bash(tmp_path):
    env = prepare(tmp_path, {"a": "ok"})
    runner.plant_tools(tmp_path, env)
    status, out, err, _ = runner.execute(tmp_path, [sys.executable, NEW], env)
    assert status == 0 and out.startswith(b"PASS a\n") and not err, out


@runner.WINDOWS
def test_mmdc_interrupt(tmp_path):
    env = prepare(tmp_path, {"a": "ok", "b": "ok"})
    (tmp_path / "bin/mmdc").write_bytes(b'#!/usr/bin/env bash\necho "$2" >> started\nkill -INT $$\n')
    status, out, err, files = runner.execute(tmp_path, [sys.executable, NEW], env)
    assert files["started"].splitlines() == [os.fsencode(Path(DEFAULT) / "a.mmd")]
    assert status == 130 and not out and not err
    assert not list((tmp_path / "tmp").iterdir())


def test_signal(tmp_path):
    env = prepare(tmp_path, {"a": "wait"})
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if runner.WIN else 0
    with subprocess.Popen([sys.executable, NEW], cwd=tmp_path, env=env, creationflags=flags,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            runner.wait_for((tmp_path / "started").exists)
            assert list((tmp_path / "tmp").iterdir())
            proc.send_signal(signal.CTRL_BREAK_EVENT if runner.WIN else signal.SIGTERM)
            _, err = proc.communicate(timeout=runner.LIMIT)
        finally:
            proc.kill()
    assert proc.returncode == (130 if runner.WIN else 143) and not err
    if not runner.WIN:
        assert (tmp_path / "trapped").exists()
    assert not list((tmp_path / "tmp").iterdir())


@runner.WINDOWS
def test_ignored_break(tmp_path):
    env = prepare(tmp_path, {"a": "ignore"})
    # MSYS can terminate on console BREAK despite the traps. Give Bash its own
    # group so the case must stop a live tree with an inherited stdout handle.
    launch = ("import functools, runpy, subprocess, sys; "
              "subprocess.Popen = functools.partial(subprocess.Popen, "
              "creationflags=subprocess.CREATE_NEW_PROCESS_GROUP); "
              "runpy.run_path(sys.argv.pop(), run_name='__main__')")
    with subprocess.Popen([sys.executable, "-c", launch, NEW], cwd=tmp_path, env=env,
                          creationflags=subprocess.CREATE_NEW_PROCESS_GROUP) as proc:
        try:
            runner.wait_for((tmp_path / "started").exists)
            start = time.monotonic()
            proc.send_signal(signal.CTRL_BREAK_EVENT)
            assert proc.wait(timeout=20) == 130
            assert time.monotonic() - start < 20
        finally:
            proc.kill()
    assert not any(p.is_dir() for p in (tmp_path / "tmp").iterdir())
    count = tmp_path / "count"
    before = count.read_bytes()
    time.sleep(1)
    assert before and count.read_bytes() == before


def test_no_bash(tmp_path):
    env = prepare(tmp_path, {"a": "ok"})
    if runner.WIN:
        shutil.copyfile(sys.executable, tmp_path / "bash.exe")
    env.update(PATH="." + os.pathsep + str(tmp_path / "bin"), PROGRAMFILES=str(tmp_path))
    status, out, err, _ = runner.execute(tmp_path, [sys.executable, NEW], env)
    assert status == 1 and out.startswith(b"FAIL diagrams-render: bash not found") and not err


def test_old_runner(tmp_path):
    env = prepare(tmp_path, {"a": "ok"})
    python = shlex.quote(Path(sys.executable).as_posix())
    command = b'run "diagrams-render" python3 _verify/cases/diagrams-render.py --env "$ENV"\n'
    old = (runner.TESTS / "data/run_all_frozen.sh").read_bytes().replace(b"# Every case", command + b"# Every case")
    runner.build(tmp_path, {runner.OLD: old, "bin/python3": f'#!/usr/bin/env bash\nexec {python} "$@"\n'.encode()})
    result = runner.execute(tmp_path, [runner.BASH, runner.OLD], env)
    assert result[:3] == (0, b"REGRESSION target: dev (read-only)\nPASS diagrams-render\nPASS diagrams-render\n"
                          b"REGRESSION: 2 passed, 0 failed, 0 skipped against dev\n", b"")
