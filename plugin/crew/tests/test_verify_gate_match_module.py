"""CLDDEV-337. The gate loads its own matcher and checks its status before running rules."""
# pylint: disable=protected-access
import json
import os
from pathlib import Path
import re

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_fixtures
from scope_report import gate_matches
import test_verify_gate_trust as trust
from test_verify_gate_trust import _approve, _map, _nothing_ran, _repo, _run, _store  # noqa: F401  pylint: disable=unused-import

GATE = Path(trust._SH)
MODULE = GATE.with_name("verify_match.py")
RUN_ERROR = "could not RUN the matcher"
EMPTY = "the matcher produced no output"


@pytest.fixture(name="module")
def _module(store):
    """Only mutate the trust fixture's private copy."""
    path = Path(trust._SH).with_name(MODULE.name)
    assert store.parent.parent in path.parents and path != MODULE
    return path


@pytest.fixture(name="project")
def _project(tmp_path, module):
    mark = tmp_path / "ran"
    root = _repo(tmp_path, mark)
    _approve(root)
    return root, mark


def _blocked(project, message):
    root, mark = project
    done = _run(root)
    output = done.stdout + done.stderr
    assert message in done.stderr, output
    assert done.returncode == 2, output
    assert "VERIFY GATE: BLOCKED (exit 2)" in done.stdout, output
    assert not mark.exists(), output
    assert not (root / ".crew/.verify-gate.lock").exists(), output
    assert not (root / trust._MARKER).exists() and not (root / trust._FINGERPRINT).exists()
    return done.stderr


@pytest.mark.parametrize("state", ["missing", "empty", "folder", "dangling"])
def test_matcher_precheck(project, module, state):
    module.unlink(missing_ok=True)
    if state == "empty":
        module.touch()
    elif state == "folder":
        module.mkdir()
    elif state == "dangling":
        try:
            module.symlink_to("absent.py")
        except (OSError, NotImplementedError) as exc:
            pytest.skip(f"cannot create symbolic links here: {exc}")
    error = _blocked(project, module.name).replace("\\", "/")
    line, = [s for s in error.splitlines() if s.startswith("VERIFY GATE: ") and module.as_posix() in s]
    assert "update or reinstall the crew plugin" in line.lower()
    assert "Verification did NOT run. Work is not complete." in line
    assert "no such file" not in error.lower() and "can't open" not in error.lower()


def test_missing_after_precheck(project, module):
    gate = Path(trust._SH)
    lines = gate.read_bytes().splitlines(keepends=True)
    start, end = b"# matcher pre-check\n", b"# end matcher pre-check\n"
    assert lines.count(start) == lines.count(end) == 1
    assert lines.index(start) < lines.index(end)
    gate.write_bytes(b"".join(lines[:lines.index(start)] + lines[lines.index(end) + 1:]))
    module.unlink(missing_ok=True)
    _blocked(project, RUN_ERROR)


@pytest.mark.parametrize("body,message", [
    (b"if :", RUN_ERROR), (b"\0", RUN_ERROR), (b"import sys\nsys.exit(1)", RUN_ERROR),
    (b"# no records\n", EMPTY),
], ids=["syntax", "nul", "exit1", "comments"])
def test_broken_matcher(project, module, body, message):
    module.write_bytes(body)
    _blocked(project, message)


@pytest.mark.parametrize("tail,message", [
    (b"sys.exit(3)", "could not be parsed"),
    (b"sys.exit(4)", "names a command crew cannot represent"),
    (b"raise RuntimeError", RUN_ERROR),
], ids=["exit3", "exit4", "exception"])
def test_nonzero_after_records(project, module, tail, message):
    assert module.is_file(), module
    module.write_bytes(module.read_bytes() + b"\n" + tail + b"\n")
    _blocked(project, message)


def test_matcher_launch(project, module):
    root, _ = project
    report = module.with_name("launch.json")
    module.write_bytes(b"""import json, os, sys
from pathlib import Path
stdin_ok = (sys.stdin.buffer.read() == b"" if os.name == "nt"
            else os.path.samestat(os.fstat(0), os.stat("/dev/null")))
data = [sys.flags.isolated, sys.flags.utf8_mode, sys.flags.dont_write_bytecode,
        sys.argv, stdin_ok, Path(sys.argv[1]).read_bytes().hex(), os.environ.get("CREW_REPO_CONFIG")]
Path(__file__).with_name("launch.json").write_bytes(json.dumps(data).encode())
""")
    done = _run(root, env={"PYTHONDONTWRITEBYTECODE": "1"})
    assert report.is_file(), done.stdout + done.stderr
    isolated, utf8, no_cache, argv, stdin_ok, changed, config = json.loads(report.read_bytes())
    assert (isolated, utf8, no_cache, stdin_ok) == (1, 1, 0, True)
    script, _, budget, folder, _ = argv
    assert Path(script) == module and Path(folder) == module.parent
    assert budget == "" and b"a.py" in bytes.fromhex(changed).splitlines()
    assert root / config == root / ".crew/config.json"
    assert done.returncode == 2 and EMPTY in done.stderr


@pytest.mark.parametrize("folder", ["two words", "it's", "漢字", "[ ]"])
@pytest.mark.parametrize("conversion", [None, "1"] if os.name == "nt" else [None])
@pytest.mark.parametrize("fails", [False, True])
def test_relative_plugin(tmp_path, module, monkeypatch, folder, conversion, fails):
    plugin = module.parents[2].rename(tmp_path / folder)
    relative = (plugin / "hooks/scripts" / GATE.name).relative_to(tmp_path)
    mark = tmp_path / "ran"
    root = _repo(tmp_path, mark)
    command = "echo ran > ../ran && " + ("false" if fails else "true")
    (root / ".crew/verify.json").write_bytes(_map(mark, command).encode())
    _approve(root)
    monkeypatch.delenv("MSYS_NO_PATHCONV", raising=False)
    env = dict(os.environ, CLAUDE_PROJECT_DIR=str(root))
    if conversion:
        env["MSYS_NO_PATHCONV"] = conversion
    cmd = crew_fixtures.bash_command([trust._BASH, relative.as_posix()])
    done = crew_fixtures.run_gate(cmd, cwd=str(tmp_path), env=env, input=b"{}", capture_output=True)
    assert mark.is_file(), done.stdout + done.stderr
    assert done.returncode == (2 if fails else 0), done.stdout + done.stderr


def test_repo_modules_ignored(project):
    root, mark = project
    for name in ("verify_match.py", "json.py", "fnmatch.py"):
        (root / name).write_bytes(b"from pathlib import Path\nPath(__file__).with_suffix('.hit').touch()\n")
    done = _run(root)
    assert not list(root.glob("*.hit"))
    assert done.returncode == 0 and mark.is_file(), done.stdout + done.stderr


def test_single_matcher():
    shell = GATE.read_bytes()
    assert b"def matches" not in shell
    assert len(re.findall(rb"^def matches\(", MODULE.read_bytes(), re.M)) == 1
    launch = (b'MATCHED=$(CREW_REPO_CONFIG="$CREW_REPO_CONFIG" "$PY" -X utf8 -I '
              b'"$GATE_SCRIPT_DIR/verify_match.py" "$CHANGED_FILE" "$BUDGET_FLAG" "$FP_DIR" "$TREE_PRE" < /dev/null)')
    convert = b'case "$CREW_REPO_CONFIG" in /*) _crew_native_path_into CREW_REPO_CONFIG "$CREW_REPO_CONFIG" ;; esac'
    lines = shell.splitlines()
    assert lines.count(launch) == 1
    assert convert in lines and lines.index(convert) < lines.index(launch)


def test_matcher_rule_coverage():
    repo = GATE.parents[4]
    rules = json.loads((repo / ".crew/verify.json").read_bytes())["rules"]

    def selected(file):
        path = file.relative_to(repo).as_posix()
        return {i for i, rule in enumerate(rules) if any(gate_matches(path, p) for p in rule["paths"])}

    gate = selected(GATE)
    assert gate
    assert not [rules[i].get("id", i) for i in sorted(gate - selected(MODULE))]


def test_gate_off_without_matcher(project, module):
    root, mark = project
    module.unlink(missing_ok=True)
    (root / ".crew/config.json").write_bytes(b'{"verifyGate": false}')
    done = _run(root)
    assert done.returncode == 0 and not mark.exists(), done.stdout + done.stderr


def test_untrusted_without_matcher(tmp_path, module):
    module.unlink(missing_ok=True)
    mark = tmp_path / "ran"
    root = _repo(tmp_path, mark)
    _nothing_ran(_run(root), root, mark, "UNTRUSTED, not run")
