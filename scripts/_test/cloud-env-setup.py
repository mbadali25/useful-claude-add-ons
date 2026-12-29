#!/usr/bin/env python3
"""Suite for scripts/cloud_env_setup.py, the cloud environment's setup script.

Every command goes through cloud_env_setup.spawn, replaced here by a fake that
records it, so nothing is installed and no real config is touched; HOME and REPO
are throwaway directories. Only the spawn case and the shim case start a real
process. Same cases on Windows and Linux.

    python3 scripts/_test/cloud-env-setup.py
"""

import contextlib
import hashlib
import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SCRIPT = os.path.join(ROOT, "scripts", "cloud_env_setup.py")
SHIM = os.path.join(ROOT, "scripts", "cloud-env-setup.sh")

_SPEC = importlib.util.spec_from_file_location("cloud_env_setup", SCRIPT)
setup = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(setup)

REAL_SPAWN = setup.spawn
TARBALL = b"not really a tarball"
ASSET = "powershell-7.10.1-linux-x64.tar.gz"
EVERY_TOOL = set(setup.DOCTOR) | {"fdfind", "go", "timeout"}


class World:
    """What is on PATH and what each command answers."""

    def __init__(self, present=(), fail=(), hashes=(), pwsh_starts=""):
        self.present = set(present)
        self.fail = list(fail)
        self.hashes = list(hashes)
        self.pwsh_starts = pwsh_starts  # "" never, else the path that reports a version
        self.calls = []
        self.envs = {}
        self.outputs = {"pytest": "pytest 8.3.0", "ruff": "ruff 0.16.3", "codex": "codex 1.0\nx",
                        "mmdc": setup.MERMAID_VERSION, "actionlint": "1.7.12"}
        self.tags = ("a\trefs/tags/v7.4.0\nb\trefs/tags/v7.10.1\n"
                     "c\trefs/tags/v7.11.0-rc.1\nd\trefs/tags/9.9.9\n")
        self.uv_tools = ""
        self.libs = True

    def which(self, name):
        return f"/stub/{name}" if name in self.present else None

    def spawn(self, argv, stdout=None, stderr=None, env=None, cwd=None):
        argv = list(argv)
        line = " ".join(argv)
        self.calls.append(line)
        if env:
            self.envs[argv[0]] = env
        del stderr, cwd
        code, out = self.answer(argv, line)
        if isinstance(stdout, int) and stdout >= 0 and out:
            os.write(stdout, out)
        return subprocess.CompletedProcess(argv, code, out, b"")

    def answer(self, argv, line):
        if any(line.startswith(prefix) for prefix in self.fail):
            return 3, f"stub failure {argv[0]}\n".encode()
        if argv[0] == "timeout":
            argv = argv[2:]
        if argv[0] == "git" and argv[1] == "ls-remote":
            return 0, self.tags.encode()
        if argv[:3] == ["uv", "tool", "list"]:
            return 0, self.uv_tools.encode()
        if argv[0] == "python3":
            return (0 if self.libs else 1), b""
        if argv[0] == "curl":
            if line.endswith("hashes.sha256"):
                return 0, "".join(f"{h.upper()} *{ASSET}\r\n" for h in self.hashes).encode("utf-16")
            with open(argv[argv.index("-o") + 1], "wb") as handle:
                handle.write(TARBALL)
            return 0, b""
        if argv[0].endswith("pwsh"):
            return 0, b"7.10.1\n" if argv[0] == self.pwsh_starts else b""
        text = self.outputs.get(argv[0])
        return 0, f"{text}\n".encode() if text else b""


class Box:
    """A throwaway HOME, REPO and log directory, with the module's seams replaced."""

    def __init__(self, world):
        self.world = world
        self.path = self.home = self.repo = ""
        self.saved_env = {}
        self.saved = ()

    def __enter__(self):
        self.path = tempfile.mkdtemp()
        self.home = os.path.join(self.path, "home")
        self.repo = os.path.join(self.path, "repo")
        os.makedirs(self.home)
        os.makedirs(os.path.join(self.repo, "mcp-servers"))
        self.saved_env = dict(os.environ)
        self.saved = (setup.spawn, setup.which, setup.REPO, setup.OS_RELEASE, tempfile.tempdir,
                      setup.platform.machine)
        os.environ["HOME"] = self.home
        os.environ.pop("SKIP_GIZMODUCK", None)
        setup.spawn, setup.which, setup.REPO = self.world.spawn, self.world.which, self.repo
        setup.OS_RELEASE = os.path.join(self.path, "os-release")
        setup.platform.machine = lambda: "x86_64"
        tempfile.tempdir = self.path
        return self

    def __exit__(self, *_):
        (setup.spawn, setup.which, setup.REPO, setup.OS_RELEASE, tempfile.tempdir,
         setup.platform.machine) = self.saved
        os.environ.clear()
        os.environ.update(self.saved_env)
        shutil.rmtree(self.path, ignore_errors=True)

    def main(self, **env):
        os.environ.update(env)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = setup.main()
        return status, out.getvalue()


def expect(condition, message):
    if not condition:
        raise AssertionError(message)


def test_everything_present_installs_nothing():
    world = World(present=EVERY_TOOL, pwsh_starts="pwsh")
    world.uv_tools = "ruff v0.16.3\npylint v4.0.0\n"
    with Box(world) as box:
        status, out = box.main()
    expect(status == 0 and "done, all steps OK" in out, out)
    for text in ("codex: already installed (codex 1.0)", "suite libraries already importable",
                 "uv tool: ruff~=0.16.0 already installed", "pwsh: already installed (7.10.1)",
                 "actionlint: already installed (1.7.12)", "apt: bubblewrap, fd-find, hyperfine",
                 "mermaid-cli: already installed", "scanners already installed"):
        expect(text in out, f"missing {text!r} in:\n{out}")
    expect("MISSING" not in out, out)
    installs = [c for c in world.calls if c.startswith(("apt-get", "dpkg", "curl", "go ", "bash "))
                or c.startswith(("npm install", "uv pip", "uv tool install --force"))]
    expect(installs == ["uv tool install --force shellcheck-py==0.11.0.1",
                        "uv tool install --force pre-commit",
                        "uv tool install --force graphifyy"], installs)


def test_steps_run_most_needed_first():
    expect([name for name, _ in setup.STEPS] == [
        "git", "codex", "py-libs", "ruff", "pylint", "path", "shellcheck", "actionlint",
        "pre-commit", "graphify", "apt", "pwsh", "mermaid", "mcp-deps", "gizmoduck"],
           setup.STEPS)
    expect(setup.CORE == ("git", "codex", "py-libs", "ruff", "pylint"), setup.CORE)


def test_each_core_failure_exits_1_and_the_rest_still_runs():
    for name, prefix in (("git", "git config"), ("codex", "npm install -g @openai"),
                         ("py-libs", "uv pip"), ("ruff", "uv tool install --force ruff"),
                         ("pylint", "uv tool install --force pylint")):
        world = World(present={"mmdc", "timeout"}, fail=[prefix])
        world.libs = False
        with Box(world) as box:
            status, out = box.main()
        expect(status == 1, f"{name}: exit {status}\n{out}")
        expect(f"FAILED: {name} (exit 3)" in out and "    stub failure" in out, out)
        expect("mcp-servers: npm ci done" in out, f"{name} stopped the later steps:\n{out}")


def test_an_optional_failure_exits_0():
    world = World(present=EVERY_TOOL - {"bwrap"}, fail=["apt-get -o"], pwsh_starts="pwsh")
    with Box(world) as box:
        status, out = box.main()
    expect(status == 0 and "done with FAILURES: apt" in out, out)
    expect("only optional tools failed; exiting 0" in out, out)


def test_a_failed_step_shows_only_the_last_15_lines():
    with Box(World()) as box:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ok = setup.run_step("x", lambda step: [step.error(f"line {n}") for n in range(40)],
                                box.path)
    lines = out.getvalue().splitlines()
    expect(not ok and len(lines) == 16 and lines[1] == "    line 25", lines)


def test_skip_gizmoduck():
    world = World()
    with Box(world) as box:
        _, out = box.main(SKIP_GIZMODUCK="1")
    expect("gizmoduck: skipped (SKIP_GIZMODUCK=1)" in out, out)
    expect(not any(c.startswith("bash ") for c in world.calls), world.calls)


def test_gizmoduck_that_leaves_a_scanner_missing_fails():
    with Box(World()) as box:
        _, out = box.main()
    expect("FAILED: gizmoduck (exit 1)" in out and "still missing: nuclei" in out, out)


def _pwsh(world, os_release='VERSION_ID="24.04"\n'):
    with Box(world) as box:
        with open(setup.OS_RELEASE, "w", encoding="utf-8") as handle:
            handle.write(os_release)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ok = setup.run_step("pwsh", setup.pwsh_tool, box.path)
        with open(os.path.join(box.path, "pwsh.log"), encoding="utf-8") as handle:
            log = handle.read()
    return ok, out.getvalue(), log


def test_pwsh_from_the_hash_checked_tarball():
    world = World(present={"timeout"}, hashes=[hashlib.sha256(TARBALL).hexdigest()],
                  pwsh_starts=f"{setup.PWSH_DIR}/pwsh")
    ok, out, log = _pwsh(world)
    expect(ok and "from the v7.10.1 release tarball (sha256 checked)" in out, out + log)
    expect(any(c.startswith("tar -xzf") for c in world.calls), world.calls)
    expect(f"ln -sf {setup.PWSH_DIR}/pwsh /usr/local/bin/pwsh" in world.calls, world.calls)
    expect(not any(c.startswith("dpkg") for c in world.calls), world.calls)
    expect(all(c.startswith("curl -fsSL --connect-timeout 20 --max-time 600 ")
               for c in world.calls if c.startswith("curl")), world.calls)
    expect(any(c.startswith("timeout 120 git ls-remote") for c in world.calls), world.calls)
    expect(any(c.startswith("timeout 60 ") for c in world.calls), world.calls)


def test_a_bad_hash_is_never_unpacked():
    good = hashlib.sha256(TARBALL).hexdigest()
    for hashes, reason in (([], "no sha256 for"), (["0" * 64], "hashes.sha256 says"),
                           ([good, good], "more than once")):
        world = World(present={"timeout"}, hashes=hashes)
        ok, out, log = _pwsh(world)
        expect(reason in log, f"{reason}: {log}")
        expect(not any(c.startswith("tar ") for c in world.calls), world.calls)
        expect("trying Microsoft's apt repo" in log, log)
        expect("dpkg -i" in " ".join(world.calls) and not ok, world.calls)
        expect("installed from apt but does not start" in out, out)


def test_the_apt_fallback():
    world = World()
    world.tags = ""
    ok, out, log = _pwsh(world)
    expect("no tag resolved" in log and "/ubuntu/24.04/" in " ".join(world.calls), log)
    expect(not ok, out)
    world = World()
    world.tags = ""
    ok, out, _ = _pwsh(world, os_release="NAME=x\n")
    expect(not ok and "no VERSION_ID" in out, out)


def test_the_libraries_and_the_shadowing_pytest():
    world = World(present=EVERY_TOOL, pwsh_starts="pwsh")
    world.libs, world.uv_tools = False, "pytest v9.0.0\n"
    world.outputs["pytest"] = "pytest 9.0.0"
    with Box(world) as box:
        status, out = box.main()
    expect("uv pip install --system --break-system-packages pytest~=8.0 pytest-xdist pyyaml "
           "python-docx numpy pillow requests markdown" in world.calls, world.calls)
    expect("uv tool uninstall pytest" in world.calls, world.calls)
    expect(status == 1 and "pytest on PATH is not 8.x: /stub/pytest: pytest 9.0.0" in out, out)


def test_the_environment_the_commands_get():
    world = World(present={"go"}, fail=["uv tool install --force actionlint"])
    with Box(world) as box:
        box.main()
        expect(world.envs["go"] == {"GOBIN": f"{box.home}/.local/bin"}, world.envs)
        expect(os.environ["PATH"].startswith(f"{box.home}/.local/bin{os.pathsep}"), "PATH")
    expect(world.envs["npm"] == {"PUPPETEER_SKIP_DOWNLOAD": "1"}, world.envs)
    expect(setup.ENVIRONMENT["GIT_HTTP_LOW_SPEED_TIME"] == "30", setup.ENVIRONMENT)


def test_bashrc_gets_the_line_once():
    with Box(World()) as box:
        box.main()
        box.main()
        with open(os.path.join(box.home, ".bashrc"), "rb") as handle:
            data = handle.read()
    expect(data == b'export PATH="$HOME/.local/bin:$PATH"\n', data)


def test_npm_ci_only_when_the_lock_moved():
    with Box(World()) as box:
        folder = os.path.join(box.repo, "mcp-servers")
        marker = os.path.join(folder, "node_modules", ".package-lock.json")
        lock = os.path.join(folder, "package-lock.json")
        os.makedirs(os.path.dirname(marker))
        for path in (marker, lock):
            with open(path, "w", encoding="utf-8"):
                pass
        for lock_time, runs in ((1000, False), (3000, True)):
            os.utime(marker, (2000, 2000))
            os.utime(lock, (lock_time, lock_time))
            box.world.calls.clear()
            with contextlib.redirect_stdout(io.StringIO()):
                setup.run_step("mcp-deps", setup.mcp_deps, box.path)
            expect(bool(box.world.calls) is runs, f"{lock_time}: {box.world.calls}")


def test_spawn_has_no_stdin_and_names_a_missing_command():
    with tempfile.TemporaryFile() as out:
        done = REAL_SPAWN((sys.executable, "-c", "import sys; print(len(sys.stdin.read()))"),
                          stdout=out.fileno(), stderr=out.fileno())
        missing = REAL_SPAWN(("no-such-command-361",), stdout=out.fileno(), stderr=out.fileno())
        out.seek(0)
        text = out.read().decode()
    expect(done.returncode == 0 and text.startswith("0"), text)
    expect(missing.returncode == 127 and "no-such-command-361" in text, text)


def _bash():
    if os.name != "nt":
        return shutil.which("bash")
    # A bare "bash" on Windows can be WSL's; take Git's, beside git.
    folder = os.path.dirname(shutil.which("git") or "")
    for _ in range(3):
        found = os.path.join(folder, "bin", "bash.exe")
        if os.path.isfile(found):
            return found
        folder = os.path.dirname(folder)
    return None


def test_the_shim_execs_the_python_file():
    bash = _bash()
    expect(bash, "no bash found")
    with tempfile.TemporaryDirectory() as stubs:
        with open(os.path.join(stubs, "python3"), "w", encoding="utf-8", newline="\n") as handle:
            handle.write('#!/bin/sh\nprintf "%s\\n" "$@"\nexit 7\n')
        os.chmod(os.path.join(stubs, "python3"), 0o755)
        done = subprocess.run(
            [bash, "-c", 'PATH="$(cd "$1" && pwd):$PATH" exec "$BASH" "$2" extra', "sh",
             stubs.replace("\\", "/"), SHIM.replace("\\", "/")],
            capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL, timeout=120)
    lines = done.stdout.splitlines()
    expect(done.returncode == 7 and len(lines) == 3, done.stdout + done.stderr)
    expect(lines[0] == "-I" and lines[1].endswith("/cloud_env_setup.py") and lines[2] == "extra",
           lines)


def main():
    sys.stdout.reconfigure(errors="replace")
    tests = [(name, value) for name, value in globals().items() if name.startswith("test_")]
    failures = 0
    for name, test in tests:
        try:
            test()
        except Exception as error:  # pylint: disable=broad-exception-caught
            failures += 1
            print(f"FAIL {name}: {type(error).__name__}: {error}")
        else:
            print(f"ok   {name}")
    print(f"{len(tests) - failures} passed, {failures} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
