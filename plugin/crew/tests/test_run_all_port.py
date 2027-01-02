"""Compare the standalone runner with its frozen predecessor in fresh repos."""
import ast
import os
from pathlib import Path
import random
import shlex
import shutil
import signal
import subprocess
import sys
import time

import pytest

import crew_fixtures

TESTS = Path(__file__).resolve().parent
TEMPLATES = TESTS.parent / "skills/crew-setup/templates"
OLD = "_verify/run-all.sh"
NEW = "_verify/run-all.py"
BASH = crew_fixtures.resolve_bash()
LIMIT = crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S
WIN = os.name == "nt"
WINDOWS = pytest.mark.skipif(not WIN, reason="needs Windows process and path handling")
RO = ["--read-only"]
ARGS = ["a b", "*", "", 'q"r', "t\\", "END", "a\\\\b", "$x", "`", "'", "/tmp/x"]
SHOW = b'#!/usr/bin/env bash\nfor a; do printf "%s <%s>\\n" "${#a}" "$a"; done\nexit 1\n'
ENV_CASE = b'# readonly: yes\nprintf "%s %s %s" "${ENV-none}" "${READONLY-none}" "$2" > seen\n'


def environment(root, **extra):
    path = [str(root / "bin"), os.environ["PATH"]]
    if WIN and BASH:
        path.insert(1, str(Path(BASH).parent.parent / "usr/bin"))
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "PATHEXT", "PROGRAMFILES") if k in os.environ}
    temp = str(root / "tmp")
    env.update(PATH=os.pathsep.join(path), LC_ALL="C.UTF-8", TMPDIR=temp, TEMP=temp, TMP=temp,
               PYTHONDONTWRITEBYTECODE="1")
    env.update(extra)
    return crew_fixtures.isolated_home_env(root / "home", env)


def build(root, files):
    for folder in ("bin", "tmp", "_verify/cases"):
        (root / folder).mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if data is None:
            path.mkdir()
        else:
            path.write_bytes(data)
            if name.startswith("bin/"):
                path.chmod(0o755)


def tree(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() if p.is_file() else None for p in root.rglob("*")}


def prepare(root, files, runs=(), clean=False):
    old = (TESTS / "data/run_all_frozen.sh").read_bytes()
    new = (TEMPLATES / NEW).read_bytes()
    shell = "".join("run " + " ".join(map(shlex.quote, args)) + "\n" for args in runs)
    python = "".join(f"    run(*{args!r})\n" for args in runs)
    old = old.replace(b"# Every case", shell.encode() + b"# Every case")
    new = new.replace(b"    cases()", python.encode() + b"    cases()")
    if clean:
        old = old.replace(b"cleanup() {", b"cleanup() { touch cleaned;")
        new = new.replace(b"def cleanup():", b'def cleanup():\n    Path("cleaned").touch()')
    build(root, {OLD: old, NEW: new, "bin/show": SHOW,
                 **{"_verify/cases/" + name: data for name, data in files.items()}})


def execute(root, command, env, cwd=None, limit=LIMIT):
    if not command[0]:
        pytest.skip("needs a bash that runs the frozen script")
    result = subprocess.run(command, cwd=cwd or root, env=env, input=b"from stdin\n", capture_output=True,
                            check=False, timeout=limit)
    # Windows removes a delete-on-close log when the last background writer exits.
    wait_for(lambda: not list((root / "tmp").iterdir()))
    return result.returncode, result.stdout, result.stderr, tree(root)


def differences(old, new, allowed):
    """Only the named byte substitutions may differ. Each must actually occur."""
    for field, before, after in allowed:
        assert before in old[field] and after in new[field]
        old[field] = old[field].replace(before, after, 1)
    assert old == list(new)
    return new


def same(tmp, files=None, args=(), runs=(), allowed=(), inside=False, limit=LIMIT, **extra):
    results = []
    for script, exe in ((OLD, BASH), (NEW, sys.executable)):
        root = tmp / script[-2:]
        prepare(root, files or {}, runs)
        cwd = root / "_verify/cases" if inside else root
        results.append(execute(root, [exe, ("../../" if inside else "") + script, *args],
                               environment(root, **extra), cwd, limit))
    return differences(list(results[0]), results[1], allowed)


def test_syntax():
    assert (TEMPLATES / NEW).read_bytes().startswith(b"#!/usr/bin/env python3\n")
    ast.parse((TEMPLATES / NEW).read_bytes(), feature_version=(3, 8))


@pytest.mark.parametrize("args", [[], ["--env", ""], ["--env="], ["--env", "--read-only"],
                                  ["--env", "prod", "--env=dev"], ["-x", "junk"], ["--env=PROD"],
                                  ["--read-only=1"], ["--env", "東京"], ["--env=prod"], ["--env", "production"],
                                  RO + ["--env=prod"], ["--env=production", *RO]])
def test_args(tmp_path, args):
    same(tmp_path, {"env.sh": ENV_CASE, "write.sh": b":"}, args)


@pytest.mark.parametrize("env", [{"READONLY": "1"}, {"ENV": "qa"}, {"ENV": ""}, {"ENV": "qa", "READONLY": "0"}])
def test_exports(tmp_path, env):
    same(tmp_path, {"env.sh": ENV_CASE}, **env)
    same(tmp_path / "explicit", {"env.sh": ENV_CASE}, RO + ["--env=x"], **env)


def test_missing_value(tmp_path):
    same(tmp_path, args=["--env"], allowed=[(2, b"_verify/run-all.sh: line 13: $2: unbound variable\n",
                                             b"FAIL --env needs a value\n")])  # D1


def test_counts_exported(tmp_path):
    result = same(tmp_path, {"x.sh": b'echo "$PASS $FAIL $SKIP"; exit 1'}, PASS="4", FAIL="5", SKIP="6",
                  allowed=[(1, b"| 0 0 0\n", b"| 4 5 6\n")])  # D3
    assert result[0] == 1


def test_relative(tmp_path):
    assert b"0 passed" in same(tmp_path, {"x.sh": b":"}, inside=True)[1]


@pytest.mark.parametrize("codes", [[0], [1], [3], [77], [126], [0, 1, 3, 77, 126]])
def test_status(tmp_path, codes):
    same(tmp_path, {f"{i}.sh": f"exit {rc}".encode() for i, rc in enumerate(codes)})


MARKERS = [b"# readonly: yes", b"# readonly: yesterday", b":\n# readonly: yes", b"# readonly: yes\r",
           b" # readonly: yes", b"# readonly: no", b"# READONLY: YES", b"#readonly: yes", b"# readonly:\tyes"]


def test_markers_and_names(tmp_path):
    files = {f"{i}.sh": marker + b"\n:" for i, marker in enumerate(MARKERS)}
    files.update({name: ENV_CASE for name in ("sp ace.sh", "star[1].sh", ".hid.sh", "x.SH", "été.sh")})
    files["d.sh"] = None
    files["text.sh"] = b": <<END\n# readonly: yes\nEND\n"
    same(tmp_path, files, RO)


def emit(data, code=1):
    return b"printf '" + b"".join(b"\\%03o" % c for c in data) + b"'\nexit %d\n" % code


def null_warning(count):
    # D4. Older Bash releases silently discard NUL.
    if not BASH:
        pytest.skip("needs bash for the NUL diagnostic")
    version = subprocess.run([BASH, "-c", 'echo "$BASH_VERSION"'], capture_output=True, check=True, timeout=LIMIT)
    if int(version.stdout.split(b".")[0]) < 4 or not count:
        return []
    warning = b"_verify/run-all.sh: line 50: warning: command substitution: ignored null byte in input\n"
    return [(2, warning * count, b"")]


def test_tails(tmp_path):
    tails = [b"1\n2\n3\n4\n5\n6\n7", b"a\n\nb\n\n", b"\n\n", b"\xff\x00\\", b"a\r\nb\r\n", b"c\r",
             b"z" * 80000 + b"\n1\n2\n3\n4\n5\n"]
    same(tmp_path, {f"{i}.sh": emit(data) for i, data in enumerate(tails)}, allowed=null_warning(1))


def test_input_and_startup(tmp_path):
    same(tmp_path, {"x.sh": b"read -r value; echo \"$value\"; exit 1", "startup":
         b'[[ $0 == _verify/run-all.sh ]] || echo startup\n'},
         BASH_ENV="_verify/cases/startup")


def test_background(tmp_path):
    same(tmp_path, {"x.sh": b"sleep 12 &\necho done; exit 1"}, limit=6)


def test_run(tmp_path):
    same(tmp_path, runs=[["args", "show", *ARGS], ["empty"], ["missing", "no-such-command"]],
         allowed=[(1, b"_verify/run-all.sh: line 49: no-such-command: command not found",
                   b"_verify/run-all.py: line 1: no-such-command: command not found")])  # D5


def test_missing_tmp(tmp_path):
    folder = "absent"
    if WIN:
        path = (tmp_path / "sh/absent").as_posix()
        folder = "/" + path[0].lower() + path[2:]
    expected = f"mktemp: failed to create file via template '{folder}/tmp.XXXXXXXXXX': No such file or directory\n"
    if sys.platform == "darwin":
        expected = "mktemp: mkstemp failed on absent/tmp.XXXXXXXX: No such file or directory\n"
    same(tmp_path, {"x.sh": b":"}, TMPDIR="absent", LC_ALL="C", allowed=[(2, expected.encode(), b"")])  # D6


@pytest.mark.parametrize("seed", [int(os.getenv("CREW_RUN_SEED", "433")), 434])
def test_random(tmp_path, seed):
    print("CREW_RUN_SEED =", seed)
    rng = random.Random(seed)
    files, runs, warnings = {}, [], 0
    for i in range(24):
        marker = rng.choice(MARKERS)
        data = bytes(rng.choices(b"\r\n\n\x00\xff ab", k=rng.randrange(1, 70)))
        files[f"{i}.sh"] = marker + b"\n" + emit(data, rng.choice([0, 1, 77, 126]))
        lines = data.split(b"\n")
        tail = lines[:-1] if data.endswith(b"\n") else lines
        warnings += marker.split(b"\n")[-1].startswith(b"# readonly: yes") and b"\0" in b"\n".join(tail[-5:])
        runs.append([str(i), "show", *rng.choices(ARGS, k=6)])
    same(tmp_path, files, RO, runs, null_warning(warnings))


def test_python(tmp_path):
    files = {"x.py": b"# readonly: yesterday\nraise SystemExit(1)", "x.sh": ENV_CASE,
             "_helper.py": b"raise SystemExit(1)", "y.py": b"raise SystemExit(77)"}
    prepare(tmp_path, files)
    for args, line in [([], b"SKIP y (exit 77: tool or environment absent)"),
                       (RO, b"SKIP y (not declared '# readonly: yes')")]:
        old = execute(tmp_path, [BASH, OLD, *args], environment(tmp_path))
        assert old[:3] == (0, b"REGRESSION target: dev (read-only)\nPASS x\n"
                           b"REGRESSION: 1 passed, 0 failed, 0 skipped against dev\n", b"")
        result = execute(tmp_path, [sys.executable, NEW, *args], environment(tmp_path))
        assert result[:3] == (1, b"REGRESSION target: dev (read-only)\nFAIL x: python3 _verify/cases/x.py --env dev\n"
                              b"PASS x\n" + line + b"\nREGRESSION: 1 passed, 1 failed, 1 skipped against dev\n", b"")


@pytest.mark.skipif(getattr(os, "geteuid", lambda: 0)() == 0, reason="mode 000 cannot deny reads on Windows or as root")
def test_unreadable(tmp_path):
    prepare(tmp_path, {"x.sh": ENV_CASE})
    path = tmp_path / "_verify/cases/x.sh"
    mode = path.stat().st_mode
    path.chmod(0)
    try:
        result = subprocess.run([sys.executable, NEW, *RO], cwd=tmp_path, env=environment(tmp_path),
                                capture_output=True, timeout=LIMIT, check=False)
    finally:
        path.chmod(mode)
    assert result.returncode == 0 and b"SKIP x (not declared '# readonly: yes')" in result.stdout


@WINDOWS
@pytest.mark.parametrize("first, body", [
    ("a.sh", b"touch started\nkill -INT $$\n"),
    ("a.py", b"from pathlib import Path\nPath('started').touch()\nraise SystemExit(130)\n"),
])
def test_child_interrupt(tmp_path, first, body):
    prepare(tmp_path, {first: body, "b.py": b"from pathlib import Path\nPath('later').touch()\n"}, clean=True)
    status, out, err, files = execute(tmp_path, [sys.executable, NEW], environment(tmp_path))
    assert "started" in files and "later" not in files and "cleaned" in files
    assert status == 130 and not err
    assert out == b"REGRESSION target: dev (read-only)\n"


@pytest.mark.parametrize("entry", ["", "."])
def test_no_bash(tmp_path, entry):
    prepare(tmp_path, {"x.py": b"", "y.sh": b":"})
    if WIN:
        for name in ("bash.exe", "git.exe"):
            shutil.copyfile(sys.executable, tmp_path / name)
    env = environment(tmp_path, PATH=entry + os.pathsep + str(tmp_path / "bin"), PROGRAMFILES=str(tmp_path))
    status, out, err, _ = execute(tmp_path, [sys.executable, NEW], env)
    assert status == 1 and b"PASS x\nFAIL y:" in out and b"bash not found" in out and not err


def plant_tools(root, env):
    if not BASH:
        pytest.skip("needs real bash")
    for name in ("bash.exe", "git.exe"):
        shutil.copyfile(sys.executable, root / name)
    env["PATH"] = "." + os.pathsep + env["PATH"]


@WINDOWS
def test_real_bash(tmp_path):
    prepare(tmp_path, {"x.sh": ENV_CASE})
    env = environment(tmp_path)
    plant_tools(tmp_path, env)
    status, out, err, files = execute(tmp_path, [sys.executable, NEW], env)
    assert status == 0 and not err and files["seen"] == b"none none dev", out


@pytest.mark.parametrize("args", [["--env", "prod"], ["--env"], []])
def test_cleanup(tmp_path, args):
    prepare(tmp_path, {"x.sh": b"exit 1"}, clean=True)
    status, _, _, files = execute(tmp_path, [sys.executable, NEW, *args], environment(tmp_path))
    assert status == 1 and ("cleaned" in files) == (not args)


def test_typo(tmp_path):
    prepare(tmp_path, {}, clean=True)
    script = tmp_path / NEW
    script.write_bytes(script.read_bytes().replace(b"    cases()", b"    casess()"))
    status, _, err, files = execute(tmp_path, [sys.executable, NEW], environment(tmp_path))
    assert status != 0 and b"NameError" in err and "cleaned" in files


def test_closed(tmp_path):
    prepare(tmp_path, {}, clean=True)
    read, write = os.pipe()
    os.close(read)
    with os.fdopen(write, "wb") as stream:
        done = subprocess.run([sys.executable, NEW], cwd=tmp_path, env=environment(tmp_path),
                              stdout=stream, stderr=subprocess.PIPE, check=False, timeout=LIMIT)
    assert (done.returncode, done.stderr) == (141, b"")
    assert not (tmp_path / "cleaned").exists()  # The initial banner failed before checks().


def locale_name():
    if WIN or not shutil.which("locale"):
        return None
    names = subprocess.run([shutil.which("locale"), "-a"], capture_output=True, check=True, timeout=LIMIT)
    return next((s.decode("ascii") for s in names.stdout.split() if s.lower() in (b"en_us.utf8", b"en_us.utf-8")), None)


def test_order(tmp_path):
    locale = locale_name()
    files = {"a.sh": b":", "Z.sh": b":"}
    if locale:
        same(tmp_path, files, LC_ALL=locale, allowed=[(1, b"PASS a\nPASS Z", b"PASS Z\nPASS a")])
    else:
        prepare(tmp_path, files)
        assert b"PASS Z\nPASS a" in execute(tmp_path, [sys.executable, NEW], environment(tmp_path))[1]


@WINDOWS
def test_conversion(tmp_path):
    prepare(tmp_path, {"x.sh": b'printf %s "$API_BASE" > seen'})
    env = environment(tmp_path, API_BASE="/api/v1")
    for script, cmd, expected in [(OLD, "bash", True), (NEW, shlex.quote(Path(sys.executable).as_posix()), False),
                                  (NEW, shlex.quote(Path(sys.executable).as_posix()), True)]:
        if script == NEW and expected:
            env["MSYS2_ENV_CONV_EXCL"] = "API_BASE"
        result = execute(tmp_path, [BASH, "-c", f"{cmd} {script}"], env)
        value = result[3]["seen"]
        assert result[0] == 0 and value.endswith(b"/api/v1") and (value == b"/api/v1") == expected
    same(tmp_path / "arg", {"x.sh": ENV_CASE}, ["--env", "/qa"], MSYS_NO_PATHCONV="1")


def ready_within(predicate, seconds):
    end = time.monotonic() + seconds
    while not predicate():
        if time.monotonic() >= end:
            return False
        time.sleep(0.03)
    return True


def wait_for(predicate):
    assert ready_within(predicate, 15)


def interrupted(root, command, event):
    case = (b"trap 'touch trapped' EXIT\ntouch started\n"
            b"for ((i=0;i<100;i++)); do [ -f go ] && break; sleep .05; done\ntouch finished\n")
    prepare(root, {"x.sh": case}, clean=True)
    if not command[0] or not BASH:
        pytest.skip("needs bash for the running case")
    with subprocess.Popen(command, cwd=root, env=environment(root),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
        try:
            wait_for((root / "started").exists)
            if event:
                proc.send_signal(event)
                (root / "go").touch()
            out, err = proc.communicate(timeout=LIMIT)
        finally:
            proc.kill()
    wait_for((root / "trapped").exists)
    wait_for(lambda: not list((root / "tmp").iterdir()))
    return proc.returncode, out, err, tree(root)


@pytest.mark.skipif(WIN, reason="runner-only POSIX signals")
@pytest.mark.parametrize("name", ["SIGTERM", "SIGINT", "SIGHUP"])
def test_signals(tmp_path, name):
    event = getattr(signal, name)
    old = interrupted(tmp_path / "old", [BASH, OLD], event)
    new = interrupted(tmp_path / "new", [sys.executable, NEW], event)
    assert old == new and new[0] == 128 + event and "cleaned" in new[3]


@WINDOWS
def test_kill(tmp_path):
    python = shlex.quote(Path(sys.executable).as_posix())
    shell = (f"{python} {NEW} & pid=$!; until test -f started; do sleep .02; done; "
             "kill -TERM $pid; wait $pid")
    status, out, err, files = interrupted(tmp_path, [BASH, "-c", shell], None)
    assert "finished" not in files and "go" not in files
    assert out == b"REGRESSION target: dev (read-only)\n"
    assert status == 143 and "cleaned" not in files
    assert err == b""


def break_attempt(root):
    # Use only builtins after startup. A fork during BREAK can orphan a second log holder.
    case = (b"cat /proc/$$/winpid > winpid || exit 1\n: > started\n"
            b"while [[ ! -f go && $SECONDS -lt 10 ]]; do :; done\n")
    prepare(root, {"x.sh": case}, clean=True)
    env = environment(root)
    output = root / "output"
    with output.open("wb") as stream, subprocess.Popen(
            [sys.executable, NEW], cwd=root, env=env, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
            stdout=stream, stderr=subprocess.STDOUT) as proc:
        try:
            wait_for((root / "started").exists)
            proc.send_signal(signal.CTRL_BREAK_EVENT)
            (root / "go").touch()
            if ready_within(lambda: proc.poll() is not None, 20):
                assert proc.returncode == 130
                assert (root / "cleaned").exists()
                assert output.read_bytes() == b"REGRESSION target: dev (read-only)\n"
                if ready_within(lambda: not list((root / "tmp").iterdir()), 3):
                    return True
        finally:
            proc.kill()
            proc.wait(timeout=LIMIT)
            # Git Bash can hang after BREAK, holding the delete-on-close log open.
            if list((root / "tmp").iterdir()):
                pid = int((root / "winpid").read_bytes())
                taskkill = Path(env["SYSTEMROOT"]) / "System32/taskkill.exe"
                subprocess.run([taskkill, "/F", "/PID", str(pid)], env=env, timeout=LIMIT, check=True)
                wait_for(lambda: not list((root / "tmp").iterdir()))
    return False


@WINDOWS
def test_break(tmp_path):
    for attempt in range(1, 6):
        if break_attempt(tmp_path / str(attempt)):
            return
        print(f"CTRL_BREAK attempt {attempt} hung")
    pytest.fail("All five CTRL_BREAK attempts hung")
