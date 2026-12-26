"""`resolve-tools.sh` looks a tool name up in WSL as data, one name per argument.

Every case runs the real script. The WSL branch is reached on any OS by putting
a stub `uname` and a stub `wsl.exe` first on PATH; the `wsl.exe` stub records
its arguments and then runs them.
"""
import json
import os
import subprocess

import pytest

import context
import crew_fixtures

_ROOT = context._ROOT  # pylint: disable=protected-access
_RESOLVE = os.path.join(_ROOT, "skills", "crew-setup", "scripts", "resolve-tools.sh")

# Git for Windows' bin/bash.exe puts /usr/bin ahead of any PATH it is handed,
# so a stub `uname` is never reached through it.
_BASH = (crew_fixtures.resolve_bash_no_prepend() if os.name == "nt"
         else crew_fixtures.resolve_bash())
pytestmark = pytest.mark.skipif(_BASH is None, reason="needs bash")

# `-lc` becomes `-c`: a login shell would read this machine's profile and may
# reset PATH.
_WSL = """#!/bin/sh
for a in "$@"; do printf 'arg=%s\\n' "$a"; done >> "$CREW_TEST_WSL_LOG"
shift
if [ "$2" = -lc ]; then
  shift 2
  PATH="$CREW_TEST_WSL_BIN:$PATH" exec sh -c "$@"
fi
exec "$@"
"""

_NOT_PLAIN = ("x>made", "x$HOME", "x`made`", "x&made", "x*", "-x")


def _program(directory, name, body="#!/bin/sh\nexit 0\n"):
    path = directory / name
    path.write_text(body, encoding="utf-8", newline="\n")
    path.chmod(0o755)


class Box:
    """A throwaway repo, the stubs, and what the `wsl.exe` stub was given."""

    def __init__(self, tmp_path):
        self.repo, self.log = tmp_path / "repo", tmp_path / "wsl.log"
        self.bin, self.wsl_bin = tmp_path / "bin", tmp_path / "wslbin"
        for path in (self.repo / ".crew", self.bin, self.wsl_bin):
            path.mkdir(parents=True)
        _program(self.bin, "uname", "#!/bin/sh\necho MINGW64_NT-10.0\n")
        _program(self.bin, "wsl.exe", _WSL)
        _program(self.wsl_bin, "crew-only-in-wsl")

    def run(self, *args, commands=()):
        """{name: where}, after checking that the run left the repo alone."""
        (self.repo / ".crew" / "verify.json").write_text(
            json.dumps({"rules": [{"paths": ["**"], "run": list(commands)}]}),
            encoding="utf-8")
        inner = str(self.wsl_bin)
        if os.name == "nt":
            inner = crew_fixtures.windows_to_posix(inner)
        env = dict(os.environ, CLAUDE_PROJECT_DIR=str(self.repo),
                   CREW_TEST_WSL_LOG=self.log.as_posix(), CREW_TEST_WSL_BIN=inner,
                   PATH=crew_fixtures.shell_path("sh", [self.bin]))
        proc = subprocess.run([_BASH, _RESOLVE, *args], capture_output=True, text=True,
                              check=False, stdin=subprocess.DEVNULL, env=env,
                              cwd=str(self.repo), timeout=120)
        assert proc.returncode == 0, proc.stderr
        assert [p.name for p in self.repo.rglob("*")] == [".crew", "verify.json"]
        assert "WSL reachable" in proc.stdout, proc.stdout
        rows = proc.stdout.split("\n\n", 1)[0].splitlines()[2:]
        return {row[:18].strip(): row[19:29].strip() for row in rows}

    def asked(self):
        return self.log.read_text(encoding="utf-8").splitlines()


@pytest.fixture(name="box")
def _box(tmp_path):
    return Box(tmp_path)


@pytest.mark.parametrize("name", _NOT_PLAIN)
def test_a_word_that_is_not_a_plain_name_is_not_looked_up_in_wsl(box, name):
    rows = box.run(commands=[f"'{name}' --flag", "crew-no-such-tool --flag"])

    assert rows == {name: "UNKNOWN", "crew-no-such-tool": "MISSING"}
    assert not [line for line in box.asked() if name in line], box.asked()


@pytest.mark.parametrize("name", _NOT_PLAIN + ("x;made", "x|made"))
def test_such_a_word_given_as_an_argument_is_treated_the_same(box, name):
    assert box.run(name, "crew-no-such-tool") == {
        name: "UNKNOWN", "crew-no-such-tool": "MISSING"}


def test_a_name_reaches_wsl_as_its_own_argument(box):
    """Holds without the name check, so neither half is the only one."""
    box.run("crew-no-such-tool")

    assert "arg=crew-no-such-tool" in box.asked()
    assert [line for line in box.asked() if "crew-no-such-tool" in line] == [
        "arg=crew-no-such-tool"]


def test_ordinary_names_still_resolve(box):
    _program(box.bin, "crew-here")

    assert box.run(commands=["crew-here -q", "crew-only-in-wsl", "crew-no.tool_+1",
                             "sub/crew-tool"]) == {
        "crew-here": "native", "crew-only-in-wsl": "wsl only",
        "crew-no.tool_+1": "MISSING", "sub/crew-tool": "MISSING"}
