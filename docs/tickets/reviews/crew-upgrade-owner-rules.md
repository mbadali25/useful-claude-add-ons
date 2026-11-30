# Review evidence: crew-upgrade-owner-rules (crew 1.3.211)

Branch `feat/crew-upgrade-owner-rules`, base `7725446a0c8c8b6c7cb1a3461517b9e08028cb31` (origin/main).
Format: `docs/tickets/reviews/README.md`. Reviewer order asked for: Codex `gpt-6.2-sol`, then Kimi,
then Claude Opus 5.5. Author: Claude (`AUTHOR=claude (config)`: read from config, no dispatch recorded).
`/crew:review` `ELIGIBLE=codex kimi`; Claude is the author's family, so it is not an independent reviewer here.
No Jira ticket exists for this change (none was named), so there is no Jira comment to link; this file is
the only record.

Verify gate for every round: UNVERIFIED. The local gate printed `UNTRUSTED, not run` (this machine has
not approved the repo's verify map), and `verify-gate.yml` runs on push only for `L-*`, `T-*` and `W-*`
branches; a manual dispatch was refused with HTTP 403. The rounds ran with `--allow-unverified`, which
`review.json` records. The matched verify rules were run by hand instead (see the PR body).

## Round 1 - Codex (gpt-6.2-sol)

- Reviewed sha: `ddafa165f7506b4ea7b05c3458a3cf1244eca974` (bundle `9c4e6981875b`)
- Verdict: FINDINGS - 0 BLOCK, 13 FIX, 1 NIT (round 1 of 3)
- Jira comment: none (no ticket)

| # | Finding (model) | Severity | Disposition |
|---|---|---|---|
| 1 | Apply writes the review README after CLAUDE.md was classified unknown (gpt-6.2-sol) | FIX | Fixed: every output is planned first; any `unknown` writes nothing. `test_malformed_claude_md_writes_nothing_at_all` |
| 2 | An unreadable README is reported as missing (gpt-6.2-sol) | FIX | Fixed: own lstat-first reader; a directory or unreadable file is `unknown`. `test_unreadable_readme_is_unknown_not_missing` |
| 3 | The marker substring anywhere on line 1 lets a hand-written README be overwritten (gpt-6.2-sol) | FIX | Fixed: line 1 must start with `<!-- crew-owner-rules:generated`. `test_marker_word_mid_first_line_keeps_readme_hand_written` |
| 4 | Unicode line separators split lines, so a quoted marker can read as a marker (gpt-6.2-sol) | FIX | Fixed: `split_lines` splits on `\n` only. `test_unicode_line_separator_is_not_a_line_break` |
| 5 | The begin prefix accepts misspelt or truncated markers (gpt-6.2-sol) | FIX | Fixed: `BEGIN_RE` and an exact END; any other `<!-- crew-owner-rules:` line is `unknown`. `test_near_miss_marker_is_unknown` (4 cases) |
| 6 | An edit saved between read and replace is lost (gpt-6.2-sol) | FIX | Fixed: the file is re-read before replace and refused if changed. `test_file_changed_after_read_is_not_overwritten`. Residual: the window between that re-read and `os.replace` |
| 7 | A failed replace leaves a temp file and hides what was already written (gpt-6.2-sol) | FIX | Fixed: temp removed on failure; the failure is `unknown` and earlier writes are still listed. `test_failed_replace_cleans_up_and_reports_what_was_written` |
| 8 | Replacing drops the original permission bits (gpt-6.2-sol) | FIX | Fixed: the mode is copied to the temp file. `test_existing_file_keeps_its_mode` (POSIX; skipped on this Windows host) |
| 9 | Reading CLAUDE.md can block on a FIFO (gpt-6.2-sol) | FIX | Fixed: lstat type check before open. `test_fifo_is_refused_without_blocking` (POSIX; skipped here). Symlinks are refused too (`test_symlinked_claude_md_is_refused`) |
| 10 | `git diff -- <path>` is empty for a newly created file (gpt-6.2-sol) | FIX | Fixed in `commands/upgrade.md`: `git status --short` first, and the file itself when it is untracked |
| 11 | The build branch carries a release bump before review, against REPO-03 (gpt-6.2-sol) | FIX | Declined: the owner reserved crew 1.3.211 for this branch and asked for the bump in this PR |
| 12 | No verify rule maps the installer or its tests (gpt-6.2-sol) | FIX | Fixed: `crew-owner-rules` rule in `.crew/verify.json` with its `docs/crew/verify-rationale.md` section |
| 13 | The malformed-marker test allowed a partial write (gpt-6.2-sol) | FIX | Fixed with #1: the test now asserts the README is absent |
| 14 | The crew-graph `SKILL.md` and `reconcile.md` still call the command removed (gpt-6.2-sol) | NIT | Fixed: both now say what `/crew:upgrade` does since 1.3.211 |

Found while fixing (not raised by the reviewer): `validate-prompts.py` read the marker `crew:owner-rules` as
a crew command reference, so the markers were renamed `crew-owner-rules:` and this repo's block re-applied.

## Round 2 - Codex (gpt-6.2-sol)

- Reviewed sha: `fe44aa94893d593f4cdae5b2b83420d983ee6ef8` (bundle `345463fead27`)
- Verdict: FINDINGS - 0 BLOCK, 7 FIX, 2 NIT (round 2 of 3)
- Jira comment: none (no ticket)

| # | Finding (model) | Severity | Disposition |
|---|---|---|---|
| 1 | A marker pair inside a fenced Markdown example is taken as the installed block (gpt-6.2-sol) | FIX | Fixed: markers count only outside ``` / ~~~ fences (`unfenced`). `test_markers_inside_a_fence_are_example_text`, `test_near_miss_inside_a_fence_is_not_unknown` |
| 2 | Appending to a file that ends in an unclosed fence puts the rules inside the code block (gpt-6.2-sol) | FIX | Fixed: that is `unknown`. `test_append_into_an_unclosed_fence_is_unknown` (2 cases) |
| 3 | A near-match README header (`generated-example`) is enough to overwrite a hand-written README (gpt-6.2-sol) | FIX | Fixed: line 1 must match `README_RE`, the exact generated header. `test_readme_near_miss_header_is_hand_written` |
| 4 | An editor save between the final re-read and `os.replace` is lost (gpt-6.2-sol) | FIX | Declined as an accepted residual, now stated in the module docstring: closing it needs a lock every editor honours, and no portable API offers one. The re-read narrows the window to one atomic call |
| 5 | A directory-creation error escapes as a traceback and hides the CLAUDE.md write (gpt-6.2-sol) | FIX | Fixed: `makedirs` is inside the guarded write; the failure is `unknown` and rolls back. `test_directory_creation_failure_is_unknown_and_rolled_back` |
| 6 | Docs promise exit 4 leaves both files untouched, but a second-write failure left CLAUDE.md changed (gpt-6.2-sol) | FIX | Fixed in code, not wording: a failed write rolls back the run's earlier writes (`rolled back: <path>`; a failed rollback is named). `test_failed_second_write_rolls_back_the_first` (created and existing file) |
| 7 | `upgrade.md` has no branch for a staged (`MM`) file (gpt-6.2-sol) | FIX | Fixed: tracked files use `git diff HEAD -- <path>` (staged and unstaged together), untracked ones show the file |
| 8 | The U+2028 test held a character a viewer showed as `?` and could pass with `splitlines()` (gpt-6.2-sol) | NIT | Fixed: spelled `chr(0x2028)`, plus a direct `split_lines` assertion. Sabotage: `splitlines(keepends=True)` turns it red |
| 9 | No ticket spec or plan was supplied, so acceptance criteria could not be checked (gpt-6.2-sol) | NIT | Accepted as stated: the work came as an owner brief with no ticket; the brief's five rules are asserted in `test_block_states_the_five_owner_rules` |

Sabotage run after these fixes (each reverted): `splitlines` -> 1 red; fence tracking off -> 4 red; rollback
removed -> 3 red; README prefix check -> 1 red.
