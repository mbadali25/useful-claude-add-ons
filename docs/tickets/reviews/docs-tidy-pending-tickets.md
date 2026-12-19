# Review evidence - docs-tidy-pending-tickets

PR #819, branch `docs/tidy-pending-tickets`. **There is no Jira ticket for this PR.** The name above
is the branch label, used as the `/crew:review` ledger id. It is not a ticket id. Written by hand on
2026-11-30 because the tool that writes these records (PR #820) has not merged. Nothing was posted to
Jira, and nothing was approved or merged on GitHub.

## Round 1 - Codex - FINDINGS

- reviewer: Codex `gpt-6.2-sol` (family gpt), run by `/crew:review` (crew 1.3.200). Probe: ok.
- independence: a different family from the Claude author. crew read the author family from config
  (`claude (config)`), not from a recorded dispatch; the commit's co-author trailer was not used.
- reviewed sha: `083b13f6f039b28eaaa9e920821895c3d16f1110`
- base: `7725446a0c8c8b6c7cb1a3461517b9e08028cb31` (12 files, working tree clean)
- bundle sha256: `20a58683394f35d9da67c61e89ce001f86a80da6d1944fec0bab2a8ce49e5271`
- verdict: FINDINGS (0 BLOCK, 2 FIX, 1 NIT), round 1 of 3, recorded 2026-11-30T21:44:14Z
- verify gate: **UNVERIFIED**. The gate said `UNTRUSTED, not run - nothing was verified`. No trust
  command was run. The review used `--allow-unverified`, the route its own refusal message gives, and
  `review.json` records the override.
- specialists: none required (`verification map read; no rule matched`)
- disposition: open. The reviewer did not change the author's content. The owner or author decides.

Findings, verbatim:

```
FIX|pending-tickets.md:51|The queue still marks R-11, R-12, R-14, R-50, R-51, R-52, R-53, R-71, R-73, R-C5 and R-C7 blocked and omits them from Ready now even though every listed prerequisite is marked done|Compare each row's Depends column with the prerequisite rows' done statuses, then check the Ready now table
FIX|pending-tickets.md:62|Partially blocked rows still name completed tickets as open blockers, obscuring what must land next|Compare R-22's blocker list with R-20's done status and R-21's READY status
NIT|.work/review/docs-tidy-pending-tickets--9l4q8ylq/prompt.txt:1|No ticket spec or plan was supplied, so the review used the diff alone and could not check ticket-specific acceptance criteria|Read the Spec and Plan sections of the review prompt and confirm both are marked MISSING
```

| Finding | Checked by the wrapper | What was done |
|---|---|---|
| FIX `pending-tickets.md:51` | Confirmed by comparing each row's Depends column with the done rows. All 11 named rows have every dependency marked done. Codex missed R-P1 (line 104), which is in the same state. | Open, not fixed |
| FIX `pending-tickets.md:62` | Confirmed: R-22 still lists R-20, which is done; only R-21 is open. R-D3, R-D4, R-M3, R-35, R-A6, R-A7 and R-60 also still list at least one done ticket. | Open, not fixed |
| NIT, no spec or plan | Expected: this PR has no ticket, so it has no spec or plan. | No action |

R-31, R-32, R-34, R-41 and R-82 are also listed as blocked although every dependency in their row is
done. Their dependencies were already done before this PR. The PR deliberately leaves R-32, R-34
and R-35 as they were.

Kimi and Claude Opus 5.5 did not review. They were fallbacks, and Codex completed its round.

## Fact checks - not an independent review

Run by the wrapper agent, Claude Opus 5.5, which is the **same family** as the author.

- **GitHub, verified:** all 10 PRs (#796, #800, #801, #802, #803, #804, #808, #809, #811, #812) are
  merged. Each merge date (UTC) and merge commit matches its ticket file. #798, #806 and #807 are
  merged and #810 is open, as the PR description says.
- **Jira, UNVERIFIED:** the Jira connector refused the cloudId supplied for this review:
  `isn't explicitly granted by the user`. No other site or connector was tried. The 10 Complete
  statuses were not checked. In `R-20.md`, no row was checked against the CLDDEV-27 comments, so the
  models, verdicts, finding counts, summaries and comment ids are unconfirmed, and so is which sha
  each comment names.
- **`R-20.md` against git and GitHub, verified:** every sha in it exists. The five code-round heads
  are PR #808 commits, in order. The commits after rounds 1 to 4 are titled as the fixes for those
  rounds. The spec baselines are merge commits that are ancestors of PR #808's head. That head is
  `b3aac780f`, and GitHub shows 30 passing checks on PR #808.
- **Public repo:** a pattern search of the added lines for email addresses, Atlassian hosts, local
  paths, IP addresses, AWS ids, key or token formats, and the words "password" and "token" found
  nothing. A pattern search cannot rule out every kind of sensitive content. Main already names
  CLDDEV ids in four files. `R-20.md` describes guard gaps found in review. From its text, they were
  found before the merge, but that was not checked against Jira.
- **PR #820 (head `8f206ac9f`):** its writer was run on a scratch copy of `R-20.md`. It kept the
  existing text and appended its block, and writing the same round again changed nothing. However,
  setting a disposition on rounds 1 and 5 failed with `has no round <n>`, because the hand-written
  rows have no round markers. A generated round 1 would sit beside the hand-written round 1, and the
  file would not get the generated "Do not edit by hand" header. So the file will not be overwritten,
  but it can end up with two entries for the same round number. This record has no markers either,
  so the same applies to it.

## State when reviewed

- Main was `91973fee4` (#817). A trial merge of the PR with main had no conflicts. GitHub reported
  the PR as mergeable but behind main. Main was not merged into the branch.
- CI on `083b13f6f`: no failures. Every check passed or was skipped; the three skipped are
  `crew-windows-default`, `crew-windows-slow` and `crew-windows-wallclock`. Committing this file
  moves the head, so CI must be read again there. This file was added after the review, so Codex
  did not review it.
