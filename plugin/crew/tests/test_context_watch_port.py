"""CLDDEV-335: context-watch.sh hands its work to crew_context_watch.py. What the
port has to keep that the older suites do not drive: the shell's own route when
python cannot run it, the exit statuses, and LF line ends."""
import json
import os
import subprocess

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_fixtures

_SCRIPTS = os.path.join(context._ROOT, "hooks", "scripts")  # pylint: disable=protected-access
_BASH = crew_fixtures.resolve_bash()
pytestmark = pytest.mark.skipif(_BASH is None, reason="bash not installed - context-watch.sh was NOT run")

_MARKER = ".handoff-requested-s1"
_SENDER = "#!/usr/bin/env bash\n: > .crew/asked\necho '{\"systemMessage\": \"note\"}'\n"


def _repo(tmp_path, config='{"context": {"warnAt": 0.8}}'):
    root = tmp_path / "repo"
    (root / ".crew").mkdir(parents=True)
    (root / ".crew" / "config.json").write_text(config, encoding="utf-8")
    record = {"type": "assistant", "message": {"model": "claude-opus-4", "usage": {
        "input_tokens": 190_000, "cache_read_input_tokens": 0}}}
    (tmp_path / "t.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
    return root


def _scripts(tmp_path, module=None):
    """The shipped hook scripts with a stub auto-clear.sh; `module` replaces
    crew_context_watch.py's text."""
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in os.listdir(_SCRIPTS):
        if name.endswith(".py") or name in ("context-watch.sh", "_common.sh"):
            with open(os.path.join(_SCRIPTS, name), "rb") as source:
                (scripts / name).write_bytes(source.read())
    (scripts / "auto-clear.sh").write_text(_SENDER, encoding="utf-8", newline="\n")
    if module is not None:
        (scripts / "crew_context_watch.py").write_text(module, encoding="utf-8", newline="\n")
    return scripts


def _run(tmp_path, root, scripts, active=False, env_extra=None):
    payload = {"session_id": "s1", "cwd": str(root), "transcript_path": str(tmp_path / "t.jsonl"),
               "stop_hook_active": active}
    env = crew_fixtures.isolated_home_env(tmp_path / "home")
    env["CLAUDE_PROJECT_DIR"] = str(root)
    env.pop("CREW_PYTHON", None)
    env.update(env_extra or {})
    return subprocess.run([_BASH, str(scripts / "context-watch.sh").replace("\\", "/")], cwd=str(root),
                          env=env, input=json.dumps(payload).encode("utf-8"), capture_output=True,
                          check=False, timeout=120)


def test_the_warning_blocks_with_lf_line_ends_and_nothing_on_stdout(tmp_path):
    root = _repo(tmp_path)

    done = _run(tmp_path, root, _scripts(tmp_path))

    assert (done.returncode, done.stdout, b"\r" in done.stderr) == (2, b"", False), done.stderr
    assert done.stderr.startswith(b"You are at roughly 95% of the context budget.")
    assert (root / ".crew" / _MARKER).read_bytes().endswith(b"}\n")


@pytest.mark.parametrize("module", ["raise SystemExit(1)\n", "raise SystemExit(2)\n", "import no_such_module\n"],
                         ids=["exit-1", "exit-2", "import-error"])
def test_a_module_that_does_not_run_through_never_blocks(tmp_path, module):
    """Python's own exit 2 (a script it cannot open) must not read as a block."""
    root = _repo(tmp_path)

    done = _run(tmp_path, root, _scripts(tmp_path, module))

    assert done.returncode == 0, done.stderr
    assert b"python resolved but produced no result" in done.stderr


@pytest.mark.parametrize("broken", ["module", "python"])
def test_the_forced_continuation_still_asks_auto_clear_when_python_cannot(tmp_path, broken):
    root = _repo(tmp_path)
    (root / ".crew" / _MARKER).write_text("{}", encoding="utf-8")
    scripts = _scripts(tmp_path, "raise SystemExit(1)\n" if broken == "module" else None)
    env = crew_fixtures.no_working_python(tmp_path / "nopy") if broken == "python" else None

    done = _run(tmp_path, root, scripts, active=True, env_extra=env)

    assert (done.returncode, done.stdout.strip()) == (0, b'{"systemMessage": "note"}'), done.stderr
    assert (root / ".crew" / "asked").exists()


def test_a_malformed_context_value_names_the_file(tmp_path):
    root = _repo(tmp_path, config='{"context": null}')

    done = _run(tmp_path, root, _scripts(tmp_path))

    assert done.returncode == 0, done.stderr
    assert done.stderr.startswith(b"crew context-watch: .crew/config.json's \"context\" value is malformed")
