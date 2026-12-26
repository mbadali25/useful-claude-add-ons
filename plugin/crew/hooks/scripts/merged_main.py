"""Which commit of the integration branch a ticket branch has merged, and the
one rule the review bundle and the completion audit share for it (T-0100).

THE DEFECT. Both `review_patch.compute` and `completion_audit.audit` diff from
the ticket's recorded start (`scope_base.resolve`). After the ticket merges
main, that diff carries every file main changed in between: the reviewer
re-reviews work that already landed (T-0092's round-2 bundle held T-0076,
T-0089 and T-0091's files), and `/crew:done` check 3 flags those files as
outside the ticket's Touch (16 paths for T-0092, 89 for T-0075, all waived by
hand as merge artifacts).

THE RULE. Keep diffing from the recorded start, then leave out every path
whose content and mode in the working state are byte-identical to the latest
merged integration commit -- `git merge-base HEAD <ref>`, which after a merge
of `<ref>` is the merged commit, and after a second merge the newer one.
`keep(since_base, since_merged)` is that rule: a path stays when it differs
from the start AND differs from the merged commit. So a ticket edit on top of
main's edit to the same file stays, as does any edit after the merge.

`<ref>` is the ticket base branch, `scope_base.base_branch` (T-0061:
`tickets.baseBranch` in `.crew/config.json` when set, else origin/HEAD's target,
origin/main, main), read through that one helper so both consumers measure
against the same branch the scope base does. A configured branch that names no
commit is could-not-tell with T-0061's own reason, never a fall back.

It never applies -- behaviour is exactly the recorded-start diff -- when:
  * HEAD's branch IS the branch `<ref>` names, whatever its spelling or its
    remote (`_integration_branch`, full refs compared; CLDDEV-168), or its
    short name IS `<ref>` as spelled, with or without `origin/`: there
    `merge-base HEAD <ref>` is HEAD and every commit since the start is the
    ticket's own (the `scope_base.py` docstring's on-main case);
  * the merged commit is an ancestor of the start: no merge of `<ref>` past
    the start is reachable from HEAD.

COULD NOT TELL. No base branch names a commit (or the configured one does
not), HEAD is detached, HEAD may be on the branch `<ref>` names but git cannot
settle it (a tag sharing the name, a remote-tracking ref no single remote
owns, another letter case, a failed listing), or git gives no answer:
`resolve` returns `commit None`, `applies False` and a reason that starts
"could not tell". Nothing is dropped, and every line derived from it
(manifest, review-patch stderr, the prompt's bundle block, the audit verdict,
the receipt check) says so -- an unknown never reads as "nothing merged".

Corners, stated rather than special-cased: a fast-forward "merge" of main
makes HEAD the merged commit, so everything committed drops and only
working-tree edits remain (the ticket committed nothing of its own). A branch
already merged into main drops everything committed for the same reason. The
same fix landing on main and on the ticket, byte-identical, drops too. A
ticket that reverts a merged-in path to its start content is invisible here,
as it is to the recorded-start diff alone.
"""
import subprocess

import crew_common
import scope_base

UNKNOWN = "could not tell"


def _is_ancestor(root, older, newer):
    """True, False, or None when git could not answer."""
    try:
        done = subprocess.run(
            [crew_common.require_tool("git"), "merge-base", "--is-ancestor", older, newer], cwd=root,
            capture_output=True, timeout=crew_common.GIT_TIMEOUT, check=False,
            stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    return {0: True, 1: False}.get(done.returncode)


def _integration_branch(root, ref, branch):
    """`(full, None)`: the local branch HEAD carries when it is ON `ref`, as a full
    `refs/heads/<x>`; `(None, why)` when HEAD may be on it but that could not be told;
    `(None, None)` when it could not be told which branch `ref` names, yet no reading of
    it is HEAD's. `branch` is HEAD's own full ref.

    git resolves `ref`, so every spelling (`x`, `heads/x`, `refs/heads/x`, `<r>/x`,
    `remotes/<r>/x`, `refs/remotes/<r>/x`) reaches the full ref git itself uses, and a
    remote is taken off by the names `git remote` lists (a remote's name may hold `/`).
    The same rules as `crew_refresh_check.integration_branch_names`, which cannot be
    imported here: that module imports this one. Both refs must also be listed by
    `for-each-ref` letter for letter: on a case-insensitive disk git answers for
    `Develop` with `develop`'s commit, and the two would compare as different branches."""
    full = crew_common.git_out(root, "rev-parse", "--verify", "--quiet",
                               "--symbolic-full-name", ref)

    def untold(why):
        # HEAD may be on it only when HEAD's name ends the ref. A close branch never is,
        # and `crew_refresh_check.own_changes` needs the merged commit to call it landed.
        own = branch.removeprefix("refs/heads/").casefold()
        names = [name.casefold() for name in (ref, full or "")]
        if any(name == own or name.endswith("/" + own) for name in names):
            return None, why
        return None, None

    if not full:
        return untold("git resolves it to no single ref (a tag of the same name, or no branch)")
    listed = crew_common.git_out(root, "for-each-ref", "--format=%(refname)",
                                 "refs/heads", "refs/remotes")
    if listed is None:
        return untold("git could not list the branches")
    for name in (full, branch):
        if name not in listed.splitlines():
            return untold(f"{name} is not a branch git lists under that exact name")
    if full.startswith("refs/heads/"):
        return full, None
    remotes = crew_common.git_out(root, "remote")
    if remotes is None:
        return untold("git could not list the remotes")
    rest = full.removeprefix("refs/remotes/")
    owners = [name for name in remotes.split() if rest.startswith(name + "/")]
    if len(owners) != 1:
        return untold(f"{len(owners)} configured remotes match {full}, not one")
    return "refs/heads/" + rest[len(owners[0]) + 1:], None


def resolve(root, base_sha, head="HEAD"):
    """{"ref", "commit", "applies", "reason"} for the ticket that started at
    `base_sha`. `commit` is None only on could-not-tell. `head` is the commit
    whose merge of the integration ref is asked about: HEAD for a bundle of the
    working state, a reviewed head when the delta gate rebuilds the bundle that
    round read (L-0522)."""
    ref, problem = scope_base.base_branch(root)
    if problem:
        return {"ref": None, "commit": None, "applies": False,
                "reason": f"{UNKNOWN}: {problem}; nothing dropped"}
    if not ref:
        return {"ref": None, "commit": None, "applies": False,
                "reason": f"{UNKNOWN}: no integration ref (origin/HEAD, origin/main, main) "
                          "names a commit here; nothing dropped"}
    branch = crew_common.git_out(root, "symbolic-ref", "--quiet", "HEAD")
    if not branch:
        return {"ref": ref, "commit": None, "applies": False,
                "reason": f"{UNKNOWN}: HEAD is detached, so which commits since the start "
                          f"are {ref}'s cannot be told; nothing dropped"}
    integration, why = _integration_branch(root, ref, branch)
    # The ref as spelled counts too: git may resolve it past HEAD's branch (a local branch
    # named `origin/main`, `origin/master` a symbolic ref to `origin/main`).
    short = crew_common.git_out(root, "symbolic-ref", "--quiet", "--short", "HEAD")
    if short in (ref, ref.removeprefix("origin/")):
        integration, why = branch, None
    if why:
        return {"ref": ref, "commit": None, "applies": False,
                "reason": f"{UNKNOWN}: whether HEAD is on the branch {ref} names "
                          f"(tickets.baseBranch, else the default) - {why}; nothing dropped"}
    if branch == integration:
        return {"ref": ref, "commit": crew_common.git_out(root, "rev-parse", head),
                "applies": False,
                "reason": f"HEAD is on {branch.removeprefix('refs/heads/')} itself; every commit "
                          "since the start is this ticket's; nothing dropped"}
    commit = crew_common.git_out(root, "merge-base", head, ref)
    if not commit:
        return {"ref": ref, "commit": None, "applies": False,
                "reason": f"{UNKNOWN}: git merge-base {head} {ref} gave no answer; "
                          "nothing dropped"}
    before = _is_ancestor(root, commit, base_sha)
    if before is None:
        return {"ref": ref, "commit": None, "applies": False,
                "reason": f"{UNKNOWN}: git merge-base --is-ancestor {commit[:12]} "
                          f"{str(base_sha)[:12]} gave no answer; nothing dropped"}
    if before:
        return {"ref": ref, "commit": commit, "applies": False,
                "reason": f"no merge of {ref} past the ticket start {base_sha[:12]}; "
                          "nothing dropped"}
    return {"ref": ref, "commit": commit, "applies": True,
            "reason": f"merged {ref} at {commit[:12]}; paths identical to it are left out"}


def pinned(root, base_sha, commit, ref=None):
    """`resolve`'s answer with the merged commit NAMED by the caller (L-0770),
    for rebuilding a round's bundle after its reviewed head has itself merged
    into `<ref>`: `merge-base <head> <ref>` is then the head, so `resolve`
    would drop everything the round showed. The caller passes the commit that
    was the merged commit when the round ran (promote-gate's release mode
    uses `merge-base <reviewed head> <merge commit's first parent>`). The
    branch rule is not applied: the caller is not asking about HEAD. A commit
    that names nothing here, or an ancestry question git cannot answer, is
    could-not-tell (`commit None`, nothing dropped), as in `resolve`."""
    # A name git would read as an option, or one subprocess refuses (a NUL),
    # is no commit: could-not-tell, never a traceback (Codex L-0770 r1).
    usable = isinstance(commit, str) and commit and not commit.startswith("-")
    try:
        full = crew_common.git_out(root, "rev-parse", "--verify", "-q",
                                   f"{commit}^{{commit}}") if usable else None
    except ValueError:
        full = None
    if not full:
        return {"ref": ref, "commit": None, "applies": False,
                "reason": f"{UNKNOWN}: the pinned merged commit {commit!r} names no commit "
                          "here; nothing dropped"}
    if not crew_common.git_out(root, "merge-base", full, str(base_sha)):
        # A commit from unrelated history is no merge of the ticket's base
        # branch; its paths must not be dropped (Codex L-0770 r3).
        return {"ref": ref, "commit": None, "applies": False,
                "reason": f"{UNKNOWN}: the pinned merged commit {full[:12]} shares no history "
                          f"with the ticket start {str(base_sha)[:12]}; nothing dropped"}
    older = _is_ancestor(root, full, base_sha)
    if older is None:
        return {"ref": ref, "commit": None, "applies": False,
                "reason": f"{UNKNOWN}: git merge-base --is-ancestor {full[:12]} "
                          f"{str(base_sha)[:12]} gave no answer; nothing dropped"}
    if older:
        return {"ref": ref, "commit": full, "applies": False,
                "reason": f"pinned merged commit {full[:12]} is no merge past the ticket start "
                          f"{base_sha[:12]}; nothing dropped"}
    return {"ref": ref, "commit": full, "applies": True,
            "reason": f"pinned merged commit {full[:12]}; paths identical to it are left out"}


def keep(since_base, since_merged):
    """The paths of `since_base` that also differ from the merged commit:
    a path drops only when it is in the base diff AND identical to the merged
    commit (absent from `since_merged`). Sorted."""
    return sorted(set(since_base) & set(since_merged))


def bare_reason(merged):
    """`merged["reason"]` without its "could not tell: " lead and its
    "; nothing dropped" tail, for a line that states both in its own words."""
    reason = str((merged or {}).get("reason") or "")
    return reason.removeprefix(UNKNOWN + ": ").removesuffix("; nothing dropped")
