# Before landing: the unbumped build branch and the docs check's pre-landing mode

This is the repo-only explanation behind REPO-03 (`.crew/standards.md`, "Release bookkeeping for this
marketplace"). REPO-03's rule text stays short because the review files generated from it
(`REVIEW.md`, `.cursor/BUGBOT.md`) are near their 28,000-character budget. The installed plugin does
not ship this page, and nothing reads it at run time.

## The order

REPO-03 puts the version bump on the land branch, after the review receipt. The build branch carries
none: it declares the version of the `origin/main` it last merged, whatever its plugin content.

1. `/crew:implement` builds and documents the change. No bump.
2. `/crew:review` reviews it. No bump.
3. At land (`/crew:done`'s landing order): catch up with main, bump one patch past main's version,
   add a `CHANGELOG.md` line naming the new version, refresh, commit, run the gate, review again if
   the receipt reads stale, then run `/crew:done`.

`scripts/land-prep.py` does step 3's catch-up, bump, changelog line and refresh in one run, on the
reviewed branch:

```bash
python3 scripts/land-prep.py            # dry run: works in a temporary clone, changes nothing
python3 scripts/land-prep.py --apply    # moves the local branch to the prepared commits
```

It makes a merge commit of `origin/main` (never a rebase), then one landing commit. The number is one
patch above main's, or the next one no open pull request or local worktree holds;
`--set crew=2.1.0` chooses it. It resolves a conflict only in version numbers, added changelog entries
and generated text, and stops, naming the files, on any other. It runs `check-marketplace.py`,
`check-changelog.py`, `sync-updates.py --check` and the rules check, not the full gate, and it never
pushes. The new head needs its own review and green CI.

Keep the pull request a draft until then. A draft's Marketplace run passes the missing bump as pending;
a ready pull request into `main` runs the full check, which fails without the bump, by design. Push the
landing commit first, then mark it ready.

Two checks would refuse an unbumped build branch. Each has a mode that says "owed at land" instead.

## check-marketplace.py --pending-bump (L-0511)

Its version-drift check reports `<plugin>: <source>/ has changed since version <X> was set` whenever
plugin content changed without a bump. With `--pending-bump` it prints that drift as
`pending at land: ...` and exits 0 for that check alone; every other check still fails. It is ignored on
branch `main`, where drift fails. A detached HEAD (a CI merge ref) is not `main`.

Three rules in `.crew/verify.json` run it with the flag:

| Rule | What else it runs |
|---|---|
| `marketplace-manifests` (rule 0) | nothing else |
| `root-docs-registration` | `scripts/_test/self-claims.py`, `sync-updates.py --check`, `autopilot-guide.py` |
| `scripts-checks` | the `scripts/_test/` suites the Marketplace workflow runs |

CI's Marketplace job passes it on a draft pull request. A ready pull request and every push to `main`
run the full check, which is where the bump must be.

## crew_docs_check.py --pending-bump (owner decision 2026-12-01)

The docs check (`plugin/crew/hooks/scripts/crew_docs_check.py`) requires, for each marketplace entry
whose source the ticket changed, a `CHANGELOG.md` line the ticket added, under `## [Unreleased]` or
`## [<version>]`, naming the entry at the version its range ends on. That version must also move up
from the version where the range starts. The start is merged main, or the scope base; after landing,
it is main just before the landing merge. Compared with it:

- Equal: `MISSING` (no version bump), whatever the CHANGELOG says, so a line naming the old version
  can't let a forgotten bump through.
- Either end not a plain semantic version (`X.Y.Z` with optional `-pre` and `+build`; a space or a
  leading `v` does not count): `unknown`.
- Not strictly higher (a downgrade, or a pre-release below the start): `MISSING`.
- Higher, but the range is not the ticket's own: `unknown`. That is when `own_changes` falls back to
  every path since the base (it reports `told` False: a detached HEAD, no integration ref, no review
  receipt or one naming another ticket or base, a landing that is not a merge), or when HEAD is on
  the integration branch, where every commit since the base counts as the ticket's. There another
  landing's bump and its CHANGELOG line would read as this ticket's, so whose bump it is can't be
  told. The same holds for an entry that is absent (or has no version) at the start of such a range:
  another landing may have added it and its line, so the row is `unknown` ("could not tell whether
  this ticket added the entry").

These `unknown` states are strict on purpose (owner decisions 2026-12-02), and each row names its
remedy:

- On the integration branch a plugin-changing ticket cannot be closed: an unbumped change is
  `MISSING` and a bumped one `unknown`. Run `/crew:done` from the ticket branch or the close branch.
- After a squash, rebase or fast-forward landing, or with no review receipt, the landing merge is not
  found, so a post-landing close stays `unknown`. `/crew:done` runs before landing for any landing
  that is not a merge commit.
- With no integration ref (a default branch such as `master` and no `origin/HEAD`), set
  `tickets.baseBranch`. With versions that are not plain semver (`1.0`, `2026.12.01`), the row stays
  `unknown`: make them plain semver.
- A detached HEAD stays strict; check out the ticket branch or the close branch.
- HEAD on the integration branch is reported first when the range is also untold: closing from
  another branch is the fix there whatever else is unknown.
- A cause outside these says so: a misconfigured `tickets.baseBranch` says to fix it, no merge-base
  (a shallow clone or unrelated history) says to check the clone, an integration ref git cannot
  resolve to a branch says how to spell it, and git failing says "could not tell why; check that git
  runs in this work tree".

A forgotten bump cannot pass `/crew:done` where the range is told and whose bump it is can be told:
the row is `MISSING` or `unknown`, and both refuse. Two states are not covered, because the local refs
cannot tell them from "before landing": a close branch that is one commit past main (L-0753), and a
kept ticket branch or a stale `origin/<branch>` after a squash or rebase landing (`landed` False means
"not seen inside the local integration ref", not "known to be before landing").

Before review the bump does not exist yet, so the pre-review calls pass `--pending-bump`:

- `/crew:implement` step 6 and `/crew:docs <id>` run `crew_docs_check.py --pending-bump`.
- Autopilot's docs phase before the refresh and each review round calls `ticket_docs(...,
  pending_bump=True)`, and so does the attempt `crew_autopilot.py tracker --after "/crew:docs <id>"`
  records.

In that mode, on a range known to be before landing (`own_changes` reports `landed` False and a
range it told), a changed entry whose version is known to be unchanged reads `pending at land` and
does not fail. Known means non-empty, read at both ends of the range, and equal. Everything else
still blocks:

- A start version git cannot read, or a `marketplace.json` that does not parse there: `unknown`.
- An entry that is new in this change, or one with an empty version: `MISSING`.
- A bumped version with no line naming it: `MISSING`.
- Every other row (README, SECURITY.md, TODO.md, the standards export, a missing or doubted scope base).
- On a range not known to be before landing the flag changes nothing: after landing, when the landing
  merge cannot be found (`own["new"]` is None there too, so it is not taken to mean "before landing"),
  and on a detached HEAD, where `merged_main` cannot tell the range. This differs from
  check-marketplace.py, which keeps its flag on a detached HEAD (a CI merge ref); the docs check runs
  from a ticket branch, not CI.
- On the integration branch the flag is ignored (the top line says so), as check-marketplace.py
  ignores its own on `main`, so that branch never shows `pending at land`. The integration branch is
  `scope_base.base_branch`'s (`tickets.baseBranch`, else origin/HEAD's target, `origin/main`, `main`),
  as `merged_main` reads it, plus `main` itself. git resolves the ref (`rev-parse --symbolic-full-name`), so it may be
  spelled `<x>`, `origin/<x>`, `upstream/<x>`, `remotes/<remote>/<x>`, `refs/heads/<x>` or
  `refs/remotes/<remote>/<x>`, and the remote is stripped by the names `git remote` lists (a remote's
  name may contain `/`). A ref git cannot resolve, finds ambiguous (a tag sharing the name) or
  resolves to something other than a branch, or one two remotes' names both prefix, cannot be told. HEAD is on it when
  `git symbolic-ref -q HEAD` is `refs/heads/<branch>`: the full ref, so a tag also named `main` can't fool it (`rev-parse
  --abbrev-ref HEAD` prints `heads/main` there). When git can't say which branch HEAD is on, or the
  integration branch can't be told, the flag is ignored too: an unknown never turns into the
  permissive mode.

The strict calls are the ones at or after landing:

- `/crew:done` check 5 runs `crew_docs_check.py` without the flag.
- Autopilot's check after an accepted receipt, right before `/crew:done`, is strict too. An unbumped
  plugin change stops there as `docs-after-review`.

## Why the two modes

Without the pre-landing mode, every unbumped build that changes plugin content reads `CHANGELOG MISSING`
before review, and `/crew:implement` step 6 stops on it. The only ways through were an early bump, which
breaks REPO-03's order, or a temporary line naming the old version, which also hid a forgotten bump at
`/crew:done`. The pre-landing mode removes the first problem; the strict no-bump rule removes the second.

## Fragment lanes (CLDDEV-161)

A lane that leaves the version alone and adds a `changelog.d/<TICKET>.md` part naming the
plugin owes the bump and line to the landing. That row reads `updated` with or without
`--pending-bump`, `/crew:done` included, unless the range is known to have landed (the part
was then never assembled). A versionless entry counts the same way. Without such a part, the rules above apply. A part
does not count once the range sets the version.

## Batch lanes (CLDDEV-162)

Several unbumped lanes merged into one batch branch (`batch/<date>`) share one version and one
CHANGELOG entry, set by a landing commit on that branch. When a lane may close:

| Where `/crew:done` runs | Check 5's CHANGELOG row |
| --- | --- |
| The lane's own branch, batch not landed | `updated` on its `changelog.d/` part, as for any fragment lane; `MISSING` without one |
| The batch branch, not landed | `unknown`: the bump, line or part there may be another lane's |
| A close branch at `main`, batch landed | `updated` only when this lane's own part is under the batch's version, else `MISSING`; a lane built on another lane can pass falsely (first limit below) |

- Closing before the batch lands follows the rule for landings that leave no merge: close from the
  ticket branch, before landing.
- After landing, `own_changes` finds the merge that brought the batch into `main`, then this lane's
  own commits behind the review receipt's head. Checks 4 and 5 judge only the paths those commits
  changed, so another lane's workflow edit does not make SECURITY.md owed here, even when this lane
  merged the batch or that lane into itself before its review. Lanes built on each other are the
  exception (the two limits below).
- The lane's own part is an added `#### ` heading naming the ticket, or the ticket its own
  `changelog.d/<TICKET>.md` is named after, inside a `### ` entry naming the plugin at that version.
  `sync-updates.py --assemble` writes that shape. Listing the ticket in the `### ` heading, or
  mentioning it in a bullet, does not count.
- A fragment that came in through a merge never counts, before landing or after.
- **Limit: a lane built on another lane's commits.** Those commits sit on this lane's own line, so git
  does not show whose they are. This lane is judged on the other lane's paths too, and with no part of
  its own it can read `updated` on the other lane's fragment, a false pass:
  - before the batch lands, always;
  - after it lands, when the other lane was never merged there itself, or went on by squash or
    fast-forward;
  - after it lands, even though the other lane has its own merge commit there, when that lane was
    fast-forwarded to the batch (`git merge batch/<date>`) after this lane was merged, then committed
    and merged. Its first-parent line is then the batch's, and the shared commits show only behind this
    lane's merge.

  A merge commit of its own on the batch is therefore no guarantee. Before closing a lane that was
  built on another, check by eye that it has its own `changelog.d/<TICKET>.md` or `#### ` part.
- **Limit: a lane built on top of this one.** Its line contains this lane's reviewed head, exactly as
  this lane merged a second time would, so once both are on the batch its files are judged here too. Its
  workflow edit makes this ticket's SECURITY.md row `MISSING`: record the reason in `docs.json`, or
  close this lane from its own branch before the batch lands.
- Put each lane on the batch branch with a merge commit (`gh pr merge --merge`, `git merge --no-ff`).
  A lane that was fast-forwarded or squashed there cannot be told apart, and the lookup then reads as
  it did before: an ordinary landing, or (squashed) no landing merge found, which is `unknown`.
- A land branch that merged one ticket and `main` only is an ordinary landing, not a batch. One that
  merged the same ticket twice reads as a batch, because git cannot tell that from a stacked lane: the
  commits of every one of those merges are judged, and a `#### ` part naming the ticket itself is
  required for work first merged before the review.
- Before the batch lands, everything the lane's branch holds that `main` does not is judged. A lane that
  merged the batch into itself is asked about the other lanes' files there; close it after landing.
- Leave `tickets.baseBranch` on `main`. Set to the batch branch, a merged lane reads as landed there,
  in a range that sets no version, so the row stays `MISSING`.
