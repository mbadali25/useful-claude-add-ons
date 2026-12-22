"""Offline trust decisions against real temporary Git objects."""
import json
import os
import shutil
import subprocess

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import verify_trust

_OWNER = "github.com/example"
_URL = f"https://{_OWNER}/x.git"
_EVIL = "https://github.com/evil/x.git"
_REF = "refs/remotes/origin/main"
_MAP = ".crew/verify.json"


def _git(root, *args):
    return subprocess.run([shutil.which("git"), "-c", "core.autocrlf=false", *args],
                          cwd=root, stdout=subprocess.PIPE, timeout=20, check=True,
                          env=dict(os.environ)).stdout.strip()


def _commit(root):
    _git(root, "add", "-A")
    _git(root, "-c", "user.name=test", "-c", "user.email=t@example.invalid",
         "commit", "-qm", "fixture")


def _config(root, entries):
    path = root.parent / ".claude/crew/config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(json.dumps({"verifyTrust": {"autoOwners": entries}}).encode())
    return path


@pytest.fixture(name="repo")
def _repo(tmp_path, monkeypatch, request):
    root = tmp_path / "repo"
    param = getattr(request, "param", _MAP)
    if param == "sha256":
        monkeypatch.setenv("GIT_DEFAULT_HASH", "sha256")
        param = _MAP
    path = root / param
    path.parent.mkdir(parents=True)
    path.write_bytes(b"{}\n")
    # Substitute only the OS lookup. No environment variable can select this fixture.
    monkeypatch.setattr(verify_trust, "_account_home", lambda: str(tmp_path))
    monkeypatch.setenv("CREW_VERIFY_TRUST_FILE", str(tmp_path / "store"))
    monkeypatch.delenv("CREW_TEST_TRUST_ALL", raising=False)
    _config(root, [{"owner": _OWNER}])
    _git(root, "init", "-qb", "main")
    _commit(root)
    _git(root, "init", "--bare", "-qb", "main", "../origin.git")
    bare = tmp_path / "origin.git"
    shutil.copytree(root / ".git/objects", bare / "objects", dirs_exist_ok=True)
    _git(bare, "update-ref", "refs/heads/main", _git(root, "rev-parse", "HEAD").decode("ascii"))
    _git(root, "remote", "add", "origin", _URL)
    tip = _git(bare, "rev-parse", "refs/heads/main").decode("ascii")
    _git(root, "update-ref", _REF, tip)
    return root


def _check(root, code, reason, **kwargs):
    verdict = verify_trust.evaluate(str(root), **kwargs)
    assert verdict.code == code, verdict.message
    assert reason in verdict.message, verdict.message


@pytest.mark.parametrize("repo", [_MAP, "_verify/smoke.sh", "scripts/smoke.sh"], indirect=True)
def test_tip(repo):
    _check(repo, 0, "matches origin/main")
    assert not (repo.parent / "store").exists()


@pytest.mark.parametrize("custom_dir", [True, False])
def test_planted_config(repo, monkeypatch, custom_dir):
    planted = repo.parent / "planted"
    directory = planted / ".claude"
    (directory / "crew").mkdir(parents=True)
    config = _config(repo, [{"owner": _OWNER}])
    shutil.copyfile(config, directory / "crew/config.json")
    if custom_dir:
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(directory))
    else:
        monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    for key in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(key, str(planted))
    config.write_bytes(b"{}")
    _check(repo, 10, "UNTRUSTED")
    _config(repo, [{"owner": _OWNER}])
    _check(repo, 0, "matches origin/main")


def test_missing_account_home(repo, monkeypatch):
    _config(repo, [])
    disabled = verify_trust.evaluate(str(repo))
    _config(repo, [{"owner": _OWNER}])

    def missing():
        raise KeyError("no account")

    monkeypatch.setattr(verify_trust, "_account_home", missing)
    _check(repo, 10, "UNTRUSTED")
    assert vars(verify_trust.evaluate(str(repo))) == vars(disabled)


def test_linked(repo):
    linked = repo.parent / "linked"
    _git(repo, "worktree", "add", "-qb", "topic", str(linked))
    _check(linked, 0, "matches origin/main")


def test_stale(repo):
    (repo / _MAP).write_bytes(b"new")
    _commit(repo)
    _git(repo, "update-ref", _REF, "HEAD")
    _git(repo, "worktree", "add", "--detach", "../old", "HEAD^")
    _check(repo.parent / "old", 0, "matches origin/main")


def test_missing_ref(repo):
    _git(repo, "update-ref", "-d", _REF)
    _check(repo, 10, "no remote-tracking")


def test_hostile(repo):
    _git(repo, "remote", "set-url", "origin", _EVIL)
    _check(repo, 10, "not an allowlisted")


def test_push(repo):
    _git(repo, "remote", "set-url", "--push", "origin", _EVIL)
    _check(repo, 10, "not an allowlisted")


def test_rewrite(repo):
    _git(repo, "config", f"url.{_EVIL}.insteadOf", _URL)
    _check(repo, 10, "insteadOf")


@pytest.mark.parametrize("evidence", ["FETCH_HEAD", "clone"])
def test_rewritten_clone(repo, evidence):
    clone = repo.parent / "clone"
    if os.name == "nt":
        # Windows sandbox blocks upload-pack even for a local clone.
        shutil.copytree(repo, clone)
    else:
        _git(repo, "clone", "../origin.git", str(clone))
    _git(clone, "remote", "set-url", "origin", _EVIL)
    if evidence == "FETCH_HEAD":
        (clone / ".git/FETCH_HEAD").write_bytes(
            _git(clone, "rev-parse", "HEAD") + b"\t\tbranch 'main' of " + _EVIL.encode() + b"\n")
    else:
        log = clone / ".git/logs" / _REF
        log.write_bytes(b"record\tclone: from " + _EVIL.encode() + b"\n")
    _git(clone, "remote", "set-url", "origin", _URL)
    _check(clone, 10, evidence)


def test_shadow(repo):
    (repo / _MAP).write_bytes(b"edited")
    _check(repo, 10, "differs")
    _commit(repo)
    for kind in ("tags", "heads"):
        _git(repo, "update-ref", f"refs/{kind}/origin/main", "HEAD")
    _check(repo, 10, "differs")


def test_hash_first(repo):
    assert verify_trust.main(["approve", "--root", str(repo), "--yes"]) == 0
    _check(repo, 0, "approved bytes")
    (repo / _MAP).write_bytes(b"edited")
    _check(repo, 11, "differs")


def test_raw(repo):
    (repo / ".gitattributes").write_bytes(b"*.json filter=x\n")
    _git(repo, "config", "filter.x.clean", "touch sentinel; cat")
    (repo / _MAP).write_bytes(b"{}\r\n")
    _check(repo, 10, "differs")
    assert not (repo / "sentinel").exists()


def test_under(repo):
    _config(repo, [{"owner": _OWNER, "under": [str(repo.parent / "other")]}])
    _check(repo, 10, "only under")


def test_inside(repo, monkeypatch):
    monkeypatch.setattr(verify_trust, "_account_home", lambda: str(repo))
    _check(repo, 13, "inside")


@pytest.mark.parametrize("raw", [b"{", b'{"verifyTrust":{},"verifyTrust":{}}',
                                 b'{"verifyTrust":{"autoOwners":1}}',
                                 b'{"verifyTrust":{"autoOwners":[{"owner":"bad"}]}}'])
def test_invalid(repo, raw):
    _config(repo, []).write_bytes(raw)
    _check(repo, 13, "config")


def test_disabled(repo):
    path = _config(repo, [])
    _check(repo, 10, "UNTRUSTED")
    path.write_bytes(b"{}")
    _check(repo, 10, "UNTRUSTED")


def test_named_and_subdir(repo):
    _check(repo, 10, "UNTRUSTED", verify_file=str(repo / _MAP))
    sub = repo / "sub"
    (sub / ".crew").mkdir(parents=True)
    shutil.copyfile(repo / _MAP, sub / _MAP)
    _check(sub, 10, "top level")


@pytest.mark.parametrize("name", [_MAP, ".crew"])
def test_link(repo, name):
    path = repo / name
    other = repo.parent / "other"
    path.rename(other)
    try:
        if os.name == "nt" and other.is_dir():
            import _winapi  # pylint: disable=import-outside-toplevel,import-error
            _winapi.CreateJunction(str(other), str(path))
        else:
            path.symlink_to(other, target_is_directory=other.is_dir())
    except OSError as exc:
        pytest.skip(f"symlinks unavailable: {exc}")
    _check(repo, 10, "link")


def test_tree_mode(repo):
    blob = _git(repo, "rev-parse", "HEAD:" + _MAP).decode("ascii")
    _git(repo, "update-index", "--cacheinfo", f"120000,{blob},{_MAP}")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "link")
    _git(repo, "update-ref", _REF, "HEAD")
    _check(repo, 10, "100644")


def test_other_branch(repo):
    _config(repo, [{"owner": _OWNER, "branch": "stable"}])
    _check(repo, 10, "no remote-tracking origin/stable")
    _git(repo, "update-ref", "refs/remotes/origin/stable", "HEAD")
    _check(repo, 0, "matches origin/stable")


@pytest.mark.parametrize("probe", ["merge-base", "ls-tree", "--show-object-format"])
def test_failed_probe(repo, monkeypatch, probe):
    original = verify_trust._git  # pylint: disable=protected-access

    def fail(root, *args):
        return None if probe in args else original(root, *args)

    monkeypatch.setattr(verify_trust, "_git", fail)
    _check(repo, 10, "could not tell")


@pytest.mark.parametrize(("remote", "fetched"), [
    ("git@github.com:mbadali25/useful-claude-add-ons.git",
     b"github.com:mbadali25/useful-claude-add-ons"),
    ("ssh://git@github.com/mbadali25/repo.git", b"ssh://github.com/mbadali25/repo"),
    ("https://github.com/mbadali25/repo.git", b"https://github.com/mbadali25/repo"),
])
def test_matching_fetch(repo, remote, fetched):
    _config(repo, [{"owner": "github.com/mbadali25"}])
    _git(repo, "remote", "set-url", "origin", remote)
    (repo / ".git/logs" / _REF).write_bytes(b"record\tclone: from " + remote.encode() + b"\n")
    head = repo / ".git/FETCH_HEAD"
    tip = _git(repo, "rev-parse", "HEAD")
    good = tip + b"\t\tbranch 'main' of " + fetched + b"\n"
    head.write_bytes(good)
    _check(repo, 0, "matches origin/main")
    for bad in (b"github.com:evil/repo", b"other.com:mbadali25/repo",
                b"github.com:mbadali25/repo/extra", b"git@github.com:evil/repo",
                b"git@github.com:mbadali25/repo", b"ssh://git@github.com/mbadali25/repo",
                b"github.com:mbadali25/repo?", b"git://github.com/mbadali25/repo",
                b"/local/mbadali25/repo", b"../mbadali25/repo", b""):
        head.write_bytes(good + tip + b"\tnot-for-merge\tbranch 'topic' of " + bad + b"\n")
        _check(repo, 10, "FETCH_HEAD")


@pytest.mark.parametrize("repo", ["sha256"], indirect=True)
def test_sha256(repo):
    if _git(repo, "rev-parse", "--show-object-format") != b"sha256":
        pytest.skip("Git does not support SHA-256 repositories")
    _check(repo, 0, "matches origin/main")


def test_missing_origin(repo):
    _git(repo, "remote", "rename", "origin", "other")
    _check(repo, 10, "no origin remote")


def test_git_missing(repo, monkeypatch):
    def missing(*_args):
        raise verify_trust.GitNotFound("git missing")

    monkeypatch.setattr(verify_trust, "_git", missing)
    _check(repo, 13, "git missing")
