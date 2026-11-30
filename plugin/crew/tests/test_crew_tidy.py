"""Post-merge tidy (owner rule, 2026-11-30): "Once we merge a branch, we can
close an item, and we can delete the branch."

    python3 -m pytest plugin/crew/tests/test_crew_tidy.py -q

`crew_tidy.py` runs after a PR lands: it moves the ticket to done (Jira is
delegated to /crew:jira-sync), removes the branch's worktree, deletes the
local branch and deletes the remote branch, one reported line per step.

Every case builds a throwaway bare origin, a clone and linked worktrees under
tmp_path with HOME pointed at scratch: nothing touches a real branch.

The MUST-NOT-DELETE cases are the reason the script exists in this shape: a
branch with commits the merge did not bring, the base branch itself, a branch
checked out somewhere other than the one worktree being removed, a merge that
is not on the base, a remote branch that moved after the merge, and a fetch
that fails. `sabotage_tidy.py` reintroduces the bug behind each one.
"""
import json
import os
import subprocess
import sys

import pytest

import context  # noqa: F401  pylint: disable=unused-import
import crew_tidy

_SCRIPT = os.path.join(context._ROOT, "hooks", "scripts", "crew_tidy.py")  # pylint: disable=protected-access
B = "feat/x"


def git(cwd, *args, check=True):
    done = subprocess.run(["git", "-C", str(cwd), "-c", "user.email=t@example.com", "-c",
                           "user.name=t", "-c", "core.autocrlf=false"] + list(args),
                          capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL)
    if check and done.returncode != 0:
        raise AssertionError(f"git {args}: {done.stderr}")
    return done.stdout.strip()


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        monkeypatch.delenv(name, raising=False)
    return home


def _commit(cwd, name, text="x\n"):
    with open(os.path.join(str(cwd), name), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    git(cwd, "add", name)
    git(cwd, "commit", "-q", "-m", name)
    return git(cwd, "rev-parse", "HEAD")


class Land:  # pylint: disable=too-few-public-methods
    """origin (bare), main clone, a worktree on B, B pushed and merged --no-ff."""

    def __init__(self, tmp_path, merge=True):
        self.origin = tmp_path / "origin.git"
        git(tmp_path, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self.main = tmp_path / "main"
        git(tmp_path, "clone", "-q", str(self.origin), str(self.main))
        git(self.main, "checkout", "-q", "-b", "main")
        _commit(self.main, "base.txt")
        git(self.main, "push", "-q", "-u", "origin", "main")
        self.wt = tmp_path / "wt"
        git(self.main, "worktree", "add", "-q", "-b", B, str(self.wt), "main")
        self.head = _commit(self.wt, "feature.txt")
        git(self.wt, "push", "-q", "-u", "origin", B)
        self.merged = None
        if merge:
            self.merge()

    def merge(self):
        """What GitHub's --merge does, done on a scratch clone and pushed."""
        scratch = self.main.parent / "merger"
        git(self.main.parent, "clone", "-q", str(self.origin), str(scratch))
        git(scratch, "merge", "-q", "--no-ff", "-m", "Merge PR", f"origin/{B}")
        git(scratch, "push", "-q", "origin", "main")
        self.merged = git(scratch, "rev-parse", "HEAD")

    def run(self, *extra, branch=B, head=None, merged=None, cwd=None):
        argv = ["--root", str(cwd or self.main), f"--branch={branch}", "--head", head or self.head,
                "--merged", merged or self.merged, "--json"] + list(extra)
        return crew_tidy.main(argv)

    def local(self, branch=B):
        return git(self.main, "branch", "--list", branch)

    def remote(self, branch=B):
        return git(self.main, "ls-remote", "--heads", "origin", branch)

    def has_worktree(self):
        return str(self.wt).replace("\\", "/").lower() in git(
            self.main, "worktree", "list").replace("\\", "/").lower()


def _steps(capsys):
    out = capsys.readouterr().out
    data = json.loads(out[out.index("{"):])
    return {s["step"]: s for s in data["steps"]}, data


# --- the happy path ---------------------------------------------------------------

def test_tidy_removes_worktree_local_and_remote_branch(tmp_path, capsys):
    land = Land(tmp_path)
    assert land.run() == 0
    steps, _ = _steps(capsys)

    assert (steps["worktree"]["state"], steps["local-branch"]["state"],
            steps["remote-branch"]["state"]) == ("done", "done", "done")
    assert (land.has_worktree(), land.local(), land.remote()) == (False, "", "")


def test_every_step_reports_a_line(tmp_path, capsys):
    land = Land(tmp_path)
    assert crew_tidy.main(["--root", str(land.main), "--branch", B, "--head", land.head,
                           "--merged", land.merged]) == 0
    out = capsys.readouterr().out
    for step in ("tracker", "merge", "worktree", "local-branch", "remote-branch"):
        assert f"tidy: {step}:" in out, (step, out)


def test_already_gone_remote_is_reported_not_silent(tmp_path, capsys):
    land = Land(tmp_path)
    git(land.main, "push", "-q", "origin", "--delete", B)
    assert land.run() == 0
    steps, _ = _steps(capsys)

    assert steps["remote-branch"]["state"] == "already-gone"
    # the upstream is gone and the main checkout's main is behind origin/main, so
    # `branch -d` says "not fully merged": the proven compare-and-swap deletes it
    assert (steps["local-branch"]["state"], "update-ref" in steps["local-branch"]["detail"]) == (
        "done", True)
    assert land.local() == ""


def test_dry_run_changes_nothing(tmp_path, capsys):
    land = Land(tmp_path)
    assert land.run("--dry-run") == 0
    steps, _ = _steps(capsys)

    assert {s["state"] for s in steps.values() if s["step"] != "tracker"} <= {"would", "ok"}
    assert (land.has_worktree(), bool(land.local()), bool(land.remote())) == (True, True, True)


# --- MUST NOT DELETE ----------------------------------------------------------------

def test_unmerged_local_commit_keeps_worktree_and_branches(tmp_path, capsys):
    land = Land(tmp_path)
    _commit(land.wt, "late.txt")          # after the merge: the merge did not bring it
    assert land.run() == 1
    steps, _ = _steps(capsys)

    assert steps["local-branch"]["state"] == "refused"
    assert "not in the merge" in steps["local-branch"]["detail"]
    assert (land.has_worktree(), bool(land.local())) == (True, True)


def test_unmerged_remote_commit_keeps_the_remote_branch(tmp_path, capsys):
    land = Land(tmp_path)
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", "-b", B, str(land.origin), str(other))
    _commit(other, "pushed-late.txt")
    git(other, "push", "-q", "origin", B)
    assert land.run() == 1
    steps, _ = _steps(capsys)

    assert steps["remote-branch"]["state"] == "refused"
    assert land.remote() != ""


@pytest.mark.parametrize("branch", ["main", "master", "HEAD"])
def test_the_base_branch_is_never_deleted(tmp_path, capsys, branch):
    land = Land(tmp_path)
    assert land.run(branch=branch) == 1
    steps, data = _steps(capsys)

    assert data["refused"] and "protected" in data["refused"]
    assert all(s["state"] in ("refused", "skipped") for s in steps.values()
               if s["step"] not in ("tracker",))
    assert git(land.main, "ls-remote", "--heads", "origin", "main") != ""


def test_branch_checked_out_in_the_main_checkout_is_kept(tmp_path, capsys):
    land = Land(tmp_path)
    git(land.main, "worktree", "remove", str(land.wt))
    git(land.main, "checkout", "-q", B)
    assert land.run() == 1
    steps, _ = _steps(capsys)

    assert steps["local-branch"]["state"] == "refused"
    assert "checked out" in steps["local-branch"]["detail"]
    assert land.local() != ""


def test_running_inside_the_worktree_refuses_its_removal(tmp_path, capsys):
    land = Land(tmp_path)
    assert land.run(cwd=land.wt) == 1
    steps, _ = _steps(capsys)

    assert steps["worktree"]["state"] == "refused"
    assert (land.has_worktree(), bool(land.local())) == (True, True)


def test_dirty_worktree_is_kept_and_so_is_its_branch(tmp_path, capsys):
    land = Land(tmp_path)
    (land.wt / "scratch.txt").write_text("wip\n", encoding="utf-8")
    assert land.run() == 1
    steps, _ = _steps(capsys)

    assert (steps["worktree"]["state"], steps["local-branch"]["state"]) == ("refused", "refused")
    assert (land.wt / "scratch.txt").exists() and land.local() != ""


def test_a_merge_not_on_the_base_deletes_nothing(tmp_path, capsys):
    land = Land(tmp_path, merge=False)
    assert land.run(merged=land.head) == 1
    steps, data = _steps(capsys)

    assert steps["merge"]["state"] == "refused" and data["refused"]
    assert (land.has_worktree(), bool(land.local()), bool(land.remote())) == (True, True, True)


def test_a_head_the_merge_did_not_bring_deletes_nothing(tmp_path, capsys):
    land = Land(tmp_path)
    stray = _commit(land.main, "unrelated.txt")
    assert land.run(head=stray) == 1
    _steps(capsys)

    assert (land.has_worktree(), bool(land.local()), bool(land.remote())) == (True, True, True)


def test_a_failed_fetch_is_could_not_tell_and_deletes_nothing(tmp_path, capsys):
    land = Land(tmp_path)
    git(land.main, "fetch", "-q", "origin")   # the merge is known here: only the fetch fails
    git(land.main, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    assert land.run() == 1
    steps, _ = _steps(capsys)

    assert steps["merge"]["state"] == "could-not-tell"
    assert (land.has_worktree(), bool(land.local())) == (True, True)


@pytest.mark.parametrize("bad", ["-rf", "a..b", "x y", "", "refs/heads/../main"])
def test_a_branch_name_that_is_not_plain_is_usage(tmp_path, bad):
    land = Land(tmp_path)
    assert land.run(branch=bad) == 2
    assert land.local() != ""


# --- the tracker -------------------------------------------------------------------

def test_jira_tracker_is_delegated_and_said(tmp_path, capsys):
    land = Land(tmp_path)
    (land.main / ".crew").mkdir()
    (land.main / ".crew" / "config.json").write_text(json.dumps({"tracker": "jira"}),
                                                     encoding="utf-8")
    land.run("--ticket", "ABC-12")
    steps, _ = _steps(capsys)

    assert steps["tracker"]["state"] == "delegated"
    assert "/crew:jira-sync ABC-12 --push --to done" in steps["tracker"]["detail"]


def test_no_ticket_is_a_reported_skip(tmp_path, capsys):
    land = Land(tmp_path)
    land.run()
    steps, _ = _steps(capsys)

    assert steps["tracker"]["state"] == "skipped"
    assert "no --ticket" in steps["tracker"]["detail"]


def test_cli_runs_as_a_script(tmp_path):
    land = Land(tmp_path)
    done = subprocess.run([sys.executable, _SCRIPT, "--root", str(land.main), "--branch", B,
                           "--head", land.head, "--merged", land.merged, "--dry-run"],
                          capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    assert "tidy: remote-branch: would" in done.stdout
