"""merged_main.py: which commit of the integration branch a ticket branch has
merged, and the one rule both the review bundle and the completion audit use
to leave out a path byte-identical to it (T-0100).

The unknown never collapses into "nothing merged" or "everything merged":
each could-not-tell cause drops nothing and says so.
"""
import json
import os

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import completion_audit
import crew_common
import merged_main
import review_patch
import scope_base
from merged_main_fixtures import DROPPED, advance_main, build, merge_main, ticket_commit, write
from review_fixtures import git, init_repo


def test_no_merge_past_the_start_changes_nothing(tmp_path):
    root, upstream, sha = build(tmp_path)
    ticket_commit(root, "src/t.txt", "ticket line\n")
    advance_main(upstream)
    git(root, "fetch", "-q", "origin")

    got = merged_main.resolve(str(root), sha["base"])

    assert (got["applies"], got["commit"], got["ref"]) == (False, sha["base"], "origin/main")
    assert "no merge of origin/main past" in got["reason"]


def test_a_merge_of_main_is_found_and_the_latest_one_wins(tmp_path):
    root, upstream, sha = build(tmp_path)
    ticket_commit(root, "src/t.txt", "ticket line\n")
    advance_main(upstream)
    first = merge_main(root)
    once = merged_main.resolve(str(root), sha["base"])
    advance_main(upstream, ("write", "later.txt", "later, from main\n"))
    second = merge_main(root)

    twice = merged_main.resolve(str(root), sha["base"])

    assert ((once["applies"], once["commit"]), (twice["applies"], twice["commit"])) == (
        (True, first), (True, second))


def test_head_on_the_integration_branch_never_applies(tmp_path):
    root = init_repo(tmp_path / "r")
    base = git(root, "rev-parse", "HEAD")
    write(root, "other/after.py", "y = 22\n")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "after the start")

    got = merged_main.resolve(str(root), base)

    assert (got["applies"], got["ref"]) == (False, "main")
    assert "HEAD is on main itself" in got["reason"]


def test_a_fallback_base_equal_to_the_merge_base_changes_nothing(tmp_path):
    root, upstream, _ = build(tmp_path)
    ticket_commit(root, "src/t.txt", "ticket line\n")
    advance_main(upstream)
    merged = merge_main(root)
    fallback = git(root, "merge-base", "HEAD", "origin/main")

    got = merged_main.resolve(str(root), fallback)

    assert (fallback, got["applies"], got["commit"]) == (merged, False, merged)


def _no_ref(monkeypatch, _root):
    monkeypatch.setattr(scope_base, "base_branch", lambda root: (None, None))


def _base_branch_names_no_commit(_monkeypatch, root):
    """T-0061: a configured `tickets.baseBranch` naming no commit is its own
    could-not-tell, never a fall back to origin/HEAD's main."""
    write(root, ".crew/config.json", '{"tickets": {"baseBranch": "nope"}}\n')


def _detached(_monkeypatch, root):
    git(root, "checkout", "-q", "--detach")


def _merge_base_fails(monkeypatch, _root):
    real = crew_common.git_out

    def fake(root, *args):
        if args[:1] == ("merge-base",) and "--is-ancestor" not in args:
            return None
        return real(root, *args)
    monkeypatch.setattr(crew_common, "git_out", fake)


def _is_ancestor_fails(monkeypatch, _root):
    monkeypatch.setattr(merged_main, "_is_ancestor", lambda root, older, newer: None)


@pytest.mark.parametrize("cause", [_no_ref, _detached, _merge_base_fails, _is_ancestor_fails,
                                   _base_branch_names_no_commit],
                         ids=["no-ref", "detached-head", "merge-base-fails", "is-ancestor-fails",
                              "base-branch-names-no-commit"])
def test_could_not_tell_drops_nothing(tmp_path, monkeypatch, cause):
    root, upstream, sha = build(tmp_path)
    ticket_commit(root, "src/t.txt", "ticket line\n")
    advance_main(upstream)
    merge_main(root)
    cause(monkeypatch, root)

    got = merged_main.resolve(str(root), sha["base"])

    assert (got["applies"], got["commit"], got["reason"].startswith("could not tell")) == (
        False, None, True)


def test_could_not_tell_names_t0061s_reason_for_a_configured_base_branch(tmp_path):
    """The reason carries `scope_base.base_branch`'s own problem, not a claim
    that origin/HEAD, origin/main and main were tried."""
    root, upstream, sha = build(tmp_path)
    ticket_commit(root, "src/t.txt", "ticket line\n")
    advance_main(upstream)
    merge_main(root)
    write(root, ".crew/config.json", '{"tickets": {"baseBranch": "nope"}}\n')

    got = merged_main.resolve(str(root), sha["base"])

    assert ("tickets.baseBranch 'nope' names no commit here" in got["reason"],
            "origin/HEAD, origin/main, main" in got["reason"]) == (True, False)


def test_the_configured_base_branch_is_the_integration_ref(tmp_path):
    """T-0061: with `tickets.baseBranch: development` the merged commit is the
    merge-base with origin/development, although origin/HEAD names main; and
    HEAD on development itself never applies."""
    root, upstream, sha = build(tmp_path)
    git(upstream, "branch", "development", "main")
    git(root, "fetch", "-q", "origin")
    git(root, "checkout", "-q", "-B", "T-1", "origin/development")
    write(root, ".crew/config.json", '{"tickets": {"baseBranch": "development"}}\n')
    ticket_commit(root, "src/t.txt", "ticket line\n")
    git(upstream, "checkout", "-q", "development")
    advance_main(upstream)
    git(upstream, "checkout", "-q", "main")
    git(root, "fetch", "-q", "origin")
    git(root, "merge", "-q", "--no-edit", "origin/development")
    merged = git(root, "rev-parse", "origin/development")
    on_branch = merged_main.resolve(str(root), sha["base"])
    git(root, "checkout", "-q", "-b", "development", "origin/development")

    on_development = merged_main.resolve(str(root), sha["base"])

    assert ((on_branch["ref"], on_branch["commit"], on_branch["applies"]),
            (on_development["applies"], "HEAD is on development itself" in on_development["reason"])
            ) == (("origin/development", merged, True), (False, True))


# --- CLDDEV-168: HEAD's branch and <ref> are compared as full refs --------------

# Every spelling of `main` a `tickets.baseBranch` may hold, for three remotes, one of
# them with a `/` in its name.
_SPELLINGS = ["main", "origin/main", "refs/heads/main", "heads/main", "remotes/origin/main",
              "refs/remotes/origin/main", "upstream/main", "a/b/main", "refs/remotes/a/b/main"]


def _configure_base(root, value):
    write(root, ".crew/config.json", json.dumps({"tickets": {"baseBranch": value}}) + "\n")


def _track_main(root, commit):
    """`main` on the remotes `origin`, `upstream` and `a/b`, all at `commit`."""
    url = git(root, "remote", "get-url", "origin")
    for remote in ("upstream", "a/b"):
        git(root, "remote", "add", remote, url)
    for remote in ("origin", "upstream", "a/b"):
        git(root, "update-ref", f"refs/remotes/{remote}/main", commit)


@pytest.mark.parametrize("spelling", _SPELLINGS)
def test_head_on_the_integration_branch_never_applies_whatever_the_spelling(tmp_path, spelling):
    """The defect: with `refs/heads/main` the ticket's own commit on main read as merged
    main, and the review bundle and the audit left its paths out."""
    root, _, sha = build(tmp_path)
    git(root, "checkout", "-q", "main")
    head = ticket_commit(root, "src/t.txt", "ticket line\n")
    _track_main(root, head)
    _configure_base(root, spelling)

    got = merged_main.resolve(str(root), sha["base"])

    assert (got["applies"], got["commit"]) == (False, head), got
    assert "HEAD is on main itself" in got["reason"], got


@pytest.mark.parametrize("spelling", _SPELLINGS)
def test_a_ticket_branch_that_merged_main_applies_whatever_the_spelling(tmp_path, spelling):
    root, upstream, sha = build(tmp_path)
    ticket_commit(root, "src/t.txt", "ticket line\n")
    advance_main(upstream)
    merged = merge_main(root)
    _track_main(root, merged)
    git(root, "branch", "-f", "main", merged)
    _configure_base(root, spelling)

    got = merged_main.resolve(str(root), sha["base"])

    assert (got["applies"], got["commit"]) == (True, merged), got


def test_a_local_branch_named_like_the_remote_ref_is_a_ticket_branch(tmp_path):
    """`refs/heads/origin/main` is not `refs/remotes/origin/main`, nor local `main`."""
    root, upstream, sha = build(tmp_path, branch="origin/main")
    ticket_commit(root, "src/t.txt", "ticket line\n")
    advance_main(upstream)
    git(root, "fetch", "-q", "origin")
    git(root, "merge", "-q", "--no-edit", "refs/remotes/origin/main")
    merged = git(root, "rev-parse", "refs/remotes/origin/main")
    _configure_base(root, "refs/remotes/origin/main")

    got = merged_main.resolve(str(root), sha["base"])

    assert (got["applies"], got["commit"]) == (True, merged), got


# Each state is set up with HEAD on `trunk`, whose tip the integration ref names, so a
# guess that HEAD is elsewhere would apply and drop every commit.

def _tag_named_as_the_base(_monkeypatch, root):
    git(root, "tag", "trunk")
    _configure_base(root, "trunk")


def _two_remotes_prefix_the_ref(_monkeypatch, root):
    git(root, "update-ref", "refs/remotes/fork/up/trunk", "HEAD")
    for remote in ("fork", "fork/up"):
        git(root, "config", f"remote.{remote}.url", "nowhere")
    _configure_base(root, "refs/remotes/fork/up/trunk")


def _no_remote_owns_the_ref(_monkeypatch, root):
    git(root, "update-ref", "refs/remotes/gone/trunk", "HEAD")
    _configure_base(root, "gone/trunk")


def _git_fails(first):
    def cause(monkeypatch, root):
        git(root, "config", "remote.upstream.url", "nowhere")
        git(root, "update-ref", "refs/remotes/upstream/trunk", "HEAD")
        _configure_base(root, "upstream/trunk")
        real = crew_common.git_out
        monkeypatch.setattr(crew_common, "git_out", lambda root, *args: (
            None if first in args else real(root, *args)))
    return cause


def _ref_in_the_wrong_letter_case(monkeypatch, root):
    """On a case-insensitive disk git answers for `Trunk` with `trunk`'s commit and calls
    it `refs/heads/Trunk`. Faked, so every platform runs the same state."""
    real = crew_common.git_out

    def fake(top, *args):
        got = real(top, *(str(arg).replace("Trunk", "trunk") for arg in args))
        asked = "--symbolic-full-name" in args and args[-1].endswith("Trunk")
        return got.replace("trunk", "Trunk") if asked and got else got
    monkeypatch.setattr(crew_common, "git_out", fake)
    _configure_base(root, "refs/heads/Trunk")


def _head_in_the_wrong_letter_case(monkeypatch, root):
    """`git checkout Trunk` on such a disk leaves HEAD naming `refs/heads/Trunk`."""
    real = crew_common.git_out

    def fake(top, *args):
        got = real(top, *args)
        return got.replace("trunk", "Trunk") if "symbolic-ref" in args and got else got
    monkeypatch.setattr(crew_common, "git_out", fake)
    _configure_base(root, "refs/heads/trunk")


_UNTOLD = {
    "ambiguous-with-a-tag": _tag_named_as_the_base, "two-remotes": _two_remotes_prefix_the_ref,
    "no-remote": _no_remote_owns_the_ref, "full-name-fails": _git_fails("--symbolic-full-name"),
    "remote-fails": _git_fails("remote"), "for-each-ref-fails": _git_fails("for-each-ref"),
    "ref-letter-case": _ref_in_the_wrong_letter_case,
    "head-letter-case": _head_in_the_wrong_letter_case}


@pytest.mark.parametrize("cause", list(_UNTOLD))
def test_a_branch_that_cannot_be_told_drops_nothing(tmp_path, monkeypatch, cause):
    root, _, sha = build(tmp_path, branch="trunk")
    ticket_commit(root, "src/t.txt", "ticket line\n")
    _UNTOLD[cause](monkeypatch, root)

    got = merged_main.resolve(str(root), sha["base"])

    assert (got["applies"], got["commit"], got["reason"].startswith("could not tell"),
            got["reason"].endswith("nothing dropped")) == (False, None, True, True), got


def _base_is_a_tag(_monkeypatch, root):
    git(root, "tag", "v1", "trunk")
    _configure_base(root, "v1")


def _base_is_a_bare_commit(_monkeypatch, root):
    _configure_base(root, git(root, "rev-parse", "trunk"))


def _remote_head_names_no_branch(_monkeypatch, root):
    git(root, "update-ref", "--no-deref", "refs/remotes/origin/HEAD", "trunk")
    _configure_base(root, "origin/HEAD")


_ELSEWHERE = {"a-tag": _base_is_a_tag, "a-bare-commit": _base_is_a_bare_commit,
              "remote-head": _remote_head_names_no_branch,
              **{key: _UNTOLD[key] for key in ("ambiguous-with-a-tag", "two-remotes", "no-remote",
                                               "full-name-fails", "remote-fails",
                                               "for-each-ref-fails", "ref-letter-case")}}


@pytest.mark.parametrize("cause", list(_ELSEWHERE))
def test_a_branch_the_ref_cannot_name_still_applies(tmp_path, monkeypatch, cause):
    """HEAD on a close branch: whichever branch the ref names, it is not this one, so the
    answer stays the merged commit. `crew_refresh_check.own_changes` reads "landed" from it."""
    root, _, sha = build(tmp_path, branch="trunk")
    head = ticket_commit(root, "src/t.txt", "ticket line\n")
    git(root, "checkout", "-q", "-b", "close")
    _ELSEWHERE[cause](monkeypatch, root)

    got = merged_main.resolve(str(root), sha["base"])

    assert (got["applies"], got["commit"]) == (True, head), got


@pytest.mark.parametrize("value", [None, "main"], ids=["unset", "main"])
def test_a_stray_local_branch_named_origin_main_does_not_hide_main(tmp_path, value):
    """`origin/main` is a local branch here and nothing is fetched, so git resolves the ref
    to `refs/heads/origin/main`. HEAD on `main` is still the integration branch."""
    root = init_repo(tmp_path / "r")
    base = git(root, "rev-parse", "HEAD")
    head = ticket_commit(root, "src/t.txt", "ticket line\n")
    git(root, "branch", "origin/main")
    if value:
        _configure_base(root, value)

    got = merged_main.resolve(str(root), base)

    assert (got["ref"], got["applies"], got["commit"]) == ("origin/main", False, head), got


def test_a_remote_ref_that_points_at_another_does_not_hide_its_own_branch(tmp_path):
    """`origin/master` a symbolic ref to `origin/main`, HEAD on `master`."""
    root, _, sha = build(tmp_path, branch="master")
    head = ticket_commit(root, "src/t.txt", "ticket line\n")
    git(root, "update-ref", "refs/remotes/origin/main", head)
    git(root, "symbolic-ref", "refs/remotes/origin/master", "refs/remotes/origin/main")
    _configure_base(root, "master")

    got = merged_main.resolve(str(root), sha["base"])

    assert (got["ref"], got["applies"], got["commit"]) == ("origin/master", False, head), got


def test_a_detached_head_is_named_as_the_cause(tmp_path):
    root, _, sha = build(tmp_path)
    git(root, "checkout", "-q", "--detach")

    got = merged_main.resolve(str(root), sha["base"])

    assert got["reason"].startswith("could not tell: HEAD is detached"), got


def test_a_tag_named_main_beside_the_default_main_is_could_not_tell(tmp_path):
    """No remote and no baseBranch: the ref is `main`, and git resolves the tag."""
    root = init_repo(tmp_path / "r")
    base = git(root, "rev-parse", "HEAD")
    git(root, "tag", "main")
    ticket_commit(root, "src/t.txt", "ticket line\n")

    got = merged_main.resolve(str(root), base)

    assert (got["applies"], got["commit"], got["reason"].startswith("could not tell")) == (
        False, None, True), got


def test_is_ancestor_answers_true_false_and_none_when_git_cannot(tmp_path):
    """Neighbour of the is-ancestor-fails cause: a real git error (a sha
    that names no commit) is None, never False."""
    root, upstream, sha = build(tmp_path)
    head = ticket_commit(root, "src/t.txt", "ticket line\n")
    advance_main(upstream)
    git(root, "fetch", "-q", "origin")

    got = (merged_main._is_ancestor(str(root), sha["base"], head),  # pylint: disable=protected-access
           merged_main._is_ancestor(str(root), head, sha["base"]),  # pylint: disable=protected-access
           merged_main._is_ancestor(str(root), "f" * 40, head))  # pylint: disable=protected-access

    assert got == (True, False, None)


def test_keep_is_the_intersection():
    since_base = ["a", "b", "c", "d"]
    since_merged = {"d", "b", "z"}

    kept = merged_main.keep(since_base, since_merged)

    assert kept == ["b", "d"]


def test_the_bundle_and_the_audit_name_the_same_changed_paths(tmp_path):
    root, upstream, sha = build(tmp_path)
    ticket_commit(root, "src/t.txt", "ticket line\n")
    advance_main(upstream)
    merge_main(root)
    ticket_commit(root, "src/shared.py", "shared = 1\nmain_line = 2\nticket_line = 3\n")
    write(root, "other/x.py", "x = 2, unstaged\n")
    write(root, "src/untracked.txt", "untracked\n")
    top, base = str(root), sha["base"]

    manifest, _, _ = review_patch.compute(top, base)
    audited = completion_audit.changed_paths(top, base, merged_main.resolve(top, base))

    bundled = set()
    for key in ("committed_files", "staged_files", "unstaged_files", "untracked_files"):
        bundled.update(manifest[key])
    assert (bundled, bundled & set(DROPPED)) == (set(audited), set())


@pytest.mark.parametrize("content,counted", [("m v2, a longer line from main\n", False),
                                             ("m v3, the ticket's own edit\n", True)],
                         ids=["identical-to-merged", "edited"])
def test_the_bundle_and_the_audit_agree_on_a_merged_in_path_removed_from_the_index(
        tmp_path, content, counted):
    """`git rm --cached` on a merged-in path leaves it untracked on disk. The
    bundle stages it again (`add -A`), so both consumers judge its bytes:
    identical to the merged commit drops from both, edited stays in both."""
    root, upstream, sha = build(tmp_path)
    ticket_commit(root, "src/t.txt", "ticket line\n")
    advance_main(upstream)
    merge_main(root)
    git(root, "rm", "-q", "--cached", "m.txt")
    write(root, "m.txt", content)
    top, base = str(root), sha["base"]

    manifest, _, _ = review_patch.compute(top, base)
    audited = completion_audit.changed_paths(top, base, merged_main.resolve(top, base))

    bundled = set()
    for key in ("committed_files", "staged_files", "unstaged_files", "untracked_files"):
        bundled.update(manifest[key])
    assert (bundled == set(audited), "m.txt" in audited) == (True, counted)


@pytest.mark.skipif(os.name == "nt", reason="NTFS carries no execute bit git can see, so "
                    "every file reads 100644 there")
@pytest.mark.parametrize("exec_bit,file_mode,counted", [
    (True, "true", True), (True, "false", False), (False, "true", False),
    (False, "false", False)], ids=["exec-filemode-true", "exec-filemode-false",
                                   "noexec-filemode-true", "noexec-filemode-false"])
def test_the_bundle_and_the_audit_agree_on_the_mode_of_a_merged_in_path_removed_from_the_index(
        tmp_path, exec_bit, file_mode, counted):
    """Content identical to merged main, so only the mode can tell. The bundle's
    `add -A` records the execute bit only when core.fileMode is not false; the audit
    must judge the same way, or the reviewer and the audit see different sets."""
    root, upstream, sha = build(tmp_path)
    ticket_commit(root, "src/t.txt", "ticket line\n")
    advance_main(upstream)
    merge_main(root)
    git(root, "rm", "-q", "--cached", "m.txt")
    git(root, "config", "core.fileMode", file_mode)
    path = root / "m.txt"
    mode = path.stat().st_mode
    path.chmod(mode | 0o111 if exec_bit else mode & ~0o111)
    top, base = str(root), sha["base"]

    manifest, _, _ = review_patch.compute(top, base)
    audited = completion_audit.changed_paths(top, base, merged_main.resolve(top, base))

    bundled = set()
    for key in ("committed_files", "staged_files", "unstaged_files", "untracked_files"):
        bundled.update(manifest[key])
    assert (bundled == set(audited), "m.txt" in audited) == (True, counted)
