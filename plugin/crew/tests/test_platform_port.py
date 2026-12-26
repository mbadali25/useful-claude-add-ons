"""CLDDEV-332: `platform_facts.py` reports what the two scripts it came from did.

`tests/data/platform_frozen.sh` and `.ps1` are `platform.sh` and `platform.ps1` as
they were before their bodies moved to Python. Each case runs the frozen script
and today's in the same folder and compares the exit code, stdout and stderr, so
the expected answer always comes from the frozen script. Do not edit a frozen
copy to make a case pass.

The two reports differ on purpose: the shell one has no `python`, the PowerShell
one no `wslVersion`. What an entry does not look for must stay out of its report,
because a false there would say it was looked for and is not installed.

PATH holds stub tools and the few system tools the shell script needs, so what
this machine has installed does not decide what a case reaches.
"""
import contextlib
import ctypes
import importlib.util
import json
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
_DATA = os.path.join(_ROOT, "tests", "data")
_NT = os.name == "nt"
_PYTHON = sys.executable.replace("\\", "/")

_BASH = crew_fixtures.resolve_bash()
_SHELLS = {"bash": _BASH, "pwsh": crew_fixtures.resolve_pwsh(),
           "powershell-5.1": crew_fixtures.resolve_windows_powershell()}
_POWERSHELLS = [name for name in _SHELLS if name != "bash"]

needs_bash = pytest.mark.skipif(_BASH is None, reason="needs bash")


def _param(name):
    return pytest.param(name, marks=pytest.mark.skipif(not _SHELLS[name], reason=f"needs {name}"))


any_shell = pytest.mark.parametrize("shell", [_param(name) for name in _SHELLS])
any_powershell = pytest.mark.parametrize("shell", [_param(name) for name in _POWERSHELLS])

_SH_TOOLS = ["git", "docker", "jq", "python3", "node", "npx", "dotnet", "php", "composer",
             "terraform", "aws", "az", "psql", "codex", "pwsh"]
_PS_TOOLS = ["git", "docker", "python", "node", "npx", "dotnet", "php", "composer",
             "terraform", "aws", "az", "psql", "codex", "bash"]
_SH_FIELDS = ["os", "wsl", "wslVersion", "distro", "windowsHostIp", "repoFilesystem", "shell",
              "tools", "crlfDetected"]
_PS_FIELDS = ["os", "wsl", "wslDistros", "repoFilesystem", "shell", "tools", "crlfDetected"]
_SYSTEM = ("bash", "uname", "grep", "cut", "awk", "head", "cat", "readlink", "env")

_LAUNCH = ('PATH="$(cd "$STUBS" && pwd):${SYSTEM_PATH:-/usr/bin:/bin}"; export PATH; '
           'unset STUBS SYSTEM_PATH; exec bash "$1"')


class Place:
    """A folder to report on, with its own stub tools."""

    def __init__(self, tmp_path):
        self.tmp, self.repo, self.stubs = tmp_path, tmp_path / "repo", tmp_path / "stubs"
        self.system = tmp_path / "system"
        for folder in (self.repo, self.stubs, self.system):
            folder.mkdir()
        if not _NT:
            for name in _SYSTEM:
                os.symlink(shutil.which(name), self.system / name)
        self.python()

    def stub(self, *names, body="exit 0"):
        """A tool that bash and, off Windows, PowerShell can run."""
        for name in names:
            path = self.stubs / name
            path.write_text(f"#!/usr/bin/env bash\n{body}\n", encoding="utf-8", newline="\n")
            path.chmod(0o755)

    def cmd(self, *names, body="exit /b 0"):
        """A tool that PowerShell can run on Windows."""
        for name in names:
            (self.stubs / f"{name}.cmd").write_text(f"@{body}\n", encoding="utf-8")

    def tool(self, shell, *names):
        self.stub(*names)
        if _NT and shell != "bash":
            self.cmd(*names)

    def python(self, name="python3"):
        self.stub(name, body=f"exec '{_PYTHON}' \"$@\"")
        if _NT:
            self.cmd(name, body=f'"{sys.executable}" %*')

    def no_python(self):
        self.stub("python3", "python", "py", body="echo 'Python was not found' >&2; exit 49")
        if _NT:
            self.cmd("python3", "python", "py", body="echo Python was not found>&2& exit /b 49")

    def write(self, files):
        for name, body in files.items():
            path = self.repo / name
            if name.endswith("/"):
                path.mkdir(parents=True, exist_ok=True)
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)

    def _env(self, shell, extra):
        env = {k: v for k, v in os.environ.items()
               if k.upper() not in ("BASH_ENV", "WSL_DISTRO_NAME", "WSL_INTEROP", "WSL_UTF8")}
        if shell == "bash":
            env["STUBS"] = str(self.stubs).replace("\\", "/")
            if not _NT:
                env["SYSTEM_PATH"] = str(self.system)
        else:
            path = [str(self.stubs)] + ([] if _NT else [str(self.system)])
            env = {k: v for k, v in env.items() if k.upper() not in ("PATH", "PSMODULEPATH")}
            env["PATH"] = os.pathsep.join(path)
        return {**env, **extra}

    def run(self, shell, script=None, env=None, cwd=None, frozen=False):
        kind = "sh" if shell == "bash" else "ps1"
        script = str(script or (f"{_DATA}/platform_frozen.{kind}" if frozen
                                else f"{_DIR}/platform.{kind}").replace("\\", "/"))
        command = ([_BASH, "-c", _LAUNCH, "launch", script] if shell == "bash"
                   else [_SHELLS[shell], "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script])
        return subprocess.run(command, capture_output=True, check=False, cwd=str(cwd or self.repo),
                              stdin=subprocess.DEVNULL, env=self._env(shell, env or {}),
                              timeout=crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S)

    def same(self, shell, **how):
        """The report both scripts give, parsed."""
        old, new = self.run(shell, frozen=True, **how), self.run(shell, **how)
        assert new.stdout == old.stdout
        assert (new.returncode, new.stderr) == (old.returncode, old.stderr) == (0, b"")
        return json.loads(old.stdout)


@pytest.fixture(name="place")
def _place(tmp_path):
    return Place(tmp_path)


@any_shell
def test_each_entry_reports_its_own_fields_and_no_others(place, shell):
    """Pinned here as well, since these are what a reader of the report relies on."""
    said = place.same(shell)
    fields, tools = ((_SH_FIELDS, _SH_TOOLS) if shell == "bash" else (_PS_FIELDS, _PS_TOOLS))
    assert (list(said), list(said["tools"])) == (fields, tools)


@any_shell
@pytest.mark.parametrize("which", ["odd", "even", "all"])
def test_every_tool_is_answered_for_itself(place, shell, which):
    """In halves: with every tool there, or none, two swapped answers look right."""
    names = _SH_TOOLS if shell == "bash" else _PS_TOOLS
    there = {"odd": names[1::2], "even": names[::2], "all": names}[which]
    place.tool(shell, *(name for name in there if name not in ("python3", "bash", "python")))
    if "python" in there:
        place.python("python")
    if "bash" in there and _NT and shell != "bash":
        place.cmd("bash")
    said = place.same(shell)["tools"]
    # python3 is always stubbed, pwsh may be at its Windows path, and bash is a
    # system tool the stubs need off Windows.
    left_out = ("python3", "pwsh", "bash")
    assert {name for name in said if said[name]} - set(left_out) == set(there) - set(left_out)


@pytest.fixture(name="grep_drops_cr", scope="module")
def _grep_drops_cr():
    """grep 3.0, in some releases of Git for Windows, drops the CR of a CRLF before
    it matches. The old shell script asked grep, so there it never saw a CRLF."""
    if _BASH is None:
        return False
    return subprocess.run([_BASH, "-c", "printf 'x\\r\\n' | grep -q $'\\r'"], check=False,
                          stdin=subprocess.DEVNULL, timeout=60).returncode != 0


@any_shell
@pytest.mark.parametrize("files, by_sh, by_ps", [
    ({"_verify/smoke.sh": b"#!/bin/sh\r\nx\r\n"}, True, True),
    ({"_verify/smoke.sh": b"#!/bin/sh\nx\r\n"}, False, True),
    ({"_verify/run-all.sh": b"x\r\n"}, True, True),
    ({"_verify/other.sh": b"x\r\n"}, True, False),
    ({"_verify/cases/a.sh": b"x\r\n"}, True, False),
    ({"_verify/cases/sub/a.sh": b"x\r\n"}, False, False),
    ({"scripts/smoke.sh": b"x\r\n"}, True, True),
    ({"scripts/other.sh": b"x\r\n"}, False, False),
    ({".crew/a.sh": b"x\r\n"}, True, False),
    ({"_verify/.hidden.sh": b"x\r\n", "_verify/a.txt": b"x\r\n", "a.sh": b"x\r\n"}, False, False),
    ({"_verify/smoke.sh": b"a\rb\n"}, True, True),
    ({"_verify/smoke.sh": b"x\r"}, True, True),
    ({"_verify/smoke.sh": b""}, False, False),
    ({"_verify/smoke.sh": b"x\n"}, False, False),
    ({"_verify/smoke.sh": b"\0\xff\r\n"}, True, True),
    ({"_verify/a.sh": b"x\r\n", "_verify/run-all.sh": b"x\n"}, True, False),
    ({"_verify/a.sh/": b""}, False, False),
    ({"_verify": b"x\r\n"}, False, False),
])
def test_the_same_files_are_looked_at_for_a_cr(place, shell, files, by_sh, by_ps, grep_drops_cr):
    place.write(files)
    old, new = place.run(shell, frozen=True), place.run(shell)
    assert json.loads(new.stdout)["crlfDetected"] is (by_sh if shell == "bash" else by_ps)
    if shell == "bash" and grep_drops_cr:
        old.stdout, new.stdout = (re.sub(rb'("crlfDetected": )\w+', rb"\1", done.stdout)
                                  for done in (old, new))
    assert new.stdout == old.stdout
    assert (new.returncode, new.stderr) == (old.returncode, old.stderr) == (0, b"")


@contextlib.contextmanager
def _unreadable(path):
    """Off Windows by its mode. On Windows by holding it open with no sharing,
    which stops an administrator too."""
    if not _NT:
        path.chmod(0)
        yield
        return
    generic_read, share_nothing, open_existing = 0x80000000, 0, 3
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = ctypes.c_void_p
    handle = kernel32.CreateFileW(str(path), generic_read, share_nothing, None, open_existing, 0, None)
    assert handle != ctypes.c_void_p(-1).value, ctypes.get_last_error()
    try:
        yield
    finally:
        kernel32.CloseHandle(ctypes.c_void_p(handle))


@any_shell
@pytest.mark.skipif(not _NT and os.geteuid() == 0,  # pylint: disable=no-member
                    reason="root can read every file")
def test_a_script_that_cannot_be_read_is_named(place, shell):
    """The report says false for it, as it did, but not without a word. Git Bash can
    read a file that a native python is refused, so there the old script had nothing
    to say, and the file has no CR for it to find."""
    git_bash = _NT and shell == "bash"
    place.write({"_verify/smoke.sh": b"x\n" if git_bash else b"x\r\n"})
    with _unreadable(place.repo / "_verify/smoke.sh"):
        old, new = place.run(shell, frozen=True), place.run(shell)
    assert (new.returncode, new.stdout) == (old.returncode, old.stdout)
    assert old.stderr or git_bash
    assert b"could not read _verify/smoke.sh" in new.stderr


# --- the shell entry ---------------------------------------------------------

@needs_bash
@pytest.mark.parametrize("uname, name", [
    ("Darwin", "macos"), ("MINGW64_NT-10.0-26300", "windows-bash"), ("MSYS_NT-10.0", "windows-bash"),
    ("CYGWIN_NT-10.0", "windows-bash"), ("FreeBSD", "unknown"), ("xLinux", "unknown"),
    ("", "unknown")])
def test_the_os_comes_from_uname(place, uname, name):
    # A function, because Git Bash puts its own tools before any stub.
    (place.tmp / "env.sh").write_text(f"uname() {{ echo '{uname}'; }}\n", encoding="utf-8",
                                      newline="\n")
    said = place.same("bash", env={"BASH_ENV": "../env.sh"})
    assert (said["os"], said["wsl"]) == (name, "no")


@needs_bash
def test_where_this_checkout_is(place):
    """The real answer of this machine. Under WSL that covers the Windows mount."""
    place.same("bash", cwd=_DIR)


def _copies(place, changes):
    """Copies of both shell scripts with these paths in place of their own."""
    made = []
    for folder, sources in (("old", [(_DATA, "platform_frozen.sh")]),
                            ("new", [(_DIR, "platform_facts.py"), (_DIR, "platform.sh")])):
        (place.tmp / folder).mkdir()
        for at, name in sources:
            with open(os.path.join(at, name), encoding="utf-8") as handle:
                text = handle.read()
            for was, now in changes.items():
                assert was in text or name == "platform.sh"
                text = text.replace(was, now.as_posix())
            (place.tmp / folder / name).write_text(text, encoding="utf-8", newline="\n")
        made.append(place.tmp / folder / name)
    return made[0], made[1]


@needs_bash
@pytest.mark.parametrize("state", ["runs", "no-execute-bit", "absent"])
def test_pwsh_at_its_windows_path(place, state):
    """Looked for in a folder of this test's own, since the machine may have one."""
    pwsh = place.tmp / "7" / "pwsh.exe"
    pwsh.parent.mkdir()
    if state != "absent":
        shutil.copy(sys.executable, pwsh)
        pwsh.chmod(0o755 if state == "runs" else 0o644)
    old, new = (place.run("bash", script=script) for script in
                _copies(place, {"C:/Program Files/PowerShell/7/pwsh.exe": pwsh}))
    assert new.stdout == old.stdout
    assert (new.returncode, new.stderr) == (old.returncode, old.stderr) == (0, b"")
    # Windows has no such bit: a program that is there can be run.
    runs = state == "runs" or (_NT and state == "no-execute-bit")
    assert json.loads(old.stdout)["tools"]["pwsh"] is runs


def _on_wsl(place, monkeypatch, release, os_release, env, ip):
    """What the old script and the port say on a Linux with these files, this
    environment and this route. The old one is run for real, in this machine's bash.

    The port is called with the same facts on every platform. Where its python can
    also be the one `platform.sh` starts, that is run too and must say the same. On
    Windows it cannot: the script turns a Windows python away when uname says Linux
    (test_a_windows_python_is_not_asked_about_linux)."""
    files = {"/proc/sys/kernel/osrelease": place.tmp / "osrelease",
             "/etc/os-release": place.tmp / "os-release"}
    for path, body in zip(files.values(), (release, os_release)):
        if body is not None:
            path.write_text(body, encoding="utf-8", newline="\n")
    place.stub("uname", body="echo Linux")
    if ip is not None:
        place.stub("ip", body=f"[ \"$*\" = 'route show default' ] || exit 9\necho '{ip}'")
    old_script, new_script = _copies(place, files)
    old = place.run("bash", script=old_script, env=env)
    assert (old.returncode, old.stderr) == (0, b"")

    port = _port()
    monkeypatch.setattr(port, "OSRELEASE", str(files["/proc/sys/kernel/osrelease"]))
    monkeypatch.setattr(port, "OS_RELEASE", str(files["/etc/os-release"]))
    route = {("ip", "route", "show", "default"): f"{ip}\n".encode() if ip is not None else b""}
    monkeypatch.setattr(port, "output_of", lambda command: route[tuple(command)])
    monkeypatch.chdir(place.repo)
    for name in ("WSL_DISTRO_NAME", "WSL_INTEROP"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    # Which tools are there is bash's answer, and not what is compared here.
    tools = {name.decode(): answer == b"true" for name, answer in
             re.findall(rb'"(\w+)": (true|false)', old.stdout.partition(b'"tools"')[2])}
    del tools["crlfDetected"]
    facts, crlf = port.from_bash("Linux", tools)
    said = port.layout(facts, tools, crlf).encode()
    if not _NT:
        new = place.run("bash", script=new_script, env=env)
        assert (new.returncode, new.stdout, new.stderr) == (0, said, b"")
    return old.stdout, said


_WSL2 = "6.6.87.2-microsoft-standard-WSL2\n"
_WSL1 = "4.4.0-19041-Microsoft\n"
_ROUTE = "default via 172.24.16.1 dev eth0 proto kernel"
_UBUNTU = "NAME=\"Ubuntu\"\nVERSION_ID=1\nID=ubuntu\nID=second\nID_LIKE=debian\n"


@needs_bash
@pytest.mark.parametrize("release, os_release, env, ip, want", [
    (_WSL2, _UBUNTU, {"WSL_DISTRO_NAME": "My-Distro"}, _ROUTE, ("yes", "2", "My-Distro", "172.24.16.1")),
    (_WSL2, _UBUNTU, {}, _ROUTE, ("yes", "2", "ubuntu", "172.24.16.1")),
    (_WSL2, _UBUNTU, {"WSL_DISTRO_NAME": ""}, "", ("yes", "2", "ubuntu", "")),
    (_WSL1, _UBUNTU, {}, _ROUTE, ("yes", "1", "ubuntu", "172.24.16.1")),
    (_WSL1, _UBUNTU, {"WSL_INTEROP": "/run/x"}, _ROUTE, ("yes", "2", "ubuntu", "172.24.16.1")),
    (_WSL1, _UBUNTU, {"WSL_INTEROP": ""}, _ROUTE, ("yes", "1", "ubuntu", "172.24.16.1")),
    ("custom-wsl\n", "ID=a=b\n", {}, "none\ndefault dev eth0\n" + _ROUTE, ("yes", "1", "a", "eth0")),
    (_WSL2, "NAME=x\n", {}, "default", ("yes", "2", "", "")),
    (_WSL2, None, {}, None, ("yes", "2", "", "")),
    ("6.8.0-generic\n", _UBUNTU, {"WSL_DISTRO_NAME": "x", "WSL_INTEROP": "x"}, _ROUTE,
     ("no", "", "", "")),
    (None, _UBUNTU, {}, _ROUTE, ("no", "", "", "")),
])
def test_wsl_is_described_the_same(place, monkeypatch, release, os_release, env, ip, want):
    old, new = _on_wsl(place, monkeypatch, release, os_release, env, ip)
    assert new == old
    said = json.loads(old)
    assert (said["os"], said["wsl"], said["wslVersion"], said["distro"],
            said["windowsHostIp"]) == ("linux", *want)


@needs_bash
def test_a_quoted_distro_id_is_valid_json(place, monkeypatch):
    """`ID="rhel"` made the old report unreadable."""
    old, new = _on_wsl(place, monkeypatch, _WSL2, 'ID="rhel"\n', {}, None)
    assert b'"distro": ""rhel""' in old
    assert json.loads(new)["distro"] == "rhel"


def _port():
    spec = importlib.util.spec_from_file_location(
        "crew_setup_platform_facts", os.path.join(_DIR, "platform_facts.py"))
    port = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(port)
    return port


@pytest.mark.parametrize("where, want", [
    ("/mnt/c/repos/x", "windows-mount"), ("/mnt/c", "native"), ("/mnt/wsl/x", "native"),
    ("/home/mnt/c/x", "native"), ("/mnt/C/x", "native")])
def test_a_repo_on_a_windows_drive_is_reported(monkeypatch, where, want):
    port = _port()
    monkeypatch.setattr(port, "read", lambda path: _WSL2)
    monkeypatch.setattr(port, "output_of", lambda command: b"")
    monkeypatch.setattr(port.os, "getcwd", lambda: where)
    assert port.wsl_facts()["repoFilesystem"] == want


@needs_bash
@pytest.mark.skipif(not _NT, reason="needs a Windows python")
def test_a_windows_python_is_not_asked_about_linux(place):
    """It cannot see /proc, so it would report "wsl": "no" from inside WSL."""
    (place.tmp / "env.sh").write_text("uname() { echo Linux; }\n", encoding="utf-8", newline="\n")
    done = place.run("bash", env={"BASH_ENV": "../env.sh"})
    assert (done.returncode, done.stdout) == (1, b"")
    assert b"no working python" in done.stderr


@needs_bash
@pytest.mark.parametrize("env", [
    {"BASH_ENV": "../env.sh"}, {"MSYS_NO_PATHCONV": "1", "MSYS2_ARG_CONV_EXCL": "*"}])
def test_the_caller_s_shell_settings(place, env):
    """A BASH_ENV is sourced by every bash, so also by a python that is a script."""
    (place.tmp / "env.sh").write_text("codex() { :; }; echo some noise; echo warned >&2\n",
                                      encoding="utf-8", newline="\n")
    old, new = place.run("bash", env=env, frozen=True), place.run("bash", env=env)
    assert (new.returncode, new.stdout) == (old.returncode, old.stdout)
    assert (b'"codex": true' in old.stdout) is ("BASH_ENV" in env)


@needs_bash
def test_the_script_is_found_from_anywhere(place):
    """Relative with a CDPATH, with backslashes, and through links, with a
    `readlink` that has no -f, as on older macOS."""
    want = place.run("bash", frozen=True, cwd=_DIR).stdout
    (place.tmp / "scripts").mkdir()
    for script, cwd in (("./platform.sh", _DIR), ("platform.sh", _DIR),
                        ("scripts/platform.sh", os.path.dirname(_DIR)),
                        (os.path.normpath(os.path.join(_DIR, "platform.sh")), place.repo)):
        done = place.run("bash", script=script, cwd=cwd, env={"CDPATH": str(place.tmp)})
        assert (done.returncode, done.stderr) == (0, b""), script
        assert done.stdout == want or cwd != _DIR
    place.stub("readlink", body='case "$1" in -*) exit 1 ;; esac\nPATH="${PATH#*:}" exec readlink "$1"')
    made = subprocess.run(
        [_BASH, "-c", 'mkdir bin && ln -s "$1" bin/first.sh && ln -s bin/first.sh linked.sh '
         '&& [ -L linked.sh ] && [ -L bin/first.sh ]', "ln",
         os.path.join(_DIR, "platform.sh").replace("\\", "/")],
        capture_output=True, check=False, stdin=subprocess.DEVNULL, timeout=60,
        cwd=str(place.tmp), env={**os.environ, "MSYS": "winsymlinks:sys"})
    assert made.returncode == 0, made.stderr
    done = place.run("bash", script="../linked.sh")
    assert (done.returncode, done.stderr) == (0, b"")
    assert done.stdout == place.run("bash", frozen=True).stdout


# --- the PowerShell entry ----------------------------------------------------

def _utf16(*names):
    return "".join(name + "\r\n" for name in names).encode("utf-16-le")


@any_powershell
@pytest.mark.parametrize("prints, want", [
    (_utf16("Ubuntu", "docker-desktop"), "Ubuntu,,docker-desktop,,"),
    (b"Ubuntu\r\nDebian\r\n", "Ubuntu,Debian"), (b"Ubuntu\nDebian", "Ubuntu,Debian"),
    (_utf16("One"), "One,,"), (b"", ""), (b"\r\n", ""), (b"a\r\rb\r\n", "a,,b")])
def test_the_distributions_are_listed_the_same(place, shell, prints, want):
    (place.tmp / "list.bin").write_bytes(prints)
    (place.tmp / "wsl.py").write_text(
        "import sys\nassert sys.argv[2:] == ['--list', '--quiet'], sys.argv\n"
        "sys.stdout.buffer.write(open(sys.argv[1], 'rb').read())\nsys.exit('a warning')\n",
        encoding="utf-8")
    args = f'"{place.tmp / "wsl.py"}" "{place.tmp / "list.bin"}"'
    if _NT:
        place.cmd("wsl", body=f'"{sys.executable}" {args} %*')
    else:
        place.stub("wsl", body=f'exec "{sys.executable}" {args} "$@"')
    said = place.same(shell)
    assert (said["wsl"], said["wslDistros"]) == ("available", want)


@any_powershell
def test_no_wsl(place, shell):
    said = place.same(shell)
    assert (said["wsl"], said["wslDistros"]) == ("no", "")


@any_powershell
def test_a_caller_still_gets_one_string(place, shell):
    """Lines would reach `ConvertFrom-Json` or `Set-Content` differently."""
    said = []
    for script in (os.path.join(_DATA, "platform_frozen.ps1"), os.path.join(_DIR, "platform.ps1")):
        (place.tmp / "caller.ps1").write_text(
            f"$r = & '{script}'\n\"$($r.GetType().Name) $($r.Length)\"\n", encoding="utf-8")
        said.append(place.run(shell, script=place.tmp / "caller.ps1").stdout)
    assert said[0] == said[1]
    assert said[0].startswith(b"String ")


# --- python ------------------------------------------------------------------

def _plain(stderr):
    """PowerShell colours an error and wraps it over several lines."""
    return re.sub(rb"\s+(\|\s*)?", b" ", re.sub(rb"\x1b\[[0-9;]*m", b"", stderr))


@any_shell
def test_no_working_python_is_named_and_nothing_is_reported(place, shell):
    """Windows' `python3` can be a stub that only offers the Store."""
    place.no_python()
    done = place.run(shell)
    assert (done.returncode, done.stdout) == (1, b"")
    said = _plain(done.stderr)
    assert b"no working python 3.6 or later found (tried python3, python, py)" in said
    assert b"was not found" not in said


@any_shell
@pytest.mark.parametrize("works", ["python", "py"])
def test_a_python_that_does_not_start_is_passed_over(place, shell, works):
    place.no_python()
    place.python(works)
    place.same(shell)


@any_shell
def test_a_python_that_is_too_old_is_passed_over(place, shell):
    """A real python that claims another version when the script asks."""
    (place.tmp / "old.py").write_text(
        "import sys\nsys.version_info = (3, 5, 9, 'final', 0)\n"
        "exec(sys.argv[sys.argv.index('-c') + 1])\n", encoding="utf-8")
    old = str(place.tmp / "old.py").replace("\\", "/")
    place.stub("python3", "python", "py", body=f"exec '{_PYTHON}' '{old}' \"$@\"")
    if _NT:
        place.cmd("python3", "python", "py", body=f'"{sys.executable}" "{old}" %*')
    done = place.run(shell)
    assert (done.returncode, done.stdout) == (1, b"")
    assert b"no working python" in _plain(done.stderr)


@any_shell
def test_a_missing_port_is_named(place, shell):
    name = "platform.sh" if shell == "bash" else "platform.ps1"
    shutil.copy(os.path.join(_DIR, name), place.tmp / name)
    done = place.run(shell, script=place.tmp / name)
    assert (done.returncode, done.stdout) == (1, b"")
    assert b"platform_facts.py is" in _plain(done.stderr)


@any_shell
@pytest.mark.parametrize("path", [os.pathsep, "."])
def test_modules_in_the_repo_are_not_loaded(place, shell, path):
    """An empty PYTHONPATH entry means the current directory."""
    place.write({f"{name}.py": b"raise SystemExit(9)"
                 for name in ("site", "sitecustomize", "json", "re", "signal")})
    place.same(shell, env={"PYTHONPATH": path})


@pytest.mark.parametrize("answer", ["jq", "jq=", "jq=no"])
@pytest.mark.parametrize("entry", [["bash", "Linux"], ["powershell", "--wsl="]])
def test_a_tool_nobody_looked_for_is_never_false(entry, answer):
    done = subprocess.run(
        [sys.executable, "-I", os.path.join(_DIR, "platform_facts.py"), *entry, "wsl=false",
         answer], capture_output=True, check=False, timeout=60, stdin=subprocess.DEVNULL)
    assert (done.returncode, done.stdout) == (1, b"")
    assert b"no answer for the tool in 'jq" in done.stderr


@needs_bash
def test_a_reader_that_has_gone_ends_it_quietly(place):
    """`platform.sh | true`: 141 and no message, as the shell script ended."""
    python = [sys.executable, "-I", os.path.join(_DIR, "platform_facts.py"), "bash", "x", "git=true"]
    reader, writer = os.pipe()
    os.close(reader)
    try:
        done = subprocess.run(python, stdout=writer, stderr=subprocess.PIPE, check=False,
                              timeout=60, stdin=subprocess.DEVNULL, cwd=str(place.repo))
    finally:
        os.close(writer)
    assert (done.returncode, done.stderr) == (141 if _NT else -13, b"")
