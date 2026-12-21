#!/usr/bin/env python3
"""Sabotage suite for check-marketplace.py's version-drift check.

Every case builds a throwaway git repo in a temp directory and points the
checker's ROOT at it, then runs the real ``check_versions``. Nothing touches
this repository's own files.

The check answers one question - "when was this version set?" - and the answer
is a commit, which is then diffed against HEAD. Get the commit wrong in the
*newer* direction and the diff window shrinks; shrink it to HEAD itself and the
commit diffs against its own tree, reports nothing, and the check passes while
a plugin ships changed under an unbumped version. That is not a wrong answer,
it is a missing one wearing the label of a check that ran - which is this
repo's recurring bug, and it shipped as crew 0.19.29.

Two orderings of the manifest's history are walked because each is blind to a
shape the other catches. The two mutation cases below are what prove that: a
suite that only broke one arm would pass with the other arm deleted.

Run: python3 scripts/_test/version-drift.py
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
from unittest.mock import patch

HERE = os.path.dirname(os.path.abspath(__file__))
TARGET = os.path.join(os.path.dirname(HERE), "check-marketplace.py")


def load_checker():
    spec = importlib.util.spec_from_file_location("check_marketplace", TARGET)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


CHECKER = load_checker()


# ------------------------------------------------------------------ fixtures

# Commit dates are pinned, never left to the clock. `git log` orders by commit
# date, and a fixture whose commits all land in the same second is ordered by
# git's tie-breaking instead - which made the merge case below report the drift
# on roughly one run in five and miss it on the other four. A regression case
# that goes red by coincidence is the same defect as the bug it is meant to
# catch, so every commit here is given an explicit second.
EPOCH = 1700000000
STEP = 100


def sh(cwd: str, *args: str, when: int | None = None) -> str:
    env = None
    if when is not None:
        env = dict(os.environ)
        stamp = f"@{when} +0000"
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = stamp
    done = subprocess.run(args, cwd=cwd, capture_output=True, text=True,
                          check=False, env=env)
    if done.returncode != 0:
        raise RuntimeError(f"{args} -> {done.returncode}\n{done.stderr}")
    return done.stdout.strip()


def manifest(tmp: str, crew_version: str, other_version: str = "1.0.0") -> None:
    path = os.path.join(tmp, ".claude-plugin", "marketplace.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = {
        "plugins": [
            {"name": "crew", "source": "./plugin/crew", "version": crew_version,
             "description": "d"},
            {"name": "other", "source": "./plugin/other", "version": other_version,
             "description": "d"},
        ]
    }
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(data, fh, indent=2)


def plugin_file(tmp: str, name: str, body: str) -> None:
    path = os.path.join(tmp, "plugin", name, "thing.py")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(body)


def commit(tmp: str, message: str, at: int) -> str:
    """Commit at an explicit second since the epoch. `at` is not optional."""
    sh(tmp, "git", "add", "-A")
    sh(tmp, "git", "-c", "user.email=t@t", "-c", "user.name=t",
       "commit", "-q", "--no-gpg-sign", "-m", message, when=EPOCH + at)
    return sh(tmp, "git", "rev-parse", "HEAD")


def merge(tmp: str, branch: str, message: str, at: int, *extra: str) -> None:
    sh(tmp, "git", "-c", "user.email=t@t", "-c", "user.name=t",
       "merge", "-q", "--no-ff", "--no-gpg-sign", *extra, "-m", message, branch,
       when=EPOCH + at)


def init(tmp: str) -> None:
    sh(tmp, "git", "init", "-q", "-b", "main")
    manifest(tmp, "1.0.0")
    plugin_file(tmp, "crew", "v0\n")
    plugin_file(tmp, "other", "v0\n")
    commit(tmp, "initial", 0)


def compare_readers(run, counts: list[int] | None = None):
    """Run cold both times. Popen sees subprocess.run's children too."""
    popen = subprocess.Popen
    children = []
    batches = []

    def start(args, **kwargs):
        # The caller owns the child. Closing it here would mask a leak.
        child = popen(args, **kwargs)  # pylint: disable=consider-using-with
        children.append(child)
        if "cat-file" in args:
            batches.append(child)
        return child

    def without_batch(args, **kwargs):
        if "cat-file" in args:
            raise OSError("simulate unavailable cat-file")
        return popen(args, **kwargs)

    with patch.object(CHECKER, "_DECLARED", {}), patch.object(subprocess, "Popen", start):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            actual = run()
        assert not out.getvalue(), out.getvalue()
        assert len(batches) == 1, f"expected one cat-file, got {len(batches)}"
        assert all(child.poll() is not None for child in batches), "cat-file still running"
    if counts is not None:
        counts.append(len(children))
    with patch.object(CHECKER, "_DECLARED", {}), patch.object(subprocess, "Popen", without_batch):
        note = io.StringIO()
        with contextlib.redirect_stderr(note):
            expected = run()
        assert actual == expected, (actual, expected)
        assert len(note.getvalue().splitlines()) == 1, note.getvalue()
    return actual


def run_check(tmp: str, counts: list[int] | None = None) -> list[str]:
    """Run the real check_versions with the checker's ROOT pointed at a fixture."""
    return compare_readers(lambda: check_fixture(tmp), counts)


def check_fixture(tmp: str) -> list[str]:
    old_root, old_manifest = CHECKER.ROOT, CHECKER.MARKETPLACE
    CHECKER.ROOT = tmp
    CHECKER.MARKETPLACE = os.path.join(tmp, ".claude-plugin", "marketplace.json")
    problems: list[str] = []
    try:
        CHECKER.check_versions(CHECKER.load_entries(), problems.append)
    finally:
        CHECKER.ROOT, CHECKER.MARKETPLACE = old_root, old_manifest
    return problems


# ----------------------------------------------------------------- scenarios

def s_linear_stale(tmp: str) -> None:
    """Bump, THEN change the plugin. The whole reason the check exists."""
    init(tmp)
    s_linear_stale_body(tmp)


def s_linear_clean(tmp: str) -> None:
    """Change the plugin, THEN bump. The correct order, and it must stay quiet."""
    init(tmp)
    plugin_file(tmp, "crew", "v1\n")
    commit(tmp, "change crew", 100)
    manifest(tmp, "1.0.1")
    commit(tmp, "bump crew to 1.0.1 last", 200)


def s_merge_interleaved(tmp: str) -> None:
    """A branch bumps and changes crew; main's own manifest commit is dated between.

    A control, not a discriminator: both orderings catch this one, and measuring
    said so (5 runs of 5 for each arm). The window does collapse to the merge -
    but HEAD here is a later `change crew` commit, so the diff from the merge to
    HEAD is non-empty anyway and the drift is reported for a reason that has
    nothing to do with which history was walked. Kept because it is a real shape
    and the check must not go quiet on it; do NOT expect it to go red when an
    arm is deleted. The two cases that do that are named below.
    """
    init(tmp)
    sh(tmp, "git", "checkout", "-q", "-b", "feature")
    manifest(tmp, "1.0.1")
    plugin_file(tmp, "crew", "v1 from the branch\n")
    commit(tmp, "crew 1.0.1 on the branch", 100)

    sh(tmp, "git", "checkout", "-q", "main")
    manifest(tmp, "1.0.0", other_version="1.0.9")
    commit(tmp, "bump OTHER on main - crew still 1.0.0 here", 200)

    merge(tmp, "feature", "merge feature", 300, "-X", "theirs")

    plugin_file(tmp, "crew", "v2 AFTER the merge, no manifest touch\n")
    commit(tmp, "change crew after the merge", 400)


def s_merge_at_head(tmp: str) -> None:
    """The merge commit is HEAD and is where 1.0.1 first reaches main. MUST PASS.

    This one reads like a hole and is not. A branch bumped to 1.0.1 while main
    changed plugin/crew; the merge unites them. 1.0.1 has never existed on main
    before this commit, so nobody can be holding a *different* 1.0.1 - there is
    no stale install to warn about, and the next release of 1.0.1 is this tree.
    Asserted here precisely so nobody "fixes" it into a failure.
    """
    init(tmp)
    sh(tmp, "git", "checkout", "-q", "-b", "feature")
    manifest(tmp, "1.0.1")
    commit(tmp, "crew 1.0.1 on the branch, manifest only", 100)

    sh(tmp, "git", "checkout", "-q", "main")
    plugin_file(tmp, "crew", "v1 on main after the branch bumped\n")
    manifest(tmp, "1.0.0", other_version="1.0.9")
    commit(tmp, "change crew on main + bump OTHER", 200)

    merge(tmp, "feature", "merge feature", 300, "-X", "theirs")


def s_published_then_changed_then_merge(tmp: str) -> None:
    """The shape that is unambiguous user harm - and the one 0.19.29 hit.

    1.0.1 lands on main, so it is installable and somebody has it. Then
    plugin/crew changes with no bump: every installed copy is now stale. Then an
    unrelated branch - forked BEFORE the bump, so its manifest still says
    1.0.0 - is merged for its own reasons, and the merge touches the manifest.
    Walking by date, that merge resets the answer to HEAD and the staleness
    disappears.

    The branch's commit is dated AFTER the bump (t=400 against t=100) even
    though it forked before it, which is what a side branch worked on over a
    couple of days looks like. That date is the whole shape: it is what puts a
    still-1.0.0 manifest above the bump in the date-ordered log, so the walk
    stops at the merge. Left to the clock the ordering is a coin flip.
    """
    init(tmp)
    sh(tmp, "git", "checkout", "-q", "-b", "unrelated")
    plugin_file(tmp, "other", "other work\n")
    manifest(tmp, "1.0.0", other_version="1.0.9")
    commit(tmp, "unrelated branch bumps OTHER; crew still 1.0.0 here", 400)

    sh(tmp, "git", "checkout", "-q", "main")
    manifest(tmp, "1.0.1")
    commit(tmp, "crew 1.0.1 - PUBLISHED, installable from here", 100)

    plugin_file(tmp, "crew", "v1 changed AFTER 1.0.1 was installable\n")
    commit(tmp, "change crew with no bump - every installed 1.0.1 is now stale", 200)

    merge(tmp, "unrelated", "merge unrelated branch", 500, "-X", "ours")


def s_pr_merge_ref(tmp: str) -> None:
    """What CI actually judges on a `pull_request` event.

    actions/checkout@v4 checks out refs/pull/N/merge, whose FIRST parent is the
    base branch and whose second is the PR head. The PR bumps to 1.0.1 and then
    changes plugin/crew - the ordinary mistake. A first-parent walk follows main
    straight past the PR's own bump and goes blind here, which is why
    --first-parent is not the fix on its own.
    """
    init(tmp)
    sh(tmp, "git", "checkout", "-q", "-b", "pr")
    manifest(tmp, "1.0.1")
    commit(tmp, "bump crew to 1.0.1 on the PR", 100)
    plugin_file(tmp, "crew", "v1 changed after the bump, on the PR\n")
    commit(tmp, "change crew after the bump - THE MISTAKE", 200)

    sh(tmp, "git", "checkout", "-q", "main")
    merge(tmp, "pr", "Merge pr into main", 300)


def s_main_merged_into_branch(tmp: str) -> None:
    """The shape that actually happened, reproduced from this repo's own history.

    crew 0.19.29 was bumped on a working branch (8e9f3486); `origin/main` was
    then merged INTO that branch (fc88d0d1), bringing plugin/crew changes with
    it. The merge's FIRST parent is the branch - the mirror image of the CI
    merge ref, where the first parent is the base. main's own manifest commit
    (13d6fe99, the github skill) is dated after the branch's bump, so it sits
    above that bump in the date-ordered log and stops the walk at the merge.

    Confirmed against the real commits, not just reasoned about: with the
    checker pointed at a detached worktree parked on fc88d0d1, the date walk
    alone resolves the bump to fc88d0d1 itself and reports clean, while the
    first-parent walk resolves it to 8e9f3486 and reports plugin/crew dirty.
    That is the miss that shipped, and it is why `merge: published...` below is
    not the only case carrying this arm.
    """
    init(tmp)
    sh(tmp, "git", "checkout", "-q", "-b", "branch")
    manifest(tmp, "1.0.1")
    commit(tmp, "crew 1.0.1 on the working branch", 100)

    sh(tmp, "git", "checkout", "-q", "main")
    plugin_file(tmp, "crew", "v1 landed on main after the branch bumped\n")
    manifest(tmp, "1.0.0", other_version="1.0.9")
    commit(tmp, "register OTHER on main; crew still 1.0.0 here", 400)

    # Merge main INTO the branch: the branch is the first parent.
    sh(tmp, "git", "checkout", "-q", "branch")
    merge(tmp, "main", "Merge origin/main into the working branch", 500, "-X", "ours")


CASES = [
    ("linear: bump then change", s_linear_stale, 1),
    ("linear: change then bump", s_linear_clean, 0),
    ("merge: main's manifest commit is dated between bump and merge",
     s_merge_interleaved, 1),
    ("merge: the merge is HEAD and is where the version first lands",
     s_merge_at_head, 0),
    ("merge: published, changed with no bump, then an unrelated merge",
     s_published_then_changed_then_merge, 1),
    ("merge: origin/main merged INTO the branch (the real 0.19.29 shape)",
     s_main_merged_into_branch, 1),
    ("CI pull_request merge ref: the PR bumps then changes", s_pr_merge_ref, 1),
]


# ------------------------------------------------- --pending-bump (L-0511, REPO-03)

# main() runs every check, and a two-plugin fixture cannot satisfy the catalog,
# docs or claim checks. So each case runs the REAL main() with every check_*
# but registration and version drift replaced by a no-op: what is under test
# is main's routing of the version-drift finding, and that no other check's
# failure is routed with it.
KEPT = ("check_registration", "check_versions")


def run_main(tmp: str, *argv: str) -> tuple[int, str]:
    return compare_readers(lambda: main_fixture(tmp, *argv))


def main_fixture(tmp: str, *argv: str) -> tuple[int, str]:
    os.makedirs(os.path.join(tmp, "skills"), exist_ok=True)
    saved = {n: getattr(CHECKER, n) for n in dir(CHECKER) if n.startswith("check_")}
    old_root, old_manifest = CHECKER.ROOT, CHECKER.MARKETPLACE
    CHECKER.ROOT = tmp
    CHECKER.MARKETPLACE = os.path.join(tmp, ".claude-plugin", "marketplace.json")
    for name in saved:
        if name not in KEPT:
            setattr(CHECKER, name, lambda *a, **k: None)
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            rc = CHECKER.main(list(argv))
    finally:
        for name, fn in saved.items():
            setattr(CHECKER, name, fn)
        CHECKER.ROOT, CHECKER.MARKETPLACE = old_root, old_manifest
    return rc, out.getvalue()


def stale_on(tmp: str, branch: str | None) -> None:
    """s_linear_stale's drift, committed on `branch` (None: a detached HEAD)."""
    init(tmp)
    sh(tmp, "git", "checkout", "-q", "-b", branch or "work")
    s_linear_stale_body(tmp)
    if branch is None:
        sh(tmp, "git", "checkout", "-q", "--detach")


def s_linear_stale_body(tmp: str) -> None:
    manifest(tmp, "1.0.1")
    commit(tmp, "bump crew to 1.0.1", 100)
    plugin_file(tmp, "crew", "v1 changed after the bump\n")
    commit(tmp, "change crew after the bump", 200)


DRIFT = "has changed since version"


def s_pending_bump_reports_and_passes(tmp: str) -> str | None:
    stale_on(tmp, "L-0000-build")
    rc, out = run_main(tmp, "--pending-bump")
    if rc != 0:
        return f"rc={rc}, expected 0"
    if not any(ln.startswith("pending at land: crew: plugin/crew/") and DRIFT in ln
               for ln in out.splitlines()):
        return "no `pending at land: crew: ...` line"
    return None


def s_no_flag_still_fails(tmp: str) -> str | None:
    stale_on(tmp, "L-0000-build")
    rc, out = run_main(tmp)
    if rc != 1:
        return f"rc={rc}, expected 1"
    if "pending at land" in out or f"crew: plugin/crew/ {DRIFT}" not in out:
        return "the drift was not reported as a problem"
    return None


def s_pending_bump_ignored_on_main(tmp: str) -> str | None:
    init(tmp)
    s_linear_stale_body(tmp)
    rc, out = run_main(tmp, "--pending-bump")
    if rc != 1:
        return f"rc={rc}, expected 1 (the flag must not weaken main)"
    if "note: --pending-bump is ignored on branch main" not in out:
        return "no note: line saying the flag was ignored"
    if "pending at land" in out:
        return "drift reported as pending on main"
    return None


def s_pending_bump_detached_head(tmp: str) -> str | None:
    """A CI merge ref is a detached HEAD: not `main`, so the flag applies."""
    stale_on(tmp, None)
    rc, out = run_main(tmp, "--pending-bump")
    if rc != 0 or "pending at land: crew:" not in out:
        return f"rc={rc}, expected 0 with a pending line"
    return None


def s_pending_bump_keeps_other_failures(tmp: str) -> str | None:
    stale_on(tmp, "L-0000-build")
    plugin_file(tmp, "extra", "unregistered\n")
    rc, out = run_main(tmp, "--pending-bump")
    if rc != 1:
        return f"rc={rc}, expected 1"
    if "plugin/extra/ exists but is not registered" not in out:
        return "the registration failure was not named"
    if "pending at land: crew:" not in out:
        return "the drift was not reported as pending"
    return None


def s_spawn_count(tmp: str) -> str | None:
    """Other never bumps, so both walks must reach the initial manifest."""
    init(tmp)
    counts = []
    for index in range(1, 60):
        manifest(tmp, f"1.0.{index}")
        commit(tmp, "bump crew", index * STEP)
        if index in (29, 59):
            assert not run_check(tmp, counts)
    if max(counts) > 10 or abs(counts[0] - counts[1]) > 2:
        return f"git spawns at 30 and 60 commits: {counts}"
    print(f"       git spawns at 30 and 60 commits: {counts}")
    return None


def s_batch_dies(tmp: str) -> str | None:
    """Losing the reader after HEAD must not hide the branch's earlier bump."""
    s_main_merged_into_branch(tmp)
    expected = run_check(tmp)
    read_blob = CHECKER._batch_blob
    children = []

    def stop_after_reply(child, spec):
        result = read_blob(child, spec)
        children.append(child)
        child.kill()
        child.wait(timeout=5)
        return result

    note = io.StringIO()
    with patch.object(CHECKER, "_batch_blob", stop_after_reply), contextlib.redirect_stderr(note):
        assert check_fixture(tmp) == expected
    if len(children) != 1 or len(note.getvalue().splitlines()) != 1:
        return "expected one batch and one fallback note"
    return None


def check_gap(tmp: str, missing: bool) -> None:
    """The change before the gap must fall outside the diff window."""
    init(tmp)
    plugin_file(tmp, "crew", "changed before gap\n")
    path = os.path.join(tmp, ".claude-plugin", "marketplace.json")
    if missing:
        os.unlink(path)
    else:
        with open(path, "w", encoding="utf-8", errors="strict", newline="\n") as handle:
            handle.write("not JSON")
    commit(tmp, "break manifest", 100)
    manifest(tmp, "1.0.0")
    commit(tmp, "restore manifest", 200)
    assert not run_check(tmp)


def s_gaps(tmp: str) -> None:
    """A missing reply has no body. Bound a mistaken read of it."""
    for kind in ("malformed", "missing"):
        repo = os.path.join(tmp, kind)
        os.mkdir(repo)
        subprocess.run([sys.executable, __file__, "--gap", repo, kind],
                       check=True, timeout=30)


MAIN_CASES = [
    ("git spawns stay flat from 30 to 60 commits", s_spawn_count),
    ("cat-file dies after the first reply", s_batch_dies),
    ("malformed and missing manifests stop the walk", s_gaps),
    ("--pending-bump: drift is pending at land, exit 0", s_pending_bump_reports_and_passes),
    ("no flag: the same drift still fails", s_no_flag_still_fails),
    ("--pending-bump on branch main: ignored, drift fails", s_pending_bump_ignored_on_main),
    ("--pending-bump on a detached HEAD (CI merge ref) applies", s_pending_bump_detached_head),
    ("--pending-bump keeps every other failure", s_pending_bump_keeps_other_failures),
]


def main() -> int:
    passed = failed = 0
    for name, build in MAIN_CASES:
        with tempfile.TemporaryDirectory() as tmp:
            try:
                why = build(tmp)
            except Exception as exc:  # a crash is a failure of that case, never a pass
                why = f"raised {type(exc).__name__}: {exc}"
        if why is None:
            passed += 1
            print(f"  ok   {name}")
        else:
            failed += 1
            print(f"  FAIL {name}: {why}")
    for name, build, expected in CASES:
        with tempfile.TemporaryDirectory() as tmp:
            build(tmp)
            problems = run_check(tmp)
        ok = len(problems) == expected
        if ok and expected:
            ok = any("plugin/crew" in p for p in problems)
        if ok:
            passed += 1
            print(f"  ok   {name}")
        else:
            failed += 1
            print(f"  FAIL {name}")
            print(f"       expected {expected} problem(s), got {len(problems)}")
            for problem in problems:
                print(f"       says: {problem}")
    print(f"\n{passed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--gap"]:
        check_gap(sys.argv[2], sys.argv[3] == "missing")
        sys.exit(0)
    sys.exit(main())
