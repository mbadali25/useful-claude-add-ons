"""CLDDEV-332: `find_polluter.py` gives the same answers as the script it came from.

`tests/data/find_polluter_frozen.sh` is `find-polluter.sh` as it was before its
body moved to Python. Each case builds a repo, runs the frozen script in it,
builds the same repo again at the same path, runs today's `find-polluter.sh`,
and compares the exit code, stdout, stderr and the files left behind. The
expected answer always comes from the frozen script. Do not edit the frozen
copy to make a case pass.

Every "test file" in these repos is a line of bash, and the stand-in `npm` runs
it, so a case says what its tests do. The stand-in also logs its arguments and
its stdin into the repo, where the file comparison sees them.
"""
import importlib.util
import os
import shutil
import subprocess
import sys
import types

import pytest

import context
import crew_fixtures

_ROOT = context._ROOT  # pylint: disable=protected-access
_DIR = os.path.join(_ROOT, "skills", "crew-debugging")
_NEW = os.path.join(_DIR, "find-polluter.sh").replace("\\", "/")
_PORT = os.path.join(_DIR, "find_polluter.py")
_OLD = os.path.join(_ROOT, "tests", "data", "find_polluter_frozen.sh").replace("\\", "/")

_BASH = crew_fixtures.resolve_bash()
pytestmark = pytest.mark.skipif(_BASH is None, reason="needs bash")

_NPM = """#!/usr/bin/env bash
echo "noise on stdout"; echo "noise on stderr" >&2
{ printf '%s' "$#"; printf ' [%s]' "$@"; printf ' stdin=[%s]\\n' "$(cat)"; } >> npm.log
. "$2"
"""
# The stubs go first on PATH inside bash: Git for Windows' bash.exe puts its own
# directories ahead of whatever PATH it was handed. @PWD@ is the repo as bash
# spells it, a path MSYS would rewrite on its way to a native program. With ALONE
# set, PATH holds the stubs and their `more` folder and nothing else.
_LAUNCH = ('_d="$(cd "$STUBS" && pwd)"; if [ -n "$ALONE" ]; then PATH="$_d:$_d/more"; '
           'else PATH="$_d:$PATH"; fi; export PATH; unset STUBS ALONE; _s="$1"; shift; '
           'exec bash $BASH_FLAGS "$_s" "${@//@PWD@/$PWD}"')

_POLLUTE = "touch -t 202001010000 MARK"
_GLOB = "src/**/*.test.ts"
_THREE = {"src/a.test.ts": "exit 0", "src/deep/er/b.test.ts": "exit 0",
          "src/c.test.ts": "exit 0"}

# Exported names a shell script could overwrite by using them itself.
_NAMES = "a b c f s value LINK KIND PY SELF HERE RUN_BASH WINPID candidate REPLY LC_CTYPE"


def _case(files=None, args=("MARK", _GLOB), stubs=None, env=None):
    return {"files": _THREE if files is None else files, "args": args,
            "stubs": stubs or {}, "env": env or {}}


def _one(body, **more):
    return _case({**_THREE, "src/b.test.ts": body}, **more)


CASES = {
    "no-arguments": _case(args=()),
    "one-argument": _case(args=("MARK",)),
    "three-arguments": _case(args=("MARK", _GLOB, "x")),
    "empty-arguments": _case(args=("", "")),
    "empty-check": _case(args=("", _GLOB)),
    "clean": _case(),
    "leading-dot-slash": _case(args=("MARK", "./" + _GLOB)),
    "only-one-dot-slash-is-dropped": _case(args=("MARK", "././" + _GLOB)),
    "no-globstar": _case(args=("MARK", "src/*.test.ts")),
    "literal-file": _case(args=("MARK", "src/a.test.ts")),
    "globstar-at-the-end": _case(args=("MARK", "src/**")),
    "three-stars": _case(args=("MARK", "src/***/*.test.ts")),
    "four-stars": _case(args=("MARK", "src/****")),
    "two-globstars": _case(args=("MARK", "./src/**/x/**/*.test.ts")),
    "nothing-matches": _case(args=("MARK", "src/**/*.nope")),
    "exists-already": _case({**_THREE, "MARK": "here before"}),
    "check-is-a-path-bash-spells-its-own-way": _one(
        _POLLUTE, args=("@PWD@/MARK", _GLOB)),
    "same-with-msys-conversion-off": _one(
        _POLLUTE, args=("@PWD@/MARK", _GLOB),
        env={"MSYS_NO_PATHCONV": "1", "MSYS2_ARG_CONV_EXCL": "*"}),
    "polluter-passes": _one(_POLLUTE),
    "polluter-fails": _one(_POLLUTE + "; exit 3"),
    "polluter-exits-126": _one(_POLLUTE + "; exit 126"),
    "polluter-exits-127": _one(_POLLUTE + "; exit 127"),
    "polluter-is-last": _case({**_THREE, "src/z.test.ts": _POLLUTE}),
    "polluter-after-a-failure": _one("exit 1", args=("MARK", "src/**")) | {
        "files": {"src/a.test.ts": "exit 1", "src/b.test.ts": _POLLUTE}},
    # The repo's own time too: `ls` shows it as `..`.
    "pollution-is-a-directory": _one("mkdir MARK; touch -t 202001010000 MARK/in MARK ."),
    "runner-exits-126": _one("exit 126"),
    "runner-exits-127": _one("exit 127"),
    "runner-exits-125": _one("exit 125"),
    "runner-exits-128": _one("exit 128"),
    "one-failure": _one("exit 1"),
    "two-failures": _case({**_THREE, "src/b.test.ts": "exit 1", "src/d.test.ts": "exit 255"}),
    "runner-wants-stdin": _one("cat; exit 0"),
    "awkward-names": _case({
        "src/has  two spaces.test.ts": "exit 1", "src/[id].test.ts": "exit 1",
        "src/i.test.ts": "exit 0", "src/$HOME `x` 'q'.test.ts": "exit 1",
        "src/caf\u00e9.test.ts": "exit 1", "src/{a,b}.test.ts": "exit 1"}),
    "brackets-in-the-pattern": _case(args=("MARK", "src/[ab].test.ts")),
    # The space makes python quote it, or MSYS would expand it before any script ran.
    "backslashes-in-the-pattern": _case(
        {"src/[i d].test.ts": "exit 0", "src/i.test.ts": "exit 0"},
        args=("MARK", r"src/\[i d\].test.ts")),
    "check-starts-with-a-space": _one("touch -t 202001010000 ' MARK'", args=(" MARK", _GLOB)),
    "sorted-in-c": _case({f"src/{n}.test.ts": "exit 0" for n in ("B", "a", "_c", "D-d", "Dd")},
                         env={"LC_ALL": "C"}),
    "sorted-in-the-callers-locale": _case(
        {f"src/{n}.test.ts": "exit 0" for n in ("B", "a", "_c", "D-d", "Dd")},
        env={"LC_ALL": "en_US.UTF-8"}),
    "callers-pipefail": _case(args=("MARK", "src/*.test.ts"),
                              env={"BASH_FLAGS": "-o pipefail"}),
    # Under the caller's errexit a python that fails must not end the script unsaid.
    "callers-errexit": _one("exit 1", env={"BASH_FLAGS": "-e"}),
    "callers-errexit-and-a-stub-first": _case(stubs={"python3": "exit 49"},
                                              env={"BASH_FLAGS": "-e"}),
    "exported-errexit-and-a-stub-first": _case(stubs={"python3": "exit 49"},
                                               env={"SHELLOPTS": "errexit"}),
    # A newline in a file name splits it, and an empty line is not a test but is
    # still counted. A stub finds them, since Windows cannot hold such a name.
    "find-lists-duplicates-and-blank-lines": _case(stubs={
        "find": "printf './src/c.test.ts\\n\\n./src/a.test.ts\\n./src/c.test.ts\\n\\n'"}),
    "find-lists-only-blank-lines": _case(stubs={"find": "printf '\\n\\n\\n'"}),
    "find-fails-after-a-partial-list": _case(stubs={
        "find": "echo ./src/a.test.ts; echo 'find: denied' >&2; exit 3"}),
    "sort-fails": _case(stubs={"sort": "cat; exit 4"}),
    # Sourced by every bash that starts, so what it prints must not become tests.
    "bash-env-prints": _case({**_THREE, "env.sh": "echo ./src/a.test.ts; echo warned >&2",
                              "src/z.test.ts": _POLLUTE}, env={"BASH_ENV": "./env.sh"}),
    "bash-env-defines-npm": _case(
        {**_THREE, "env.sh": 'npm() { echo "function $*" >> npm.log; return 3; }'},
        env={"BASH_ENV": "./env.sh"}),
    # Startup code that reads stdin must not eat what the port sends its shells.
    "bash-env-reads-stdin": _case(
        {**_THREE, "env.sh": 'cat > /dev/null; npm() { echo "function $*" >> npm.log; }'},
        env={"BASH_ENV": "./env.sh"}),
    # python moves a C locale to C.UTF-8 in its own environment, and there `?`
    # is a whole character instead of a byte.
    "c-locale-from-lang": _case(
        {"src/ab.test.ts": "exit 0", "src/\u00e9.test.ts": _POLLUTE, "src/z.test.ts": "exit 0"},
        args=("MARK", "src/??.test.ts"), env={"LC_ALL": None, "LC_CTYPE": None, "LANG": "C"}),
    "c-locale-one-character": _case(
        {"src/a.test.ts": "exit 0", "src/\u00e9.test.ts": _POLLUTE},
        args=("MARK", "src/?.test.ts"), env={"LC_ALL": None, "LC_CTYPE": None, "LANG": "C"}),
    "environment-reaches-npm": _one(
        f"for n in {_NAMES}; do printf '%s=[%s]\\n' \"$n\" \"${{!n-unset}}\"; done >> npm.log",
        env={**{n: f"value of {n}" for n in _NAMES.split()}, "LC_ALL": None, "LC_CTYPE": None}),
    "lc-ctype-reaches-npm": _one("echo \"${LC_CTYPE-unset}\" >> npm.log",
                                 env={"LC_ALL": None, "LC_CTYPE": "C"}),
    "ls-fails": _one(_POLLUTE, stubs={"ls": "echo \"ls [$1] [$2] $#\"; exit 5"}),
}


def _stubs(tmp_path, extra):
    folder = tmp_path / "stubs"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir()
    for name, body in {"npm": _NPM, **extra}.items():
        path = folder / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(body if body.startswith("#!") else f"#!/usr/bin/env bash\n{body}\n",
                        encoding="utf-8", newline="\n")
        path.chmod(0o755)
    return folder


def _repo(tmp_path, files):
    root = tmp_path / "repo"
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir()
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body + "\n", encoding="utf-8", newline="\n")
        os.utime(path, (1577836800, 1577836800))
    return root


def _env(**changes):
    """This environment with `changes`; None takes a name out."""
    return {k: v for k, v in {**os.environ, **changes}.items() if v is not None}


def _run(script, tmp_path, case, cwd=None):
    root = _repo(tmp_path, case["files"])
    stubs = _stubs(tmp_path, case["stubs"])
    done = subprocess.run(
        [_BASH, "-c", _LAUNCH, "launch", script, *case["args"]],
        capture_output=True, check=False, stdin=subprocess.DEVNULL, cwd=str(cwd or root),
        timeout=crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S,
        env=_env(**{"BASH_FLAGS": "", "STUBS": str(stubs).replace("\\", "/"), **case["env"]}))
    tree = {str(p.relative_to(root)): p.read_bytes() if p.is_file() else None
            for p in root.rglob("*")}
    return done, tree


@pytest.mark.parametrize("name", CASES)
def test_same_output_exit_code_and_files_as_the_old_script(tmp_path, name):
    old, old_tree = _run(_OLD, tmp_path, CASES[name])
    new, new_tree = _run(_NEW, tmp_path, CASES[name])
    assert new.stdout.replace(_NEW.encode(), b"$0") == old.stdout.replace(_OLD.encode(), b"$0")
    assert (new.returncode, _stderr(new)) == (old.returncode, _stderr(old))
    assert new_tree == old_tree


def _stderr(done):
    """Without bash's complaint about a locale this machine lacks: every bash
    that starts prints it, and the port starts more of them."""
    return [line for line in done.stderr.splitlines() if b"cannot change locale" not in line]


def test_the_cases_reach_every_verdict(tmp_path):
    """Two scripts that both did nothing would agree. Each verdict is seen once
    from the frozen script, so the comparison above has something to compare."""
    verdicts = {
        "no-arguments": (1, "Usage: "), "clean": (0, "No polluter found"),
        "two-globstars": (1, "UNSUPPORTED PATTERN"), "nothing-matches": (1, "NO TESTS RAN"),
        "exists-already": (1, "Pollution already exists before test 3/3"),
        "polluter-passes": (1, "cat ./src/b.test.ts"), "runner-exits-127": (1, "RUNNER FAILED"),
        "two-failures": (1, "2 test(s) failed"),
        "find-fails-after-a-partial-list": (1, "DISCOVERY FAILED (find exit 3)"),
        "sort-fails": (1, "DISCOVERY FAILED (find exit 4)"), "ls-fails": (5, "ls [-la] [MARK] 2"),
    }
    for name, (code, text) in verdicts.items():
        old, _ = _run(_OLD, tmp_path, CASES[name])
        assert old.returncode == code, name
        assert text in old.stdout.decode("utf-8"), name


def test_a_killed_runner_is_an_ordinary_failure(tmp_path):
    """stderr is left out: bash reports the kill with its own line number and pid."""
    case = _one("kill -9 $$")
    old, old_tree = _run(_OLD, tmp_path, case)
    new, new_tree = _run(_NEW, tmp_path, case)
    assert b"(exit 137" in old.stdout
    assert (new.returncode, new.stdout, new_tree) == (old.returncode, old.stdout, old_tree)


def test_a_relative_script_path_finds_its_neighbour(tmp_path):
    """The documented call is `./find-polluter.sh` from the skill's own folder."""
    case = _case(args=("MARK", "find-polluter.sh"), stubs={"npm": "exit 0"})
    for script, cwd in (("./find-polluter.sh", _DIR), ("find-polluter.sh", _DIR),
                        ("crew-debugging/find-polluter.sh", os.path.dirname(_DIR))):
        done, _ = _run(script, tmp_path, case, cwd=cwd)
        assert done.stderr == b"", script
        assert b"Searching for test that creates: MARK" in done.stdout, script


def test_the_script_path_is_used_and_shown_as_it_was_given(tmp_path):
    """`os.path` spelling: backslashes on Windows, where bash passes them on in $0."""
    script = os.path.normpath(_NEW)
    done, _ = _run(script, tmp_path, CASES["clean"])
    assert (done.returncode, done.stderr) == (0, b"")
    done, _ = _run(script, tmp_path, CASES["no-arguments"])
    assert done.stdout.startswith(f"Usage: {script} <file_to_check>".encode())


def test_a_symlink_to_the_script_still_works(tmp_path):
    """A relative link to an absolute one, with a `readlink` that has no -f, as on
    older macOS. winsymlinks:sys makes links Git Bash reads without a Windows
    privilege."""
    made = subprocess.run(
        [_BASH, "-c", 'mkdir bin && ln -s "$1" bin/first.sh && ln -s bin/first.sh linked.sh '
         '&& [ -L linked.sh ] && [ -L bin/first.sh ]', "ln", _NEW],
        capture_output=True, check=False, stdin=subprocess.DEVNULL, timeout=60,
        cwd=str(tmp_path), env={**os.environ, "MSYS": "winsymlinks:sys"})
    assert made.returncode == 0, made.stderr
    old_readlink = ('case "$1" in -*) echo "illegal option" >&2; exit 1 ;; esac\n'
                    'PATH="${PATH#*:}" exec readlink "$1"')
    done, _ = _run("../linked.sh", tmp_path, _case(stubs={"readlink": old_readlink}))
    assert (done.returncode, done.stderr) == (0, b"")


def test_a_link_reached_through_a_linked_folder(tmp_path):
    """`..` in a link means the real parent folder, not the one in the typed path."""
    for name in ("real/bin", "real/skill", "skill"):
        (tmp_path / name).mkdir(parents=True)
    for name in (_NEW, _PORT):
        shutil.copy(name, tmp_path / "real" / "skill")
    made = subprocess.run(
        [_BASH, "-c", 'ln -s real/bin bin && ln -s ../skill/find-polluter.sh real/bin/run '
         '&& [ -L bin ] && [ -L bin/run ]'],
        capture_output=True, check=False, stdin=subprocess.DEVNULL, timeout=60,
        cwd=str(tmp_path), env={**os.environ, "MSYS": "winsymlinks:sys"})
    assert made.returncode == 0, made.stderr
    done, _ = _run("../bin/run", tmp_path, CASES["clean"])
    assert (done.returncode, done.stderr) == (0, b"")


# Each test waits for `go`, so the signal always lands while the first one runs.
_WAITING = {f"src/{n}.test.ts": "touch started; i=0; until [ -e go ] || [ $((i+=1)) -gt 600 ]; "
                                "do sleep 0.05; done" for n in "abc"}
_SIGNAL = """PATH="$(cd "$STUBS" && pwd):$PATH"; export PATH; unset STUBS
[ "$2" = group ] && set -m
bash "$1" MARK 'src/*.test.ts' > out 2> err &
pid=$!
i=0; until [ -e started ] || [ $((i+=1)) -gt 600 ]; do sleep 0.05; done
if [ "$2" = group ]; then kill -"$3" -- "-$pid"; else kill -"$3" "$pid"; fi
sleep 0.5; touch go
wait "$pid"; echo "$?" > status
sleep 1.5
"""


def _signalled(script, tmp_path, target, name, **env):
    root = _repo(tmp_path, _WAITING)
    subprocess.run([_BASH, "-c", _SIGNAL, "signal", script, target, name],
                   check=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, cwd=str(root),
                   timeout=crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S,
                   env=_env(STUBS=str(_stubs(tmp_path, {})).replace("\\", "/"), **env))
    return {item: (root / item).read_text(encoding="utf-8")
            for item in ("status", "out", "err", "npm.log")}


@pytest.mark.parametrize("target, name, status", [
    ("script", "TERM", "143"), ("script", "KILL", "137"), ("group", "INT", "130")])
def test_a_signal_to_the_script_stops_the_bisection(tmp_path, target, name, status):
    """No python may outlive the script and go on running tests. The first test's
    progress line is already out when the signal lands, which needs the flush.
    The old script is no reference for INT: on Git Bash it sometimes went on."""
    new = _signalled(_NEW, tmp_path, target, name)
    if name != "INT":
        assert new == _signalled(_OLD, tmp_path, target, name)
    assert (new["status"].strip(), new["err"]) == (status, "")
    assert len(new["npm.log"].splitlines()) == 1
    assert new["out"].splitlines()[-1] == "[1/3] Testing: ./src/a.test.ts"


def test_ctrl_c_works_whatever_encoding_python_prints_in(tmp_path):
    """The script asks python which system it is on; a byte order mark in the
    answer used to pick the wrong way to be stopped on Windows."""
    new = _signalled(_NEW, tmp_path, "group", "INT", PYTHONIOENCODING="utf-8-sig")
    assert (new["status"].strip(), new["err"]) == ("130", "")
    assert len(new["npm.log"].splitlines()) == 1


def test_an_ignored_interrupt_stays_ignored(tmp_path):
    """bash starts a background job with SIGINT ignored, and the old script kept it so."""
    old = _signalled(_OLD, tmp_path, "script", "INT")
    new = _signalled(_NEW, tmp_path, "script", "INT")
    assert new == old
    assert len(new["npm.log"].splitlines()) == 3


_CLOSED = """PATH="$(cd "$STUBS" && pwd):$PATH"; export PATH; unset STUBS
bash "$1" MARK 'src/*.test.ts' 2> err | { IFS= read -r _; exec < /dev/null; sleep 0.2; touch go; }
echo "${PIPESTATUS[0]}" > status
"""


def test_a_reader_that_leaves_stops_the_bisection_quietly(tmp_path):
    """`find-polluter.sh ... | head -1`."""
    seen = []
    for script in (_OLD, _NEW):
        root = _repo(tmp_path, _WAITING)
        subprocess.run([_BASH, "-c", _CLOSED, "closed", script], check=True,
                       stdin=subprocess.DEVNULL, capture_output=True, cwd=str(root),
                       timeout=crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S,
                       env={**os.environ, "STUBS": str(_stubs(tmp_path, {})).replace("\\", "/")})
        # A stdout that closes before the first test starts leaves no log at all.
        log = root / "npm.log"
        seen.append(((root / "status").read_text(encoding="utf-8").strip(),
                     (root / "err").read_text(encoding="utf-8"),
                     len(log.read_text(encoding="utf-8").splitlines()) if log.exists() else 0))
    assert [s[:2] for s in seen] == [("141", "")] * 2
    assert max(s[2] for s in seen) <= 1


def _only_these_pythons(pythons):
    """A clean run on a PATH where the only pythons are `pythons`: the script asks
    every one it can find, so this machine's own has to be out of sight."""
    tools = ("bash", "find", "sort", "cat", "ls")
    found = subprocess.run(
        [_BASH, "-c", 'for t; do type -P "$t" || exit 1; done', "tools", *tools],
        capture_output=True, check=True, stdin=subprocess.DEVNULL, timeout=60,
        text=True).stdout.splitlines()
    stubs = {t: f"#!/bin/sh\nexec '{path}' \"$@\"\n" for t, path in zip(tools, found)}
    return _case(stubs={**stubs, **pythons}, env={"ALONE": "1"})


_REAL_PYTHON = f"exec '{sys.executable}' \"$@\"".replace("\\", "/")


def test_a_missing_port_is_named(tmp_path):
    shutil.copy(_NEW, tmp_path / "lone.sh")
    done, _ = _run("../lone.sh", tmp_path, CASES["clean"])
    assert (done.returncode, done.stdout) == (1, b"")
    assert b"find_polluter.py is not beside this script" in done.stderr


@pytest.mark.parametrize("code", [49, 0])
def test_no_working_python_is_named(tmp_path, code):
    """The old script needed no python, so a missing one must not look like a
    verdict. Windows' `python3` can be a stub that only offers the Store."""
    broken = {name: f"echo 'Python was not found' >&2; exit {code}"
              for name in ("python3", "python", "py")}
    done, tree = _run(_NEW, tmp_path, _only_these_pythons(broken))
    assert (done.returncode, done.stdout) == (1, b"")
    assert b"no working python 3.6 or later found (tried python3, python, py)" in done.stderr
    assert "npm.log" not in tree


@pytest.mark.parametrize("works, code", [("python", 49), ("py", 49), ("python", 0)])
def test_a_python_that_does_not_start_is_passed_over(tmp_path, works, code):
    """One that only exits 0 would "run" the bisection and report success."""
    stubs = {name: f"exit {code}" for name in ("python3", "python", "py")}
    stubs[works] = _REAL_PYTHON
    done, tree = _run(_NEW, tmp_path, _only_these_pythons(stubs))
    assert (done.returncode, done.stderr) == (0, b"")
    assert len(tree["npm.log"].splitlines()) == 3


def test_a_stub_does_not_hide_a_python_of_the_same_name(tmp_path):
    """The Windows Store stub can come before an installed python3 on PATH."""
    stubs = {name: "exit 49" for name in ("python3", "python", "py")}
    done, tree = _run(_NEW, tmp_path, _only_these_pythons(
        {**stubs, "more/python3": _REAL_PYTHON}))
    assert (done.returncode, done.stderr) == (0, b"")
    assert len(tree["npm.log"].splitlines()) == 3


@pytest.mark.parametrize("version, code", [("3, 5, 9", 1), ("3, 6, 0", 0)])
def test_the_oldest_python_accepted_is_3_6(tmp_path, version, code):
    """A real python that claims another version when the script asks."""
    real = sys.executable.replace("\\", "/")
    claims = (f'[ "$1" = -I ] && shift\nif [ "$1" = -c ]; then exec \'{real}\' -c "import sys; '
              f'sys.version_info = ({version}, \'final\', 0)\n$2"; fi\nexec \'{real}\' "$@"')
    done, _ = _run(_NEW, tmp_path, _only_these_pythons(
        {name: claims for name in ("python3", "python", "py")}))
    assert done.returncode == code, done.stderr


def test_a_check_that_could_not_run_is_not_no_pollution(monkeypatch):
    spec = importlib.util.spec_from_file_location("find_polluter", _PORT)
    port = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(port)
    for code, expected in ((0, True), (1, False)):
        monkeypatch.setattr(port.Shell, "run",
                            lambda *_a, _c=code, **_k: types.SimpleNamespace(returncode=_c))
        assert port.Shell("bash").exists(b"MARK") is expected
    monkeypatch.setattr(port.Shell, "run",
                        lambda *_a, **_k: types.SimpleNamespace(returncode=127))
    with pytest.raises(SystemExit) as stop:
        port.Shell("bash").exists(b"MARK")
    assert "exit 127" in str(stop.value)
