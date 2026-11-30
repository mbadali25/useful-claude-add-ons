"""Post-merge tidy: close the item, remove the worktree, delete the branch (owner, 2026-11-30).

    python3 crew_tidy.py --branch <name> --head <sha> --merged <sha>
                         [--ticket <id>] [--remote origin] [--base <branch>]
                         [--root .] [--dry-run] [--json]

THE RULE. "We should be tidying up as we go. Once we merge a branch, we can
close an item, and we can delete the branch." `/crew:done`'s landing section
runs this after a PR is merged: `--head` is the PR head the merge took
(`gh pr merge --match-head-commit`), `--merged` the merge commit.

FIVE STEPS, EACH REPORTED. One `tidy: <step>: <state> - <detail>` line each,
never a silent one:

1. `tracker`  - `crew_tracker.move --to done`: files and obsidian move here;
                Jira and SDP are `delegated`, with the `/crew:jira-sync <id>
                --push --to done` command to run (MCP only). No `--ticket` is a
                reported `skipped`.
2. `merge`    - fetch `<remote>/<base>` and prove the merge landed: `--merged`
                is on the fetched base and `--head` is inside `--merged`. A
                failed fetch is `could-not-tell`; either way nothing below runs.
3. `worktree` - the one worktree that has the branch checked out, removed with
                `git worktree remove` (never `--force`) only when crew_worktrees'
                own classification calls it removable: clean, no untracked
                files, no commit any remote lacks, on the base. Never the main
                checkout and never the checkout this runs in.
4. `local-branch`  - `git branch -d` (never `-D`), only when the branch's tip
                is inside `--head` and no worktree still has it checked out.
5. `remote-branch` - `git push --force-with-lease=<ref>:<tip> <remote> :<ref>`,
                only when the remote tip read live (`ls-remote`) is inside
                `--head`; the lease refuses a branch that moved after the read.
                Absent is `already-gone` (GitHub's auto-delete).

NEVER DELETED: the base, `main`, `master`, `HEAD` or the remote's default
branch (`protected`, refused before anything runs); a branch with any commit
the merge did not bring; a branch checked out anywhere but the worktree this
removes; anything when the merge cannot be proven. States: `done`, `would`
(--dry-run), `ok`, `already-gone`, `none`, `skipped`, `delegated`, `refused`,
`failed`, `could-not-tell`. Exit 0 when nothing was refused, failed or
could not tell; 1 otherwise; 2 for a usage error.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import crew_common  # noqa: E402  pylint: disable=wrong-import-position
import crew_worktrees  # noqa: E402  pylint: disable=wrong-import-position

STEPS = ("tracker", "merge", "worktree", "local-branch", "remote-branch")
PROTECTED = ("main", "master", "HEAD")
BAD = ("refused", "failed", "could-not-tell")
_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,199}$")
_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
GIT_TIMEOUT = 120


class UsageError(ValueError):
    """Bad arguments: exit 2, nothing run."""


def _git(cwd, *args):
    """(code, stdout, stderr); code None when git could not run."""
    try:
        done = subprocess.run([crew_common.require_tool("git"), "-C", str(cwd)] + list(args),
                              capture_output=True, text=True, check=False, timeout=GIT_TIMEOUT,
                              stdin=subprocess.DEVNULL,
                              env=dict(os.environ, GIT_TERMINAL_PROMPT="0"))
    except (OSError, subprocess.SubprocessError) as exc:
        return None, "", f"{type(exc).__name__}: {exc}"
    return done.returncode, done.stdout.strip(), done.stderr.strip()


def _ancestor(cwd, older, newer):
    """True, False, or None (could not tell) for `older` inside `newer`."""
    code = _git(cwd, "merge-base", "--is-ancestor", older, newer)[0]
    return True if code == 0 else False if code == 1 else None


def check_branch(name):
    if (not isinstance(name, str) or not _BRANCH_RE.match(name) or ".." in name
            or "//" in name or name.endswith(("/", ".lock", "."))):
        raise UsageError(f"--branch {name!r} is not a plain branch name")
    return name


def check_sha(value, flag):
    if not isinstance(value, str) or not _SHA_RE.match(value):
        raise UsageError(f"{flag} {value!r} is not a commit sha")
    return value


def _step(step, state, detail):
    return {"step": step, "state": state, "detail": detail}


def _default_branch(root, remote):
    code, out, _ = _git(root, "symbolic-ref", "-q", f"refs/remotes/{remote}/HEAD")
    prefix = f"refs/remotes/{remote}/"
    if code == 0 and out.startswith(prefix):
        return out[len(prefix):]
    return None


def tracker_step(root, ticket, dry_run):
    if not ticket:
        return _step("tracker", "skipped", "no --ticket given; move the ticket to done by hand")
    if dry_run:
        return _step("tracker", "would", f"crew_tracker.py move --ticket {ticket} --to done")
    import crew_tracker  # pylint: disable=import-outside-toplevel
    try:
        report = crew_tracker.move(root, ticket, "done")
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        return _step("tracker", "failed", f"crew_tracker move raised {type(exc).__name__}: {exc}")
    lines = []
    for result in report["results"]:
        line = crew_tracker._line(result)  # pylint: disable=protected-access
        if result.get("target"):
            line += f" (jira target: {result['target']})"
        lines.append(line)
    code = crew_tracker.exit_code(report)
    state = {0: "done", 3: "delegated"}.get(code, "failed")
    return _step("tracker", state, "; ".join(lines) or "no tracker result")


def tidy(root, branch, head, merged, ticket=None, remote="origin", base=None, dry_run=False):  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-locals,too-many-return-statements,too-many-branches,too-many-statements
    """{"steps": [...], "refused": <why or None>}. Never raises for git."""
    check_branch(branch)
    check_sha(head, "--head")
    check_sha(merged, "--merged")
    if not _NAME_RE.match(remote or ""):
        raise UsageError(f"--remote {remote!r} is not a plain remote name")
    root = os.path.abspath(root)
    steps = [tracker_step(root, ticket, dry_run)]

    def stop(state, why):
        steps.append(_step("merge", state, why))
        for rest in STEPS[2:]:
            steps.append(_step(rest, "skipped", "nothing is deleted: " + why))
        return {"steps": steps, "refused": why}

    default = _default_branch(root, remote)
    base = base or default or "main"
    check_branch(base)
    protected = set(PROTECTED) | {base} | ({default} if default else set())
    if branch in protected:
        return stop("refused", f"{branch} is protected (the base, main, master, HEAD or "
                               f"{remote}'s default branch)")
    base_ref = f"refs/remotes/{remote}/{base}"
    code, _, err = _git(root, "fetch", "--quiet", remote, f"+refs/heads/{base}:{base_ref}")
    if code != 0:
        return stop("could-not-tell", f"git fetch {remote} {base} failed: {err or code}")
    landed, inside = _ancestor(root, merged, base_ref), _ancestor(root, head, merged)
    if landed is None or inside is None:
        return stop("could-not-tell", f"git could not compare {merged[:12]} with {base_ref} "
                                      f"or {head[:12]} with it")
    if not landed:
        return stop("refused", f"{merged[:12]} is not on {remote}/{base}: the merge has not landed")
    if not inside:
        return stop("refused", f"head {head[:12]} is not inside merge {merged[:12]}: not the "
                               "branch that merge took")
    steps.append(_step("merge", "ok", f"{merged[:12]} is on {remote}/{base} and carries "
                                      f"head {head[:12]}"))

    found = crew_worktrees.records(root)
    if not found:
        why = "git could not list worktrees"
        for rest in STEPS[2:4]:
            steps.append(_step(rest, "could-not-tell", why))
    else:
        main = found[0]["path"]
        here = {crew_worktrees._norm(p) for p in (  # pylint: disable=protected-access
            _git(root, "rev-parse", "--show-toplevel")[1], _git(os.getcwd(), "rev-parse",
                                                               "--show-toplevel")[1]) if p}
        wt_step = _worktree_step(root, found, main, here, branch, base_ref, dry_run)
        steps.append(wt_step)
        steps.append(_local_step(root, main, branch, head, dry_run,
                                 wt_step.get("path") if wt_step["state"] == "would" else None))
    steps.append(_remote_step(root, remote, branch, head, dry_run))
    return {"steps": steps, "refused": None}


def _worktree_step(root, found, main, here, branch, base_ref, dry_run):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    target = next((r for r in found if r["branch"] == branch), None)
    if target is None:
        return _step("worktree", "none", f"no worktree has {branch} checked out")
    norm = crew_worktrees._norm(target["path"])  # pylint: disable=protected-access
    if norm == crew_worktrees._norm(main):  # pylint: disable=protected-access
        return _step("worktree", "refused", f"{branch} is checked out in the main checkout "
                                            f"{target['path']}; switch it away by hand")
    if norm in here:
        return _step("worktree", "refused", f"this command runs in {target['path']}; run it "
                                            "from the main checkout")
    try:
        std_dir = crew_worktrees.resolve(root).get("dir")
    except (OSError, ValueError, RuntimeError, AttributeError):
        std_dir = None
    row = crew_worktrees.classify(target, main, std_dir, base_ref, days=0)
    if not row["removable"]:
        return _step("worktree", "refused", f"{target['path']} kept: " + "; ".join(row["why"]))
    if dry_run:
        return dict(_step("worktree", "would", f"git worktree remove {target['path']}"),
                    path=target["path"])
    code, _, err = _git(main, "worktree", "remove", target["path"])
    if code != 0:
        return _step("worktree", "failed", f"git worktree remove (no --force) failed: {err}")
    return _step("worktree", "done", f"removed {target['path']}")


def _local_step(root, main, branch, head, dry_run, removing=None):  # pylint: disable=too-many-arguments,too-many-positional-arguments,too-many-return-statements
    ref = f"refs/heads/{branch}"
    code, tip, err = _git(root, "rev-parse", "-q", "--verify", ref + "^{commit}")
    if code == 1 or (code not in (0, None) and not tip):
        return _step("local-branch", "already-gone", f"no local {branch}")
    if code != 0:
        return _step("local-branch", "could-not-tell", f"git rev-parse {ref} failed: {err}")
    inside = _ancestor(root, tip, head)
    if inside is None:
        return _step("local-branch", "could-not-tell", f"git could not compare {tip[:12]} "
                                                       f"with head {head[:12]}")
    if not inside:
        return _step("local-branch", "refused", f"{branch} at {tip[:12]} has commits not in the "
                                                f"merge (head {head[:12]})")
    gone = crew_worktrees._norm(removing) if removing else None  # pylint: disable=protected-access
    holders = [r["path"] for r in crew_worktrees.records(root) or [] if r["branch"] == branch
               and crew_worktrees._norm(r["path"]) != gone]  # pylint: disable=protected-access
    if holders:
        return _step("local-branch", "refused", f"{branch} is still checked out in "
                                                + ", ".join(holders))
    if dry_run:
        return _step("local-branch", "would", f"git branch -d {branch}")
    code, _, err = _git(main, "branch", "-d", branch)
    if code == 0:
        return _step("local-branch", "done", f"deleted {branch} (was {tip[:12]})")
    if "not fully merged" not in err:
        return _step("local-branch", "failed", f"git branch -d {branch} (never -D) failed: {err}")
    # `branch -d` judges against the upstream, or HEAD once the upstream is
    # gone (GitHub's auto-delete), and a main checkout behind the fetched base
    # reads every merged branch as unmerged. The proof above is against the
    # fetched base, so delete by compare-and-swap: only while the ref is
    # still exactly `tip`. Never `-D`.
    code, _, err2 = _git(main, "update-ref", "-d", ref, tip)
    if code != 0:
        return _step("local-branch", "failed", f"git branch -d said: {err}; update-ref -d "
                                               f"{ref} {tip[:12]} failed: {err2}")
    _git(main, "config", "--remove-section", f"branch.{branch}")
    return _step("local-branch", "done", f"deleted {branch} (was {tip[:12]}) by update-ref: "
                                         f"branch -d compared with a stale HEAD")


def _remote_step(root, remote, branch, head, dry_run):
    ref = f"refs/heads/{branch}"
    code, out, err = _git(root, "ls-remote", "--heads", remote, ref)
    if code != 0:
        return _step("remote-branch", "could-not-tell", f"git ls-remote {remote} failed: {err}")
    tips = [line.split()[0] for line in out.splitlines() if line.strip().endswith("\t" + ref)
            or line.split()[-1:] == [ref]]
    if not tips:
        return _step("remote-branch", "already-gone", f"{remote} has no {branch}")
    tip = tips[0]
    if tip != head:
        _git(root, "fetch", "--quiet", remote, ref)
    inside = True if tip == head else _ancestor(root, tip, head)
    if inside is None:
        return _step("remote-branch", "could-not-tell", f"could not compare {remote}/{branch} "
                                                        f"{tip[:12]} with head {head[:12]}")
    if not inside:
        return _step("remote-branch", "refused", f"{remote}/{branch} at {tip[:12]} has commits "
                                                 f"not in the merge (head {head[:12]})")
    if dry_run:
        return _step("remote-branch", "would", f"git push {remote} --delete {branch} "
                                               f"(lease {tip[:12]})")
    code, _, err = _git(root, "push", "--quiet", f"--force-with-lease={ref}:{tip}", remote,
                        f":{ref}")
    if code != 0:
        return _step("remote-branch", "failed", f"git push --delete {branch} failed: {err}")
    return _step("remote-branch", "done", f"deleted {remote}/{branch} (was {tip[:12]})")


def exit_for(result):
    return 1 if result["refused"] or any(s["state"] in BAD for s in result["steps"]) else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=".")
    parser.add_argument("--branch", required=True)
    parser.add_argument("--head", required=True, help="the PR head sha the merge took")
    parser.add_argument("--merged", required=True, help="the merge commit sha")
    parser.add_argument("--ticket")
    parser.add_argument("--remote", default="origin")
    parser.add_argument("--base", help="default: the remote's default branch, else main")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = tidy(args.root, args.branch, args.head, args.merged, args.ticket, args.remote,
                      args.base, args.dry_run)
    except UsageError as exc:
        sys.stderr.write(f"tidy: usage: {exc}\n")
        return 2
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for step in result["steps"]:
            print(f"tidy: {step['step']}: {step['state']} - {step['detail']}")
        print("tidy: " + ("REFUSED - " + result["refused"] if result["refused"] else
                          ("PARTLY DONE - read the refused, failed and could-not-tell lines"
                           if exit_for(result) else "done")))
    return exit_for(result)


if __name__ == "__main__":
    sys.exit(main())
