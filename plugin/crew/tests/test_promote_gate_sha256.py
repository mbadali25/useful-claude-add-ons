"""CLDDEV-280: full ids in the promote gate, including real SHA-256 objects."""
import copy
import json
import time

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import _promote_github as github
import _promote_review as review
import test_promote_gate_effective_tree as tree
from test_promote_gate_effective_tree import _git
from test_promote_gate_github import _GH_MAP, _prefix


class Repo:  # pylint: disable=too-few-public-methods
    """Use the actual first commit for waivers instead of the cached SHA-1 base."""

    def __init__(self, tmp_path, policy, fmt="sha256"):
        self.main = main = tmp_path / "main"
        main.mkdir()
        _git(main, "init", "-q", f"--object-format={fmt}")
        _git(main, "config", "user.name", "Fixture")
        _git(main, "config", "user.email", "fixture@example.invalid")
        _git(main, "config", "commit.gpgsign", "false")
        _git(main, "commit", "-q", "--allow-empty", "-m", "base")
        self.base = _git(main, "rev-parse", "HEAD")
        _git(main, "update-ref", "refs/remotes/origin/main", self.base)

        self.policy = copy.deepcopy(policy)
        for entry in self.policy["environments"].values():
            entry["reviewWaiverSha"] = self.base
        (main / ".crew").mkdir()
        (main / ".work").mkdir()
        (main / ".gitignore").write_bytes(b".crew/*\n!.crew/verify.json\n.work/\n")
        (main / ".crew" / "verify.json").write_bytes(json.dumps(self.policy).encode("utf-8"))
        _git(main, "add", "-A")
        _git(main, "commit", "-q", "-m", "policy")
        self.main_full = _git(main, "rev-parse", "HEAD")
        assert len(self.main_full) == (64 if fmt == "sha256" else 40)
        wt = tmp_path / "linked"
        _git(main, "worktree", "add", "-q", "--detach", str(wt))
        _git(wt, "commit", "-q", "--allow-empty", "-m", "ahead")
        self.wt_full = _git(wt, "rev-parse", "HEAD")
        assert self.wt_full != self.main_full

    def in_flight(self):
        path = self.main / ".crew" / ".deploy-in-flight"
        return path.read_bytes().decode("utf-8").strip() if path.exists() else None


def _check_gate(flavour, repo, command, reason, env="development"):
    code, err = tree.run_gate(flavour, repo, command)
    if reason:
        assert code == 2, err
        assert reason in err, err
        assert repo.in_flight() is None
    else:
        assert code == 0, err
        assert repo.in_flight() == f"{env} {_git(repo.main, 'rev-parse', '--short', 'HEAD')}"


@pytest.mark.parametrize("flavour", tree.FLAVOURS)
@pytest.mark.parametrize("case", ["head", "other", "upper", "40", "63", "65"])
def test_dispatch(flavour, tmp_path, case):
    repo = Repo(tmp_path, _GH_MAP)
    head = repo.main_full
    value, reason = {
        "head": (head, None),
        "other": (repo.wt_full, repo.wt_full),
        "upper": (head.upper(), "lowercase hex"),
        "40": (head[:40], "but the tree the deploy runs"),
        "63": (head[:63], "lowercase hex"),
        "65": (head + "a", "lowercase hex"),
    }[case]
    _check_gate(flavour, repo, f"{_prefix('dev')} -f sha={value}", reason)


@pytest.mark.parametrize("flavour", tree.FLAVOURS)
@pytest.mark.parametrize("fmt,case", [
    ("sha256", "head"), ("sha256", "other"), ("sha256", "other50"),
    ("sha256", "digest"), ("sha1", "digest")])
def test_literal(flavour, tmp_path, fmt, case):
    repo = Repo(tmp_path, tree._VERIFY, fmt)
    value = {"head": repo.main_full, "other": repo.wt_full,
             "other50": repo.wt_full[:50], "digest": "d" * 64}[case]
    reason = f"command names commit '{value}'" if case.startswith("other") else None
    _check_gate(flavour, repo, f"deploy-dev --ref {value}", reason)


@pytest.mark.parametrize("value", ["a" * n for n in (39, 40, 41, 63, 64, 65)]
                         + ["A" * 64, "a" * 64 + "\n"],
                         ids=["39", "40", "41", "63", "64", "65", "upper", "newline"])
def test_sha_input(value):
    scope = {"inputs": [("sha", value, None)]}
    problem = github._scope_problem(scope, "sha", "-f sha", value)
    if value in ("a" * 40, "a" * 64):
        assert problem is None
    else:
        assert problem and "lowercase hex" in problem


@pytest.mark.parametrize("length", [41, 63, 64, 65])
def test_policy_blob(tmp_path, length):
    repo = Repo(tmp_path, _GH_MAP)
    blob = _git(repo.main, "rev-parse", "HEAD:.crew/verify.json")
    assert len(blob) == 64
    if length == 64:
        assert github._policy_doc(str(repo.main), blob) == repo.policy
    else:
        with pytest.raises(ValueError):
            github._policy_doc(str(repo.main), (blob + "a")[:length])


def test_train_base(tmp_path):
    repo = Repo(tmp_path, _GH_MAP)
    assert review.train_base_sha(str(repo.main), repo.main_full, time.time() + 30) == repo.base


@pytest.mark.parametrize("length", [41, 63, 64])
def test_reviewed_head(length):
    assert bool(review._FULL_SHA.fullmatch("a" * length)) == (length == 64)


@pytest.mark.parametrize("flavour", tree.FLAVOURS)
@pytest.mark.parametrize("length", [64, 40])
def test_requires(flavour, tmp_path, length):
    repo = Repo(tmp_path, tree._VERIFY)
    row = f"| 2026-09-30 | development | {repo.main_full[:length]} | pass | pass | pass | t |\n"
    (repo.main / ".work" / "PROMOTIONS.md").write_bytes(row.encode("utf-8"))
    reason = None if length == 64 else "'development' has no all-pass row"
    _check_gate(flavour, repo, "deploy-qa", reason, "qa")
