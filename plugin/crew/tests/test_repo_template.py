"""`repo_template`: a copied fixture repository is what building it in place makes,
and nothing one test does to its copy reaches the template or another copy."""
import hashlib
import os
import pathlib
import subprocess

import pytest

import crew_fixtures
import promote_gate_corpus
import repo_template
import scope_fixtures
from _train_base import TRAIN_BASE, train_base_repo


def _git(root, *args, check=True):
    return subprocess.run(("git",) + args, cwd=root, check=check, capture_output=True,
                          text=True, stdin=subprocess.DEVNULL).stdout.strip()


def _train(root):
    train_base_repo(root, "-b", "main", config=[("commit.gpgsign", "false")])


# name -> make the repository at `root` (whose parent exists)
BUILDERS = {
    "crew": lambda root: crew_fixtures.make_repo(root.parent).rename(root),
    "scope": lambda root: scope_fixtures.make_repo(root.parent, name=root.name),
    "train-base": _train,
    "promote-corpus": lambda root: repo_template.make(
        "promote-corpus", promote_gate_corpus._build_base, root),  # pylint: disable=protected-access
}
BUILDER = pytest.mark.parametrize("build", BUILDERS.values(), ids=BUILDERS)


def _digest(root):
    """path -> content hash of every file under `root`, `.git` included."""
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(pathlib.Path(root).rglob("*")) if p.is_file()}


def _describe(root):
    """What git and the file system say, minus what the clock decides (the shas)."""
    git_dir = root / ".git"
    shape = {
        "status": _git(root, "status", "--porcelain=v1", "--branch", "--ignored"),
        "head": _git(root, "symbolic-ref", "HEAD"),
        "refs": _git(root, "for-each-ref", "--format=%(refname) %(tree) %(subject)"),
        "log": _git(root, "log", "--format=%T %an %ae %cn %ce %s"),
        "index": _git(root, "ls-files", "--stage", "-v"),
        "config": (git_dir / "config").read_text(encoding="utf-8"),
        "reflog": _git(root, "reflog", "--format=%gs"),
        "fsck": _git(root, "fsck", "--strict", "--full", check=False),
        "files": sorted(p.relative_to(root).as_posix() for p in root.rglob("*")
                        if (git_dir / "objects") not in p.parents),
        "objects": _git(root, "count-objects", "-v").splitlines()[0],
        "modes": sorted((p.relative_to(root).as_posix(), p.stat().st_mode)
                        for p in root.rglob("*") if (git_dir / "objects") not in p.parents),
    }
    if os.name == "nt":
        shape["hidden"] = git_dir.stat().st_file_attributes
    return shape


@BUILDER
def test_a_copy_is_what_building_in_place_makes(build, tmp_path, monkeypatch):
    for name in ("first", "second", "direct"):
        (tmp_path / name).mkdir()
    build(tmp_path / "first" / "r")
    build(tmp_path / "second" / "r")
    monkeypatch.setattr(repo_template, "ROOT", None)
    build(tmp_path / "direct" / "r")
    want = _describe(tmp_path / "direct" / "r")
    assert _describe(tmp_path / "first" / "r") == want
    assert _describe(tmp_path / "second" / "r") == want


@BUILDER
def test_the_index_of_a_copy_holds_the_copys_own_file_times(build, tmp_path):
    """diff-files does not refresh: a stale index names every file here."""
    build(tmp_path / "r")
    assert _git(tmp_path / "r", "diff-files", "--name-only") == ""


@BUILDER
def test_changing_one_copy_reaches_neither_the_template_nor_another_copy(build, tmp_path):
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
    one, two = tmp_path / "one" / "r", tmp_path / "two" / "r"
    build(one)
    build(two)
    templates, other = _digest(repo_template.ROOT), _digest(two)
    assert templates, "nothing was built from a template, so this proves nothing"

    _git(one, "config", "user.name", "Changed")
    for path in [p for p in one.rglob("*") if p.is_file() and ".git" not in p.parts]:
        path.write_text("changed\n", encoding="utf-8")
    (one / "new.txt").write_text("new\n", encoding="utf-8")
    _git(one, "add", "-A")
    _git(one, "commit", "-q", "-m", "changed")
    _git(one, "tag", "changed")
    _git(one, "checkout", "-q", "-b", "changed-branch")
    _git(one, "worktree", "add", "-q", str(tmp_path / "wt"))
    (one / ".git" / "hooks" / "pre-commit").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    with open(one / ".git" / "HEAD", "ab") as handle:  # in place: a hard link would carry it
        handle.write(b"\n")

    assert _digest(repo_template.ROOT) == templates
    assert _digest(two) == other


@BUILDER
def test_a_copy_shares_no_storage(build, tmp_path):
    root = tmp_path / "r"
    build(root)
    assert [p for p in root.rglob("*") if p.is_file() and p.stat().st_nlink != 1] == []
    assert [p for p in root.rglob("*") if p.is_symlink()] == []
    assert not (root / ".git" / "objects" / "info" / "alternates").exists()
    assert (root / ".git").is_dir()
    where = str(repo_template.ROOT).replace("\\", "/").encode()
    named = [p for p in root.rglob("*") if p.is_file()
             and where in p.read_bytes().replace(b"\\", b"/")]
    assert named == []


def test_the_train_base_keeps_its_fixed_sha(tmp_path):
    root = train_base_repo(tmp_path / "r")
    assert _git(root, "rev-parse", "HEAD") == TRAIN_BASE
    assert _git(root, "rev-parse", "origin/main") == TRAIN_BASE


def _counting(calls):
    def build(root):
        calls.append(root)
        root.mkdir(parents=True, exist_ok=True)
        _git(root, "init", "-q")
    return build


def test_a_key_is_built_once_and_never_handed_out(tmp_path):
    calls = []
    for name in ("a", "b", "c"):
        assert repo_template.make(("once", str(tmp_path)), _counting(calls),
                                  tmp_path / name) == tmp_path / name
    assert len(calls) == 1
    assert tmp_path not in calls[0].parents


def test_another_git_environment_gets_its_own_template(tmp_path, monkeypatch):
    calls, key = [], ("env", str(tmp_path))
    repo_template.make(key, _counting(calls), tmp_path / "a")
    monkeypatch.setenv("GIT_DEFAULT_HASH", "sha256")
    repo_template.make(key, _counting(calls), tmp_path / "b")
    assert len(calls) == 2
    assert _git(tmp_path / "a", "rev-parse", "--show-object-format") == "sha1"
    assert _git(tmp_path / "b", "rev-parse", "--show-object-format") == "sha256"


def test_a_template_is_built_without_background_maintenance(tmp_path, monkeypatch):
    """As a module fixture asks for one: before the per-test pins are set."""
    for name in [n for n in os.environ if n.startswith("GIT_CONFIG_")]:
        monkeypatch.delenv(name)
    before, seen = dict(os.environ), []

    def build(root):
        root.mkdir(parents=True)
        _git(root, "init", "-q")
        seen.extend(_git(root, "config", "--get", key) for key in ("maintenance.auto", "gc.auto"))

    repo_template.make(("pinned", str(tmp_path)), build, tmp_path / "r")
    assert seen == ["false", "0"]
    assert dict(os.environ) == before


@pytest.mark.parametrize("why", ["outside-pytest", "existing-directory", "git-dir", "home-config",
                                 "xdg-config"])
def test_what_a_template_cannot_stand_in_for_is_built_in_place(why, tmp_path, monkeypatch):
    root, calls = tmp_path / "r", []
    if why == "outside-pytest":
        monkeypatch.setattr(repo_template, "ROOT", None)
    elif why == "existing-directory":
        root.mkdir()
    elif why == "git-dir":
        monkeypatch.setenv("GIT_DIR", str(root / ".git"))
    elif why == "home-config":
        pathlib.Path(os.environ["HOME"], ".gitconfig").write_text("", encoding="utf-8")
    else:
        config = pathlib.Path(os.environ["XDG_CONFIG_HOME"], "git", "config")
        config.parent.mkdir(parents=True)
        config.write_text("", encoding="utf-8")
    repo_template.make(("in-place", str(tmp_path)), _counting(calls), root)
    assert calls == [root]
