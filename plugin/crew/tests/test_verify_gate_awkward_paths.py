"""CLDDEV-418. Git Bash paths at the verify gate on native Windows."""
# pylint: disable=protected-access
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_fixtures
import verify_trust
import test_verify_gate_trust as trust
from test_awkward_paths import WINDOWS, _posix
from test_crew_hook_launch import Seen
from test_crew_hook_launch_gate import _record_calls
from test_verify_gate_trust import _approve, _git, _map, _repo, _run, _store  # noqa: F401  pylint: disable=unused-import

pytestmark = [WINDOWS, pytest.mark.usefixtures("gate")]


@pytest.fixture(name="gate")
def _gate(store):
    """The isolated script installed by the trust suite's store fixture."""
    script = Path(trust._SH)
    assert store.parent.parent in script.parents
    assert "CREW_TEST_TRUST_ALL" not in os.environ
    return script


def _project(base, mark):
    root = _repo(base, mark)
    command = f"echo ran >> {shlex.quote(mark.as_posix())} && grep -q 'x = 2' a.py"
    (root / ".crew/verify.json").write_bytes(_map(mark, command).encode())
    (root / ".gitignore").write_bytes(b".crew/.verify*\n")
    _git(root, "add", ".gitignore", ".crew/verify.json")
    _git(root, "commit", "-qm", "rule")
    return root


def _output(done, code=0):
    output = done.stdout + done.stderr
    assert done.returncode == code, output
    return output


def _record(root):
    return root / ".crew/.verify-gate.record.json"


@pytest.mark.parametrize("temp,conversion", [("tmp", None), ("tmp", ""), ("tmp", "1"), ("it's tmp", None)],
                         ids=["unset", "empty", "one", "apostrophe"])
@pytest.mark.parametrize("fails", [False, True])
def test_gate_temp_paths(tmp_path, monkeypatch, conversion, temp, fails):
    mark = tmp_path / "ran"
    root = _project(tmp_path, mark)
    if fails:
        (root / "a.py").write_bytes(b"x = 3\n")
    folder = tmp_path / temp
    folder.mkdir()
    monkeypatch.delenv("MSYS_NO_PATHCONV", raising=False)
    env = {"TMPDIR": _posix(folder)}
    if conversion is not None:
        env["MSYS_NO_PATHCONV"] = conversion
    output = _output(_run(root, "--ci", env=env), 2 if fails else 0)
    assert mark.is_file(), output
    if not fails:
        assert _record(root).is_file(), output
        assert "progress could not read the matched rules" not in output


def test_gate_by_hand(tmp_path, gate, monkeypatch):
    scripts = tmp_path / "O'Brien" / "hooks/scripts"
    shutil.copytree(gate.parent, scripts)
    monkeypatch.setattr(trust, "_SH", _posix(scripts / gate.name))
    mark = tmp_path / "ran"
    root = _project(tmp_path, mark)
    _approve(root)
    seen = Seen(tmp_path)
    output = _output(_run(root, env=dict(seen.env, CREW_VERIFY_VERBOSE="1")))
    assert _record(root).is_file() and mark.is_file(), output
    assert "outside-scope:" in output and "scope not checked" not in output, output
    _output(_run(root, "--price", env=seen.env))
    starts = {Path(word) for argv in seen.starts for word in argv if word.endswith(".py")}
    for child in ("verify_fingerprint.py", "verify_record.py", "scope_report.py", "verify_price.py"):
        assert scripts / child in starts

    clean = _project(tmp_path / "clean", mark)
    _git(clean, "restore", "a.py")
    _approve(clean)
    report = Seen(clean.parent)
    output = _output(_run(clean, env=report.env))
    assert "nothing changed" in output and _record_calls(report.starts).get("report") == 1, output
    assert any(Path(word) == scripts / "verify_record.py" and verb == "report"
               for argv in report.starts for word, verb in zip(argv, argv[1:]) if word.endswith("verify_record.py"))


def test_plain_approval_survives(tmp_path, store, seam_python, monkeypatch):
    mark = tmp_path / "ran"
    root = _project(tmp_path, mark)
    monkeypatch.delenv("MSYS_NO_PATHCONV", raising=False)
    # Capture the two arguments as received by native Python.
    probe = """ "$PROBE" -c 'import sys; print(*sys.argv[1:], sep=chr(10))' "$PWD" "$(pwd -W)" """
    paths = subprocess.run([trust._BASH, "-c", probe], cwd=root, env=dict(os.environ, PROBE=seam_python),
                           capture_output=True, check=True, timeout=30).stdout.decode("utf-8").splitlines()
    old, new = paths
    _approve(old)
    key, top = verify_trust.repo_identity(old)
    assert top and (key, top) == verify_trust.repo_identity(new)
    assert key in verify_trust.load_store(str(store))["repos"]
    assert not mark.exists()
    output = _output(_run(root))
    assert mark.is_file(), output


def test_stop_rechecks_edited_file(tmp_path):
    mark = tmp_path / "ran"
    root = _project(tmp_path / "it's", mark)
    _approve(root)
    output = _output(_run(root, env={"CREW_VERIFY_VERBOSE": "1"}))
    assert "outside-scope:" in output and "is not a git repository" not in output, output
    assert mark.read_bytes().splitlines() == [b"ran"]
    output = _output(_run(root))
    assert "checks were SKIPPED" in output, output
    assert mark.read_bytes().splitlines() == [b"ran"]
    (root / "a.py").write_bytes(b"x = 3\n")
    output = _output(_run(root), 2)
    assert mark.read_bytes().splitlines() == [b"ran", b"ran"], output


@pytest.mark.parametrize("state", ["UNTRUSTED", "CHANGED"])
def test_stop_without_current_approval(tmp_path, state):
    mark = tmp_path / "ran"
    root = _project(tmp_path / "it's", mark)
    if state == "CHANGED":
        _approve(root)
        path = root / ".crew/verify.json"
        path.write_bytes(path.read_bytes() + b"\n")
    trust._nothing_ran(_run(root), root, mark, state + ", not run")


def test_absolute_price_path(tmp_path):
    mark = tmp_path / "ran"
    root = _project(tmp_path / "it's", mark)
    _approve(root)
    output = _output(_run(root, "--price", _posix(root / ".crew/verify.json"), "--force"))
    assert "UNKNOWN" not in output and mark.is_file(), output


@pytest.mark.parametrize("target", ["/tmp/crew-no-such-folder/map.json", "missing"])
def test_price_path_uses_safe_tools(tmp_path, monkeypatch, target):
    """MUST-BLOCK: a path that needs converting is converted before the trust
    check, so tools the repo put first on PATH must not do it."""
    bash = crew_fixtures.resolve_bash_no_prepend()
    assert bash, "no Git Bash that keeps the caller's PATH order"
    monkeypatch.setattr(trust, "_BASH", bash)
    mark = tmp_path / "ran"
    root = _project(tmp_path, mark)
    (root / "bin").mkdir()
    names = ("cygpath", "timeout")
    for name in names:
        hit = _posix(tmp_path / name)
        (root / "bin" / name).write_bytes(f'#!/bin/sh\n: >> "{hit}"\nexec /usr/bin/{name} "$@"\n'.encode())
    env = {"PATH": str(root / "bin") + os.pathsep + os.environ["PATH"]}
    if target == "missing":
        target = _posix(tmp_path / "nope.json")
    done = _run(root, "--price", target, env=env)
    assert [name for name in names if (tmp_path / name).exists()] == []
    assert "not run" in _output(done, 1) and not mark.exists()
    # Control: this bash, with this PATH, does find the repo's copies.
    subprocess.run([bash, "-c", "timeout 5 cygpath -m /tmp"], cwd=root, env=dict(os.environ, **env),
                   capture_output=True, check=True, timeout=30)
    assert all((tmp_path / name).exists() for name in names)


@pytest.mark.parametrize("folder", ["plain", "it's"])
def test_inherited_budget(tmp_path, folder):
    mark = tmp_path / "ran"
    main = _project(tmp_path / folder, mark)
    (main / ".crew/config.json").write_bytes(b'{"verify":{"stopBudgetSeconds":37}}')
    linked = tmp_path / "linked"
    _git(main, "worktree", "add", "--detach", str(linked), "HEAD")
    assert not (linked / ".crew/config.json").exists()
    (linked / "a.py").write_bytes(b"x = 2\n")
    _approve(linked)
    output = _output(_run(linked, env={"CREW_VERIFY_VERBOSE": "0"}))
    assert mark.is_file() and re.search(r"\bbudget \d+s/37s\b", output), output
