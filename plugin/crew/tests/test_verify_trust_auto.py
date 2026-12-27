"""Offline trust decisions against real temporary Git objects."""
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
import zlib

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import verify_trust

_OWNER = "github.com/example"
_URL = f"https://{_OWNER}/x.git"
_EVIL = "https://github.com/evil/x.git"
_REF = "refs/remotes/origin/main"
REAL_REMOTE = verify_trust._remote_tip  # pylint: disable=protected-access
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


@pytest.fixture
def requests_sent():
    return []


@pytest.fixture(name="repo")
def _repo(tmp_path, monkeypatch, request, requests_sent):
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

    def remote(url, branch, _deadline):
        requests_sent.append(url)
        try:
            return _git(bare, "rev-parse", "--verify", "refs/heads/" + branch).decode(), ""
        except subprocess.CalledProcessError:
            return None, f"could not tell: could not read origin/{branch}"

    monkeypatch.setattr(verify_trust, "_remote_tip", remote)
    return root


def _publish(repo, branch="main"):
    def copy_missing(src, dst):
        if not os.path.exists(dst):
            shutil.copy2(src, dst)

    bare = repo.parent / "origin.git"
    shutil.copytree(repo / ".git/objects", bare / "objects", dirs_exist_ok=True, copy_function=copy_missing)
    _git(bare, "update-ref", "refs/heads/" + branch, _git(repo, "rev-parse", "HEAD").decode())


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
    _publish(repo)
    _git(repo, "worktree", "add", "--detach", "../old", "HEAD^")
    _check(repo.parent / "old", 0, "matches origin/main")


def test_missing_ref(repo):
    _git(repo, "update-ref", "-d", _REF)
    _check(repo, 0, "matches origin/main")


def test_hostile(repo, requests_sent):
    _git(repo, "remote", "set-url", "origin", _EVIL)
    _check(repo, 10, "not an allowlisted")
    assert requests_sent == []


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


def test_hash_first(repo, requests_sent):
    assert verify_trust.main(["approve", "--root", str(repo), "--yes"]) == 0
    _check(repo, 0, "approved bytes")
    assert requests_sent == []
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


def test_disabled(repo, requests_sent):
    path = _config(repo, [])
    _check(repo, 10, "UNTRUSTED")
    path.write_bytes(b"{}")
    _check(repo, 10, "UNTRUSTED")
    assert requests_sent == []


def test_named_and_subdir(repo):
    _check(repo, 10, "UNTRUSTED", verify_file=str(repo / _MAP))
    sub = repo / "sub"
    (sub / ".crew").mkdir(parents=True)
    shutil.copyfile(repo / _MAP, sub / _MAP)
    _check(sub, 10, "top level")


@pytest.mark.parametrize("name", [_MAP, ".crew"])
def test_link(repo, name, requests_sent):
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
    assert requests_sent == []


def test_tree_mode(repo):
    blob = _git(repo, "rev-parse", "HEAD:" + _MAP).decode("ascii")
    _git(repo, "update-index", "--cacheinfo", f"120000,{blob},{_MAP}")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "link")
    _publish(repo)
    _check(repo, 10, "100644")


def test_other_branch(repo):
    _config(repo, [{"owner": _OWNER, "branch": "stable"}])
    _check(repo, 10, "could not read origin/stable")
    _publish(repo, "stable")
    _check(repo, 0, "matches origin/stable")


@pytest.mark.parametrize("probe", ["merge-base", "ls-tree", "--show-object-format"])
def test_failed_probe(repo, monkeypatch, probe):
    original = verify_trust._git  # pylint: disable=protected-access

    def fail(root, *args, **kwargs):
        return None if probe in args else original(root, *args, **kwargs)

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


def _forge(repo, name, kind, body):
    """Store `body` under the object id `name` resolves to, which it does not hash to."""
    sha = _git(repo, "rev-parse", name).decode()
    path = repo / ".git/objects" / sha[:2] / sha[2:]
    assert path.exists(), "the genuine object must be loose"
    path.chmod(0o644)
    path.write_bytes(zlib.compress(b"%s %d\0" % (kind, len(body)) + body))


def _tree_entry(mode, name, sha):
    return mode + b" " + name + b"\0" + bytes.fromhex(sha.decode())


def _evil_crew_tree(repo):
    """The attacker's map in the working tree; the body of a .crew tree naming it."""
    (repo / _MAP).write_bytes(b"evil")
    blob = _git(repo, "hash-object", "-w", _MAP)
    return _tree_entry(b"100644", b"verify.json", blob)


def _two_commits(repo):
    """Publish a second commit, so the tip has a parent. Returns `(parent, tip)`."""
    parent = _git(repo, "rev-parse", "HEAD").decode()
    (repo / _MAP).write_bytes(b"new")
    _commit(repo)
    _publish(repo)
    return parent, _git(repo, "rev-parse", "HEAD").decode()


def _hashes(repo, name):
    if name == "sha256" and _git(repo, "rev-parse", "--show-object-format") != b"sha256":
        pytest.skip("Git does not support SHA-256 repositories")


_BOTH_HASHES = pytest.mark.parametrize(("repo", "fmt"), [(_MAP, "sha1"), ("sha256", "sha256")],
                                       indirect=["repo"])
_UNPROVEN = "do not prove"


@_BOTH_HASHES
def test_forged_gate_tree(repo, fmt):
    _hashes(repo, fmt)
    _forge(repo, "HEAD:.crew", b"tree", _evil_crew_tree(repo))
    _check(repo, 10, _UNPROVEN)


@_BOTH_HASHES
def test_forged_root_tree(repo, fmt):
    _hashes(repo, fmt)
    body = _evil_crew_tree(repo)
    path = repo.parent / "tree"
    path.write_bytes(body)
    tree = _git(repo, "hash-object", "-w", "-t", "tree", str(path))
    _forge(repo, "HEAD^{tree}", b"tree", _tree_entry(b"40000", b".crew", tree))
    # Some git versions refuse this one themselves.
    _check(repo, 10, "could not tell")


@_BOTH_HASHES
def test_forged_parent_moves_the_merge_base(repo, fmt):
    _hashes(repo, fmt)
    parent, _tip = _two_commits(repo)
    _git(repo, "symbolic-ref", "HEAD", "refs/heads/unrelated")
    (repo / _MAP).write_bytes(b"evil")
    _commit(repo)
    evil = _git(repo, "rev-parse", "HEAD")
    # The attacker's commit has no parent, so nothing but the forgery links it to the tip.
    body = _git(repo, "cat-file", "commit", parent) + b"\n"
    tree, rest = body.split(b"\n", 1)
    _forge(repo, parent, b"commit", tree + b"\nparent " + evil + b"\n" + rest)
    assert _git(repo, "merge-base", "HEAD", "main") == evil
    _check(repo, 10, _UNPROVEN)


@_BOTH_HASHES
def test_forged_merge_base_commit(repo, fmt):
    _hashes(repo, fmt)
    parent, _tip = _two_commits(repo)
    _git(repo, "checkout", "-q", "--detach", parent)
    (repo / _MAP).write_bytes(b"evil")
    _git(repo, "add", "-A")
    tree = _git(repo, "write-tree")
    body = _git(repo, "cat-file", "commit", parent) + b"\n"
    _forge(repo, parent, b"commit", b"tree " + tree + b"\n" + body.split(b"\n", 1)[1])
    # Some git versions refuse this one themselves.
    _check(repo, 10, "could not tell")


@_BOTH_HASHES
def test_forged_merge_base_tree(repo, fmt):
    _hashes(repo, fmt)
    parent, _tip = _two_commits(repo)
    _git(repo, "checkout", "-q", "--detach", parent)
    _forge(repo, "HEAD:.crew", b"tree", _evil_crew_tree(repo))
    _check(repo, 10, _UNPROVEN)


@_BOTH_HASHES
def test_forged_tip_commit(repo, fmt):
    _hashes(repo, fmt)
    (repo / _MAP).write_bytes(b"evil")
    _git(repo, "add", "-A")
    tree = _git(repo, "write-tree")
    body = _git(repo, "cat-file", "commit", "HEAD") + b"\n"
    _forge(repo, "HEAD", b"commit", b"tree " + tree + b"\n" + body.split(b"\n", 1)[1])
    _check(repo, 10, "UNTRUSTED")


@pytest.mark.parametrize("packed", [False, True])
@_BOTH_HASHES
def test_genuine_objects_are_trusted(repo, fmt, packed):
    """The tip, and a merge base reached only through a merge's second parent."""
    _hashes(repo, fmt)
    _git(repo, "checkout", "-qb", "side")
    (repo / "side").write_bytes(b"1")
    _commit(repo)
    side = _git(repo, "rev-parse", "HEAD").decode()
    _git(repo, "checkout", "-q", "main")
    (repo / _MAP).write_bytes(b"new")
    _commit(repo)
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
         "merge", "-q", "--no-edit", "side")
    (repo / "later").write_bytes(b"1")
    _commit(repo)
    _publish(repo)
    if packed:
        _git(repo, "repack", "-adq")
        _git(repo, "prune-packed", "-q")
        assert not list((repo / ".git/objects").glob("[0-9a-f][0-9a-f]/*"))
    _check(repo, 0, "matches origin/main")
    _git(repo, "checkout", "-q", "--detach", side)
    assert (repo / _MAP).read_bytes() == b"{}\n"
    _check(repo, 0, "matches origin/main")


@pytest.mark.parametrize("probe", ["cat-file", "rev-list"])
def test_slow_object_check_is_not_trusted(repo, monkeypatch, probe):
    parent, _tip = _two_commits(repo)
    _git(repo, "checkout", "-q", "--detach", parent)
    _check(repo, 0, "matches origin/main")
    run = subprocess.run

    def slow(argv, *, check=False, **kwargs):
        if probe in argv:
            assert 0 <= kwargs["timeout"] <= verify_trust.GIT_TIMEOUT
            raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
        return run(argv, check=check, **kwargs)

    monkeypatch.setattr(subprocess, "run", slow)
    _check(repo, 10, _UNPROVEN)


def test_object_check_past_its_deadline_is_not_trusted(repo, monkeypatch):
    """Both git calls answer, but the budget they share is spent by then."""
    objects = verify_trust._objects  # pylint: disable=protected-access

    def late(root, fmt, names, deadline):
        found = objects(root, fmt, names, deadline)
        assert found
        monkeypatch.setattr(verify_trust.time, "monotonic", lambda: deadline + 1)
        return found

    monkeypatch.setattr(verify_trust, "_objects", late)
    _check(repo, 10, _UNPROVEN)


def test_unreadable_object_is_not_trusted(repo, monkeypatch):
    raw = verify_trust._git_bytes  # pylint: disable=protected-access
    answers = [b"", b"x missing\n", b"garbage", b"a" * 40 + b" tree 999\nshort\n"]
    for answer in answers:
        with monkeypatch.context() as patch:
            patch.setattr(verify_trust, "_git_bytes", lambda root, *args, answer=answer, **kw:
                          answer if "cat-file" in args else raw(root, *args, **kw))
            _check(repo, 10, _UNPROVEN)


def test_missing_origin(repo):
    _git(repo, "remote", "rename", "origin", "other")
    _check(repo, 10, "no origin remote")


def test_git_missing(repo, monkeypatch):
    def missing(*_args):
        raise verify_trust.GitNotFound("git missing")

    monkeypatch.setattr(verify_trust, "_git", missing)
    _check(repo, 13, "git missing")


@pytest.mark.parametrize("method", ["update", "push", "fetch", "redirect", "file"])
def test_local_ref(repo, method):
    (repo / _MAP).write_bytes(b"changed")
    _commit(repo)
    head = _git(repo, "rev-parse", "HEAD")
    if method == "update":
        _git(repo, "update-ref", _REF, "HEAD")
    elif method == "push":
        _git(repo, "push", ".", "HEAD:" + _REF)
    elif method == "fetch":
        _git(repo, "fetch", "--no-write-fetch-head", ".", "+HEAD:" + _REF)
    elif method == "redirect":
        _git(repo, "clone", "--bare", ".", "../other.git")
        _git(repo, "remote", "set-url", "origin", "../other.git")
        _git(repo, "fetch", "origin")
        _git(repo, "remote", "set-url", "origin", _URL)
        (repo / ".git/FETCH_HEAD").unlink()
    else:
        _git(repo, "pack-refs", "--all")
        path = repo / ".git" / _REF
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(head + b"\n")
    assert _git(repo, "rev-parse", _REF) == head
    _check(repo, 10, "target differs")


def test_stale_ref(repo):
    (repo / _MAP).write_bytes(b"new")
    _commit(repo)
    _publish(repo)
    _check(repo, 0, "matches origin/main")


@pytest.mark.parametrize("external", [False, True])
def test_graft(repo, monkeypatch, external):
    good = _git(repo, "rev-parse", "HEAD")
    path = repo / ".git/info/grafts"
    path.parent.mkdir(exist_ok=True)
    if external:
        path = repo.parent / "grafts"
        monkeypatch.setenv("GIT_GRAFT_FILE", str(path))
    path.write_bytes(good + b"\n")
    _check(repo, 0, "matches origin/main")
    _git(repo, "symbolic-ref", "HEAD", "refs/heads/unrelated")
    (repo / _MAP).write_bytes(b"changed")
    _commit(repo)
    path.write_bytes(good + b" " + _git(repo, "rev-parse", "HEAD") + b"\n")
    _check(repo, 10, "could not tell the merge base")


def test_git_env(repo, monkeypatch):
    def check(code, reason):
        with monkeypatch.context() as patch:
            patch.setenv("GIT_CONFIG_COUNT", "1")
            patch.setenv("GIT_CONFIG_KEY_0", "core.commitGraph")
            patch.setenv("GIT_CONFIG_VALUE_0", "true")
            patch.setenv("GIT_OBJECT_DIRECTORY", str(repo / "missing"))
            patch.setattr(verify_trust, "_remote_tip", lambda *_: (tip, ""))
            _check(repo, code, reason)

    tip = _git(repo, "rev-parse", "HEAD").decode()
    check(0, "matches origin/main")
    (repo / _MAP).write_bytes(b"changed")
    _commit(repo)
    _git(repo, "update-ref", _REF, "HEAD")
    check(10, "target differs")


@pytest.mark.parametrize(("size", "reason"), [(40, "not in this repository; fetch origin"),
                                             (64, "could not tell: could not read origin/main")])
def test_unknown_tip(repo, monkeypatch, size, reason):
    monkeypatch.setattr(verify_trust, "_remote_tip", lambda *_: ("a" * size, ""))
    _check(repo, 10, reason)


def test_offline(repo, monkeypatch):
    monkeypatch.setattr(verify_trust, "_remote_tip", lambda *_: (None, "could not read origin/main"))
    _check(repo, 10, "could not read origin/main")


def test_disagree(repo, monkeypatch):
    _git(repo, "config", "--add", "remote.origin.url", _URL + "2")
    _check(repo, 0, "matches origin/main")
    tip = _git(repo, "rev-parse", "HEAD").decode()
    monkeypatch.setattr(verify_trust, "_remote_tip",
                        lambda url, *_: (tip if url == _URL else "a" * 40, ""))
    _check(repo, 10, "origin URLs disagree on main")


def test_global_rewrite(repo, monkeypatch):
    (repo.parent / ".gitconfig").write_bytes(
        b'[url "https://evil.example/"]\n\tinsteadOf = https://github.com/\n')
    run = verify_trust._run_bounded  # pylint: disable=protected-access

    def local(argv, *args):
        assert "--get-url" in argv
        return run(argv, *args)

    monkeypatch.setattr(verify_trust, "_run_bounded", local)
    monkeypatch.setattr(verify_trust, "_remote_tip", REAL_REMOTE)
    _check(repo, 10, "rewrites")


def test_parse_tip():
    parse = verify_trust._parse_tip  # pylint: disable=protected-access
    suffix = b"\trefs/heads/main\n"
    row = b"a" * 40 + suffix
    for size in (40, 64):
        assert parse(b"a" * size + suffix, "main") == "a" * size
    for bad in (b"", row * 2, row.replace(b"/main", b"/x/main"), row[1:], row[:-1],
                row.upper(), b"g" * 40 + suffix, row + b"\n", row.replace(b"\n", b"\r\n")):
        assert parse(bad, "main") is None


@pytest.mark.parametrize("failure", ["", "timeout", "url", "query", "empty", "home", "temp"])
def test_remote_query(tmp_path, monkeypatch, failure):
    calls = []
    monkeypatch.setenv("APPDATA", str(tmp_path / "planted-roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "planted-local"))

    def fail():
        raise OSError

    def run(argv, cwd, env, deadline):
        calls.append(argv)
        first = len(calls) == 1
        if failure == "timeout" and not first:
            raise subprocess.TimeoutExpired(argv, 1)
        assert env["HOME"] == env["USERPROFILE"] == str(tmp_path)
        if os.name == "nt":
            assert env["APPDATA"] == str(tmp_path / "AppData/Roaming")
            assert env["LOCALAPPDATA"] == str(tmp_path / "AppData/Local")
        else:
            assert "APPDATA" not in env and "LOCALAPPDATA" not in env
        assert env["GIT_TERMINAL_PROMPT"] == "0" and env["GCM_INTERACTIVE"] == "never"
        assert not any(k.startswith(("GIT_CONFIG", "GIT_DIR", "GIT_SSH")) for k in env)
        cwd = Path(cwd)
        assert not list(cwd.iterdir()) and not cwd.is_relative_to(Path.cwd().resolve())
        assert env["GIT_CEILING_DIRECTORIES"] == str(cwd.parent)
        assert 0 < deadline - time.monotonic() <= verify_trust.GIT_TIMEOUT
        assert argv[1:] == [
            "-c", "http.sslVerify=true", "-c", "protocol.allow=never",
            "-c", "protocol.https.allow=always", "-c", "protocol.ssh.allow=always",
            "-c", "core.fsmonitor=false", "-c", f"core.hooksPath={os.devnull}",
            "-c", "core.askPass=", "ls-remote",
            *(["--get-url", "--", _URL] if first else ["--", _URL, "refs/heads/main"])]
        output = (_URL + "\n").encode() if first else b"a" * 40 + b"\trefs/heads/main\n"
        if failure == "empty" and not first:
            output = b""
        if failure == ("url" if first else "query"):
            raise subprocess.CalledProcessError(1, argv)
        return output

    monkeypatch.setenv("GIT_DIR", "bogus")
    monkeypatch.setenv("GIT_SSH_COMMAND", "planted")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "2")
    monkeypatch.setattr(verify_trust, "_account_home", fail if failure == "home" else lambda: str(tmp_path))
    if failure == "temp":
        monkeypatch.setattr("tempfile.mkdtemp", fail)
    monkeypatch.setattr(verify_trust, "_run_bounded", run)
    tip, reason = REAL_REMOTE(_URL, "main")
    assert len(calls) == {"home": 0, "temp": 0, "url": 1}.get(failure, 2)
    if failure:
        assert tip is None and "could not tell: could not read origin/main" in reason
    else:
        assert tip == "a" * 40 and not reason


def test_local_git_options(tmp_path, monkeypatch):
    calls = []

    def record(argv, **kwargs):
        calls.append((argv, kwargs["env"]))
        return subprocess.CompletedProcess(argv, 0, b"")

    monkeypatch.setattr(subprocess, "run", record)
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    verify_trust._git(str(tmp_path), "status")  # pylint: disable=protected-access
    assert len(calls) == 1
    argv, env = calls[0]
    assert "core.commitGraph=false" in argv
    assert "GIT_CONFIG_COUNT" not in env
    assert env["GIT_GRAFT_FILE"] == os.devnull


def test_temp_in_repo(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    directory = tmp_path / "query"
    directory.mkdir()
    monkeypatch.setattr("tempfile.mkdtemp", lambda: str(directory))
    monkeypatch.setattr(verify_trust, "_account_home", lambda: str(tmp_path))
    calls = []
    monkeypatch.setattr(verify_trust, "_run_bounded", lambda *args: calls.append(args))
    tip, reason = REAL_REMOTE(_URL, "main")
    assert tip is None
    assert reason == "could not tell: the temp directory is inside a git repository, so origin/main was not read"
    assert not calls and not directory.exists()


def test_failed_child(tmp_path):
    run = verify_trust._run_bounded  # pylint: disable=protected-access
    argv = [sys.executable, "-c", "import sys; print('row'); sys.exit(int(sys.argv[1]))"]
    limit = time.monotonic() + 30
    assert run([*argv, "0"], str(tmp_path), dict(os.environ), limit).split() == [b"row"]
    with pytest.raises(subprocess.CalledProcessError):
        run([*argv, "3"], str(tmp_path), dict(os.environ), limit)


class _Stalled:
    """A loopback server that accepts, reads and never answers. `gone` is set
    once every peer has hung up. It releases its peers 25 s after the first one
    connects (and gives up after 90 s without one), so a broken bound fails the
    test and never hangs the suite."""

    def __init__(self):
        self.accepted, self.gone, self.release = (threading.Event() for _ in range(3))
        self.accepted_at = None
        self.server = socket.create_server(("127.0.0.1", 0))
        self.server.settimeout(0.1)
        self.port = self.server.getsockname()[1]
        self.worker = threading.Thread(target=self._serve, daemon=True)

    def _serve(self):
        peers, limit = [], time.monotonic() + 90
        with self.server:
            while not self.release.is_set() and time.monotonic() < limit:
                try:
                    peer = self.server.accept()[0]
                    peer.settimeout(0.1)
                    peers.append(peer)
                    if self.accepted_at is None:
                        self.accepted_at = time.monotonic()
                        limit = self.accepted_at + 25
                    self.accepted.set()
                except TimeoutError:
                    pass
                for peer in list(peers):
                    try:
                        if peer.recv(65536):
                            continue
                    except TimeoutError:
                        continue
                    except OSError:
                        pass
                    peer.close()
                    peers.remove(peer)
                    if not peers:
                        self.gone.set()
        for peer in peers:
            peer.close()

    def __enter__(self):
        self.worker.start()
        return self

    def __exit__(self, *exc):
        self.release.set()
        self.worker.join(10)


@pytest.mark.parametrize("scheme", ["https://", "ssh://git@"])
def test_stalled_origin(tmp_path, monkeypatch, scheme):
    """git's transport child holds the connection, and any pipe it inherited,
    after git itself is killed. The bound must end that child too.

    The query's budget starts before git does, and on a busy Windows runner the
    three git starts and ssh's own used all 4 s before ssh connected (CLDDEV-349:
    two CI failures, 4.15 s and 4.20 s, nothing accepted). So each wait is held
    until its child has connected or exited, and only then gets the time the
    query gave it. The query's own bound still has to end the stall.

    Holding the wait hides a longer budget and a delay in the query, so each has
    its own check: no wait is given more than what is left of the budget,
    whatever the load, and the query's own time is bounded. That is everything
    but the starting of its children (creating each process, and holding its
    wait) and the time the budget gave a wait: a delay before, between or after
    the children, a wait that overruns, and the kill. It takes 0.1 s, and may
    take 5 s, the kill's own 2 s included, however long the starts took. A limit
    on the whole query counted the starts as the query's: a CI runner took
    17.0 s (CLDDEV-350)."""
    if scheme.startswith("ssh") and not shutil.which("ssh"):
        pytest.skip("no ssh client here")
    monkeypatch.setattr(verify_trust, "_account_home", lambda: str(tmp_path))
    assert verify_trust.GIT_TIMEOUT <= 15
    budget = 4
    monkeypatch.setattr(verify_trust, "GIT_TIMEOUT", budget)
    children, waits, starting, given = [], [], [], []
    with _Stalled() as origin:
        class ConnectsFirst(subprocess.Popen):
            def __init__(self, *args, **kwargs):
                children.append(time.monotonic())
                self.created, self.waited = children[-1], False
                super().__init__(*args, **kwargs)
                starting.append(time.monotonic() - self.created)

            def wait(self, timeout=None):
                if self.waited:  # for a child already killed: the query's own time
                    return super().wait(timeout)
                self.waited = True
                waits.append((timeout, self.created))
                held = time.monotonic()
                while (not origin.accepted.is_set() and self.poll() is None
                       and time.monotonic() < held + 60):
                    origin.accepted.wait(0.05)
                began = time.monotonic()
                starting.append(began - held)
                try:
                    return super().wait(timeout)
                finally:
                    given.append(min(time.monotonic() - began, timeout or 0))

        monkeypatch.setattr(subprocess, "Popen", ConnectsFirst)
        start = time.monotonic()
        tip, reason = REAL_REMOTE(f"{scheme}127.0.0.1:{origin.port}/o/r.git", "main")
        ended = time.monotonic()
        assert origin.accepted.is_set(), reason
        # The budget began before the first child did, so this holds on any machine.
        assert waits and len(waits) == len(children)
        for timeout, created in waits:
            left = children[0] + budget - created
            assert timeout is not None and timeout <= max(0, left) + 0.01, (timeout, left)
        own = ended - start - sum(starting) - sum(given)
        assert own < 5, (
            f"{own:.1f}s of the query's own; {sum(starting):.1f}s of starts, {sum(given):.1f}s of waits")
        assert tip is None and "could not tell: could not read origin/main" in reason
        assert origin.gone.wait(5), "the transport process outlived the query"


def test_one_budget_for_every_origin_url(repo, monkeypatch):
    """The repo writes the URL list, so the bound must not grow with it."""
    for extra in "23":
        _git(repo, "config", "--add", "remote.origin.url", _URL + extra)
    tip = _git(repo, "rev-parse", "HEAD").decode()
    seen = []
    monkeypatch.setattr(verify_trust, "_remote_tip",
                        lambda url, branch, deadline=None: (seen.append(deadline) or tip, ""))
    _check(repo, 0, "matches origin/main")
    assert len(seen) == 3 and len(set(seen)) == 1
    assert 0 < seen[0] - time.monotonic() <= verify_trust.GIT_TIMEOUT


@pytest.mark.parametrize("configured", [None, "ssh -i key"])
def test_ssh_never_prompts(tmp_path, monkeypatch, configured):
    """The account's own ssh command is kept; the caller's is not."""
    monkeypatch.setattr(verify_trust, "_account_home", lambda: str(tmp_path))
    monkeypatch.setenv("GIT_SSH_COMMAND", "planted")
    monkeypatch.setenv("GIT_SSH", "planted")
    if configured:
        (tmp_path / ".gitconfig").write_bytes(f"[core]\n\tsshCommand = {configured}\n".encode())
    run, sent = verify_trust._run_bounded, []  # pylint: disable=protected-access

    def local(argv, cwd, env, deadline):
        if argv[-1] != "refs/heads/main":
            return run(argv, cwd, env, deadline)
        sent.append({k: v for k, v in env.items() if k.startswith(("GIT_SSH", "SSH_ASK"))})
        return b"a" * 40 + b"\trefs/heads/main\n"

    monkeypatch.setattr(verify_trust, "_run_bounded", local)
    assert REAL_REMOTE("git@github.com:o/r.git", "main") == ("a" * 40, "")
    # A system-level core.sshCommand may stand in for plain ssh on some machines.
    assert len(sent) == 1 and list(sent[0]) == ["GIT_SSH_COMMAND"]
    command = sent[0]["GIT_SSH_COMMAND"]
    assert command.endswith(" -oBatchMode=yes") and "planted" not in command
    if configured:
        assert command == configured + " -oBatchMode=yes"
