"""render.sh answers as tests/data/render_frozen.sh, the script before its move to Python.

Never update the frozen script to make a comparison pass. Both run in the same
directory, rebuilt between the two, with a stand-in `mmdc` that does what the
first line of each source says and logs how it was called. The real mmdc is
covered by skills/crew-diagrams/scripts/_test/render.sh, which skips without it.
"""
import hashlib
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import time

import pytest

import context
import crew_fixtures

_ROOT = Path(context._ROOT)  # pylint: disable=protected-access
_SCRIPTS = _ROOT / "skills" / "crew-diagrams" / "scripts"
_NEW = _SCRIPTS / "render.sh"
_PORT = _SCRIPTS / "render_diagrams.py"
_OLD = _ROOT / "tests" / "data" / "render_frozen.sh"
_BASH = crew_fixtures.resolve_bash()
_TIMEOUT = crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S

pytestmark = pytest.mark.skipif(_BASH is None, reason="needs a bash that runs scripts here")

_MMDC = r"""#!/usr/bin/env bash
{ printf 'call'; printf ' <%s>' "$@"; printf ' conv=%s excl=%s own=%s\n' \
    "${MSYS_NO_PATHCONV-unset}" "${MSYS2_ARG_CONV_EXCL-unset}" "$(compgen -e CREW_RENDER_)"; } >> "$MMDC_LOG"
while [ $# -gt 0 ]; do
  case "$1" in -i) in="$2" ;; -o) out="$2" ;; -p) conf="$2" ;; esac
  shift
done
cat "$conf" >> "$MMDC_LOG"
read -r does < "$in"
case "$does" in
  ok*) echo "picture of $does" > "$out" ;;
  empty*) : > "$out" ;;
  nothing*) ;;
  partial*) echo half > "$out"; echo "parse error" >&2; exit 3 ;;
  loud*) for i in 1 2 3 4 5 6 7; do echo "line $i"; echo "err $i" >&2; done; printf 'no newline'; exit 1 ;;
  browser*) tail -f /dev/null & trap "kill $!; wait; touch closed; exit 1" TERM
    echo "$$ $!" > pids; mv pids started; wait ;;
  stubborn*) trap "" TERM; echo $$ > pids; mv pids started
    for ((i = 0; i < 600; i++)); do sleep 0.05; done; touch late ;;
  wait*) echo $$ > started; for ((i = 0; i < 200; i++)); do [ -e go ] && break; sleep 0.05; done; echo late > "$out" ;;
esac
"""
_D = "docs/diagrams"


def _env(root, **extra):
    keep = ("SYSTEMROOT", "WINDIR", "PATHEXT", "TEMP", "TMP", "TMPDIR")
    env = {key: os.environ[key] for key in keep if key in os.environ}
    env.update(LC_ALL="C.UTF-8", PYTHONDONTWRITEBYTECODE="1", MMDC_LOG="../log",
               PATH=str(root / "bin") + os.pathsep + os.environ["PATH"])
    env.update(extra)
    return crew_fixtures.isolated_home_env(root / "home", {k: v for k, v in env.items() if v is not None})


def _tool(root, name, text):
    (root / "bin").mkdir(exist_ok=True)
    path = root / "bin" / name
    path.write_text(text, encoding="utf-8", newline="\n")
    path.chmod(0o755)


def _build(root, files, ages=None):
    work = root / "work"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir()
    (root / "log").write_bytes(b"")
    now = time.time()
    for name, data in files.items():
        path = work / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        age = now - (ages or {}).get(name, 100)
        os.utime(path, (age, age))
    _tool(root, "mmdc", _MMDC)
    return work


def _run(root, script, *args, **env):
    return subprocess.run([_BASH, script.as_posix(), *args], cwd=root / "work", env=_env(root, **env),
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=_TIMEOUT, check=False)


def _calls(root, directory=None):
    """The log, with the temporary config's own path taken out. Git Bash can name the
    port's C:/x as /c/x or use a mount such as /tmp."""
    log = re.sub(r"<[^<>]*puppeteer-[^<>]*>", "<config>", (root / "log").read_text(encoding="utf-8"))
    if directory is not None:
        shell, native = directory
        log = log.replace(f"<{shell}/", f"<{native}/")
    return re.sub(r"</([a-z])/", lambda m: "<" + m.group(1).upper() + ":/", log)


def _tree(root):
    work = root / "work"
    return {p.relative_to(work).as_posix(): p.read_bytes() if p.is_file() else None
            for p in work.rglob("*")}


def _same(root, files, *args, ages=None, directory=None, **env):
    """The port's result, once it equals the frozen script's in every respect."""
    seen = []
    for script in (_OLD, _NEW):
        _build(root, files, ages)
        done = _run(root, script, *args, **env)
        seen.append((done.returncode, done.stdout, done.stderr, _calls(root, directory), _tree(root)))
    assert seen[1] == seen[0]
    return seen[1]


def _sources(**named):
    return {f"{_D}/{name}.mmd": text for name, text in named.items()}


_OK = _sources(a=b"ok a\n", b=b"ok b\n")
_SHA = hashlib.sha256(b"ok a\n").hexdigest().encode()


@pytest.mark.parametrize("args, code", [
    ([], 0), ([_D], 0), (["./" + _D], 0), ([_D + "/"], 0), (["--force"], 0), (["--svg-only"], 0),
    ([_D, "--png-only"], 0), (["--png-only", "--force", _D], 0), (["--", _D], 0), ([""], 0), (["", _D], 0),
    (["--png-only", "--svg-only"], 2), (["-x"], 2), (["--bogus", _D], 2), ([_D, "more"], 2),
    (["--", _D, "--force"], 2), (["--", "--force"], 1), (["nowhere"], 1), (["/no/such/place"], 1),
    ([_D + "/a.mmd"], 1)])
def test_arguments(tmp_path, args, code):
    done = _same(tmp_path, _OK, *args)
    assert done[0] == code
    assert ("call" in done[3]) == (code == 0)


@pytest.mark.parametrize("folder", [
    "-dash", "with space", "a[1]*" if os.name != "nt" else "a[1]", "$HOME", "\u00e9t\u00e9"])
def test_an_odd_directory(tmp_path, folder):
    files = {f"{folder}/x y [1] $(id) 'q' \u00e9.mmd": b"ok\n", "a1/decoy.mmd": b"ok\n"}
    done = _same(tmp_path, files, "--", folder)
    assert done[0] == 0 and b"done: 2 ok" in done[1]


def test_an_absolute_directory(tmp_path):
    _build(tmp_path, _OK)
    # Pinned: `pwd` can answer under /tmp, which Git for Windows mounts from the TEMP of
    # whichever process created the shared mount table. Unheld, that table can end between
    # this `pwd` and the runs below, and the next one maps /tmp to this test's own TEMP.
    env = _env(tmp_path)
    with crew_fixtures.msys_tmp_pinned(_BASH, env):
        paths = 'pwd && if [[ $(command -v cygpath) ]]; then cygpath -m "$PWD"; else pwd; fi'
        where, native = subprocess.run([_BASH, "-c", paths], cwd=tmp_path / "work", env=env, check=True,
                                       stdout=subprocess.PIPE, timeout=_TIMEOUT).stdout.decode("utf-8").splitlines()
        assert where.startswith("/") and native
        done = _same(tmp_path, _OK, f"{where}/{_D}", directory=(where, native) if where != native else None)
    assert done[0] == 0 and f"output: {where}/{_D}/out\n".encode() in done[1]


@pytest.mark.parametrize("does", ["ok", "empty", "nothing", "partial", "loud"])
def test_a_render_result(tmp_path, does):
    """A failed render leaves the last good picture and its hash alone."""
    last = {f"{_D}/out/m.svg": b"last good", f"{_D}/out/m.svg.src": b"old hash\n",
            f"{_D}/out/m.png": b"last good", f"{_D}/out/m.tmp.png": b"left over"}
    done = _same(tmp_path, {**_sources(a=b"ok\n", m=does.encode() + b"\n", z=b"ok\n"), **last}, "--force")
    assert done[0] == (0 if does == "ok" else 1)
    assert (done[4][f"{_D}/out/m.svg"] == b"last good") == (does != "ok")
    assert (done[4][f"{_D}/out/m.svg.src"] == b"old hash\n") == (does != "ok")


@pytest.mark.parametrize("src", [None, _SHA + b"\n", _SHA, _SHA + b"\n\n", b"0" * 64 + b"\n", b""])
@pytest.mark.parametrize("age", [50, 100, 150])
def test_unchanged_sources_are_skipped(tmp_path, src, age):
    files = {**_sources(a=b"ok a\n"), f"{_D}/out/a.svg": b"svg", f"{_D}/out/a.png": b"png"}
    ages = {f"{_D}/out/a.svg": age, f"{_D}/out/a.png": age}
    if src is not None:
        files[f"{_D}/out/a.svg.src"] = src
    out = _same(tmp_path, files, ages=ages)[1]
    assert (b"skip  a.svg" in out) == (age == 50 if src is None else src.startswith(_SHA))
    assert (b"skip  a.png" in out) == (age == 50)


def test_force_renders_an_unchanged_source(tmp_path):
    files = {**_sources(a=b"ok a\n"), f"{_D}/out/a.svg": b"svg", f"{_D}/out/a.svg.src": _SHA, f"{_D}/out/a.png": b"png"}
    ages = {f"{_D}/out/a.svg": 50, f"{_D}/out/a.png": 50}
    assert b"done: 0 ok, 2 skipped" in _same(tmp_path, files, ages=ages)[1]
    assert b"done: 2 ok, 0 skipped" in _same(tmp_path, files, "--force", ages=ages)[1]


def test_a_hash_without_its_picture_is_not_a_render(tmp_path):
    assert b"ok    a.svg" in _same(tmp_path, {**_sources(a=b"ok a\n"), f"{_D}/out/a.svg.src": _SHA})[1]


def test_only_visible_mmd_files_are_sources(tmp_path):
    files = {f"{_D}/{name}": b"ok\n" for name in
             (".mmd", ".hidden.mmd", "a.mmd.bak", "a.mermaid", "b.MMD", "sub/c.mmd")}
    assert _same(tmp_path, files)[0] == 1
    assert b"done: 2 ok" in _same(tmp_path, {**files, f"{_D}/one.two.mmd": b"ok\n"})[1]


def test_the_order_is_the_shells(tmp_path):
    files = _sources(**{name: b"ok\n" for name in ("b", "B2", "a", "a-b", "a_b", "ab", "Z", "10", "9")})
    _same(tmp_path, files, "--svg-only")


@pytest.mark.skipif(os.name == "nt", reason="this host's own locale names are not Git Bash's")
def test_the_order_follows_the_locale(tmp_path):
    names = subprocess.run(["locale", "-a"], stdout=subprocess.PIPE, check=False).stdout.decode().split()
    found = [n for n in names if n.lower() in ("en_us.utf-8", "en_us.utf8")]
    if not found:
        pytest.skip("no en_US.UTF-8 here")
    _same(tmp_path, _sources(b=b"ok\n", B2=b"ok\n", a=b"ok\n", C=b"ok\n"), LC_ALL=found[0])


@pytest.mark.parametrize("env", [
    {}, {"MSYS_NO_PATHCONV": "1"}, {"MSYS2_ARG_CONV_EXCL": "*"}, {"CREW_RENDER_DIR": "x", "CREW_RENDER_BASH": "y"}])
def test_mmdc_gets_the_callers_path_settings(tmp_path, env):
    """The port turns MSYS's rewriting off to start python; mmdc must not inherit that,
    or see a CREW_RENDER_ name."""
    _build(tmp_path, _OK)
    assert _run(tmp_path, _NEW, **env).returncode == 0
    log = _calls(tmp_path)
    assert f"conv={env.get('MSYS_NO_PATHCONV', 'unset')} excl={env.get('MSYS2_ARG_CONV_EXCL', 'unset')} own=\n" in log
    assert '{"args":["--no-sandbox","--disable-dev-shm-usage"]}' in log


def test_the_temporary_config_is_removed(tmp_path):
    (tmp_path / "tmp").mkdir()
    _build(tmp_path, _sources(a=b"ok\n", b=b"loud\n"))
    where = str(tmp_path / "tmp")
    env = _env(tmp_path)
    env.update(TMPDIR=where, TEMP=where, TMP=where)
    with crew_fixtures.msys_tmp_pinned(_BASH, env):
        assert _run(tmp_path, _NEW, **env).returncode == 1
    assert "puppeteer-" in (tmp_path / "log").read_text(encoding="utf-8")
    assert not list((tmp_path / "tmp").iterdir())


def test_a_picture_that_cannot_be_replaced_is_a_failure(tmp_path):
    """The old script said ok, and left a hash that vouched for the old picture."""
    _build(tmp_path, {**_sources(a=b"ok a\n"), f"{_D}/out/a.svg/kept": b"in the way"})
    done = _run(tmp_path, _NEW, "--svg-only")
    assert done.returncode == 1 and b"done: 0 ok, 0 skipped, 1 failed" in done.stdout
    assert b"FAIL  a.svg" in done.stderr
    assert set(_tree(tmp_path)) == {"docs", _D, f"{_D}/a.mmd", f"{_D}/out", f"{_D}/out/a.svg", f"{_D}/out/a.svg/kept"}


def _bare_path(tmp_path):
    """PATH without the host's own mmdc."""
    (tmp_path / "bin" / "mmdc").unlink()
    parts = [p for p in os.environ["PATH"].split(os.pathsep)
             if p and not any(os.path.exists(os.path.join(p, n)) for n in ("mmdc", "mmdc.cmd"))]
    return os.pathsep.join(parts)


@pytest.mark.parametrize("args, code", [([], 1), (["nowhere"], 1), (["-x"], 2)])
def test_no_mmdc(tmp_path, args, code):
    seen = []
    for script in (_OLD, _NEW):
        _build(tmp_path, _OK)
        done = _run(tmp_path, script, *args, PATH=_bare_path(tmp_path))
        seen.append((done.returncode, done.stdout, done.stderr, _tree(tmp_path)))
    assert seen[1] == seen[0] and seen[1][0] == code
    assert (b"mmdc not found" in seen[1][2]) == (code == 1)


def test_a_missing_port_is_named(tmp_path):
    _build(tmp_path, _OK)
    shutil.copy(_NEW, tmp_path / "lone.sh")
    done = _run(tmp_path, tmp_path / "lone.sh")
    assert (done.returncode, done.stdout) == (1, b"")
    assert b"render_diagrams.py is not beside this script" in done.stderr


_NOT_PYTHON = "#!/usr/bin/env bash\necho 'Python was not found' >&2; exit 49\n"


def test_no_working_python_is_named(tmp_path):
    """Windows' `python3` can be a stub that only offers the Store."""
    _build(tmp_path, _OK)
    for name in ("python3", "python", "py"):
        _tool(tmp_path, name, _NOT_PYTHON)
    done = _run(tmp_path, _NEW)
    assert (done.returncode, done.stdout) == (1, b"")
    assert b"no working python 3.6 or later found (tried python3, python, py)" in done.stderr
    assert not (tmp_path / "work" / _D / "out").exists()


@pytest.mark.parametrize("works", ["python", "py"])
def test_a_python_that_does_not_start_is_passed_over(tmp_path, works):
    _build(tmp_path, _OK)
    for name in ("python3", "python", "py"):
        _tool(tmp_path, name, _NOT_PYTHON)
    real = sys.executable.replace("\\", "/")
    _tool(tmp_path, works, f"#!/usr/bin/env bash\nexec '{real}' \"$@\"\n")
    done = _run(tmp_path, _NEW)
    assert (done.returncode, done.stderr) == (0, b"")


def test_modules_in_the_repo_are_not_loaded(tmp_path):
    _build(tmp_path, {**_OK, **{f"{name}.py": b"raise SystemExit(9)" for name in ("site", "hashlib", "locale")}})
    done = _run(tmp_path, _NEW, PYTHONPATH=".")
    assert (done.returncode, done.stderr) == (0, b"")


@pytest.mark.skipif(os.name == "nt", reason="Windows starts mmdc.cmd, which this stand-in is not")
def test_the_python_file_runs_on_its_own(tmp_path):
    _build(tmp_path, _OK)
    done = subprocess.run([sys.executable, "-I", str(_PORT)], cwd=tmp_path / "work", env=_env(tmp_path),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=_TIMEOUT, check=False)
    assert (done.returncode, done.stderr) == (0, b"") and b"done: 4 ok" in done.stdout


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
@pytest.mark.parametrize("name", ["SIGTERM", "SIGHUP", "SIGINT"])
def test_a_signal_ends_the_run_and_removes_the_config(tmp_path, name):
    work = _build(tmp_path, _sources(a=b"wait\n", b=b"ok\n"))
    (tmp_path / "tmp").mkdir()
    with subprocess.Popen([_BASH, str(_NEW)], cwd=work, env=_env(tmp_path, TMPDIR=str(tmp_path / "tmp")),
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as run:
        try:
            until = time.monotonic() + 30
            while not (work / "started").exists() and time.monotonic() < until:
                time.sleep(0.02)
            assert list((tmp_path / "tmp").iterdir())
            run.send_signal(getattr(signal, name))
            out, err = run.communicate(timeout=_TIMEOUT)
        finally:
            (work / "go").touch()
            run.kill()
    assert run.returncode == -getattr(signal, name)
    assert (out, err) == (b"", b"") and not list((tmp_path / "tmp").iterdir())


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
@pytest.mark.parametrize("does, name", [
    ("browser", "SIGTERM"), ("browser", "SIGINT"), ("browser", "SIGHUP"), ("stubborn", "SIGTERM")])
def test_a_signal_to_the_script_alone_lets_mmdc_close_its_browser(tmp_path, does, name):
    """mmdc can close its browser on SIGTERM and cannot on SIGKILL, which is only for a
    mmdc that does not end."""
    work = _build(tmp_path, _sources(a=does.encode() + b"\n"))
    pids = []
    with subprocess.Popen([_BASH, str(_NEW)], cwd=work, env=_env(tmp_path), stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as run:
        try:
            until = time.monotonic() + 30
            while not (work / "started").exists() and time.monotonic() < until:
                time.sleep(0.02)
            pids = [int(pid) for pid in (work / "started").read_text(encoding="utf-8").split()]
            assert len(pids) == (2 if does == "browser" else 1)
            run.send_signal(getattr(signal, name))
            assert run.wait(timeout=_TIMEOUT) == -getattr(signal, name)
            assert [pid for pid in pids if _alive(pid)] == []
            assert (work / "closed").exists() == (does == "browser")
            assert not (work / "late").exists()
        finally:
            run.kill()
            for pid in filter(_alive, pids):
                os.kill(pid, 9)


def test_a_closed_stdout_stops_the_run(tmp_path):
    """The reader ends at once; the first line then has nowhere to go."""
    _build(tmp_path, _OK)
    script = f"""bash '{_NEW.as_posix()}' 2> ../err | {{ exec < /dev/null; }}
echo "${{PIPESTATUS[0]}}" > ../status
"""
    subprocess.run([_BASH, "-c", script], cwd=tmp_path / "work", env=_env(tmp_path), check=True,
                   stdin=subprocess.DEVNULL, timeout=_TIMEOUT)
    assert (tmp_path / "err").read_bytes() == b""
    assert (tmp_path / "status").read_text(encoding="utf-8").strip() == "141"
    assert _calls(tmp_path).count("call") == 1
