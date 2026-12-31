"""A deployment map crew cannot read must not read as "not a deployment".

`promote-gate.sh` caught every failure of its own env-resolution step with
`except Exception: sys.exit(0)`, and read the empty output that followed as "this
command deploys nothing". So a single stray comma in `.crew/verify.json` removed
every pre-deploy gate -- requires, rollback, requireHuman, clean tree -- with no
output, exit 0, and behaviour byte-identical to an unrelated command. The same
collapse sat one level in: `environments` holding a list instead of an object
found no environment in it and permitted for the same reason.

An ABSENT `verify.json` is a repo that opted out of deploy gating and still
exits 0. That distinction is the whole point: absent is a decision somebody
made, unreadable is a file nobody can read, and the two were one answer.

Both flavours: promote-gate.sh on a Bash call, and the Python gate reading a
PowerShell call (`_promote_gate.py --language powershell`). One reader serves
both, so a stray comma is refused in each.

SABOTAGE-TEST THIS FILE before trusting it: see `sabotage.py`.
"""
import json
import os
import subprocess

import pytest

import context  # noqa: F401  pylint: disable=unused-import
from _train_base import TRAIN_BASE, train_base_repo
import crew_fixtures

_HOOKS = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                      os.pardir, "hooks", "scripts")

_BASH = crew_fixtures.resolve_bash()
needs_bash = pytest.mark.skipif(_BASH is None, reason="no MSYS/POSIX bash")

_DEPLOY = "deploy-prod"

# One environment that passes every gate it declares, so any exit 2 below is
# about the map being unreadable and nothing else.
_GOOD = {"environments": {"prod": {
    "deploy": [_DEPLOY], "rollback": "none",
    "rollbackReason": "the fixture deploys nothing",
    # L-0703: review evidence opted out; test_promote_gate_review.py owns it.
    "requireReview": False, "reviewReason": "the fixture deploys nothing",
    "reviewWaiverSha": TRAIN_BASE}}}

# Every shape that must BLOCK in both flavours. Keyed by what is wrong with it,
# because the label is what a failure report will show.
_UNREADABLE = {
    "not json at all": "{ not json, half-edited",
    "truncated": '{ "environments": { "prod": ',
    "top level list": "[1, 2, 3]",
    "environments is a list": json.dumps({"environments": [{"prod": {}}]}),
    "environments is a string": json.dumps({"environments": "prod"}),
    "an environment is a number": json.dumps({"environments": {"prod": 7}}),
    "deploy is a number": json.dumps({"environments": {"prod": {
        "deploy": 7, "rollback": "none", "rollbackReason": "x"}}}),
}


def _fixture(tmp_path, body, name="repo"):
    """A clean, committed repo whose `.crew/verify.json` holds `body`.

    Committing matters and so does the .gitignore: leave the tree dirty and the
    gate's clean-tree check fires first and blocks for a different reason
    entirely, which reads as "the gate works" while proving nothing about this.
    `body=None` writes no map at all.
    """
    root = tmp_path / name
    train_base_repo(root)
    (root / ".crew").mkdir()
    (root / ".work").mkdir()
    (root / ".gitignore").write_text(".crew/\n.work/\n", encoding="utf-8")
    (root / "README.md").write_text("x\n", encoding="utf-8")
    if body is not None:
        (root / ".crew" / "verify.json").write_text(body, encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=root, check=False,
                   capture_output=True, text=True, stdin=subprocess.DEVNULL)
    subprocess.run(["git", "commit", "-q", "-m", "fixture"], cwd=root,
                   check=False, capture_output=True, text=True,
                   stdin=subprocess.DEVNULL)
    dirty = subprocess.run(["git", "status", "--porcelain"], cwd=root,
                           capture_output=True, text=True, check=False,
                           stdin=subprocess.DEVNULL).stdout
    assert dirty.strip() == "", f"fixture tree must be clean, got: {dirty!r}"
    return root


def _sh(root, command=_DEPLOY, flavour="sh"):
    payload = json.dumps({"tool_name": "Bash",
                          "tool_input": {"command": command}})
    argv, env = crew_fixtures.bash_gate(flavour, _HOOKS, dict(os.environ, CLAUDE_PROJECT_DIR=str(root)))
    return subprocess.run(argv, input=payload, capture_output=True, text=True,
                          check=False, cwd=str(root), env=env)


def _python_route(root, command=_DEPLOY):
    payload = json.dumps({"tool_name": "PowerShell",
                          "tool_input": {"command": command}})
    return subprocess.run(
        crew_fixtures.python_gate_argv(_HOOKS),
        input=payload, capture_output=True, text=True, check=False, timeout=120,
        cwd=str(root), env=dict(os.environ, CLAUDE_PROJECT_DIR=str(root), OS="Windows_NT"))


def _marker(root):
    return (root / ".crew" / ".deploy-in-flight").exists()


# --- must block ------------------------------------------------------------


@needs_bash
@pytest.mark.parametrize("label", sorted(_UNREADABLE))
def test_sh_blocks_on_a_map_it_cannot_read(tmp_path, label):
    root = _fixture(tmp_path, _UNREADABLE[label])

    proc = _sh(root, flavour="wrapper")

    assert proc.returncode == 2, f"{label}: exit {proc.returncode}"
    assert "PROMOTION BLOCKED" in proc.stderr
    assert "NOT a pass" in proc.stderr
    assert not _marker(root), "a blocked deploy must leave no in-flight marker"


def test_sh_blocks_on_the_stray_comma_that_started_this(tmp_path):
    """The exact trigger from the ticket: one comma, in a file that otherwise
    declares a complete and valid environment. Asserted for bash only -- see
    the module docstring on ConvertFrom-Json."""
    body = json.dumps(_GOOD)[:-1] + ",}"
    root = _fixture(tmp_path, body)

    proc = _sh(root)

    assert proc.returncode == 2, proc.stderr
    assert "does not parse as JSON" in proc.stderr
    assert not _marker(root)


def test_sh_blocks_when_the_map_is_not_a_file_at_all(tmp_path):
    """A directory named `.crew/verify.json`. The test for the map's presence
    was `-f`, which answers false for a directory, so this exited 0 as though
    the repo had opted out of gating. `-e` sends it to the read, which fails
    and says so."""
    root = _fixture(tmp_path, None)
    (root / ".crew" / "verify.json").mkdir()

    proc = _sh(root)

    assert proc.returncode == 2, proc.stderr
    assert "could not be read" in proc.stderr


# --- must allow ------------------------------------------------------------


def test_sh_an_absent_map_is_still_an_opt_out(tmp_path):
    """The distinction the fix rests on. A repo that never wrote a verify.json
    is not gated, and turning that into a refusal would make every deploy in
    every ungated repo fail."""
    root = _fixture(tmp_path, None)

    assert _sh(root).returncode == 0


def test_sh_a_readable_map_still_gates_and_still_allows(tmp_path):
    """The control that stops "block everything" passing as a fix: the gate
    must still run the real checks and still allow when they are met, and it
    must still record the deploy for the Stop gate."""
    root = _fixture(tmp_path, json.dumps(_GOOD))

    proc = _sh(root)

    assert proc.returncode == 0, proc.stderr
    assert _marker(root), "an allowed deploy must record itself"


def test_sh_an_unrelated_command_passes_straight_through(tmp_path):
    root = _fixture(tmp_path, json.dumps(_GOOD))

    assert _sh(root, "npm test").returncode == 0
    assert not _marker(root)


def test_sh_a_string_deploy_matches_the_whole_string_not_its_letters(tmp_path):
    """`deploy: "deploy-prod"` -- a string where the schema shows a list -- was
    iterated CHARACTER BY CHARACTER, so `"d" in cmd` matched any command with a
    `d` in it. `echo done` was therefore treated as a deploy to production: it
    ran the whole gate and wrote `.crew/.deploy-in-flight`, which the Stop gate
    then demands a PROMOTIONS row for. Both halves are asserted -- the string
    still matches its own command, and an unrelated one no longer does --
    because dropping the string form entirely would break every map that uses
    it.
    """
    body = json.dumps({"environments": {"prod": {
        "deploy": _DEPLOY, "rollback": "none", "rollbackReason": "x",
        "requireReview": False, "reviewReason": "x",
        "reviewWaiverSha": TRAIN_BASE}}})
    root = _fixture(tmp_path, body)

    assert _sh(root, "echo done").returncode == 0
    assert not _marker(root), "`echo done` deploys nothing"

    assert _sh(root, _DEPLOY).returncode == 0
    assert _marker(root), "the declared command must still be recognised"


# --- the Python route, for a PowerShell call (CLDDEV-334) --------------------


@pytest.mark.parametrize("label", sorted(_UNREADABLE))
def test_python_route_blocks_on_a_map_it_cannot_read(tmp_path, label):
    root = _fixture(tmp_path, _UNREADABLE[label])

    proc = _python_route(root)

    assert proc.returncode == 2, f"{label}: exit {proc.returncode}"
    assert "PROMOTION BLOCKED" in proc.stderr
    assert "NOT a pass" in proc.stderr
    assert not _marker(root)


def test_python_route_blocks_when_the_map_is_not_a_file_at_all(tmp_path):
    root = _fixture(tmp_path, None)
    (root / ".crew" / "verify.json").mkdir()

    proc = _python_route(root)

    assert proc.returncode == 2, proc.stderr
    assert "PROMOTION BLOCKED" in proc.stderr
    assert "could not be read or parsed" in proc.stderr


def test_python_route_an_absent_map_is_still_an_opt_out(tmp_path):
    root = _fixture(tmp_path, None)

    assert _python_route(root).returncode == 0


def test_python_route_a_readable_map_still_gates_and_still_allows(tmp_path):
    root = _fixture(tmp_path, json.dumps(_GOOD))

    proc = _python_route(root)

    assert proc.returncode == 0, proc.stderr
    assert _marker(root)


def test_python_route_an_unrelated_command_passes_straight_through(tmp_path):
    root = _fixture(tmp_path, json.dumps(_GOOD))

    assert _python_route(root, "npm test").returncode == 0
    assert not _marker(root)


def test_python_route_a_string_deploy_is_one_command(tmp_path):
    body = json.dumps({"environments": {"prod": {
        "deploy": _DEPLOY, "rollback": "none", "rollbackReason": "x",
        "requireReview": False, "reviewReason": "x",
        "reviewWaiverSha": TRAIN_BASE}}})
    root = _fixture(tmp_path, body)

    assert _python_route(root, "echo done").returncode == 0
    assert not _marker(root)
    assert _python_route(root, _DEPLOY).returncode == 0
    assert _marker(root)
