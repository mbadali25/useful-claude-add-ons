"""CLDDEV-332: `detect.py` gives the same report as the script it came from.

`tests/data/detect_frozen.sh` is `detect.sh` as it was before its body moved to
Python. Each case builds one repo, runs the frozen script and today's
`detect.sh` in it, and compares the exit code, stdout and stderr, and that
neither changed the repo. The expected answer always comes from the frozen
script. Do not edit the frozen copy to make a case pass.

PATH is cut down to a stub folder, bash's own tools and git, so what this
machine has installed does not decide which branches a case reaches. Off
Windows those folders also hold whatever is installed system-wide, so there a
copy of them made of links, without the tools the report looks for, is used.
"""
import importlib.util
import os
import re
import shutil
import subprocess
import sys

import pytest

import context
import crew_fixtures

_ROOT = context._ROOT  # pylint: disable=protected-access
_DIR = os.path.join(_ROOT, "skills", "crew-setup", "scripts")
_NEW = os.path.join(_DIR, "detect.sh").replace("\\", "/")
_OLD = os.path.join(_ROOT, "tests", "data", "detect_frozen.sh").replace("\\", "/")

_BASH = crew_fixtures.resolve_bash()
pytestmark = pytest.mark.skipif(_BASH is None, reason="needs bash")

_PATH = ('g="$(command -v git)"; '
         'PATH="$(cd "$STUBS" && pwd):${SYSTEM_PATH:-/usr/bin:/bin:${g%/*}}"; '
         'export PATH; unset STUBS SYSTEM_PATH; ')
_SYSTEM_DIRS = ("/usr/bin", "/bin")
_LAUNCH = _PATH + 'exec bash "$1"'
_REAL_PYTHON = f"exec '{sys.executable}' \"$@\"".replace("\\", "/")
_TOOLS = ("codex", "ruff", "tflint", "terraform-docs", "phpstan", "pwsh", "mmdc", "aws",
          "az", "uvx")
_ANGULAR = "x = angular.module('a')"


@pytest.fixture(scope="module", autouse=True)
def system_tools(tmp_path_factory):
    """Sets SYSTEM_PATH for both scripts. Git Bash's own folders hold none of
    `_TOOLS`, and linking them needs a Windows privilege, so Windows uses them
    as they are."""
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("SYSTEM_PATH", raising=False)
        if os.name != "nt":
            farm = tmp_path_factory.mktemp("system-tools")
            found = [entry for folder in _SYSTEM_DIRS if os.path.isdir(folder)
                     for entry in os.scandir(folder)]
            # git may live elsewhere, in a folder with tools of its own.
            git = shutil.which("git")
            wanted = {entry.name: entry.path for entry in reversed(found)}
            if git:
                wanted["git"] = git
            for name, path in wanted.items():
                if name not in _TOOLS:
                    os.symlink(path, farm / name)
            patch.setenv("SYSTEM_PATH", str(farm))
        yield


def _case(*names, files=None, tools=(), env=None, git=None, stubs=None):
    """A name ending in "/" is a folder."""
    return {"files": {**dict.fromkeys(names, "x"), **(files or {})}, "env": env or {},
            "git": git, "stubs": {**dict.fromkeys(tools, "exit 0"), **(stubs or {})}}


CASES = {
    "empty": _case(),
    "every-stack": _case("a.sln", "requirements.txt", "package.json", "composer.json", "a.tf",
                         "pom.xml", "go.mod", "Cargo.toml", "Gemfile", "a.psd1",
                         files={"a.js": _ANGULAR}),
    "second-spellings": _case("a.csproj", "pyproject.toml", "build.gradle", "a.psm1",
                              "scripts/smoke.sh", "azure-pipelines.yml", "playwright.config.ts",
                              "vendor/bin/phpstan"),
    "third-spellings": _case("build.gradle.kts", ".gitlab-ci.yml"),
    "set-up-repo": _case("_verify/smoke.sh", "scripts/smoke.sh", "_verify/run-all.sh",
                         ".github/workflows/a.yml", ".crew/config.json", "CLAUDE.md",
                         "a.tf", ".terraform-docs.yml", "playwright.config.js"),
    "docs-config-without-terraform": _case(".terraform-docs.yml"),
    "folders-with-file-names": _case(
        "requirements.txt/", "package.json/", "CLAUDE.md/", ".crew/config.json/",
        "_verify/smoke.sh/", ".terraform-docs.yml/", "vendor/bin/phpstan/", "go.mod/"),
    "a-file-named-workflows": _case(".github/workflows"),
    "names-a-glob-leaves-out": _case(".a.tf", ".a.sln", "b.TF", "b.SLN", "c.tf.bak", "sub/d.tf"),
    # `ls *.tf` on one folder lists what is in it, and prints nothing for an empty one.
    "one-empty-tf-folder": _case("m.tf/"),
    "one-tf-folder-with-hidden-files": _case("m.tf/.keep"),
    "one-tf-folder-with-files": _case("m.tf/main"),
    "two-empty-tf-folders": _case("m.tf/", "n.tf/"),
    "empty-sln-and-psm1-folders": _case("m.sln/", "m.psm1/"),
    "angular-in-node-modules": _case(files={"node_modules/a/b/c/.x.js": "\n\n  " + _ANGULAR}),
    "angular-in-other-files": _case(files={"a.ts": _ANGULAR, "a.JS": _ANGULAR, "a.js.map": _ANGULAR,
                                           "b.js": "angularmodule Angular.module", "d.js/": ""}),
    "angular-dot-is-any-character": _case(files={"a.js": "angular[module"}),
    "angular-dot-is-a-wide-character": _case(files={"a.js": "angular\u20acmodule"},
                                             env={"LC_ALL": "C.UTF-8"}),
    "angular-dot-is-a-carriage-return": _case(files={"a.js": "angular\rmodule"}),
    "angular-dot-is-not-a-newline-or-nul": _case(files={"a.js": "angular\nmodule",
                                                        "b.js": "angular\0module"}),
    "angular-in-a-binary": _case(files={"a.js": b"\0\xff\xfe\n angular.module \xff"}),
    "tests-counted": _case(
        "a_test.py", "Spec.js", "deep/er/MyTESTs.cs", "deep/node_modules/inspect.txt",
        "tests/plain.py", ".hidden/.test", "contest/latest", "node_modules/test.js",
        "node_modules/x/spec.js", "te_st.py", "caf\u00e9 test"),
    "migrations-in-capitals": _case("src/db/Migrations/1.sql"),
    "migrate-in-node-modules": _case("node_modules/a/migrate/"),
    "files-and-near-names-are-not-migrations": _case("migrations", "a/migrate", "b/migrations2/"),
    "conventions-by-depth": _case("a/b/qa/", "a/b/c/spec/", "Qa/", "qa2/", "d/_tests/", "e/spec"),
    "conventions-stop-at-four": _case("a/qa/", "b/spec/", "c/_verify/", "d/_test/", "e/qa/",
                                      "f/_test_x/"),
    "conventions-nested": _case("qa/spec/_verify/"),
    "conventions-test-folders": _case("_test1/_test2/_test3/_test4/"),
    "conventions-not-in-node-modules-or-git": _case(
        "node_modules/qa/", ".git/spec/", "node_modules/a/_test/", "a/node_modules/qa/"),
    "conventions-not-ascii": _case("_test caf\u00e9/"),
    "every-tool": _case(tools=_TOOLS),
    "some-tools": _case(tools=("tflint", "pwsh", "az")),
    "aws-and-uvx": _case(tools=("aws", "uvx", "phpstan")),
    "pwsh-at-its-windows-path": _case(
        *(() if os.name == "nt" else ("C:/Program Files/PowerShell/7/pwsh.exe",))),
    "branch": _case("a_test.py", git="topic/caf\u00e9=/x"),
    "no-commit-yet": _case(git=""),
    "global-find-skills": _case(files={"@HOME@/.claude/skills/find-skills/": ""}),
    "find-skills-is-a-file": _case(files={"@HOME@/.claude/skills/find-skills": "x"}),
    "named-by-the-project-variable": _case("sub dir/go.mod", "pom.xml",
                                           env={"CLAUDE_PROJECT_DIR": "sub dir"}),
    "empty-project-variable": _case("go.mod", env={"CLAUDE_PROJECT_DIR": ""}),
    "project-found-through-cdpath": _case("up/sub/go.mod", env={"CLAUDE_PROJECT_DIR": "sub",
                                                                "CDPATH": "up"}),
    "missing-project": _case(env={"CLAUDE_PROJECT_DIR": "gone"}),
    "msys-conversion-off": _case("go.mod", "qa/", git="main", env={
        "MSYS_NO_PATHCONV": "1", "MSYS2_ARG_CONV_EXCL": "*"}),
    # Sourced by every bash that starts, so a python that is a bash script prints it.
    "bash-env-prints": _case("go.mod", files={"env.sh": "echo some noise; echo warned >&2"},
                             env={"BASH_ENV": "./env.sh"}),
    "bash-env-defines-a-tool": _case(files={"env.sh": "codex() { :; }"},
                                     env={"BASH_ENV": "./env.sh"}),
    "path-longer-than-260": _case("/".join("abc"[i] * 100 for i in range(3)) + "/migrate/a_test"),
}


def _long(path):
    return "\\\\?\\" + os.path.abspath(path) if os.name == "nt" else str(path)


def _write(root, name, body):
    path = _long(root / name)
    if name.endswith("/"):
        os.makedirs(path, exist_ok=True)
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(body if isinstance(body, bytes) else body.encode("utf-8"))


def _repo(tmp_path, case):
    root, home, stubs = (tmp_path / name for name in ("repo", "home", "stubs"))
    for folder in (root, home, stubs):
        folder.mkdir()
    for name, body in case["files"].items():
        if name.startswith("@HOME@/"):
            _write(home, name[len("@HOME@/"):], body)
        else:
            _write(root, name, body)
    for name, body in {"python3": _REAL_PYTHON, **case["stubs"]}.items():
        path = stubs / name
        path.write_text(f"#!/usr/bin/env bash\n{body}\n", encoding="utf-8", newline="\n")
        path.chmod(0o755)
    if case["git"] is not None:
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
               "-c", "commit.gpgsign=false", "-c", "core.hooksPath="]
        subprocess.run([*git, "init", "-q"], cwd=root, check=True)
        if case["git"]:
            subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], cwd=root, check=True)
            subprocess.run([*git, "checkout", "-q", "-b", case["git"]], cwd=root, check=True)
    return root


def _env(tmp_path, extra):
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_PROJECT_DIR", "BASH_ENV")}
    return {**env, "HOME": str(tmp_path / "home"), "GIT_CEILING_DIRECTORIES": str(tmp_path),
            "STUBS": str(tmp_path / "stubs").replace("\\", "/"), **extra}


def _run(script, tmp_path, case, cwd=None):
    return subprocess.run([_BASH, "-c", _LAUNCH, "launch", script], capture_output=True,
                          check=False, stdin=subprocess.DEVNULL, cwd=str(cwd or tmp_path / "repo"),
                          timeout=crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S,
                          env=_env(tmp_path, case["env"]))


def _tree(root):
    return sorted(os.path.join(at, name) for at, dirs, files in os.walk(_long(root))
                  for name in dirs + files)


def _stderr(done):
    """bash names the script and line it complains about, and both differ."""
    return re.sub(rb"(?m)^.*(detect|detect_frozen)\.sh: line \d+: ", b"", done.stderr)


def _same(tmp_path, case):
    before = _tree(tmp_path / "repo")
    old, new = _run(_OLD, tmp_path, case), _run(_NEW, tmp_path, case)
    assert new.stdout == old.stdout
    assert (new.returncode, _stderr(new)) == (old.returncode, _stderr(old))
    assert _tree(tmp_path / "repo") == before
    return old.stdout.decode("utf-8")


@pytest.mark.parametrize("name", CASES)
def test_same_report_as_the_old_script(tmp_path, name):
    _repo(tmp_path, CASES[name])
    _same(tmp_path, CASES[name])


@pytest.mark.parametrize("extra", [(), ("_verify/run-all.sh",)])
def test_python_regression_runner(tmp_path, extra):
    case = _case("_verify/run-all.py", *extra)
    _repo(tmp_path, case)
    result = _run(_NEW, tmp_path, case)
    assert result.returncode == 0, result.stderr
    assert b"regression:      present" in result.stdout


# Two scripts that both saw nothing would agree, so what the frozen script says
# is pinned where a case depends on this file having built it properly.
@pytest.mark.parametrize("name, lines", {
    "empty": ["stack:             unknown", "cloud:           ", "branch:          not a git repo",
              "tests:           0 files matching test/spec", "find-skills:     not global"],
    "every-stack": ["stack:            dotnet python node php terraform java go rust ruby "
                    "powershell angularjs"],
    "tests-counted": ["tests:           7 files matching test/spec"],
    "conventions-stop-at-four": ["conventions:     ./a/qa ./b/spec ./c/_verify ./d/_test "]
                                if os.name == "nt" else [],
    "every-tool": ["linters:          ruff tflint terraform-docs phpstan pwsh",
                   "cloud:           aws az uvx ", "codex:           available"],
    "branch": ["branch:          topic/caf\u00e9=/x"],
    "no-commit-yet": ["branch:          HEAD", "not a git repo"],
    "bash-env-prints": ["some noise", "stack:            go"],
    "bash-env-defines-a-tool": ["codex:           available"],
    "path-longer-than-260": ["migrations:      present",
                             "tests:           1 files matching test/spec"],
}.items())
def test_the_cases_reach_what_they_are_named_for(tmp_path, name, lines):
    _repo(tmp_path, CASES[name])
    said = _run(_OLD, tmp_path, CASES[name]).stdout.decode("utf-8").split("\n")
    assert [line for line in lines if line not in said] == []


def test_links_are_not_followed_and_unreadable_folders_are_passed_over(tmp_path):
    case = _case("real/a_test.py", "real/qa/", "real/migrations/", files={"real/a.js": _ANGULAR})
    root = _repo(tmp_path, case)
    os.rename(root / "real", tmp_path / "elsewhere")
    if os.name == "nt":
        # A junction: what pnpm fills node_modules with, and it needs no privilege.
        import _winapi  # pylint: disable=import-outside-toplevel,import-error
        _winapi.CreateJunction(str(tmp_path / "elsewhere"), str(root / "linked"))
    else:
        os.symlink(tmp_path / "elsewhere", root / "linked")
        os.symlink(tmp_path / "elsewhere", root / "migrate")
        os.symlink(tmp_path / "elsewhere", root / "m.tf")
        os.symlink("nowhere", root / "a.sln")
        os.symlink(tmp_path / "elsewhere" / "a.js", root / "test.js")
        (root / "shut" / "qa").mkdir(parents=True)
        (root / "shut.js").write_text(_ANGULAR, encoding="utf-8")
        (root / "shut").chmod(0)
        (root / "shut.js").chmod(0)
    try:
        said = _same(tmp_path, case)
        if os.name != "nt":
            (root / "m.tf").unlink()
            (root / "shut").rename(root / "shut.tf")
            _same(tmp_path, case)
    finally:
        for name in ("shut", "shut.tf"):
            if (root / name).exists():
                (root / name).chmod(0o755)
    assert "tests:           0 files" in said
    assert "migrations:      none" in said


def test_a_relative_script_path_finds_its_neighbour(tmp_path):
    _repo(tmp_path, _case("go.mod"))
    (tmp_path / "other" / "scripts").mkdir(parents=True)
    case = _case(env={"CLAUDE_PROJECT_DIR": str(tmp_path / "repo").replace("\\", "/"),
                      "CDPATH": str(tmp_path / "other")})
    want = _run(_OLD, tmp_path, case)
    for script, cwd in (("./detect.sh", _DIR), ("detect.sh", _DIR),
                        ("scripts/detect.sh", os.path.dirname(_DIR)),
                        (os.path.normpath(_NEW), tmp_path)):
        done = _run(script, tmp_path, case, cwd=cwd)
        assert (done.returncode, done.stdout, done.stderr) == (0, want.stdout, b""), script


def test_a_symlink_to_the_script_still_works(tmp_path):
    """A relative link to an absolute one, with a `readlink` that has no -f, as on
    older macOS. winsymlinks:sys makes links Git Bash reads without a Windows
    privilege."""
    case = _case("go.mod", stubs={
        "readlink": 'case "$1" in -*) echo "illegal option" >&2; exit 1 ;; esac\n'
                    'PATH="${PATH#*:}" exec readlink "$1"'})
    _repo(tmp_path, case)
    made = subprocess.run(
        [_BASH, "-c", 'mkdir bin && ln -s "$1" bin/first.sh && ln -s bin/first.sh linked.sh '
         '&& [ -L linked.sh ] && [ -L bin/first.sh ]', "ln", _NEW],
        capture_output=True, check=False, stdin=subprocess.DEVNULL, timeout=60,
        cwd=str(tmp_path), env={**os.environ, "MSYS": "winsymlinks:sys"})
    assert made.returncode == 0, made.stderr
    done = _run("../linked.sh", tmp_path, case)
    assert (done.returncode, done.stderr) == (0, b"")
    assert done.stdout == _run(_OLD, tmp_path, case).stdout


def _port():
    spec = importlib.util.spec_from_file_location("crew_setup_detect", _NEW[:-2] + "py")
    port = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(port)
    return port


@pytest.mark.parametrize("where, want", [
    (r"C:\repo", r"\\?\C:\repo"), (r"\\host\share\repo", r"\\?\UNC\host\share\repo"),
    (r"\\?\C:\repo", r"\\?\C:\repo")])
def test_windows_is_given_the_spelling_with_no_length_limit(monkeypatch, where, want):
    """The long-path case above cannot tell on a Windows set to allow them anyway."""
    port = _port()
    monkeypatch.setattr(port.os, "getcwd", lambda: where)
    assert port.here() == (want if os.name == "nt" else where)


def test_linters_on_a_machine_with_and_without_pwsh(tmp_path, monkeypatch):
    """Most machines have a pwsh the cases above cannot hide from bash."""
    port = _port()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(port, "PWSH", str(tmp_path / "pwsh.exe"))
    assert dict(port.report("", []))["linters:"] == " none installed"
    (tmp_path / "pwsh.exe").write_bytes(b"")
    (tmp_path / "pwsh.exe").chmod(0o755)
    assert dict(port.report("", []))["linters:"] == " pwsh"
    if os.name != "nt":
        (tmp_path / "pwsh.exe").chmod(0o644)
        assert dict(port.report("", []))["linters:"] == " none installed"


def test_a_missing_port_is_named(tmp_path):
    _repo(tmp_path, _case())
    shutil.copy(_NEW, tmp_path / "lone.sh")
    done = _run("../lone.sh", tmp_path, _case())
    assert (done.returncode, done.stdout) == (1, b"")
    assert b"detect.py is not beside this script" in done.stderr


# /usr/bin has a python3 of its own on Linux, so all three names are stubbed.
_NO_PYTHON = {name: "echo 'Python was not found' >&2; exit 49"
              for name in ("python3", "python", "py")}


def test_no_working_python_is_named(tmp_path):
    """Windows' `python3` can be a stub that only offers the Store."""
    case = _case(stubs=_NO_PYTHON)
    _repo(tmp_path, case)
    done = _run(_NEW, tmp_path, case)
    assert (done.returncode, done.stdout) == (1, b"")
    assert b"no working python 3.6 or later found (tried python3, python, py)" in done.stderr
    assert b"was not found" not in done.stderr


@pytest.mark.parametrize("works", ["python", "py"])
def test_a_python_that_does_not_start_is_passed_over(tmp_path, works):
    case = _case(stubs={**_NO_PYTHON, works: _REAL_PYTHON})
    _repo(tmp_path, case)
    done = _run(_NEW, tmp_path, case)
    assert (done.returncode, done.stderr) == (0, b"")


@pytest.mark.parametrize("version, code", [("3, 5, 9", 1), ("3, 6, 0", 0)])
def test_the_oldest_python_accepted_is_3_6(tmp_path, version, code):
    """A real python that claims another version when the script asks."""
    real = sys.executable.replace("\\", "/")
    claims = f"exec '{real}' -c \"import sys; sys.version_info = ({version}, 'final', 0)\n$3\""
    case = _case(stubs=dict.fromkeys(_NO_PYTHON, claims))
    _repo(tmp_path, case)
    done = _run(_NEW, tmp_path, case)
    assert done.returncode == code, done.stderr


@pytest.mark.parametrize("path", [os.pathsep, "."])
def test_modules_in_the_repo_are_not_loaded(tmp_path, path):
    """An empty PYTHONPATH entry means the current directory. python loads `site`
    as it starts, and the port imports the others."""
    case = _case("go.mod", env={"PYTHONPATH": path}, files={
        f"{name}.py": "raise SystemExit(9)" for name in ("site", "ctypes", "re", "signal")})
    _repo(tmp_path, case)
    assert "stack:            go\n" in _same(tmp_path, case)


# Runs the port with its first look at a folder waiting for `go`. It leaves
# `went-on` if it is still alive after that.
_WAITING = """import os, runpy, sys, time
real = os.scandir
def scandir(path):
    os.scandir = real
    side = os.environ["SIDE"]
    open(os.path.join(side, "started"), "w").close()
    for _ in range(600):
        if os.path.exists(os.path.join(side, "go")):
            break
        time.sleep(0.05)
    time.sleep(0.5)
    open(os.path.join(side, "went-on"), "w").close()
    return real(path)
os.scandir = scandir
runpy.run_path(sys.argv[1], run_name="__main__")
"""
# Bounded by elapsed time, not poll count: a loaded runner can take longer than
# 600 polls to reach python (CLDDEV-400). Inside the 120 s subprocess limit.
_STARTED = "end=$((SECONDS+90)); until [ -e ../side/started ] || [ $SECONDS -ge $end ]; do sleep 0.05; done\n"
_SIGNAL = _PATH + """
[ "$2" = group ] && set -m
bash "$1" > ../side/out 2> ../side/err &
pid=$!
""" + _STARTED + """[ -e ../side/started ] || exit 9
if [ "$2" = group ]; then kill -"$3" -- "-$pid"; else kill -"$3" "$pid"; fi
sleep 0.5; touch ../side/go
wait "$pid"; echo "$?" > ../side/status
sleep 1.5
"""
_CLOSED = _PATH + """
bash "$1" 2> ../side/err | { exec < /dev/null; """ + _STARTED + """touch ../side/go; }
echo "${PIPESTATUS[0]}" > ../side/status
"""


def _held(tmp_path, script, *args):
    """Runs today's script with its python held at its first folder. The python it
    finds names `held` as the one to run, which becomes the real one."""
    side = tmp_path / "side"
    side.mkdir()
    (side / "waiting.py").write_text(_WAITING, encoding="utf-8")
    at = str(side).replace("\\", "/")
    real = sys.executable.replace("\\", "/")
    held = side / "held"
    held.write_text(f"#!/usr/bin/env bash\nexec '{real}' -I '{at}/waiting.py' \"${{@: -1}}\"\n",
                    encoding="utf-8", newline="\n")
    held.chmod(0o755)
    _repo(tmp_path, _case("a_test.py", stubs={
        "python3": f"printf '\\n%s %s' {os.name} '{at}/held'"}))
    subprocess.run([_BASH, "-c", script, "held", _NEW, *args], check=True,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   cwd=str(tmp_path / "repo"), timeout=crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S,
                   env=_env(tmp_path, {"SIDE": str(side)}))
    return side


@pytest.mark.parametrize("target, name, status", [
    ("script", "TERM", "143"), ("script", "KILL", "137"), ("group", "INT", "130")])
def test_a_signal_to_the_script_stops_the_python_too(tmp_path, target, name, status):
    side = _held(tmp_path, _SIGNAL, target, name)
    assert (side / "status").read_text(encoding="utf-8").strip() == status
    assert ((side / "out").read_bytes(), (side / "err").read_bytes()) == (b"", b"")
    assert not (side / "went-on").exists()


def test_a_reader_that_leaves_ends_it_quietly(tmp_path):
    """`detect.sh | head -1`: 141 and no message, as the shell script ended."""
    side = _held(tmp_path, _CLOSED)
    assert (side / "went-on").exists()
    assert (side / "status").read_text(encoding="utf-8").strip() == "141"
    assert (side / "err").read_bytes() == b""
