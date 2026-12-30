"""A command is a declared deploy only when it CONTAINS the declared text (L-0689).

Both promote gates also matched the reverse - a command that is a FRAGMENT of
a declared deploy - so `git rev-parse HEAD`, `HEAD` or `development` matched
`gh workflow run deploy.yml -f environment=development -f ref=$(git rev-parse
HEAD)`: on a clean tree the gate let it through and wrote
`.crew/.deploy-in-flight`, and the Stop gate then demanded a PROMOTIONS row
("DEPLOY NOT RECORDED") for a deploy that never ran. Reproduced on this branch
before the fix (development only declared: exit 0, marker `development
<sha>`; with production declared too, the fragment matched both and was
blocked as production).

The declared command run verbatim, with arguments after it, or wrapped
(`cd <dir> && <declared>`) is gated as before. The PowerShell flavour's two
sites use one literal, case-insensitive containment test. Both flavours run
every case (`ps1` slow, skipped without PowerShell 7).
"""
import json
import os
import pathlib
import subprocess
import sys

import pytest

import context  # noqa: F401  pylint: disable=unused-import
from _train_base import TRAIN_BASE
import _promote_match
import crew_ghdeploy
import test_promote_gate_effective_tree as tree
import test_promote_gate_literal_match as literal
from test_promote_gate_effective_tree import _git

# L-0703: review evidence is opted out here; test_promote_gate_review.py owns
# the review rule.
_NO_REVIEW = {"requireReview": False, "reviewReason": "fixture",
              "reviewWaiverSha": TRAIN_BASE}

DEV = "gh workflow run deploy.yml -f environment=development -f ref=$(git rev-parse HEAD)"
PROD = "gh workflow run deploy.yml -f environment=production -f ref=$(git rev-parse HEAD)"
MAP = {"environments": {
    "development": {"deploy": DEV, "rollback": "none", "rollbackReason": "fixture", **_NO_REVIEW},
    "production": {"deploy": PROD, "requires": ["development"],
                   "rollback": "none", "rollbackReason": "fixture", **_NO_REVIEW},
}}


def _write(repo, doc, commit=True):
    (repo.main / ".crew" / "verify.json").write_text(json.dumps(doc, indent=2) + "\n",
                                                     encoding="utf-8")
    if commit:
        _git(repo.main, "add", "-A")
        _git(repo.main, "commit", "-q", "-m", "match map")
        repo.main_sha = _git(repo.main, "rev-parse", "--short", "HEAD")
        repo.main_full = _git(repo.main, "rev-parse", "HEAD")


@pytest.fixture(name="repo")
def _repo(tmp_path):
    made = tree.Repo(tmp_path)
    _write(made, MAP)
    return made


_FRAGMENTS = ["git rev-parse HEAD", "HEAD", "development", "echo development",
              "gh workflow run", "gh workflow run --help", "gh workflow run deploy.yml",
              "-f environment=development"]


@pytest.mark.parametrize("flavour", tree.FLAVOURS)
@pytest.mark.parametrize("command", _FRAGMENTS)
def test_a_fragment_of_a_declared_deploy_is_not_a_deploy_must_allow(flavour, command, repo):
    """must-allow: no in-flight marker, and exit 0 - except the two
    dispatch-shaped fragments, which T-0062's dispatch reader (it runs when
    containment matches nothing) reads as could-not-tell: `gh workflow run`
    names no workflow (gh would prompt for one) and `gh workflow run
    deploy.yml` fits no declared environment. Those block as could-not-tell,
    never as a deploy of development; the spec's must-allow list predates
    T-0062's reader."""
    code, err = tree.run_gate(flavour, repo, command)
    if command in ("gh workflow run", "gh workflow run deploy.yml"):
        assert code == 2 and "could not tell" in err, err
        assert "(development" not in err, err
    else:
        assert code == 0, err
    assert repo.in_flight() is None


@pytest.mark.parametrize("flavour", tree.FLAVOURS)
def test_a_fragment_with_the_map_dirty_matches_nothing_committed(flavour, repo):
    """must-allow, committed-map site: with an uncommitted edit renaming the
    deploy, `git rev-parse HEAD` still matches neither map."""
    doc = json.loads(json.dumps(MAP))
    doc["environments"]["development"]["deploy"] = "./deploy-dev.sh"
    _write(repo, doc, commit=False)
    code, err = tree.run_gate(flavour, repo, "git rev-parse HEAD")
    assert code == 0, err
    assert repo.in_flight() is None


@pytest.mark.parametrize("flavour", tree.FLAVOURS)
def test_the_production_deploy_verbatim_must_block(flavour, repo):
    code, err = tree.run_gate(flavour, repo, PROD)
    assert code == 2, err
    assert "PROMOTION BLOCKED (production" in err and "'development' has no all-pass row" in err
    assert repo.in_flight() is None


@pytest.mark.parametrize("flavour", tree.FLAVOURS)
@pytest.mark.parametrize("form", ["verbatim", "extra-args", "wrapped"])
def test_the_declared_deploy_is_still_gated(flavour, form, repo):
    """The declared text verbatim, with ` --verbose` after it, or as
    `cd <worktree> && <declared>`: allowed, the marker names development."""
    command = {"verbatim": DEV, "extra-args": DEV + " --verbose",
               "wrapped": tree._cd(flavour, repo.main) + DEV}[form]  # pylint: disable=protected-access
    code, err = tree.run_gate(flavour, repo, command)
    assert code == 0, err
    assert repo.in_flight() == f"development {repo.main_sha}"


@pytest.mark.parametrize("flavour", tree.FLAVOURS)
@pytest.mark.parametrize("deploy,command", [
    ("gh api -X POST repos/o/r/actions/workflows/deploy.yml/dispatches "
     "-f 'inputs[environment]=production'",
     "gh api -X POST repos/o/r/actions/workflows/deploy.yml/dispatches "
     "-f 'inputs[environment]=production'"),
    ("Deploy-App prod", "deploy-app prod"),
], ids=["brackets", "case"])
def test_a_literal_case_insensitive_match(flavour, deploy, command, tmp_path):
    """U3: brackets in a declared deploy are text, and case is ignored: the
    command matches its own declared text and the unmet `requires` blocks."""
    repo = tree.Repo(tmp_path)
    _write(repo, {"environments": {
        "development": {"deploy": "deploy-dev", "rollback": "none", "rollbackReason": "f", **_NO_REVIEW},
        "production": {"deploy": deploy, "requires": ["development"],
                       "rollback": "none", "rollbackReason": "f", **_NO_REVIEW}}})
    code, err = tree.run_gate(flavour, repo, command)
    assert code == 2, err
    assert "PROMOTION BLOCKED (production" in err, err


# --- environment names equal under Windows' case rule (CLDDEV-334) ------------
#
# Python's per-character upper case and Windows' rule differ on 27 Greek pairs.
# Two environment names that are one such pair refuse the map, as two names that
# differ by any other case do. Every other map is read as before.

_LOW, _UP = "\u1fb3", "\u1fbc"
_GATE_PY = pathlib.Path(__file__).resolve().parents[1] / "hooks" / "scripts" / "_promote_gate.py"
_LANGUAGES = [pytest.param("bash", marks=literal.needs_bash), "powershell"]


def _judge(language, repo, command, cwd=None):
    """The gate for `language`: promote-gate.sh, or the Python gate that judges a PowerShell call."""
    payload = {"tool_name": "Bash" if language == "bash" else "PowerShell",
               "tool_input": {"command": command}, "cwd": str(cwd or repo.root)}
    argv = ([literal._BASH, literal._SH.as_posix()] if language == "bash"  # pylint: disable=protected-access
            else [sys.executable, str(_GATE_PY), "--language", "powershell"])
    proc = subprocess.run(argv, input=json.dumps(payload), capture_output=True, encoding="utf-8",
                          errors="replace", check=False, cwd=str(repo.root), timeout=120,
                          env=dict(os.environ, CLAUDE_PROJECT_DIR=str(repo.root)))
    return proc.returncode, proc.stderr


def _pair():
    return {_LOW: literal._env("deploy-a"), _UP: literal._env("deploy-b")}  # pylint: disable=protected-access


def _refused(answer, repo):
    code, err = answer
    assert code == 2, err
    assert "PROMOTION BLOCKED" in err and "environment names" in err and "same name" in err, err
    assert repo.in_flight() is None


@pytest.mark.parametrize("language", _LANGUAGES)
@pytest.mark.parametrize("command", ["deploy-b", "echo hi"])
def test_names_equal_under_windows_case_refuse_the_map(language, command, tmp_path):
    repo = literal.Repo(tmp_path / "r", _pair())
    _refused(_judge(language, repo, command), repo)


@pytest.mark.parametrize("language", _LANGUAGES)
def test_names_equal_under_windows_case_refuse_the_committed_map(language, tmp_path):
    """The working map was edited to one name; the committed one still holds both."""
    repo = literal.Repo(tmp_path / "r", _pair())
    repo.write_map({_LOW: literal._env("deploy-a")})  # pylint: disable=protected-access
    _refused(_judge(language, repo, "echo hi"), repo)


@pytest.mark.parametrize("language", _LANGUAGES)
def test_names_equal_under_windows_case_refuse_the_deployed_shas_map(language, tmp_path):
    """The project's map holds one name; the map in the sha being deployed holds both."""
    repo = literal.Repo(tmp_path / "r", {_LOW: literal._env("deploy-a")})  # pylint: disable=protected-access
    work = tmp_path / "work"
    _git(repo.root, "worktree", "add", "-q", "-b", "feature", str(work))
    (work / ".crew" / "verify.json").write_text(json.dumps({"environments": _pair()}) + "\n",
                                                encoding="utf-8")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "both")
    _refused(_judge(language, repo, "deploy-a", cwd=work), repo)


@pytest.mark.parametrize("language", _LANGUAGES)
@pytest.mark.parametrize("extra", ["one-of-the-pair", "the-pair-below-a-name"])
def test_a_map_with_distinct_names_is_read_as_before_must_allow(language, extra, tmp_path):
    entry = literal._env("deploy-a")  # pylint: disable=protected-access
    if extra == "the-pair-below-a-name":
        entry.update({_LOW: 1, _UP: 2})
    repo = literal.Repo(tmp_path / "r", {
        _LOW: entry, "\u0391": literal._env("deploy-b"), "a": literal._env("deploy-c")})  # pylint: disable=protected-access
    code, err = _judge(language, repo, "deploy-a")
    assert code == 0, err
    assert repo.in_flight() == f"{_LOW} {repo.sha}"


def test_the_name_rule_adds_only_the_measured_pairs():
    """`crew_ghdeploy`'s measured table and nothing else, over every character."""
    added = {}
    for point in range(sys.maxunicode + 1):
        char = chr(point)
        if _promote_match.name_fold(char) != _promote_match.fold(char):
            added[char] = _promote_match.name_fold(char)
    assert added == crew_ghdeploy._DOTNET_ONLY_FOLDS  # pylint: disable=protected-access
