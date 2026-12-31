"""CLDDEV-332: `providers.sh` with `providers_report.py` reports as it did before.

`tests/data/providers_frozen.sh` is `providers.sh` as it was before its body
moved to Python. Each case builds one small copy of the plugin, runs the frozen
script and today's in it, and compares the exit code, stdout, and every call
made to a provider. The expected answer always comes from the frozen script. Do
not edit the frozen copy to make a case pass.

No real provider is ever reached: PATH holds only stub CLIs, a few system tools
and a python, and the copy's `kimi_probe.py` is a stub too.
"""
import hashlib
import os
import re
import shutil
import subprocess
import sys

import pytest

import context
import crew_fixtures
from kimi_fixtures import kimi_home, npm_kimi_bin, plant

_ROOT = context._ROOT  # pylint: disable=protected-access
_DIR = os.path.join(_ROOT, "skills", "crew-setup", "scripts")
_LAUNCHER = os.path.join(_DIR, "providers.sh")
_REPORT = os.path.join(_DIR, "providers_report.py")
_FROZEN = os.path.join(_ROOT, "tests", "data", "providers_frozen.sh")

_WINDOWS = os.name == "nt"
_BASH = (crew_fixtures.resolve_bash_no_prepend() if _WINDOWS
         else crew_fixtures.resolve_bash())
pytestmark = pytest.mark.skipif(_BASH is None, reason="needs bash")

_TOKENS = ("COPILOT_GITHUB_TOKEN", "GH_TOKEN", "GITHUB_TOKEN")
_SYSTEM = ("sh", "cat", "head", "sed", "grep", "awk", "tr", "dirname", "readlink")
_ANSWERS = {
    "codex": b"codex-cli 0.99.0\nsecond line\n",
    "kimi": b"kimi 2.1.1\n",
    "copilot": b"1.2.3\nCommit: abc\n",
    "gemini": b"Usage: gemini\n  -m, --model\n  -p, --prompt  Run it\n",
    "ollama": b"NAME ID SIZE\nqwen3:8b abc 5 GB\n  llama3:70b def 40 GB\n",
}

# Reads what to answer from the files beside it, and logs that it was called.
_PROBE = """import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
with open(os.environ["CREW_TEST_LOG"], "a", newline="\\n") as log:
    log.write(" ".join(["kimi_probe.py"] + sys.argv[1:]) + "\\n")
for name, stream in (("err", sys.stderr), ("out", sys.stdout)):
    with open(os.path.join(here, "probe." + name), "rb") as answer:
        stream.buffer.write(answer.read())
    stream.flush()
sys.exit(1)
"""


def released(data):
    """The digest providers.sh holds for providers_report.py."""
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


class Box:
    """A small copy of the plugin, the stub CLIs and what was called."""

    def __init__(self, tmp_path):
        self.root, self.log = tmp_path, tmp_path / "calls.log"
        self.scripts = tmp_path / "crew" / "skills" / "crew-setup" / "scripts"
        self.hooks = tmp_path / "crew" / "hooks" / "scripts"
        self.bin, self.home, self.cwd = (tmp_path / n for n in ("bin", "home", "cwd"))
        for path in (self.scripts, self.hooks, self.bin, self.home, self.cwd):
            path.mkdir(parents=True)
        shutil.copy(_FROZEN, self.scripts / "providers_old.sh")
        shutil.copy(_LAUNCHER, self.scripts)
        shutil.copy(_REPORT, self.scripts)
        (self.hooks / "kimi_probe.py").write_text(_PROBE, encoding="utf-8")
        shutil.copy(os.path.join(_ROOT, "hooks", "scripts", "review_launch.py"), self.hooks)
        self.probe(out=b"kimi: ok - stub\n")
        self.python = [os.path.dirname(sys.executable)]
        self.system = [os.path.dirname(_BASH)]
        if not _WINDOWS:
            # Links to the few tools needed: /usr/bin may hold a real provider.
            tools, pythons = tmp_path / "tools", tmp_path / "pythons"
            tools.mkdir()
            pythons.mkdir()
            for name in _SYSTEM:
                (tools / name).symlink_to(shutil.which(name))
            (pythons / "python3").symlink_to(sys.executable)
            self.system, self.python = [str(tools)], [str(pythons)]

    def restamp(self):
        """Give the launcher copy the digest of the report as it is now, so a mutated
        report is judged by what it does, not refused unread."""
        launcher = self.scripts / "providers.sh"
        digest = released((self.scripts / "providers_report.py").read_bytes())
        text, count = re.subn(r"\b[0-9a-f]{64}\b", digest, launcher.read_text(encoding="utf-8"))
        assert count == 1
        launcher.write_text(text, encoding="utf-8", newline="\n")

    def npm_kimi(self):
        """Kimi as npm installs it, and the `git` that the launch check looks up."""
        git = shutil.which("git")
        npm_kimi_bin(self.bin, self.bin)
        if _WINDOWS:
            self.system.append(os.path.dirname(git))
        else:
            (self.root / "tools" / "git").symlink_to(git)

    def probe(self, out=b"", err=b""):
        (self.hooks / "probe.out").write_bytes(out)
        (self.hooks / "probe.err").write_bytes(err)

    def tool(self, name, out=None, err=b"", folder=None):
        """A CLI that logs its arguments and answers `out` and `err`."""
        folder = folder or self.bin
        (folder / f"{name}.stdout").write_bytes(_ANSWERS[name] if out is None else out)
        (folder / f"{name}.stderr").write_bytes(err)
        crew_fixtures.write_shim(
            folder, name,
            sh_body=('#!/bin/sh\nhere=${0%/*}\n'
                     f'echo "{name} $*" >> "$CREW_TEST_LOG"\n'
                     f'cat "$here/{name}.stderr" >&2\ncat "$here/{name}.stdout"\n'),
            cmd_body=('@echo off\r\n'
                      f'>>"%CREW_TEST_LOG%" echo {name} %*\r\n'
                      f'type "%~dp0{name}.stderr" 1>&2\r\ntype "%~dp0{name}.stdout"\r\n'))

    def copilot_config(self, data):
        folder = self.home / ".copilot"
        folder.mkdir()
        (folder / "config.json").write_bytes(data)

    def run(self, script="providers.sh", args=(), python=True, first=(), cwd=None, **extra):
        """(exit code, stdout, stderr, calls). `first` goes on PATH as it is."""
        env = {k: v for k, v in os.environ.items()
               if k.upper() not in (*_TOKENS, "GEMINI_API_KEY", "PYTHONPATH", "PYTHONHOME",
                                    "BASH_ENV", "NODEFAULTCURRENTDIRECTORYINEXEPATH")}
        path = crew_fixtures.shell_path(
            "sh", [self.bin, *self.system, *(self.python if python else ())], base="")
        env.update(HOME=str(self.home), CREW_TEST_LOG=self.log.as_posix(),
                   PATH=(";" if ";" in path else ":").join([*first, path]), **extra)
        if not os.path.dirname(script):
            script = (self.scripts / script).as_posix()
        self.log.write_bytes(b"")
        done = subprocess.run([_BASH, script, *args], capture_output=True, check=False,
                              stdin=subprocess.DEVNULL, env=env, cwd=str(cwd or self.cwd),
                              timeout=120)
        calls = [line.rstrip() for line in self.log.read_text(encoding="utf-8").splitlines()]
        return done.returncode, done.stdout, done.stderr, calls

    def same(self, *args, **options):
        old = self.run("providers_old.sh", args, **options)
        new = self.run("providers.sh", args, **options)
        assert (new[0], new[1], new[3]) == (old[0], old[1], old[3])
        assert (new[0], new[2]) == (0, b"")
        return new[1].decode("utf-8"), new[3]


@pytest.fixture(name="box")
def _box(tmp_path):
    return Box(tmp_path)


def _all(box):
    for name in _ANSWERS:
        box.tool(name)


# --- the same report ---------------------------------------------------------

def test_nothing_installed(box):
    out, calls = box.same()

    assert "codex:         NOT FOUND" in out and calls == []


def test_everything_installed(box):
    _all(box)
    box.copilot_config(b'{\n  "lastLoggedInUser": {\n    "login": "octo"\n  }\n}\n')

    out, calls = box.same(GH_TOKEN="a-token", GEMINI_API_KEY="twelve-chars")

    assert calls == ["codex --version", "kimi --version", "copilot --version",
                     "gemini --help", "ollama list"]
    for text in ("found (codex-cli 0.99.0)", "yes (octo)", "GH_TOKEN is set and OVERRIDES",
                 "set (12 chars)", "models:        qwen3:8b llama3:70b\n",
                 "flag check:    -p\n"):
        assert text in out
    assert "a-token" not in out and "twelve-chars" not in out


@pytest.mark.parametrize("name", sorted(_ANSWERS))
def test_each_tool_alone(box, name):
    box.tool(name)

    assert len(box.same()[1]) == 1


@pytest.mark.parametrize("out,err", [
    (b"", b""), (b"", b"only on stderr\n"), (b"\nsecond\n", b""), (b"no newline", b"noise\n"),
    (b"with\r\ncarriage return\r\n", b""), ("versi\u00f3n 1\n".encode("utf-8"), b""),
    (b"  spaces  \n", b""), (b"%s %d \\n\n", b""),
], ids=["empty", "stderr", "blank-first", "no-newline", "crlf", "utf-8", "spaces", "percent"])
def test_version_lines(box, out, err):
    for name in ("codex", "kimi", "copilot"):
        box.tool(name, out, err)

    box.same()


@pytest.mark.parametrize("out,err", [
    (b"", b""), (b"nothing here\n", b""), (b"--prompt first, then -p\n", b""),
    (b"-pretty\n-p\n", b""), (b"-pretty\n", b""), (b"--prompt-interactive\n", b""), (b"", b"  -p, --prompt\n"),
    (b"--p x\n", b""),
], ids=["empty", "none", "long-first", "word", "only-a-word", "longer", "stderr", "two-dashes"])
def test_the_gemini_flag(box, out, err):
    box.tool("gemini", out, err)

    box.same()


@pytest.mark.parametrize("out", [
    b"", b"NAME ID\n", b"NAME\na\n", b"NAME\na x\n\nb y\n", b"NAME\na\n\n", b"NAME\n\tb y",
    b"NAME ID\r\na x\r\nb\r\n",
], ids=["empty", "header", "one", "blank-between", "blank-last", "tab", "crlf"])
def test_the_ollama_models(box, out):
    box.tool("ollama", out, b"noise\n")

    box.same()


@pytest.mark.parametrize("config", [
    None, b"", b"{}", b'{"login": "octo"}', b'{"lastLoggedInUser": {}}',
    b'{"lastLoggedInUser": {"login": "octo"}}', b'{"lastLoggedInUser": {"login":"octo"}}',
    b'{"lastLoggedInUser": {"login": "one"}, "x": {"login": "two"}}',
    b'{"lastLoggedInUser":\n{"login": "one"},\n"x": {"login": "two"}}\n',
    b'// not json\n"lastLoggedInUser" "login": ""\n',
    b'{\r\n"lastLoggedInUser": {\r\n"login": "octo"\r\n}}\r\n',
], ids=["absent", "empty", "no-key", "login-only", "no-login", "one", "no-space",
        "two-on-a-line", "two-lines", "not-json", "crlf"])
def test_the_copilot_login(box, config):
    box.tool("copilot")
    if config is not None:
        box.copilot_config(config)

    box.same()


@pytest.mark.parametrize("names", [(t,) for t in _TOKENS] + [_TOKENS, _TOKENS[1:]])
def test_a_token_is_named_and_never_shown(box, names):
    box.tool("copilot")

    out, _ = box.same(**{name: "the-value" for name in names})

    assert f"{names[0]} is set and OVERRIDES" in out
    assert out.count("OVERRIDES") == 1 and "the-value" not in out


def test_empty_variables_are_not_set(box):
    box.tool("copilot")

    out, _ = box.same(GEMINI_API_KEY="", **{name: "" for name in _TOKENS})

    assert "OVERRIDES" not in out and "GEMINI_API_KEY: not set" in out


# --- the probe, which spends a request -----------------------------------------

@pytest.mark.parametrize("args,times", [
    ((), 0), (("--probe-kimi",), 1), (("x", "--probe-kimi", "--probe-kimi"), 1),
    (("--probe-kimi=1",), 0), (("--help",), 0),
])
def test_the_probe_runs_once_and_only_when_asked(box, args, times):
    box.tool("kimi")

    _, calls = box.same(*args)

    assert calls.count("kimi_probe.py") == times


def test_the_probe_does_not_run_without_kimi(box):
    assert box.same("--probe-kimi")[1] == []


@pytest.mark.parametrize("out,err", [
    (b"", b""), (b"", b"on stderr\nmore\n"), (b"first\nsecond\n", b""), (b"out\n", b"err\n"),
], ids=["empty", "stderr", "lines", "both"])
def test_the_first_line_of_the_probe(box, out, err):
    box.tool("kimi")
    box.probe(out, err)

    box.same("--probe-kimi")


# --- how it is started -----------------------------------------------------------

def _starts(box):
    """(script, cwd) for each way to name the script."""
    yield "./providers.sh", box.scripts
    yield "../crew/skills/crew-setup/scripts/providers.sh", box.cwd
    if _WINDOWS:
        yield str(box.scripts / "providers.sh"), box.cwd
        return
    (box.cwd / "link.sh").symlink_to(box.scripts / "providers.sh")
    (box.home / "again.sh").symlink_to("../cwd/link.sh")
    yield "./link.sh", box.cwd
    yield str(box.home / "again.sh"), box.root


def test_every_way_to_name_the_script(box):
    box.tool("kimi")
    want = box.run(args=("--probe-kimi",))
    assert want[3] == ["kimi --version", "kimi_probe.py"]

    for script, cwd in _starts(box):
        assert box.run(script, ("--probe-kimi",), cwd=cwd) == want, script


def test_a_bare_name_from_its_own_folder(box):
    done = subprocess.run(
        [_BASH, "providers.sh"], capture_output=True, check=False, cwd=str(box.scripts),
        stdin=subprocess.DEVNULL, timeout=120,
        env=dict(os.environ, HOME=str(box.home), CREW_TEST_LOG=box.log.as_posix(),
                 PATH=crew_fixtures.shell_path("sh", [box.bin, *box.system, *box.python],
                                               base="")))

    assert (done.returncode, done.stderr) == (0, b"")
    assert b"== QA reviewer ==" in done.stdout


def test_no_python_is_said_and_nothing_is_reported(box):
    """Intended difference: the old script reported everything but the probe."""
    _all(box)

    code, out, err, calls = box.run(python=False)

    assert (code, out, calls) == (1, b"", [])
    assert b"no working python 3.6 or later" in err
    assert box.run("providers_old.sh", python=False)[0] == 0


def test_a_missing_python_file_is_said(box):
    (box.scripts / "providers_report.py").unlink()

    code, out, err, _ = box.run()

    assert (code, out) == (1, b"")
    assert b"providers_report.py is not beside this script" in err


def test_piped_into_bash_is_refused(box):
    with open(_LAUNCHER, "rb") as script:
        done = subprocess.run([_BASH], stdin=script, capture_output=True, check=False,
                              cwd=str(box.scripts), timeout=120)

    assert (done.returncode, done.stdout) == (1, b"")
    assert b"has to be run as a file" in done.stderr


# --- nothing planted is run ------------------------------------------------------

def _plant(path, box):
    path.write_text(f"open({str(box.root / 'planted')!r}, 'w').close()\n", encoding="utf-8")


def test_the_launcher_holds_the_digest_of_the_shipped_report():
    with open(_REPORT, "rb") as report, open(_LAUNCHER, encoding="utf-8") as launcher:
        want, text = released(report.read()), launcher.read()

    assert re.findall(r"\b[0-9a-f]{64}\b", text) == [want], (
        f'providers_report.py changed: set RELEASED="{want}" in providers.sh')


def test_another_report_beside_the_launcher_is_not_run(box):
    _plant(box.scripts / "providers_report.py", box)

    code, out, err, _ = box.run()

    assert (code, out) == (1, b"")
    assert b"is not the providers_report.py this launcher was released with" in err
    assert not (box.root / "planted").exists()


def test_a_report_with_crlf_line_endings_is_the_same_report(box):
    report = box.scripts / "providers_report.py"
    report.write_bytes(report.read_bytes().replace(b"\n", b"\r\n"))

    box.same()


def test_planted_modules_are_not_imported(box):
    box.tool("kimi")
    lib = box.root / "lib"
    lib.mkdir()
    for folder in (box.cwd, box.scripts, box.hooks, lib):
        for name in ("os", "re", "sys", "json", "subprocess", "hashlib", "sitecustomize"):
            _plant(folder / f"{name}.py", box)

    code, _, err, calls = box.run(args=("--probe-kimi",), PYTHONPATH=str(lib))

    assert (code, err, calls) == (0, b"", ["kimi --version", "kimi_probe.py"])
    assert not (box.root / "planted").exists()


def test_a_provider_is_not_handed_pythonpath(box):
    """Intended difference: one written in Python would load modules from there."""
    crew_fixtures.write_shim(box.bin, "codex", '#!/bin/sh\necho "[$PYTHONPATH$PYTHONHOME]"\n',
                             "@echo [%PYTHONPATH%%PYTHONHOME%]\r\n")

    out = box.run(PYTHONPATH=str(box.cwd), PYTHONHOME=str(box.cwd))[1]

    assert b"found ([])" in out


@pytest.mark.parametrize("entry", [".", "", "sub"], ids=["dot", "empty", "relative"])
def test_programs_in_the_current_directory_are_not_run(box, entry):
    """Intended difference: a relative or empty PATH entry is not used."""
    folder = box.cwd / entry
    folder.mkdir(exist_ok=True)
    for name in ("codex", "kimi"):
        box.tool(name, folder=folder)
    for name in ("python3", "python"):
        crew_fixtures.write_shim(folder, name, '#!/bin/sh\necho planted >> "$CREW_TEST_LOG"\n',
                                 '@echo planted>>"%CREW_TEST_LOG%"\r\n')

    code, out, err, calls = box.run(args=("--probe-kimi",), first=(entry,))

    assert (code, err, calls) == (0, b"", [])
    assert b"codex:         NOT FOUND" in out
    if entry or not _WINDOWS:  # Git Bash drops an empty entry it is started with.
        assert box.run("providers_old.sh", first=(entry,))[3] != []


def test_the_shipped_probe_runs_no_program_beside_it(box):
    """A Kimi installed as npm installs it, and the probe crew ships (CLDDEV-403)."""
    marker = box.root / "ran.txt"
    shutil.copy(os.path.join(_ROOT, "hooks", "scripts", "kimi_probe.py"), box.hooks)
    box.npm_kimi()
    plant(box.cwd, marker, "kimi", "node", "git")

    code, out, err, _ = box.run(args=("--probe-kimi",),
                                KIMI_CODE_HOME=str(kimi_home(box.root / "kimi-home")))

    assert not marker.exists(), marker.read_text(encoding="utf-8")
    assert (code, err) == (0, b"") and b"kimi:          found (2.11.1)" in out
    if not _WINDOWS or sys.version_info >= (3, 12):
        assert b"probe:         kimi: ok - answered PROBE_OK" in out


@pytest.mark.parametrize("args", [(), ("--probe-kimi",)], ids=["report", "probe"])
@pytest.mark.parametrize("name", ["kimi", "node", "git"])
def test_the_version_call_runs_no_program_of_the_repository(box, name, args):
    """An absolute PATH folder inside the repository it is run in (CLDDEV-403)."""
    marker, tools = box.root / "ran.txt", box.cwd / "tools"
    shutil.copy(os.path.join(_ROOT, "hooks", "scripts", "kimi_probe.py"), box.hooks)
    (box.cwd / ".git").mkdir()
    tools.mkdir()
    box.npm_kimi()
    plant(tools, marker, name)
    box.restamp()

    code, out, err, _ = box.run(args=args, first=(str(tools),),
                                KIMI_CODE_HOME=str(kimi_home(box.root / "kimi-home")))

    assert not marker.exists(), marker.read_text(encoding="utf-8")
    assert (code, err) == (0, b"")
    if name == "node":  # passed over: the next one on PATH is used
        assert b"kimi:          found (2.11.1)" in out
    else:
        why = f"{name} is not in an absolute PATH folder outside the repository"
        assert f"kimi:          not started - {why}\n".encode() in out.replace(b"\r\n", b"\n")
    if args:
        answer = b"ok - answered PROBE_OK" if name == "node" else b"unknown - kimi was not started: "
        assert b"probe:         kimi: " + answer in out


def test_kimi_is_not_started_without_the_launch_check(box):
    box.tool("kimi")
    (box.hooks / "review_launch.py").unlink()

    code, out, err, calls = box.run()

    assert (code, err, calls) == (0, b"", [])
    assert b"kimi:          not started - review_launch.py is missing" in out
