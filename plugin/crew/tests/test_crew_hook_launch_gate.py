"""CLDDEV-417: verify-gate.sh starts its own record helper the same way whatever the environment says, and a
rule's command still gets the environment it was approved with.

Two logs per run. `loaded` is written by a module the environment names, so it lists the Python processes that
took the environment's word. `started` is written by the test virtualenv itself, for every Python whatever its
flags, so an empty `loaded` can be told from a helper that never ran.
"""
import json
import os
import subprocess
import time

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_fixtures
import verify_record

_SH = os.path.join(context._ROOT, "hooks", "scripts", "verify-gate.sh")  # pylint: disable=protected-access
_BASH = crew_fixtures.resolve_bash()
pytestmark = pytest.mark.skipif(_BASH is None, reason="needs bash")

# A log is a folder and each process writes a file of its own there: hooks run side by side, and on Windows two
# processes that append to one file can overwrite each other's line.
_LOG = """import json, os, sys
with open(os.path.join({log!r}, str(os.getpid()) + "-" + os.urandom(8).hex()), "x", encoding="utf-8") as fh:
    fh.write(json.dumps(list(getattr(sys, "orig_argv", None) or getattr(sys, "argv", []))))
"""
_STABLE = "tree-snapshot --stable"
_PROBE = "python3 probe.py '{out}'"
# The verbs of the eight calls this ticket changed. The helper has others, whose calls were isolated before it.
_VERBS = {"inflight-settle", _STABLE, "tree-snapshot", "progress", "passes-save", "passes-clear"}
_ORDINARY = {_STABLE: 2, "progress": 2, "passes-save": 1}


def _git(root, *args):
    subprocess.run(("git",) + args, cwd=root, check=True, capture_output=True,
                   timeout=crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S)


def _rule(run, **extra):
    return dict({"paths": ["a.py"], "seconds": 1, "reach": "local", "why": "fixture", "run": [run]}, **extra)


def _repo(tmp_path, rules):
    root = tmp_path / "repo"
    (root / ".crew").mkdir(parents=True)
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "t")
    (root / "probe.py").write_text(
        "import os, sys\nopen(sys.argv[1], 'a').write(os.environ.get('PYTHONPATH', 'unset') + '\\n')\n",
        encoding="utf-8")
    (root / ".gitignore").write_text(".crew/.verify*\n", encoding="utf-8")
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    (root / ".crew" / "verify.json").write_text(json.dumps(
        {"version": 1, "rules": rules, "default": [], "unmapped": "ignore"}), encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "fixture")
    (root / "a.py").write_text("x = 2\n", encoding="utf-8")
    return root


def _writer(folder):
    """The source that records each process that runs it, in `folder`, which this makes."""
    folder.mkdir()
    return _LOG.format(log=str(folder))


def _entries(folder):
    """One entry per process. A file that does not parse is an error here, never a start left out."""
    return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(folder.iterdir())]


def _record_calls(entries):
    """{verb: count} of the verify_record.py starts among `entries`."""
    calls = {}
    for argv in entries:
        at = [i for i, word in enumerate(argv) if os.path.basename(word.replace("\\", "/")) == "verify_record.py"]
        if at:
            rest = argv[at[0] + 1:]
            verb = " ".join(rest[:2]) if rest[:2] == _STABLE.split() else rest[0]
            calls[verb] = calls.get(verb, 0) + 1
    return calls


def _gate(tmp_path, root, *args):
    folder = tmp_path / "named"
    folder.mkdir()
    loaded, started = tmp_path / "loaded", tmp_path / "started"
    (folder / "sitecustomize.py").write_text(_writer(loaded), encoding="utf-8")
    seam = tmp_path / "start.py"
    seam.write_text(_writer(started), encoding="utf-8")
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root), PYTHONPATH=str(folder), CREW_TEST_START_FILE=str(seam))
    env.pop("PYTEST_ADDOPTS", None)
    done = crew_fixtures.run_gate([_BASH, _SH, *args], input="{}", cwd=str(root), env=env, capture_output=True,
                                  text=True, check=False, timeout=crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S)
    return done, _entries(loaded), _entries(started), str(folder)


def _killed_run(root, rules):
    now = int(time.time())
    (root / ".crew" / ".verify-gate.inflight.json").write_text(json.dumps(
        {"cmd": "true", "keys": [verify_record.rule_key(rules[0])], "started": now - 30, "deadline": now + 500}),
        encoding="utf-8")


def _case(tmp_path, name):
    out = (tmp_path / "probe.out").as_posix()
    rules = [_rule(_PROBE.format(out=out))]
    if name.endswith("coverage"):
        rules = [_rule(_PROBE.format(out=out), id="suite"), _rule("echo subset", coveredBy="suite")]
    if name.endswith("moved-tree"):
        rules = [_rule(_PROBE.format(out=out) + " && echo y > generated.txt")]
    root = _repo(tmp_path, rules)
    if name.endswith("killed-run"):
        _killed_run(root, rules)
    return root


# name -> (the arguments of the gate, the record calls it makes)
_CASES = {
    "ci": (["--ci"], _ORDINARY),
    "ci-moved-tree": (["--ci"], {_STABLE: 2, "progress": 2, "passes-clear": 1}),
    "stop": ([], _ORDINARY),
    "stop-killed-run": ([], dict(_ORDINARY, **{"inflight-settle": 1})),
    "stop-moved-tree": ([], {_STABLE: 2, "progress": 2, "passes-clear": 1}),
    "all": (["--all"], _ORDINARY),
    "all-killed-run": (["--all"], dict(_ORDINARY, **{"inflight-settle": 1})),
    "all-coverage": (["--all"], dict(_ORDINARY, **{"tree-snapshot": 2})),
}


@pytest.mark.parametrize("name", _CASES)
def test_the_record_helper_starts_alone_and_a_rule_keeps_its_environment(tmp_path, name):
    args, calls = _CASES[name]
    root = _case(tmp_path, name)

    done, loaded, started, folder = _gate(tmp_path, root, *args)

    assert done.returncode == 0, done.stderr
    # The rule ran, and with the environment the owner approved it with.
    assert (tmp_path / "probe.out").read_text(encoding="utf-8").splitlines() == [folder], done.stderr
    assert any("probe.py" in argv for argv in loaded), "the planted module never loads, so this test proves nothing"
    # Every call this case is here for was made ...
    assert {k: n for k, n in _record_calls(started).items() if k in _VERBS} == calls, done.stderr
    # ... and none of crew's own Python took the environment's word.
    assert _record_calls(loaded) == {}
    assert [argv for argv in loaded if "probe.py" not in argv] == []
