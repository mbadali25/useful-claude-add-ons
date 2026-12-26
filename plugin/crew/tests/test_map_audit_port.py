"""CLDDEV-332: `map_audit.py` gives the same answers as the script it came from.

`tests/data/map_audit_frozen.sh` is `map-audit.sh` as it was before its body
moved to Python. Each case builds the same repo twice, runs the frozen script on
one copy and today's `map-audit.sh` on the other, and compares the exit code,
stdout, stderr and the files left behind. The expected answer always comes from
the frozen script, never from the new code. Do not edit the frozen copy to make
a case pass.

The one difference allowed is a traceback's own text (an unreadable map): the
old code ran from stdin and the new code runs from a file, so the frames differ.
The exception line itself must still match.
"""
import json
import os
import subprocess

import pytest

import context
import crew_fixtures

_ROOT = context._ROOT  # pylint: disable=protected-access
_NEW = os.path.join(_ROOT, "skills", "crew-setup", "scripts", "map-audit.sh")
_PORT = os.path.join(_ROOT, "skills", "crew-setup", "scripts", "map_audit.py")
_OLD = os.path.join(_ROOT, "tests", "data", "map_audit_frozen.sh")

_BASH = crew_fixtures.resolve_bash()
pytestmark = pytest.mark.skipif(_BASH is None, reason="needs bash")


def _map(run, **more):
    return json.dumps({"rules": [{"paths": ["**"], "run": run}], **more})


# name -> (verify.json text or None, files to create)
CASES = {
    "no-map": (None, []),
    "empty-map": ("{}", ["tests/test_a.py"]),
    "clean": (_map(["bash _verify/smoke.sh"]), ["_verify/smoke.sh"]),
    "orphans": (_map(["true"]), [
        "scripts/smoke.sh", "_verify/cases/a.sh", "qa/b.sh", "e2e/x/c.spec.ts",
        "e2e/d.test.js", "tests/e.py", "test/f.py", "spec/g.rb", "deep/h_test.py",
        "deep/ITests.cs", "deep/JTest.php", "deep/ignored.py",
        "tests/node_modules/k.py"]),
    "over-forty": (_map(["true"]), [f"tests/t{i:02}.py" for i in range(43)]),
    "exactly-forty": (_map(["true"]), [f"tests/t{i:02}.py" for i in range(40)]),
    "by-basename": (_map(["pytest e.py"]), ["tests/e.py", "tests/sub/f.py"]),
    "by-directory": (_map(["pytest tests"]), ["tests/e.py", "tests/sub/f.py"]),
    "missing": (_map(["bash ./gone.sh", "python3 a/b.py && node c.js", "sh here.sh"]),
                ["here.sh"]),
    # Matches tests/**/* and **/*_test.py, so "checks found" counts it twice.
    "counted-twice": (_map(["true"]), ["tests/a_test.py"]),
    # Not a dot-directory, which glob would skip by itself.
    "dot-git-in-path": (_map(["true"]), ["tests/mirror.git/a.py", "tests/b.py"]),
    # The token read out of this is "/here.sh", found only without its slash.
    "leading-slash": (_map(["bash ${ROOT}/here.sh"]), ["here.sh"]),
    "missing-ps1": (_map(["pwsh -File gone.ps1"]), []),
    "always-default": (json.dumps({"always": ["bash x.sh"], "default": ["bash y.sh"]}),
                       ["x.sh"]),
    "non-ascii": (_map(["bash caf\u00e9.sh"]), []),
    "newline": (_map(["echo a\necho b"]), []),
    "carriage-return": (_map(["true"], always=["a\rb"]), []),
    "group-separator": (_map(["true"], default=["ok", "a\x1db"]), []),
    "record-separator": (_map(["a\x1eb"]), []),
}
BROKEN = {
    "not-json": "{",
    "null-run": '{"rules": [{"run": null}]}',
    "rules-null": '{"rules": null}',
    "rule-not-a-dict": '{"rules": ["x"]}',
}


def _repo(root, verify_map, files):
    (root / ".crew").mkdir(parents=True)
    if verify_map is not None:
        (root / ".crew" / "verify.json").write_text(
            verify_map, encoding="utf-8", newline="\n")
    for name in files:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x\n", encoding="utf-8", newline="\n")
    return root


def _run(script, root, cwd=None, **env):
    return subprocess.run(
        [_BASH, script], capture_output=True, check=False,
        stdin=subprocess.DEVNULL, cwd=str(cwd or root),
        timeout=crew_fixtures.GATE_SUBPROCESS_TIMEOUT_S,
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(root), **env})


def _tree(root):
    return {str(p.relative_to(root)): p.read_bytes() if p.is_file() else None
            for p in root.rglob("*")}


def _both(tmp_path, verify_map, files, **env):
    old_root = _repo(tmp_path / "old", verify_map, files)
    new_root = _repo(tmp_path / "new", verify_map, files)
    old, new = _run(_OLD, old_root, **env), _run(_NEW, new_root, **env)
    assert _tree(old_root) == _tree(new_root)
    assert (new.returncode, new.stdout) == (old.returncode, old.stdout), new.stderr
    return old, new


@pytest.mark.parametrize("name", CASES)
def test_same_output_and_exit_code_as_the_old_script(tmp_path, name):
    old, new = _both(tmp_path, *CASES[name])
    assert new.stderr == old.stderr


@pytest.mark.parametrize("name", BROKEN)
def test_a_map_that_cannot_be_read_fails_the_same_way(tmp_path, name):
    old, new = _both(tmp_path, BROKEN[name], [])
    assert old.returncode != 0
    assert new.stderr.splitlines()[-1] == old.stderr.splitlines()[-1]


def test_msys_path_conversion_off_still_finds_the_port(tmp_path):
    """The old body arrived on stdin, so no path had to be converted for a
    native Windows python. The new one is a path argument and must be one that
    python can open without MSYS rewriting it."""
    old, new = _both(tmp_path, *CASES["missing"], MSYS_NO_PATHCONV="1",
                     MSYS2_ARG_CONV_EXCL="*")
    assert new.stderr == old.stderr


def test_a_relative_script_path_resolves_before_the_directory_change(tmp_path):
    """The script changes to CLAUDE_PROJECT_DIR; its neighbour must be found
    from where it was started."""
    root = _repo(tmp_path / "repo", *CASES["clean"])
    scripts = os.path.dirname(_NEW)
    old = _run(_OLD, root)
    for script, cwd in (("map-audit.sh", scripts),
                        ("scripts/map-audit.sh", os.path.dirname(scripts))):
        new = _run(script, root, cwd=cwd)
        assert (new.returncode, new.stdout, new.stderr) == (0, old.stdout, old.stderr)


def test_a_missing_port_is_named_and_is_not_the_refusal_code(tmp_path):
    """python exits 2 when it cannot open a file, and 2 here means "the map
    names a command crew cannot represent"."""
    root = _repo(tmp_path / "repo", *CASES["clean"])
    lone = tmp_path / "lone" / "map-audit.sh"
    lone.parent.mkdir()
    with open(_NEW, "rb") as handle:
        lone.write_bytes(handle.read())
    new = _run(str(lone), root)
    assert new.returncode == 1
    assert b"map_audit.py" in new.stderr
    assert new.stdout == b""


def test_the_body_lives_in_the_python_file():
    assert os.path.isfile(_PORT)
    with open(_NEW, encoding="utf-8") as handle:
        assert "import json" not in handle.read()
