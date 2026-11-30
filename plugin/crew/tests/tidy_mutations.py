"""Post-merge tidy mutations (owner rule 2026-11-30), in `sabotage.py`'s tuple shape.

Each puts back one way `crew_tidy.py` could delete a branch or a worktree it
must not, and names the must-not-delete case in `test_crew_tidy.py` that has
to go red.

NOT wired into `sabotage.py`'s MUTATIONS: `sabotage*.py` is review harness
(`scripts/check-tooling-pr.py` `HARNESS`), so wiring it in lands with a harness
change of its own (as `worktrees_mutations.py` does). Run it alone:

    cd plugin/crew/tests && python3 -c "import sabotage, tidy_mutations as m; \
        sabotage.MUTATIONS = m.TIDY_MUTATIONS; raise SystemExit(sabotage.main())"
"""
import os

CREW = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TIDY = os.path.join(CREW, "hooks", "scripts", "crew_tidy.py")
_T = "tests/test_crew_tidy.py::"

TIDY_MUTATIONS = (
    ("tidy: the base branch is not protected", TIDY,
     "    if branch in protected:\n",
     "    if False:\n",
     _T + "test_the_base_branch_is_never_deleted"),
    ("tidy: a merge not on the base still tidies", TIDY,
     "    if not landed:\n",
     "    if False:\n",
     _T + "test_a_merge_not_on_the_base_deletes_nothing"),
    ("tidy: a head outside the merge still tidies", TIDY,
     "    if not inside:\n        return stop(",
     "    if False:\n        return stop(",
     _T + "test_a_head_the_merge_did_not_bring_deletes_nothing"),
    ("tidy: a failed fetch reads as landed", TIDY,
     "    if code != 0:\n        return stop(\"could-not-tell\"",
     "    if False:\n        return stop(\"could-not-tell\"",
     _T + "test_a_failed_fetch_is_could_not_tell_and_deletes_nothing"),
    ("tidy: a local branch with commits past the merge is deleted", TIDY,
     "    if not inside:\n        return _step(\"local-branch\", \"refused\"",
     "    if False:\n        return _step(\"local-branch\", \"refused\"",
     _T + "test_unmerged_local_commit_keeps_worktree_and_branches"),
    ("tidy: a branch still checked out is deleted", TIDY,
     "    if holders:\n",
     "    if False:\n",
     _T + "test_branch_checked_out_in_the_main_checkout_is_kept"),
    ("tidy: the checkout it runs in is removable", TIDY,
     "    if norm in here:\n",
     "    if False:\n",
     _T + "test_running_inside_the_worktree_refuses_its_removal"),
    ("tidy: a dirty worktree is removed", TIDY,
     "    if not row[\"removable\"]:\n",
     "    if False:\n",
     _T + "test_dirty_worktree_is_kept_and_so_is_its_branch"),
    ("tidy: a remote branch that moved is deleted", TIDY,
     "    if not inside:\n        return _step(\"remote-branch\", \"refused\"",
     "    if False:\n        return _step(\"remote-branch\", \"refused\"",
     _T + "test_unmerged_remote_commit_keeps_the_remote_branch"),
    ("tidy: dry-run deletes", TIDY,
     "    if dry_run:\n        return _step(\"remote-branch\", \"would\"",
     "    if False:\n        return _step(\"remote-branch\", \"would\"",
     _T + "test_dry_run_changes_nothing"),
)
