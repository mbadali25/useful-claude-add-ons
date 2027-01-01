"""CLDDEV-335: auto-clear.sh hands its work to crew_auto_clear.py. What the port
has to keep that the older suites do not drive: LF output, awkward paths, an
unreadable plan, or a python that cannot run, refusing as "could not tell".

Nothing here types: every run sets CREW_AUTOCLEAR_INHIBIT and stubs tmux."""
import json
import os
import shutil
import subprocess
import sys
import time

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_auto_clear
import crew_fixtures

_SCRIPTS = os.path.join(context._ROOT, "hooks", "scripts")  # pylint: disable=protected-access
_BASH = crew_fixtures.resolve_bash()
pytestmark = pytest.mark.skipif(_BASH is None, reason="bash not installed - auto-clear.sh was NOT run")

_SESSION = "s1"
_NAMES = ["o'brien", "a{b,c}d", "sp ace", "caf\u00e9"]


def _repo(tmp_path, method="notify"):
    root = tmp_path / "repo"
    (root / ".crew").mkdir(parents=True)
    (root / ".work").mkdir()
    crew = tmp_path / "home" / ".claude" / "crew"
    crew.mkdir(parents=True)
    (crew / "config.json").write_text(json.dumps(
        {"context": {"autoClear": {"enabled": True, "method": method, "delaySeconds": 0}}}), encoding="utf-8")
    return root


def _run(tmp_path, root, *args, scripts=_SCRIPTS, env_extra=None):
    env = crew_fixtures.isolated_home_env(tmp_path / "home")
    env.update(CLAUDE_PROJECT_DIR=str(root), CREW_AUTOCLEAR_INHIBIT="1")
    env.pop("CREW_PYTHON", None)
    env.update(env_extra or {})
    # In the environment, not argv: Git Bash re-parses the arguments python hands it.
    env["AC_HOOK"] = os.path.join(str(scripts), "auto-clear.sh").replace("\\", "/")
    env["AC_ARGS_SESSION"] = _SESSION
    command = 'exec "$BASH" "$AC_HOOK" --session "$AC_ARGS_SESSION" ' + " ".join(args)
    return subprocess.run([_BASH, "-c", command], cwd=str(root), env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, check=False, timeout=120)


def _run_module(tmp_path, root, *args, cwd=None):
    """crew_auto_clear.py by hand, with auto-clear.sh's options and no shell."""
    env = crew_fixtures.isolated_home_env(tmp_path / "home")
    env.update(CLAUDE_PROJECT_DIR=str(root), CREW_AUTOCLEAR_INHIBIT="1")
    return subprocess.run([sys.executable, os.path.join(_SCRIPTS, "crew_auto_clear.py"), *args],
                          cwd=str(cwd or root), env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, check=False, timeout=120)


def _log(root):
    path = root / ".crew" / ".autoclear.log"
    return path.read_text(encoding="utf-8") if path.exists() else ""


@pytest.mark.parametrize("name", _NAMES)
def test_an_awkward_root_is_gated_and_logged_with_lf_ends(tmp_path, name):
    base = tmp_path / name
    base.mkdir()
    root = _repo(base)

    done = _run(base, root, "--dry-run")

    assert done.returncode == 0, done.stderr
    assert done.stderr.startswith(b"autoclear: refusing - "), done.stderr
    assert b"could not read the plan" not in done.stderr
    assert (b"\r" in done.stdout + done.stderr, "refusing - " in _log(root)) == (False, True)


@pytest.mark.parametrize("module", [
    "raise RuntimeError('broken')\n",
    "def plan(*_args):\n    raise ValueError('broken')\n",
], ids=["import", "plan"])
def test_a_plan_that_cannot_be_read_refuses_and_sends_nothing(tmp_path, module):
    root = _repo(tmp_path)
    scripts = tmp_path / "scripts"
    shutil.copytree(_SCRIPTS, scripts, ignore=shutil.ignore_patterns("__pycache__", "_test"))
    (scripts / "crew_autocycle.py").write_text(module, encoding="utf-8")

    done = _run(tmp_path, root, scripts=scripts)

    assert (done.returncode, done.stdout) == (0, b""), done.stderr
    assert "refusing - could not read the plan from crew_autocycle.py" in _log(root)


@pytest.mark.parametrize("args, prefix, stdout", [
    ((), "refusing - could not read the plan", b""),
    (("--resume", "--source", "compact"), "refusing - auto-resume: could not read the resume plan",
     b"autoresume: refused - could not read the resume plan from crew_autocycle.py\n"),
], ids=["clear", "resume"])
def test_a_python_that_resolves_and_cannot_run_is_said(tmp_path, args, prefix, stdout):
    root = _repo(tmp_path)
    stub = tmp_path / "stub" / "python3"
    stub.parent.mkdir()
    stub.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8", newline="\n")
    stub.chmod(0o755)

    done = _run(tmp_path, root, *args, env_extra={"CREW_PYTHON": str(stub)})

    assert (done.returncode, done.stdout) == (0, stdout), done.stderr
    assert prefix in _log(root)


def test_no_python_on_path_stands_down_and_leaves_nothing(tmp_path):
    root = _repo(tmp_path, method="tmux")
    temp = tmp_path / "tmp"
    temp.mkdir()
    tools = tmp_path / "bin"
    tools.mkdir()
    # The only things on PATH: what the script runs before and after it asks for python.
    for tool in ("dirname", "date"):
        (tools / tool).write_text(f'#!/bin/sh\nexec /usr/bin/{tool} "$@"\n', encoding="utf-8", newline="\n")
        (tools / tool).chmod(0o755)
    env = crew_fixtures.isolated_home_env(tmp_path / "home")
    env.update(CLAUDE_PROJECT_DIR=str(root), CREW_AUTOCLEAR_INHIBIT="1", TMPDIR=str(temp).replace("\\", "/"),
               AC_BIN=str(tools).replace("\\", "/"),
               AC_HOOK=os.path.join(_SCRIPTS, "auto-clear.sh").replace("\\", "/"))
    env.pop("CREW_PYTHON", None)
    command = ('PATH="$(cd "$AC_BIN" && pwd)"; export PATH; '
               'command -v python3 python py && exit 97; exec "$BASH" "$AC_HOOK" --session s1')

    done = subprocess.run([_BASH, "-c", command], cwd=str(root), env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, check=False, timeout=120)

    assert (done.returncode, done.stdout, done.stderr) == (0, b"", b"")
    assert (os.listdir(root / ".crew"), os.listdir(temp)) == ([], [])


def test_an_unknown_argument_is_refused(tmp_path):
    root = _repo(tmp_path)

    done = _run(tmp_path, root, "--bogus")

    assert (done.returncode, done.stderr) == (2, b"auto-clear: unknown argument '--bogus'\n")


@pytest.mark.parametrize("args", [
    ("--dry-run", "--force"), ("--dry-run",), ("--force",), (), ("--session",), ("--bogus",),
    ("--dry-run", "--bogus"), ("--resume", "--source", "compact", "--dry-run"),
    ("--resume", "--source", "clear"), ("--root", "sub", "--dry-run", "--force"),
    ("--root", "not-there", "--dry-run", "--force"),
], ids=" ".join)
def test_the_module_takes_the_scripts_options_and_answers_the_same(tmp_path, args):
    """CLDDEV-338: `crew_auto_clear.py --dry-run --force` is what the docs name. Nothing is sent."""
    seen = []
    for flavour in ("script", "module"):
        base = tmp_path / flavour
        base.mkdir()
        root = _repo(base)
        (root / "sub" / ".crew").mkdir(parents=True)
        if flavour == "script":
            done = _run(base, root, *args)
        else:
            done = _run_module(base, root, "--session", _SESSION, *args)
        logs = [path.read_text(encoding="utf-8").split("\t", 1)[1]
                for path in sorted(root.rglob(".autoclear.log"))]
        marks = sorted(path.relative_to(root).as_posix() for path in root.rglob("*") if path.is_file())
        seen.append((done.returncode, done.stdout, done.stderr, logs, marks))

    assert seen[1] == seen[0]


def test_the_dry_run_prints_the_plan_from_another_directory(tmp_path):
    root = _repo(tmp_path)

    done = _run_module(tmp_path, root, "--dry-run", "--force", cwd=tmp_path)

    assert (done.returncode, b"notify" in done.stdout, sorted(os.listdir(root / ".crew"))) == (0, True, []), (
        done.stdout, done.stderr)


@pytest.mark.parametrize("name", _NAMES)
def test_the_detached_sender_runs_from_an_awkward_temp_directory(tmp_path, monkeypatch, name):
    temp = tmp_path / name
    temp.mkdir()
    ran = tmp_path / "ran"
    monkeypatch.setenv("TMPDIR", str(temp))
    monkeypatch.setenv("CREW_AC_BASH", _BASH)
    monkeypatch.setenv("CAC_RAN", str(ran).replace("\\", "/"))

    sender = crew_auto_clear.write_sender(lambda own: 'printf %s "$0" > "$CAC_RAN"\n')

    assert os.path.dirname(sender) == str(temp)
    assert crew_auto_clear.spawn(sender)
    deadline = time.time() + 30
    while time.time() < deadline and not (ran.exists() and ran.stat().st_size):
        time.sleep(0.05)
    assert ran.read_text(encoding="utf-8").endswith(os.path.basename(sender))


def test_the_sender_script_quotes_every_value(tmp_path):
    plan = {"target": "%1", "command": "/x 'a' {b} $(touch nope)", "timeout": "15", "delay": "2"}

    body = crew_auto_clear.resume_script("/t/o'own", "/r o'ot", plan)
    path = tmp_path / "probe.sh"
    path.write_text(body.split("note() {")[0].split("\n", 2)[2] + 'printf "%s|%s" "$TEXT" "$LOG"\n',
                    encoding="utf-8", newline="\n")
    done = subprocess.run([_BASH, str(path).replace("\\", "/")], cwd=str(tmp_path), capture_output=True,
                          check=False, timeout=60)

    assert done.stdout.decode("utf-8") == plan["command"] + "|/r o'ot/.crew/.autoclear.log", done.stderr
    assert not (tmp_path / "nope").exists()
