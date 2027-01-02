---
title: Troubleshooting
guide: crew 1.0, guide 5
date: 2026-09-23
---

# Troubleshooting

Every entry below is symptom -> check -> fix, grounded in the code that ships in this repo, not in
how a hook is supposed to behave. Where a command is shown as `<crew>/hooks/scripts/...`, that is
`${CLAUDE_PLUGIN_ROOT}/hooks/scripts/...` inside a command file, or the plugin's cache directory
when you run it by hand — see the shorthand in [Memory and Obsidian](memory-and-obsidian.md).

## Stale install

**Symptom:** a command from this guide ("`/crew:status`", a new hook, a config key) does not exist,
or behaves like an older release.

- **Check the installed version against the repo.**

  ```bash
  cat ~/.claude/plugins/installed_plugins.json | grep -A3 '"crew"'
  ```

  Compare the commit or version it records against `plugin/crew/.claude-plugin/plugin.json`'s
  `version` in the marketplace clone. `claude plugin update` decides whether to re-copy a plugin by
  comparing the **declared version**, not its content — a content change that ships with no version
  bump means every already-installed copy reports "already at the latest version" forever, holding
  the old code, with nothing in the repo itself looking wrong (`CLAUDE.md`, "Stop and ask"). This
  class of bug is why `/crew:status`'s absence, or a hook that clearly predates a documented fix, is
  worth checking here before assuming the fix is wrong.

  A related, sharper case: on a `directory`-source install (a dev checkout registered as a local
  plugin path rather than pulled from a marketplace), `installed_plugins.json` can name a version
  string with **no relationship to the code that actually executes** — the tree runs whatever is on
  disk regardless of what that file says (`TODO.md`, "`installed_plugins.json` records 0.19.56 while
  0.19.63 executes"). On that install shape, trust the code over the version string.

- **Fix:**

  ```bash
  claude plugin update crew@useful-claude-add-ons
  ```

  then **restart** `claude` — a running session does not pick up a re-copied plugin. If the update
  reports "already at the latest version" and you can see the fix in the marketplace repo's `main`,
  the version was not bumped when it should have been; that is a defect to file against the plugin,
  not something a client-side retry fixes.

- **Check it worked:**

  ```
  /crew:status
  ```

  Read-only, at most 40 lines, dispatches nothing. Its `config` line names the config file it
  read: `.crew/config.json` for a repository `/crew:init` set up, ending `run /crew:migrate` only<!-- claim: crew-config-file:config.json -->
  when that file still holds a 0.20 setup, or `.crew/crew.json` once `/crew:migrate` has run; `codemap` reports `behind:
  <subsystem>` when a map's anchor and the path diff both say it is stale.

## Hook noise

Every hook crew runs, and the config key that turns its behaviour up or down. `plugin/crew/hooks/hooks.json`
registers one bash launcher per event (`crew-hook.sh`);
the launcher starts one dispatcher, `crew_hook.py <Event>`, which runs that event's scripts below at once and
combines what they print. On Windows the same bash launcher is the only registration, so no event fires twice. On every system the dispatcher runs each hook's Python directly; only `verify-gate` keeps its `.sh` wrapper, and a run that gives no decision goes to the wrapper. Set `CREW_HOOK_DIRECT=0` to go back to the `.sh` wrappers. A promotion gate that reaches its own time limit is refused (`PROMOTION BLOCKED`) in every repository: retry the call. A message that git could not tell whether `.crew/verify.json` is committed means the call passed without the promotion check: run `git status` there and repair what it names. A completion audit whose project directory is unknown (`CLAUDE_PROJECT_DIR` unset) or whose `TMPDIR` is set to something that is not a directory has no wrapper behind it, so a crash there blocks the Stop in a repo crew governs; the same goes for one with `TMPDIR` unset (the ordinary case under Git Bash) when the launcher's `CREW_HOOK_POSIX_TMP` is missing or was not rewritten to a Windows directory (`MSYS_NO_PATHCONV=1` or `MSYS2_ENV_CONV_EXCL` in the environment), since crew 1.3.147. Any other completion audit that crashes runs its wrapper, and one that times out is `UNKNOWN (guard timeout)`, a block in an armed repo, never a pass. When the
launcher or dispatcher itself fails in a repo crew governs, `PreToolUse`, `UserPromptSubmit` and `Stop` refuse
with `crew-hook: ... failing closed (armed repo)` and the cause, rather than let the call through unjudged. One exception, on `UserPromptSubmit` only: when the prompt is wholly one harness `<task-notification>` and the failing guard is `approval-hook` (the only guard on that event), a fault (a timeout, the wrapper itself dying or exiting with no decision, or the dispatcher raising) lets the notification through with a note on stderr instead of replacing it with the hook error. A crash of `approval_hook.py` is a decision (exit 2), not a fault, and still blocks. A guard's decision (exit 2), any other event, any other guard row and any prompt that is not exactly one notification still fail closed, and the bare word `approve` now starts the approval hook only at the start of the prompt, so a notification that says "approved" never waits for Python. Only the four stateless PreToolUse judges (`role-write-guard`, `cloud-guard`, `env-guard`, `scope-guard`) are run
once more after a timeout, and only when the dispatch deadline leaves room for a second timeout's cleanup; at the
defaults that is `role-write-guard` on every platform and the 15-second `cloud-guard`, `env-guard` and `scope-guard`
rows off Windows. `promote-gate`, `approval-hook`, `verify-gate` and `completion-audit` are never retried (they record
state), and a retried guard can leave a duplicate `guard.log` row. The line says `attempts=N`, so you can tell whether
a retry ran. If the guard still cannot answer, the refusal is led by `crew-hook: UNKNOWN (guard timeout, not a policy
deny)`. A guard that could not fork or allocate (a stderr line that is itself `fork: ... Resource temporarily unavailable`, `OSError: [Errno 11]`, `BlockingIOError: EAGAIN`, a bare `MemoryError`; text that merely quotes those words, such as a path, is not matched)
is led by `UNKNOWN (resource exhaustion, not a policy deny)`, and a guard's own "no usable python" refusal
by `UNKNOWN (no usable python, not a policy deny)` (only that fixed one-line refusal; a deny that quotes the words in
a path is still a deny). An `UNKNOWN` line is a refusal because crew could not tell, not because a rule said
no: retry the call, and free memory or processes if it repeats. A real deny never carries the label. Setting
`CREW_HOOK_TIMING_FILE` to a path ending `.crew-trace` records each guard's start, end and milliseconds.

| Event and script | What it does | Switch and default |
|---|---|---|
| `SessionStart`<br>`handoff-read.sh` | resets its once-per-session markers; reads back `.work/HANDOFF.md` only if the context hook did not inject it | — (always runs)<br>Default: on |
| `SessionStart`<br>`platform-sync.sh` | detects/repairs `platform.os`, `platform.wsl`, `platform.shell` and `platform.windowsHostIp` | — (always runs)<br>Default: on |
| `SessionStart` / `UserPromptSubmit` / `PostToolUse` / `SubagentStart`<br>`crew-context.sh` | injects code-map slices and vault recall, adds crew's shared rule at a session or subagent start, tracks the token budget | `context.enabled` (whole hook; injection itself has no separate switch since 1.0.0)<br>Default: `context.enabled: true` |
| `UserPromptSubmit`<br>`approval-hook.sh` | records or refuses a `/crew:approve <id>` receipt | always records; enforcement depends on `scope.mode`<br>Default: n/a |
| `PreToolUse` (`Bash`, `PowerShell`)<br>`promote-gate.sh` | the six command/production guards plus `mergeGate` | `guards.profile`, or `guards.overrides.<guard>` for `terraformApply`, `forcePush`, `adminMerge`, `mergeGate`, `cloudDestructive`, `sqlDestructive`, `prodDatabase`, `prodServer`<br>Default: `block` / `none` (the strictest tier) |
| `PreToolUse` (`Write`, `Edit`)<br>`role-write-guard.sh` | refuses a write outside the dispatched role's declared scope | `guards.overrides.roleWrites` (`block` / `report` / `off`), or `guards.profile`<br>Default: `off` |
| `PreToolUse` (`Bash`, `PowerShell`)<br>`cloud-guard.sh` | destructive `aws` / `az` commands, wrong-identity commands, and dispatches of workflows listed in `environments.workflows` — judged only when every word on the line is a plain literal or a single-quoted word; anything else asks, and is refused unattended | `guards.overrides.cloudGuard` (`block` / `report` / `off`), or `guards.profile`<br>Default: `off`<br>Workflow dispatches: `guards.overrides.deployWorkflow` |
| `PreToolUse` (`Bash`, `PowerShell`)<br>`env-guard.sh` | a command that prints the whole environment or a credential-named variable into the agent's context; a command it cannot read is could-not-tell (L-0772) | `guards.overrides.envGuard` (`block` / `report` / `off`), or `guards.profile`<br>Default: `off` |
| `PreToolUse` (`Bash`, `PowerShell`)<br>`cloud-guard.sh`, environment layer (T-0005) | a terraform apply judged by its target environment, and a destroy never applied unattended | `environments.nonProd` (repo only; globs naming non-production workspaces), `environments.prodUnattended` (both layers; true only when **both** say `true`)<br>Default: `[]`, `false` |
| `PreToolUse` (`Write`, `Edit`, `MultiEdit`, `NotebookEdit`, `Bash`, `PowerShell`)<br>`scope-guard.sh` | plan-approval + ticket scope guard | `scope.mode` (`off` / `report` / `block` / `auto`), `scope.allowCliApproval`<br>Default: `off`, `false` |
| `PreCompact`<br>`handoff-write.sh` | writes the handoff note before compaction | — (always on; the handoff path is fixed at `.work/HANDOFF.md`)<br>Default: on |
| `Notification`<br>`notify.sh` (`crew_notify.py hook`) | a `Question` / `Needs permission` ping when Claude stopped on a permission prompt, an AskUserQuestion or an elicitation; never `idle_prompt`; once per waiting episode | `notify.provider` (`none` or null disables it), `notify.events`<br>Default: off |
| `Stop`<br>`verify-gate.sh` | runs `.crew/verify.json`'s checks | `verifyGate` (boolean)<br>Default: `true` |
| `Stop`<br>`context-watch.sh` | nags for a handoff near the context budget, drives auto-clear | `context.enabled`, `context.warnAt`, `context.reserveTokens`, `context.autoClear.*`<br>Default: on, `warnAt: 0.4` |
| `Stop`<br>`completion-audit.sh` | diffs the whole tree against the ticket's scope base | `scope.mode`<br>Default: `off` |

- **Blocker pings (`notify.events` has `blocker`).** `Stop gate refused` means the verify gate or the
  completion audit refused the same ticket at Stop twice in a row (`crew_notify.py stop` records it;
  the gates call it once their harness-only change lands). `Lane stalled` means `/crew:autopilot`
  found another runner's in-flight marker `stale` (a dead pid, or no heartbeat inside T-0049's
  30-minute TTL) and names the owner's `crew_inflight.py clear`; `Lane state unknown` means it could
  not tell. `Approval waiting` is autopilot stopped at `approve`.
- **Silence one hook without touching the rest:** set its own key. `guards.profile: off` (which leaves
  the role-write, cloud and environment guards off) and `scope.mode: off` are already the shipped defaults — a noisy session
  usually means one of these was turned on somewhere (repo or machine-global) and forgotten, not
  that the default changed.
- **Silence the SessionStart context specifically:** `{"context": {"enabled": false}}` stops the
  context hook and the Stop nag with it. There is no separate switch for injection since 1.0.0
  (the `memory.inject` setting was removed).
- **See what the context hook is actually doing:**

  ```bash
  python3 "<crew plugin root>/hooks/scripts/crew_context.py" --stats
  ```

  Reports emissions, injected characters, dedup hits, and vault-recall hit/miss/skip counts with a
  reason breakdown (see "Obsidian" below). The log itself is
  `<git-common-dir>/crew/context-log.jsonl` (or `.work/crew/context-log.jsonl` outside git), shared
  across every worktree of the repo.
- **A hook fails and you cannot tell why:** every wrapper here resolves its own Python
  (`python3`/`python`/`py`) rather than assuming one is present, and every one that can block fails
  **closed** — never silently — when no interpreter resolves. See "no-python fail-closed" under
  Scope, below; the same shape applies to `scope-guard.sh`, `role-write-guard.sh`, `cloud-guard.sh`
  and `verify-gate.sh`.

## Review loops

Each ticket gets **two** review rounds, reserved before the reviewer runs, tracked in
`<git-common-dir>/crew/review/<ticket>.json` — shared by every worktree of the repo, so a second
worktree of the same repo spends the same budget (`review_ledger.py`).

- **Symptom: review keeps re-running / "budget exhausted".**
  **Check:**
  ```bash
  python3 "<crew>/hooks/scripts/review_ledger.py" --root . --ticket <id> --status
  ```
  A round's outcome is `CLEAN`, `FINDINGS` or `INCOMPLETE`. A completed round 2 — either `FINDINGS`
  or `INCOMPLETE` — leaves the ticket state `REVIEWED`, so its `FINDINGS` can still be accepted. A
  **third** reservation attempt is refused outright and the state becomes `NEEDS_REPLAN`; that
  refusal, an explicit `--reject`, and `--reject --supersede-accepted` on an `ACCEPTED` ticket are
  the only ways into `NEEDS_REPLAN` (autopilot's `crew_autopilot.py auto-reject`, under
  `autopilot.maxAutoReplans`, is a `--reject` by the name `autopilot (policy: autopilot.maxAutoReplans)`).
  **Fix:** a final round with 0 BLOCK from a Codex or Kimi reviewer closes itself: `review: auto-accept: eligible`, then
  `--auto-accept --follow-up <id>` writes an `auto-accepted` receipt and its FIX/NIT lines go
  verbatim into one follow-up ticket. A `review: auto-accept: refused - <reason>` line names what
  stopped it (any BLOCK, INCOMPLETE, not the final round, an open healer skip, a count it could not
  read, a same-family Claude-fallback round, a provider or family it could not tell, or a verdict
  recovered from stray lines - `ignored_lines` above 0, or missing or unreadable, which is
  could-not-tell, as on a round recorded before L-0576 wrote the count). Otherwise own the FINDINGS with `--accept --by <who>` (only the most recent completed round,
  only once, never once `NEEDS_REPLAN`; a name starting `auto:` is refused), or write a new plan and get it approved — `crew_ticket.py
  approve` on a `NEEDS_REPLAN` ticket continues review only while a round of the ticket's three
  is left (<!-- review-budget-doc -->a successor plan does not reopen the budget; the rounds already spent stay in
  the ledger and keep counting). With none left it says `0 review rounds available` and the owner's
  `review_ledger.py --ticket <id> --grant-round --by <you> --reason <why>` adds one; after a grant,
  approve a changed plan, or record the unchanged one with `review_ledger.py --successor-plan <sha256>`. With notify on, a spent
  budget whose last round carries a BLOCK sends the `Review out of rounds` ping when
  `/crew:autopilot` stops on it.

- **Symptom: a round came back `INCOMPLETE`.**
  **Check:** the `review:` lines, or `failure_class` in `.work/tickets/<id>/review.json`. An
  INCOMPLETE round has one of three classes. `tool` means the answer never arrived intact: a
  timeout, a bad or unknown exit, empty output, or a failed Codex stream. `tree` means a bundle part
  or web-test report changed under the reviewer. `reviewer` means the output arrived and broke the
  contract. Harmless prose, a heading or a code fence beside well-formed findings, with every part
  acknowledged and exit 0, no longer does that: the round is FINDINGS, and the ignored lines are
  printed on a `review: FINDINGS kept; ...` line and kept in `review.json`'s `ignored_text` (`ignored_lines` is their count). A
  stray line beside `CLEAN`, a misformatted contract line (`- FIX|...`, `fix|...`, a `|` table row)
  or a line matching the shortfall wording list ("skipped", "truncated", "could not review") is
  still INCOMPLETE `reviewer`. That list cannot catch every admission: one it misses ("I only
  inspected one of the nine files") is ignored as prose and the round stays FINDINGS, so read the
  ignored lines.
  **Fix:** a `tool` round is refunded automatically, up to three per ticket. The line reads
  `review: round N was a tool failure (...); refunded`. `review_run.py` retries it once by itself
  (L-0514), except a usage limit or a timeout; `review: retry: not retried - <why>` says when it
  did not. Only the failed round is given back: the
  rerun `/crew:review` reserves a new round, charged like any other unless it is a tool failure
  too, so a ticket with two charged rounds that reruns and gets FINDINGS has spent the budget. If
  Codex is out of quota, use the next eligible provider. A fourth tool failure on
  one ticket reads `NOT refunded - refund limit 3 per ticket reached` and counts. A `reviewer` or `tree`
  round always counts. Rebuild the bundle (tree), or rerun and read what the reviewer wrote
  (reviewer).

- **Symptom: `--check-receipt` says `no accepted review receipt ... (ledger absent); could not tell whether head
  <sha> was reviewed`, or another host merged a PR whose review you cannot see.**
  **Cause:** the review ledger and receipt are host-local (`<git-common-dir>/crew/review/`, `.work/`), so a
  session on a host that did not run the review has none. That is could-not-tell, not "nothing to gate"
  (L-0780; PR #599 merged with 4 open BLOCKs on that misreading).
  **Check:**
  ```bash
  python3 "<crew>/hooks/scripts/review_status.py" check --pr <PR>
  ```
  `REVIEW_GATE ALLOW` (exit 0) means GitHub holds exactly one `crew/review` success with `blocks=0` for that
  exact head; `BLOCK` (1) and `COULD_NOT_TELL` (2) both refuse. The command reads only GitHub: no local
  ledger, no working tree. Nothing publishes the status yet (L-0821), so today it reads `COULD_NOT_TELL`,
  which is safe. A status attests, it does not prove, and `gh pr merge --admin` bypasses a required check.

- **Symptom: `/crew:done` refuses with a receipt error.**
  **Check:**
  ```bash
  python3 "<crew>/hooks/scripts/review_ledger.py" --root . --ticket <id> --check-receipt
  ```
  A `CLEAN` verdict writes a receipt automatically; a `FINDINGS` verdict only becomes one through
  `--accept`, or `--auto-accept` on a final 0-BLOCK round. An `auto-accepted` receipt stands only
  while its round still reads 0 BLOCK with the same lines from the same Codex or Kimi reviewer the receipt names. `--check-follow-up` fails until the
  follow-up's `direction.md` quotes every line verbatim (a line the receipt carries twice, twice),
  and on a non-UTF-8 file or an unknown receipt kind. `/crew:done` does not run it yet (L-0568 adds
  it to check 1), so run it yourself before closing. `--check-receipt` rebuilds the review bundle from the receipt's recorded base and
  fails unless the hash still matches, the receipt is for the **latest** recorded round, and the
  state is not `NEEDS_REPLAN` — so editing a file after the reviewer read it, or after the receipt
  was written, invalidates the receipt even though nothing about the ledger itself looks wrong.
  One exception, the delta gate: after a catch-up merge, a version bump or an anchor-only refresh,
  committed on a clean checkout, the receipt is kept (`receipt kept by delta gate: ...`) when the
  ticket's own delta is byte-identical to the reviewed one. Its stale line names what differed
  (`delta gate: <path> ...`, `excluded path changed`, `not clean`, `no train entry binds the
  integration ref` - the merge train is not armed in this clone, so the gate keeps nothing yet); a
  code map, rules file or diagram may move only its anchor sha after review.
  `excluded path changed: <path> (receipt base -> reviewed head)` in a repository that commits
  `.work/` notes: since L-0739 the bundle carries a committed text change there, so a receipt
  minted by an older crew says `outside the bundle; re-review so it is included` - run
  `/crew:review` again and the new round shows it. `outside the bundle, which cannot show it` (a
  binary, executable, symlink or gitlink file, a force-added file the repository ignores, or a
  `graphify-out/` file) has one remedy: restore the path in a new commit, then re-review. Run the
  review from another checkout of the deploy commit, so its `review.json` and metrics row do not
  dirty the tree promote-gate checks.
  **Fix:** if the edit was deliberate, get the ticket reviewed again (spends the next round); if it
  was accidental, revert the edit and re-check. crew's own bookkeeping written after acceptance
  (the verify gate's records, a metrics row, the scope base) never stales a receipt: the bundle
  leaves `crew_ticket.CREW_BOOKKEEPING_PATHS` out, whatever `.gitignore` says.

- **Symptom: `/crew:done` refuses at check 2 although every Stop turn exited 0.** Stop never fails
  a turn on a deferral: a rule priced over `verify.stopBudgetSeconds` on its own is `chronic`,
  deferred to CI, and a turn where `0 rules ran` writes no verified marker (L-0710). Check 2 needs
  evidence for HEAD itself.
  **Check:**
  ```bash
  python3 "<crew>/hooks/scripts/crew_status.py" --root .
  python3 "<crew>/hooks/scripts/ci_receipt.py" check --root .
  ```
  **Consumer repos** get this message even if they copied the workflow:
  `CI receipts are crew-source-only. HEAD contains none of crew's gate implementation files. Run /crew:verify --all locally to satisfy /crew:done Check 2.`
  Run `/crew:verify --all` locally, then retry `/crew:done`. Pushing cannot produce a usable receipt.

  **In the crew source repo**, commit and push the branch so the `verify-gate` workflow runs the whole map, then rerun
  `/crew:done` once `CI_RECEIPT VERIFIED` names HEAD. After the PR merged, close from a branch at
  `origin/main`: the merge has no run of its own, and the PR head's run counts when its tree is
  exactly the merge's (it reads `through <sha>, which has the same tree`); if `main` moved before
  the merge, the trees differ and the bytes were never gated. Or run `/crew:verify --all` here, which empties
  the record (`verify   no rules recorded`) and leaves the gate's `GATE VERIFIED` answer for this
  tree. An uncommitted edit after that pass turns it back to `GATE UNVERIFIED`: commit, then re-run. `UNKNOWN` (exit 3) is `gh`, the
  network or the artifact, never a pass; a branch that changes the gate or the workflow itself
  never gets a VERIFIED receipt, so it needs the local run.

- **Symptom: a receipt accepted under an older crew reads stale after the upgrade.** The upgrade
  to the release that brought T-0068 drops crew's bookkeeping from the bundle, so a receipt whose
  bundle held a non-ignored bookkeeping file (a repository that does not ignore `.crew/*`) no
  longer matches the rebuilt hash.
  **Fix:** one re-review of that ticket. Later bookkeeping writes cannot stale the new receipt.

- **Symptom: Codex hit a usage limit.** The probe printed `PROBE=limited` (exit 5) with the
  error on `PROBE_DETAIL=...`, or a round printed `review: codex usage limit in round N: ...`.
  **Cause:** Codex's usage limit, rate limit, quota or spend cap - its own message is quoted.
  **What happens:** that round runs on the Claude reviewer, announced as
  `same-family (codex limit)` and not independent; the limit is recorded in
  `<git-common-dir>/crew/review-limit/<ticket>.json` and applies to the next round only. The
  round is spent like any other. To check Codex yourself without spending one:
  ```bash
  python3 "<crew>/hooks/scripts/review_run.py" --root . --ticket <id> --scratch <dir> \
    --provider codex --probe
  ```
- **Symptom: you want to send a ticket back without spending another round.**
  ```bash
  python3 "<crew>/hooks/scripts/review_ledger.py" --root . --ticket <id> --reject --by <who>
  ```
  Refuses on a ticket already `ACCEPTED` or already `NEEDS_REPLAN`. An `ACCEPTED` ticket whose
  head proved unshippable takes the explicit flag, the owner's call:
  ```bash
  python3 "<crew>/hooks/scripts/review_ledger.py" --root . --ticket <id> --reject --by <who> \
    --supersede-accepted
  ```
  It moves the ticket to `NEEDS_REPLAN`, keeps the old receipt in the `superseded` list with who
  and when, and clears it; only an approved successor plan continues. It refuses, changing nothing,
  on any other state, a name starting `auto:`, or a receipt or round it cannot read. `--by` is a
  recorded name, not a check of who is calling.

- **Symptom: the receipt names the wrong accepter** (a peer ran `--accept --by` under its own name
  for a decision the owner made).
  ```bash
  python3 "<crew>/hooks/scripts/review_ledger.py" --root . --ticket <id> --correct-acceptance \
    --by <who> --reason "<why, one line>"
  ```
  Rewrites `accepted_by` on an `owner-accepted` receipt and appends `{round, was, now, reason, at}`
  to `acceptance_corrections` (shown by `--status`). Nothing else changes, so `--check-receipt`
  answers the same. Refuses a `clean` or `auto-accepted` receipt, a name starting `auto:`, the
  name already recorded, and an empty or multi-line `--by` or `--reason`. A wrong correction is
  fixed by another one; rows are never removed.

- **Symptom: `crew_train.py acquire` exits 1, or `/crew:review` stops with exit 10 and
  `review-run: train: waiting behind <ticket>`.** The clone's merge train is armed (L-0520; the
  gate round takes it since L-0526, and no round was spent) and an overlapping ticket holds it,
  or queued first on the same base.
  **Check:**
  ```bash
  python3 "<crew>/hooks/scripts/crew_train.py" --root . status
  ```
  Each waiting entry lists the ticket it is behind and every colliding pair (`<mine> x <theirs>`);
  `touch: undeclared: <why>` means that ticket's spec has no usable `## Touch`, which overlaps
  everything.
  **Fix:** wait for the holder to land and release, then review again; fix an
  undeclared Touch in the spec. `merge <base> first` means the base moved in this ticket's Touch:
  run `crew_train.py catch-up --ticket <id>` (resolve any conflict), bump the version one past
  the base's, refresh the artifacts, commit, gate the merged head, and review it again if
  `review_ledger.py --check-receipt` reads stale: the delta gate keeps the receipt only when none
  of the ticket's own code moved and the clone's merge train is armed (it keeps nothing until
  `crew_train.py arm`). Then acquire again. `could not tell` (exit 3)
  means the train state could not be read — the message names the file; nothing is guessed.

- **Symptom: a lane holds the train and its session died.** `status` prints `stale?:` beside it
  (worktree missing, head already in the base, held for hours). Nothing releases it
  automatically, by design.
  **Fix:** once you are sure it is dead:
  ```bash
  python3 "<crew>/hooks/scripts/crew_train.py" --root . release --ticket <id> --force \
    --by <who> --reason "<why>"
  ```
  The release is logged as a `force-release` event that the other lanes see.

- **Symptom: `check-land` says the base moved in Touch paths.** Another ticket landed changes to
  paths this ticket touches after it was gated, so the verdict covers a different tree.
  **Fix:** `crew_train.py catch-up --ticket <id>` (a merge; conflicts and rerere-replayed files
  are listed and left unstaged for you to inspect, `git add` and commit; a version file is never
  replayed and comes back conflicted), then bump the version one past the base's, refresh the
  artifacts, commit, gate the merged head, review it again (`/crew:review`) if
  `review_ledger.py --check-receipt` reads stale, then `check-land` again, so the tree the gate
  passed is the tree that lands. `merge-tree: HEAD conflicts with <base>` is the same fix with a
  conflict to resolve first.

## Scope: approval and the completion audit

A ticket's contract lives in `.work/tickets/<id>/`: `spec.md`'s `## Touch` section names every path
the ticket may change; `plan.md`'s `Files:` lines must each fall inside Touch (steps also carry
`Lines:` and a kind tag, stated to the planner with a 300-line cap that approval does not check yet). Two hooks hold a
session to that contract — see [Daily workflow: scope and approval](daily-workflow-scope.md) for the
contract itself. This section is what goes wrong with the approval and the audit.

- **Symptom: a done ticket "has no .work/tickets/ folder".**
  **Check:** `.work/tickets/Complete/<id>/`. `crew_tracker.py archive --ticket <id>` moves a done
  or merged ticket's folder there (and, under Obsidian, its note to `<boardDir>/Complete/`), and
  `/crew:status` counts those apart (`<m> archived in Complete/`).
  **Fix:** none needed: every crew reader finds it there. To reopen it, move the folder and the
  note back by hand; `move --reopen` refuses an archived ticket.

- **Symptom: `could not tell where <id> lives`.**
  **Check:** both `.work/tickets/<id>/` and `.work/tickets/Complete/<id>/` exist (a half-finished
  archive, or a copy made by hand), or one of them cannot be read.
  **Fix:** compare the two, keep the right one, remove the stray copy. Crew never picks one.

- **Symptom: a lane worktree does not see my settings** (a CLI approval refused, `scope.mode`
  read as `off`, guards at their defaults). `.crew/*` is gitignored, so `git worktree add` makes a
  checkout with no crew config.
  **Check:** `/crew:status` prints `config   inherited from the main checkout (<path>) ...` when
  the worktree reads the main checkout's `.crew/config.json` (crew 1.0.69+, T-0088), and
  `crew_config.py --root . --explain` starts with `repo layer: <path> (<source>)`.
  **Cause and fix:** a worktree with its own `.crew/config.json` or `.crew/crew.json` reads only
  those, never merged with the main checkout's - delete them to inherit. `/crew:status` names
  that case: `... the main checkout's (<path>) is not read ...`. A lane made before 1.0.69 almost
  always has one, a default that crew's SessionStart heal wrote there. `(unknown)` means git
  could not name the main checkout; then no default is written either. Of the shell
  readers (T-0096), the incident stand-down read (`_common.sh`), the cloud-guard no-python fallback and `auto-clear.sh` inherit too; in
  the cloud guard's fallback `unknown` counts as armed. So do the session hooks (`notify`, the
  handoff scripts, `context-watch`; crew 1.0.343, L-0680): a lane notifies with the main
  checkout's settings, and a relative handoff path still names a file in the lane. Since
  L-0681 the verify gate (both flavours), `review_gate.py` and the scope and completion
  wrappers inherit as well: an inherited `"verifyGate": false` stands a lane's Stop gate down,
  and with no python a lane whose main checkout has a config blocks every tool call but the
  Python install commands, and the Stop.
- **Symptom: which tickets still need my approval?**
  **Check:** `/crew:status --approvals`. It prints one ready-to-paste `/crew:approve <id>` line, with a
  `  why: <why>` line under it, per open ticket whose approval is missing, stale or unaccepted, and nothing for merged,
  current or spec-only tickets (`nothing needs approval` when there are none). Approving a ticket
  it does not list changes nothing.
- **Symptom: an edit inside Touch is still refused.**
  **Check:** approval status.
  ```bash
  python3 "<crew>/hooks/scripts/crew_ticket.py" status --ticket <id>
  ```
  Returns `approved` (both `spec.md` and `plan.md` hash to what was approved), `stale` (either
  file changed since), or `none`. **Editing spec.md or plan.md after approval makes the approval
  stale immediately** — that is deliberate: an edited spec cannot silently widen what the guard
  accepts. Only a receipt from the user's own prompt counts by default; a `cli`-sourced receipt
  (written by `crew_ticket.py approve` directly, for tests/CI) is accepted only when
  `.crew/config.json` sets `scope.allowCliApproval: true`, and an `autopilot` receipt (from
  `crew_autopilot.py approve`) only while that is true and `autopilot.approval` still allows it.
  That includes a receipt written inside an `autopilot.sleep.schedule` window under
  `autopilot.sleep.approval`: once the window ends, the day value decides, and it may not allow it.
  The same holds for a manual `/crew:autopilot sleep` once its `until` passes. If `settings`
  prints `sleep=unknown source=manual`, `<git-common-dir>/crew/autopilot-sleep.json` could not be
  trusted (the warning names why): the stricter value applies per key until
  `/crew:autopilot wake` removes or replaces it.
  **Fix:** re-approve. The user types `/crew:approve <id>` again — the only other route is
  `/crew:autopilot` under an opted-in `autopilot.approval`; `scope_guard.py` refuses a Write/Edit
  under `<git-common-dir>/crew/` in every mode but `off`, so a session cannot forge or refresh its
  own approval.

- **Symptom: you need to touch one more path mid-ticket.**
  **Fix:** amend `spec.md`'s `## Touch` (widen it), then approve again. There is no partial-approve;
  amending scope is edit-then-approve, same as any other spec change.

- **Symptom: the Stop prints `outside-scope: (could not tell - ...)`.**
  The verify gate's scope line (`scope_report.py`) reads the active ticket's approved
  `.work/tickets/<id>/spec.md ## Touch`, as the completion audit does. The reason names the gap:
  no readable `spec.md`, no `## Touch` paths, a Touch that is not approved (approve it, or approve
  it again after a spec edit), a broken active-ticket pointer, a pre-1.0
  `.work/tickets/<id>.md` ticket (run `/crew:migrate`), or an `INDEX.md` open ticket whose
  `.work/tickets/<id>/` folder does not exist (fix the INDEX row or restore the folder), or an
  `INDEX.md` that cannot be read. A clean line can also carry `(merged main: could not tell - ...)`,
  for example on a detached HEAD: nothing was left out as main's, the same as the audit. Before L-0711 the line said every 1.0
  ticket's file was missing. It is report-only: the refusal is `/crew:done` check 3.

- **Symptom: `/crew:done` refuses on "out of scope" for a file the edit guard never saw.**
  This is the Stop-time completion audit (`completion_audit.py`), not the edit guard. The edit guard
  only sees `Write`/`Edit`/`MultiEdit`/`NotebookEdit` tool calls; a `sed -i`, a redirect, a
  formatter or a `git mv` never reaches it. The audit instead diffs the **whole working tree**
  against the ticket's scope base (`scope_base.resolve` — the commit the ticket started from) across
  committed, staged, unstaged and untracked changes, so a shell-made write is caught here even
  though nothing blocked it at the time. A file byte-identical to main as last merged is not
  counted; a `merged main: could not tell` line (a detached HEAD, none of `origin/HEAD`,
  `origin/main` and `main` naming a commit, or a git error) means every merged-in file was
  counted, so check out the ticket branch and rerun. A missing `origin/main` alone is not that:
  a local `main` is used instead. An untracked merged-in file (after `git rm --cached`) is main's
  only when `git add` would record it identically: with `core.fileMode=false` its execute bit is
  ignored, as git ignores it. On the review side, `diffed-from-merged=could-not-tell` (or
  `fork: could not tell` from `--check-receipt`) means `git merge-base <start> <merged>` gave no
  answer, so a file main also changed shows main's lines as the ticket's: fetch, check the start
  commit still exists, and rebuild.
  **Check it directly, without waiting for a Stop:**
  ```bash
  python3 "<crew>/hooks/scripts/completion_audit.py" --check --ticket <id>
  ```
  **Fix:** either the path genuinely needs to be in scope (widen Touch and re-approve), or revert
  the out-of-scope change. Files git ignores (including everything under `.crew/`) and `.work/`
  itself are outside what the audit can see at all — that is by design, not a gap to work around.

- **Symptom: the scope base is the merge-base with `main` on a repo whose branches come from
  `development`.** `scope_base.py --record` says "(fallback) recorded ... the merge-base with
  origin/main", and the review bundle or the completion audit lists hundreds of files the ticket
  never touched. With no `tickets.baseBranch`, the base branch is `origin/HEAD`'s target, then
  `origin/main`, then `main`, so a branch cut from `development` is measured against `main` and
  the whole integration branch looks like this ticket's change.
  **Fix:** set `"tickets": {"baseBranch": "development"}` in the repo's `.crew/config.json`, then
  `scope_base.py --root . --record <id>`. A fallback recorded against the old branch is re-derived
  ("re-derived ... was a merge-base guess against origin/main"); an exact record is never moved.
  A value that names no commit here, or a config that does not parse, reads as **could not tell**:
  `--record` exits 1, `--base` exits 3 with nothing on stdout, and the audit fails. It never falls
  back to `origin/HEAD` silently. Fix the value; do not unset it to make the error go away.
- **Symptom: the completion audit or the verify gate lists `.crew/.scope-base`,
  `.crew/metrics.md` or `.crew/.verify-gate.record.json`.** Only a crew from before T-0068 does
  that, in a repository whose `.gitignore` does not ignore `.crew/*`.
  **Fix:** update crew. These are crew's own bookkeeping (`crew_ticket.CREW_BOOKKEEPING_PATHS`),
  never a changed path for the audit, the gate or the review bundle; do not add them to Touch.
  A `.crew/` path the audit still lists (`.crew/verify.json`, `.crew/config.json`, a committed
  `.crew/incident.json` or `.crew/tfplan/` file, a session marker) is a real change: only the
  ticket-flow bookkeeping and the hook logs (`.crew/guard.log`, `.crew/.autoclear.log`) are left
  out, never a file crew reads as a trust input.

- **`scope.mode` values, and what "auto" means:** `off` (hooks do nothing, the default), `report`
  (allows everything, logs the row to `.crew/guard.log`), `block` (refuses out-of-scope writes and
  fails the completion audit), `auto` (`report` for the first ten tickets approved in this repo,
  then `block`). A config file that exists but fails to parse, or names an unknown mode, resolves to
  `block` and says so — the unknown never collapses into the permissive value.

- **"git could not tell what this folder is":** the scope guard is on and git gave no answer about the
  folder, so file edits are refused. Run the `git -C ... rev-parse --show-toplevel` command the message
  names, in a terminal, and fix what it reports: a slow or missing `git`, an ownership refusal
  (`safe.directory`), or a linked worktree whose record was removed (`git worktree repair`, run in the main
  checkout, or remove the leftover folder).

- **"crew: Python 3.8 or later is required and none works here" (CLDDEV-338):** Python is missing, broken, too old
  or only the Windows Store placeholder, so crew's guards refuse what they cannot judge. Run exactly the command the
  message gives, or ask Claude to: crew lets that one command through (`winget`, `apt-get`, `dnf` or `brew`) and
  refuses it with anything added. Then start a new session.
- **What is refused until Python is there:** in a repo crew governs, every other tool call, even with `scope.mode`
  or a guard set to `off`, and the first `Stop` of each turn. In any other repo only a write by a read-only role, a
  Bash or PowerShell call where a deployment map is committed, and a call crew cannot read. A prompt that names
  `/crew:approve`, `/crew:confirm-config` or `/crew:allow-run` is refused everywhere, because nothing would be
  recorded. The launcher answers by itself and starts no hook script; before a compaction it copies no transcript
  and writes no skeleton handoff.

- **No-python fail-closed, and why it is not a bug:** this is what a hook script does when you run it by hand, or
  when Python stops working while the hooks run; otherwise the launcher has already answered. If none
  of `python3`/`python`/`py` resolves to
  a *proved* working interpreter, `scope-guard.sh` (and `completion-audit.sh`, byte-for-byte the same
  logic) does **not** silently allow the write. It checks whether `.crew/config.json` **provably**
  sets `scope.mode` to `off` — a crude, non-JSON textual check, because it runs in exactly the
  situation where python cannot parse the file for it — and only then exits 0. Anything it cannot
  prove `off` (a corrupt file, `report`, `auto`, `block`, or no `scope` key at all) fails **closed**
  with exit 2: "no usable python ... failing closed". Fix by installing a real Python 3, not by
  reading the closed refusal as a false positive.
- **"the python probe timed out" (the PowerShell scope guard, completion audit, approval hook and
  verify gate, crew 1.1.4, L-0690).** The probe gives each candidate 3 s and the whole walk 8 s; when
  it runs out of time, or kills a candidate at its bound, it says "the python probe timed out" (could
  not tell) instead of "no usable python", with the same exit code. Whenever the probe finds nothing,
  `python probe:` lines follow on stderr: a summary (`found`, `not-found`, `rejected` or
  `timed-out`, the elapsed milliseconds and both bounds), then each candidate tried with its path,
  its time and what happened (`killed-at-bound`, `exit-nonzero`, `not-python-proof`,
  `not-tried-budget-spent`, ...). A timeout under heavy load is the machine, not a missing python:
  re-run when it is idle. The other PowerShell hooks and the bash twins do not report this yet.
- **`CREW_PYTHON` and the bash guards (crew 1.2.109).** The launcher exports the interpreter it
  already ran as `CREW_PYTHON`; `crew_py`, `crew_py_strict` and `role-write-guard.sh` take it before
  walking `PATH`, so a guard started by the dispatcher no longer probes every candidate again (the
  walk was the slow part on Windows under load). It is used only when it is an absolute path
  (`C:\...` is converted with `cygpath -u`), a regular executable file, named `py`, `python` or
  `python3.x`; anything else is ignored and the old walk runs. A guard whose helper script is
  missing (or whose path cannot be resolved) now refuses with `<name>.py is missing or its path could
  not be resolved` instead of python's `can't find '__main__' module in '<repo>'`.

## Verify gate says 0 rules ran, or deferred to CI

`verify-gate.sh` (L-0710). The Stop gate runs only the rules mapped to what changed since
its marker, cheapest first, inside `verify.stopBudgetSeconds` (default 60). Two lines are expected,
not errors, and neither blocks the turn:

- **`verify-gate: 0 rules ran ...`**: nothing changed, or nothing that changed has a rule Stop can
  run. Nothing was checked, so `.crew/.verify-verified-at` is not written or advanced. Only the
  diff baseline `.crew/.verify-gate.base-at` moves (when nothing committed differs from the base),
  so a later commit is still in scope. If that file cannot be written the turn exits 2 and says so.
- **`rules[N] is permanently over budget ... deferred to CI`** and **`NOT VERIFIED ON THIS TREE -
  ... deferred to CI`** (since crew 1.2.39 the quiet Stop path counts these in the verdict line's
  `over-budget` and `deferred` figures and writes the per-rule text to `.crew/.verify-gate.log`;
  `--verbose` prints it): that rule costs more than the whole budget, so Stop never runs it. The
  `verify-gate` workflow does, and `/crew:done` refuses until its receipt for HEAD is VERIFIED or a local run passes it.
  Push the branch, or run `/crew:verify --all` to check it here.

A rule that runs inside the budget and fails still exits 2, whatever was deferred beside it.

**Tuning the budget (crew 1.3.158).** If a rule you want at Stop keeps landing in `deferred to CI`,
raise the budget instead of editing code: `/crew:config verify.stopBudgetSeconds 120`. It takes a whole
number from 1 to 540 (the Stop hook's timeout is 600 s; the gate keeps a 60 s margin) and refuses anything else, naming the range.
If a write is refused with "not a settable leaf" you are on a crew older than 1.3.158. Since 1.3.167 a value you typed
into `.crew/config.json` by hand is held to the same rule: anything that is not a whole number from 1 to
540 (0, a negative, a decimal, a string, a boolean, a number over 540, or the key written twice) is read as
60, never as no limit.

Since crew 1.3.0 the gate also keeps the **hook deadline** (`CREW_HOOK_DEADLINE`, the Stop hook's
600s limit), because the budget works from estimates and an estimate can be wrong (measured: 862s
on Windows, killed by the hook, nothing recorded):

- **`verify-gate: deferred: would pass the hook deadline - rules[N] is priced Ms and Ks are left ...
  - NOT VERIFIED this turn: <command>`**: before each rule, its price is held against the time left
  less a 60s margin. The rule did not run; the verified marker does not advance. Run
  `/crew:verify --all` (no deadline) to check it here.
- **`a previous run was killed at the hook deadline while running <command> ... priced at Ns or
  more from now on`**: the last run was killed mid-rule. The gate saved what it had measured as it
  went (`.crew/.verify-gate.timings.json`, `.crew/.verify-gate.log` headed `RUN NOT FINISHED`), and
  the command in flight is now priced at no less than the time it ran, so Stop defers it by name
  instead of starting it into the same kill. `/crew:verify --all` measures it again.
- **`the lock at .crew/.verify-gate.lock names a holder ... whose process no longer exists`**: a
  killed gate's lock is reclaimed at once instead of backing off until its deadline. A holder that is
  alive, or that cannot be asked, still makes the next run back off (`NOTHING WAS VERIFIED`).
- **Scope larger than the branch**: the diff base is the merge-base with `origin/<default>` when that
  ref exists, else the local branch; the detail log (`--verbose`) names which. A local `main` behind
  the remote no longer drags merged work into scope.

## Verify gate says UNTRUSTED, CHANGED, REMOTE CHANGED or UNKNOWN, not run

`verify-gate.sh` (L-0888, crew 1.3.19). `.crew/verify.json` is text the repo's authors wrote and its
`run` strings reach `eval`; the Stop gate (and `--all` and `--price`) therefore runs it only for a repo this
machine trusts. Otherwise it prints one line, runs nothing, writes no pass record and exits 0 (`--price` exits 1, since nothing was priced):

- **`UNTRUSTED, not run`**: nothing on this machine approves this repo (printed only when the gate reaches its trust
  decision; a Stop with no changed files or a matching fingerprint exits earlier, runs no rule and prints no such line). Read `.crew/verify.json` (or the smoke
  script the line names), then in your own terminal: `python3 <plugin>/hooks/scripts/verify_trust.py approve --root <repo>`.
  It shows the repo, the sha256, the remotes and the rule count, and asks for `yes`.
- **`CHANGED, not run`**: the bytes differ from every version you approved. Read the diff, then approve again.
- **`REMOTE CHANGED, not run`**: the repo is trusted by remote owner and its remotes differ from the set pinned
  on first sight. Check `git remote -v`, then `approve` to re-pin.
- **`UNKNOWN, not run`**: the trust store could not be read (corrupt, unreadable or locked). Fix or delete
  `${CLAUDE_CONFIG_DIR:-~/.claude}/crew/verify-trust.json`; an unknown is never read as trusted.
  It is also what you see when `git` cannot be found (the line names git), in a linked worktree, or when an
  allowlisted owner has to be checked. The gate does not use your PATH: it searches a fixed list only
  (`/mingw64/bin`, `/ucrt64/bin` and `/clangarm64/bin` on Windows; `/usr/local/bin`, `/usr/bin`, `/bin` and
  `/opt/homebrew/bin` elsewhere), so putting git on your own PATH changes nothing (verified: with git on the shell's PATH
  and absent from that list, the gate still answered UNKNOWN naming git). Install git where the gate looks (a
  standard Git for Windows install does), or approve the repo by hash: `approve` runs in your own terminal with your
  own PATH, and a hash-approved repo is recognised without git.

- **`verify trust: warning - not recorded by an approval command, still honoured`** (crew 2.0.118). The trust store or
  `verifyTrust.autoOwners` holds a grant that `approve` or `allow-owner` did not note: you edited it by hand, an older
  crew version still loaded in a session wrote it, or something else did. Nothing is blocked and the verdict is
  unchanged: this reports, it does not prevent. `verify_trust.py status` lists every such grant. If you recognise them,
  run `verify_trust.py accept-grants` in your own terminal; if not, remove them.
- **`verify trust: warning - the approval record could not be checked`**. The record under `.claude/crew/trust-seals/`
  in your account's home is damaged or unreadable, or the home cannot be determined. Grants are honoured as before. A
  damaged record is rebuilt by the next `approve` or by `accept-grants`.

- **Your own checkout still says UNTRUSTED.** Check `verifyTrust.autoOwners` in
  `.claude/crew/config.json` under your OS account's home directory. The gate ignores
  `CLAUDE_CONFIG_DIR`, `HOME` and `USERPROFILE` for this lookup. Check every fetch and push URL, the checkout's
  location against `under` and the exact file bytes. Line endings count. A conflicting fetch
  or clone record also blocks automatic trust. Investigate the source before using a hash approval.
  The gate reads the tip directly from origin with a read-only query outside the repository.
  It downloads no objects. A local ref or graft cannot establish trust. If origin is offline
  or unreachable, or you have not fetched the tip yet, the gate reports "could not tell"
  and runs nothing. A matching hash approval works offline and makes no request.
  Before it trusts a match, the gate hashes the commits from origin's tip to the matched commit and the trees down to the gate file. A forged or damaged object, or a check that takes more than about 15 seconds, is "could not tell" and nothing runs. Someone running as you can still change the global Git config or OS TLS trust.

  - **"could not read origin/main"** Check connectivity, DNS and authentication.
  - **"temp directory is inside a git repository"** Point `TEMP` or `TMPDIR` outside any repository.
  - **"not in this repository; fetch origin"** Fetch from your trusted origin and retry.
  - **"rewrites origin's URL"** Check global Git `insteadOf` rules before retrying.

- **A directory with a hand-made `.git` says UNTRUSTED though its verify map is byte-identical to an approved
  repo's**: working as designed (crew 1.3.89, round 11). A repo's identity is taken only from a plain `.git`
  directory, a linked worktree that the main repository's own `worktrees/<name>/gitdir` record confirms, or a
  submodule under `.git/modules`. A `.git` symlink, a `commondir` or `core.worktree` the directory wrote itself,
  or a gitfile naming another repo's directory is judged by its own path, so it needs its own `approve`.
- **A copied or hardlinked `.git` file, or a worktree directory recreated after removal, says UNTRUSTED**: working
  as designed (crew 1.3.92, round 12). A gitfile and the worktree admin directory's `gitdir` and `commondir`
  records must each have one name (a hardlink to them is refused; a hardlink needs the same filesystem and local
  access), and the recorded worktree path must be this directory's own real path (a symlink alias, a moved or a
  copied tree is refused). On Windows a `.git`, admin record or recorded path that is a junction or other reparse
  point is refused the same way (crew 1.3.94, round 13); a linked worktree whose recorded path runs through a junctioned
  parent, so it differs from its real path, needs its own `approve`, while a plain repository below a junctioned
  parent stays trusted. Run `git worktree prune` after removing a worktree directory. Not closed: a new real
  directory created at exactly a removed worktree's old path with a copied `.git` file looks like the original (the
  same-user, stale-record case); prune stale worktrees, and do not allowlist an owner with stale entries around.
  A plain repository's own `.git/config` is what owner trust reads, and an archive can ship a `.git/` directory:
  scope `allow-owner HOST/OWNER --under <dir>` to one directory of repos you cloned, and approve an unpacked
  archive by hash after reading its verify map, not by owner.
- **`--ci` runs the rules and prints `trust check exempt`**: by design. `--ci` never calls the trust check
  (a CI job's checkout is its own pipeline's trust, and CI has no home store), so a missing or failing trust
  helper changes nothing there. Use `--ci` only in a pipeline you control; on a workstation use Stop, `--all` or
  `--price`, which do ask.

To trust every repo of one owner: `verify_trust.py allow-owner github.com/<owner> --under <dir>` (the `--under`
limit is optional and recommended: without it a fresh directory whose `.git/config` merely names that owner is
trusted on first sight). `status` shows the verdict, `revoke` removes a repo, `disallow-owner` removes an owner.

**When the scope guard refuses a trust operation**

- “A variable, substitution or wildcard” means the guard cannot read the trust script's verb.
  Use a literal read-only verb. In Bash, a pytest `test_*.py` operand can sit beside a variable.
- “Builds a … call at run time” means the command constructs a call from pieces.
  “Imports from the plugin scripts directory at run time” means the import can reach the trust store.
- “Imports a module whose name is built or read at run time” means a computed import
  appears near a writer, a trust verb or string assembly, or reads its name from outside data.
  Use a literal module name when you know it. The same message means a call name the shell would
  join from quotes, backslashes or a brace list: write the name whole. It also means a quote or
  `${` the shell would leave open before an import call: close each one.
- “Ran out of its work limit” means the command is too large or too nested for the guard to read
  in time. A command it cannot judge is refused, never allowed: split it into smaller commands.
- “Ran out of time reading the scripts this command names” means the scripts that the command hands a word
  such as `approve` to took more than 4 seconds to read, or the hook had little time left. Name fewer
  scripts in one command. On a busy machine, retry.
- “Was still being judged after 9 s” means a shell command longer than 4,096 characters took
  longer than that to check, so the guard stopped checking and refused it. A busy machine can
  cause this for a very large command body: retry, or split it into smaller commands.
- “Could not start the process that judges a command this long” or “exited … without a decision”
  means the second Python process that checks long commands failed. The command is refused.
- “The verify trust store's test seam” means the command names the test seam variable.
  Even a search or an interpreter reading code from stdin can trigger this check.
- “May change `verifyTrust.autoOwners`” means the guard sees a possible change to the machine trust setting.
  Only the owner should edit it by hand, and approving trust does not lift this refusal. Since crew 2.0.322 the lines
  below it say what the guard found in the text (“Determined”), or that it could not tell which words decided it,
  and then “Stop”: the command may really reach crew's config, or the guard cannot prove that it does not. If it was
  not meant to, ask the owner. Do not move the refused command into a script. Two rarer refusals lack these lines:
  when a program builds the name, only the first line is shown, and when git gives no answer, a line with a git
  command to run follows it. Neither allows the command: stop there too.
  In Bash, reading the file is not a change to it: `sha256sum`,
  `cmp` and `diff` with their common read-only options may be given it, alone or piped to `head`. A redirect to a
  file, another option or another program on the line is judged as before.
  `jq` reads it too, with `-r`, `-c`, `-e`, `-S`, `-M`, `-j`, `-a` or their long names, one filter and at most one
  file. A filter that names `import`, `include` or `modulemeta` is judged as before, and so is a `$` or a
  backtick in any word (inside single quotes too) or an unquoted wildcard or brace.
  A search that names the setting may also use `awk` with a single-quoted program that writes and runs nothing
  (no `>`, `|`, `system`, `getline` or `@`; a `|` inside a `/.../` at the start of the program or after its
  first `~` is fine) and no option but `-F` and `-v` with a plain value, `sed` that prints or substitutes to
  output, `sort`, `tr`, `nl`, `column`, `find` without actions that write or run, `xargs` in front of `grep`,
  `ls`, `wc`, `cat`, `head` or `tail`, `true`, `LC_ALL=` or `timeout` in front of a reader, and comment lines.
  These listing commands may stand beside the read as well, written as `git --no-pager ...` (with or without
  `-C <folder>` after it): `git --no-pager branch` with `--show-current`, `--list`, `--all`, `--remotes`,
  `--no-color`, `-a`, `-r`, `-v` or `-vv` and no name, `git --no-pager remote` with `-v` or `--verbose`,
  `git --no-pager worktree list` with `--porcelain`, `-v` or `--verbose`, and `git --no-pager rev-list --count` with
  revisions alone. Without `--no-pager` they are judged as before: a listing may start the pager that a repository's
  config names, which is any program. So may `printf` with a single-quoted format whose only
  directives are `%s` and `%%` and whose only escapes are `\n` and `\t`, with no `$` outside single quotes. A number
  directive such as `%d` is judged as before: some shells run a command written in its argument. `git fetch` and
  `git -c` are judged as before.
  A quoted word that starts with `-` is an option all the same. In PowerShell the reading cmdlets
  (`Select-String`, `Get-Content`, `Get-ChildItem`, `Select-Object` and the like), `git` readers and `rg` are
  allowed when each word is bare or in one pair of quotes holding no other quote, and the command has no `$`,
  parenthesis, brace, redirect, backtick or carriage return. So a Windows line ending is refused: join the
  commands with `;`. A `for` loop over a wildcard is still judged as before: give the wildcard to `grep` itself.
  The same message appears for text that only mentions a copy: a word such as `copy`, `move`, `install` or
  `CI`, and later a `/` standing alone (`M / H`, `split("/", x)`), read like a copy to the root of the drive.
  The guard cannot tell the two apart in a here-document: stop and ask the owner. The `\(` of a `find` is not
  such a `/` when every word of the command is plain and none begins `-exec` or `-ok`. With any other word (`$x`,
  `~`, a brace, a wildcard) it is refused as before.
  A copy into a folder taken from `[Environment]::GetFolderPath(...)` is refused too, because the guard does not
  know where that is: name it with `$HOME`, as in `$m = "$HOME\Documents\PowerShell\Modules"`.
  An XML tag such as `<a />` in a `sed -i` script beside a `cp` may be refused as well: stop and ask
  the owner. The next point is a command it does allow.
- In PowerShell, `robocopy SOURCE TARGET /L`, which only lists, with switches that choose or show what is
  listed, such as `/E`, `/XJ`, `/BYTES`, `/NFL`, `/R:0` and `/MAX:1000`. Write the
  switches without quotes and the paths with `\`. `/LOG:`, `/SAVE:`, `/JOB:`, `/XD` and `/XF` are judged as
  before, and so is any `robocopy` without `/L`.
- “A wildcard script path is given a variable” means a word with `*`, `?` or `[` that may name a Python script
  stands before a variable. A PowerShell property (`$_.Properties[0].Value`) is not such a word in a command made
  only of common readers such as `Get-WinEvent` and `ForEach-Object {`. Nor is the text in single quotes after
  `--query`, when the whole command is only AWS CLI calls and one-letter assignments in plain words.

The guard does not work out what a variable holds, whatever the command sets it to. When a path has a
variable or a substitution in it and may be the machine config, it refuses:

- any use but a plain read of a path under a literal `.claude/`, such as `~/.claude/$C/config.json`;
- unpacking, copying or moving files into a folder such as `~/.claude/$C`;
- a redirect or a common write command (`cp`, `mv`, `tee`, `sed -i`, `Set-Content` and similar) to a path such
  as `$DIR/config.json`, when the command also names `.claude` or `crew`;
- the same to `$FILE` or `$DIR/$FILE`, when the command names `config.json` and also `.claude` or `crew`.

A write behind a prefix that runs another program, such as `timeout 5` or `sudo -E`, counts too. The last two
rules do not cover other programs that write, such as `python -c` or `git config -f`.

It treats a path that only the shell spells out in the same way:

- a wildcard or a brace list, such as `~/.claude/cre*/config.json` or `~/.claude/{crew,a}/config.json`;
- a name in `$'...'`, such as `$'\x63rew'`, or a path in PowerShell curly quotes;
- an `xargs` marker, such as `xargs -I{} cp x ~/.claude/{}/config.json`;
- a PowerShell `Join-Path`, `+`, `-f` or `-join` with a part the guard does not know.

Reading such a path is allowed. So is writing to one that cannot be the config, such as `~/.claude/{a,b}/config.json`.

It also refuses to unpack an archive, or copy or move a folder, where the files may land in your home folder or
above it:

- after a change of folder that names none, such as `cd -P`, `cd --` or `cd >/dev/null`, which goes home;
- after `cd -`, `popd`, or `cd "$DIR"` when the command does not set `DIR`, since an empty one goes home;
- into a folder that is only a variable, such as `tar xf a.tar -C "$DIR"`, `cp -r a "$DIR"` or `mv a "$DIR"`,
  also with a redirect such as `2>/dev/null` or a comment after it. If the command also names `/`, your home folder or `..`, write the folder out.
  Putting one file in the place of another, such as `mv "$F.new" "$F"`, is allowed, unless the command also
  changes to a folder the guard cannot follow.

It judges a pipeline into `xargs` or `parallel` by the command they run, and takes every word before them in the
pipeline as one they may read. To copy what a list names, write the folder out: `... | xargs cp -t out`.

It judges a brace list in a copy, an unpack, a move or a removal as the words that it gives, and a list that is the
last operand as folders that may be filled. To copy several folders into one, name that one after the list:
`cp -r {a,b} out`.

It judges a clone, a checkout, a worktree, a sync or a download by the folder that it goes to, whatever it fetches. To
clone into a variable, set it in the same command: `D=/srv/app; git clone owner/repo "$D"`. The refusal says that
the command may put files in crew's machine config folder: use another folder, or write its whole path out.

Copying one file is allowed, and so is a folder below the variable, such as `"$DIR/out"`. To unpack into
`$DIR`, set it in the same command (`DIR=/srv/app; tar xf a.tar -C "$DIR"`) or write the folder out.

This is a best-effort check of the command's text, not a sandbox. crew's README lists what it does not catch.

If a harmless write is refused, write the folder out in the path. Setting the variable to a literal
folder first does not help. `$HOME` is known unless the command sets it. `$(mktemp -d)` written in the
path itself counts as another folder. So do `$(pwd)` and `$(git rev-parse --show-toplevel)`, unless the
command changes folder to one that may be under `.claude/`. A command that sets `PATH` has no plain
reads. A command too large to judge in time is refused too: split it.

In Bash, put a single-quoted literal after a supported message option. Double quotes
also work without dollar signs, backticks or backslashes. Use a space between the
option and its value.

- Use `-m` for `git commit` or `git tag`. Commits also accept `--message`.
- Use `-t` or `--title` and `-b` or `--body` with `gh pr create`, `gh pr edit` or
  `gh issue create`. For comments, use `-b` or `--body`.

The guard treats a literal message as data only when every command on the line is a plain
`git add`, `git commit`, `git tag`, `git push`, `git status`, `gh pr create`, `gh pr edit`,
`gh pr comment`, `gh issue create`, `gh issue comment`, `cat`, `ls`, `grep`, `wc`, `echo`, `cd`
or `mkdir`. A plain `git push` accepts only a bare remote name, simple refspecs and the
`-u` option. With any other option or a remote path or URL, the guard checks the message too.
Outside the message, the line must contain no substitution, variable,
parentheses, braces, pipe or redirect. Otherwise the guard checks the whole line,
including the message, as before.

Write probes with the Write tool, or use
`cat` with a quoted here-document delimiter and a literal `.py` path. Run the probe in a
separate command. The guard still checks bodies for startup files, pytest conftest.py files, paths
under `.git` or `hooks`, and files run, imported, sourced or piped to an interpreter in the same command.
A probe that imports the trust module and names a granting verb still triggers the guard.

If Markdown in an edit script triggers a wildcard warning, quote the delimiter
and give Python the exact path in the same Bash command.

```bash
cat > /tmp/edit.py <<'EOF'
print('stops the clock.** $x')
EOF
python3 -I /tmp/edit.py
```

The wildcard check treats this body as Python when `cat` writes one literal
`.py` file and the script shows no sign of starting a process, evaluating code
or importing by name at runtime. This excludes the Python file names that pytest,
the interpreter or a package loads by itself.
Only a plain Python run may name the script. Give Python the exact path, optionally in quotes.

Other commands must leave the script untouched and omit its name. The guard accepts
`cat`, `ls`, `grep`, `wc`, `echo`, `cd`, `mkdir` and `git` with `status` or `add`,
the same short list a saved probe gets. Other readers, such as `head`, `git diff`,
`git show` and `git log`, keep the body under review. `cat >>` is treated like
`cat >`. You may use one literal assignment
to set the destination. Otherwise, pipes, redirects, quotes, variables,
substitutions, globs, comments and assignments keep the body under review.

Put a space or an operator after the closing quote of a delimiter: Bash reads `'EOF'2>&1` as
the delimiter `EOF2`, so the guard judges such a body in full.

The guard also judges the body in full when it cannot follow the command to the here-document.
That covers an opener inside a comment, a quote or another here-document, and one that comes after
backticks, `((`, `<(`, an array assignment, or a carriage return. If a harmless body is
refused, stop and ask the owner.

In Bash, this plain command no longer counts as a change to the machine trust setting:

- A search or listing that only names the setting. Every command that runs must be a
  reader, such as `grep`, `rg`, `cat`, `head`, `ls`, `git log`, `git diff` or `git show`,
  with no output saved to a file. Beside any other program, the name still triggers the guard.
  Only common read-only options are accepted, spelled in full, and no word may start with an
  unquoted wildcard: write `./*.md`, not `*.md`.

The only variables these commands may use are `$HOME` and ones set earlier in the same command
to one plain word, with a short or lowercase name. Set them on their own, not after `&&`, in a
pipe or inside a branch. A copy beside a listing of your home folder is judged as
before.

A saved note or script that names the setting can still trigger the guard. Stop and ask
the owner.

Two spellings inside Git's own arguments are not read as a change either:

- `git show origin/$b:plugin/crew/file`: a path in the repository, not a `crew` folder.
- `%ci` or `%cI` in a `git log` format: a date, not the copy command `ci`.

Loops and pipes are fine here, but only with these programs: `cd`, `cut`, `date`, `echo`, `grep`, `head`,
`mkdir`, `printf`, `tail`, `wc`, `sed -n 1,20p`, common reading `git` and `gh` commands, and
`git fetch origin`. Variables must have a one-letter name and be set in the same command to a plain word.
An unquoted wildcard, an option that is not listed, another program or output saved to a file means the
command is judged as before: run the `git` part alone.

One form is also fine beside `python`, `ls`, `cat`, `tr`, any `git` or `gh` command and `while read b`, beside
`sed -n` with one single-quoted script that prints or substitutes, beside `sort` and `uniq` that only read a pipe,
and beside `export GH_TOKEN="$(gh auth token)"`:
`git show "origin/$b:plugin/crew/file"`, with `origin/` written out and the operand in double quotes. The
quotes may go only when one `for b in ...` alone sets `b`. The same limits on variables and text apply, and
the command may not mention `.claude`, contain a `!` or change `PATH`. Otherwise run the loop as its own command.

A commit or pull request message may be a here-document, and its text is then not judged:

```bash
git add a.py && git commit -m "$(cat <<'EOF'
Copy the file, then read / write it.
EOF
)"
```

It must be the last word of the command, though `2>&1` may follow. Put the delimiter in single quotes and
capitals, and keep that word out of the text. A parenthesis in the text must close on its own line, with no quote
or apostrophe inside. Everything before the message must be plain, as for a quoted message. `gh` may have
`GH_TOKEN="$(gh auth token)"` in front. Otherwise use `git commit -F FILE` or `gh pr create --body-file FILE`.

A Python program typed into the command, beside a copy word such as `cp` or `install`, can also trigger the
guard. Stop and ask the owner; do not save the program to a file to get it run.

A copy of a folder, or an unpack, into `"$S/"` is refused when `S` is not set or is set to nothing: what is left
is the root folder. Write the folder out: `cp -r a /g/out/`.

In Git Bash on Windows, a copy or an unpack into the root folder is refused from any drive, because the root holds
every drive. A lone `/` beside a copy command, such as `cp a b; ls /`, is refused too.
A copy to `"$d"/` is refused as well, because the `/` after the quotes is read as the root folder. That holds even
when the same command sets `d` to a folder first: write the folder out.

A path part such as `/ci-speed` or `/ci-watch.json` is not read as the copy command `ci`. A branch such as
`ci/speed` is not either when `git fetch`, `log`, `diff`, `ls-tree` or `rev-parse` names it, every program in the
command is on the short list above, and the command does not mention `.claude` or `crew`.

The same short list also takes `export GH_TOKEN="$(gh auth token)"`, a `GH_TOKEN` set that way before `gh`,
part of a value given to `echo` (`${s:0:9}`), and
`b=$(gh pr view 7 --json headRefName --jq .headRefName)`. Any other `b=$(...)` is judged as before.

`python -m pytest tests/test_*.py` counts as a test run, not as a script given a wildcard, when each file is named
`test_...`, the options are common ones and every other program in the command is on that list. It may stand
in `wsl -d NAME -- bash -c '...'`. To run a loop or another script as well, use a separate command.

The wildcard check also accepts `python -m py_compile FILES` when the command does nothing
else but read. After a `cd`, inside a loop or beside another program it is judged as before.
It accepts any wildcard, such as `grep -nE 'a|b' "$d"/*.py`, when every program in the command is one of
the readers listed above; `cd` and loops are fine there.
PowerShell commands get none of these allowances.

The guard still checks the whole script for trust commands, imports, assembled commands,
store writes and overrides. You can also feed Python directly with
`python3 - <<'EOF'` or save the script with the Write tool and run it separately.

A model-run `approve`, `allow-owner`, `disallow-owner` or `revoke` is refused by the scope guard: only a person
at a terminal trusts a repo, and so is a verb or store path a command assembles as it runs (a variable, joined strings, a dynamic import, a call into the module's writers, `CREW_VERIFY_TRUST_FILE`, an unset `CLAUDECODE`), and a trust verb handed to a script by any name (read from stdin, a copy under another name, a wildcard path). Since crew 1.3.221 a script that a command names by an absolute literal path is read first and judged by what is in it: the verb is allowed only when the file exists, is under 2 MB, has no code-reaching construct in its body, and the command does not write or copy that file; every other shape above is still refused. On Windows the path must also start with a drive letter (`C:/scripts/bb.py`), because `/tmp/x` in Git Bash is not the file the guard would open. That guard is a textual tripwire, not a sandbox: the boundary is your OS user. The hash binds the verify map, not the scripts its rules call. Two swap windows are accepted residuals: `--price` opens its map, and `bash` reopens the smoke script, after the trust check, so a process running as you that swaps the file in that interval runs the swapped bytes (you can edit the store too). `--ci` is exempt. A project's `.claude/settings.json` `env` block reaches hook processes (measured 2026-10-25, claude 2.1.304), so a store location that is relative, or resolves inside the repo being checked (`CREW_VERIFY_TRUST_FILE`, `CLAUDE_CONFIG_DIR`, `HOME`), is refused as UNKNOWN and trusts nothing; the old `testTrustAll` store flag is gone and no store content trusts a repo without an approval or an allowlisted owner. The trust check runs as `python -E -s` under a scrubbed environment and a fixed PATH, so a `PYTHONPATH` set there cannot answer for it. Review fixes (crew 1.3.73): the trust check never takes its interpreter from an inherited `CREW_PYTHON`, and when the sanitized PATH has no python but the gate could still resolve one (a PATH entry inside the repo, or `CREW_PYTHON`) it answers UNKNOWN instead of leaving the run to the matcher; a hash approval covers the repository's top level only (a subdirectory with a byte-identical map is not trusted, and `approve` refuses to run there); `disallow-owner` clears only the pins that owner's trust made; a failed git probe inside a git directory is UNKNOWN, not a standalone path identity, so `revoke` fails loudly; `approve` refuses when git cannot read the remotes instead of storing a null pin. Round 8 (crew 1.3.89): before the trust decision the gate runs only a proved interpreter found on a PATH stripped of repo entries, with `CREW_PYTHON` and every `PYTHON*` variable ignored and the script run as `python -E -s`; it never executes a python it found inside the repo, even to probe it, and where none qualifies the fingerprint, scope and record helpers are skipped and `--price` says there is no python. A submodule is judged like a linked worktree (its superproject checkout is stripped from that PATH), so a hash-approved submodule runs. A store lock is not broken while the holder named in it is still running on this host, however old it is. Two more accepted residuals, both pre-existing and not changed here: the Stop launcher (`crew-hook.sh`, `hooks.json`) takes the first `python3` on the PATH it is started with, and `BASH_ENV` is sourced by bash before the launcher can scrub it; both run before any gate code and are properties of how the hook is started. Not reproduced: a verify.json deleted between the two checks reads as CHANGED, not trusted (a test pins it). Round 9 (crew 1.3.89): the gate sweeps its inherited shell functions (`BASH_FUNC_git%%`, `BASH_FUNC_dirname%%`; the sweep's boundary is stated under round 10) and removes every inherited `GATE_*` variable before anything else is called, and sets its once-per-run cache variables itself, so a repo's settings `env` block cannot pre-seed the interpreter the trust decision uses. The proving probe runs with the user site off (`PYTHONNOUSERSITE=1`), so a user-site customization module under a repo-set `HOME` cannot run in it. A trust check that cannot run (status 14) exits 2 at once, before any interpreter lookup that `CREW_PYTHON` could point into the repo. A store inside a submodule's superproject is refused, and owner trust is refused for a `.git` file whose gitdir does not name its directory back (a hand-written `gitdir:` line borrowing a trusted repo's remotes; round 10 applies the same test to a hash approval). The store lock is published with its holder note already inside (one atomic rename), and a holder note with an absurd pid is ignored instead of raising. Accepted residuals, not changed here: a lock whose note names another host is judged by age alone; a symlinked python inside an allowed absolute PATH dir is not resolved (INFERRED by the reviewer, not run); a symlinked store path is not resolved for the scope guard's Write/Edit targets (INFERRED, not run). Round 10 (crew 1.3.89), the boundary. The gate defends against what a hostile repository supplies as FILES: its verify.json and smoke script, a `.git` file, repo config (including `core.fsmonitor`), a trust-store file, repo-local python and tools, and `.crew/*`. It does not, and cannot, defend against code that already controls the environment the gate is launched in: a project settings `env` block that sets `PATH`, `BASH_ENV`, `HOME`, `LD_PRELOAD`, `LD_LIBRARY_PATH` or an exported function runs repo code before any line of the script executes. Those are documented residuals, listed exactly below. Fixed (a file the repo supplies, or cheap): a hash approval is judged under a repository identity only when the `.git` file names this directory back, so a hand-written `gitdir:` line no longer borrows an approved repo's bytes approval (verified; a real linked worktree and a real submodule still share theirs); before the trust decision the gate's own commands (git, grep, tr, sed, wc, cut, head, date) are found on the user's PATH minus every relative entry and every directory inside the repo, and the user's PATH is put back once the repo is trusted, so rules run as before; the trust check and `--price` call no external `dirname`, `basename`, `uname` (fixed PATH) or `tr`; the emergency-lane check asks the proved interpreter on that PATH, never `CREW_PYTHON` (verified: a repo python ran from it); every git call before the decision runs with `core.fsmonitor` off (verified: the command named in `.git/config` ran from `git diff` and `git ls-files`); an inherited `GIT_DIR`, `GIT_WORK_TREE`, `GIT_INDEX_FILE` or `GIT_COMMON_DIR` is removed so the changed-file scan cannot be pointed at a clean repository; the scope guard refuses a `python -m` module word that a shell will expand (an assembled name, a variable, a backtick or a wildcard) when a trust verb follows, and reads the value of `env -u NAME` as a value rather than as the command. Residuals, not fixed, each stated for what it is: (1) the function sweep's own two command words, `compgen` and `unset`, are looked up as functions before the sweep can remove anything, so an exported `BASH_FUNC_compgen%%` or `BASH_FUNC_unset%%` runs repo code first (verified); no script can avoid this, because every command word, `builtin` and `command` included, is itself looked up as a function; every other name the gate calls is swept first (the tests export 43 of them, and `builtin`, `command` and `declare`); (2) `BASH_ENV` is sourced before line 1, and `LD_PRELOAD`, `LD_LIBRARY_PATH` and `DYLD_*` load into bash itself (the trust check's python runs with them removed, the shell does not); (3) an absolute PATH entry outside the repo that an attacker controls, a symlinked python inside an allowed PATH directory, and the first `python3` the Stop launcher (`crew-hook.sh`, `hooks.json`) finds on the PATH it was started with; (4) a symlinked store path is not resolved for the scope guard's Write/Edit targets; (5) `"verifyGate": false` in the repo's `.crew/config.json` (matched with grep, not parsed as JSON, so a nested key counts) and a fresh `.crew/.verify-gate.lock` with no owner file each stand the gate down with exit 0 before the trust check: nothing runs, and the lock case says `NOTHING WAS VERIFIED this turn` (both verified), so a repo can switch its own gate off but cannot make it run; (6) a lock note naming another host is judged by age alone (a missing, empty or foreign-host note older than 30 s is broken), as before.

## Verify gate prints one line, or says "unchanged since last Stop"

Since crew 1.2.39 (L-0796) the Stop gate is quiet. It prints one verdict line, then each failure
exactly as before, and keeps the rest in `.crew/.verify-gate.log`:

```text
verify-gate: FAILED 1 cmd | PASSED 14 cmd | NOT VERIFIED 5 item(s) (reach 2, over-budget 1, dirty tree 0, deferred 1, skipped 1, other 0) | credited 3 | budget 41s/60s | detail: .crew/.verify-gate.log
```

- **Where did the pricing, `env pinned`, `PASSED on this exact tree` and per-rule seconds lines go?**
  Into the log, which holds the complete text of the last run. Run the gate with `--verbose`
  (`-Verbose` in the PowerShell flavour) or set `CREW_VERIFY_VERBOSE=1` to get them on screen. `--ci`,
  `--all` and `--price` always print everything, so CI logs and `/crew:verify` look as they did.
- **Units.** FAILED, PASSED and credited count commands; NOT VERIFIED counts items: a rule for
  reach, over-budget, dirty tree and deferred, but a command for skipped (exit 77) and for credits
  withdrawn because the tree moved (under other). Do not add the two units together.
- **`NOT VERIFIED` is not `PASSED`.** A deferred, skipped, reach-excluded, over-budget or dirty-tree
  rule is counted under NOT VERIFIED; `other` is a rule the gate could not classify. Run
  `/crew:verify --all` to run them.
- **`verify-gate: unchanged since last Stop (N failing, M NOT VERIFIED): <command> | detail: <log> | ...`**: the same
  session is failing the same way it reported on the last Stop, so the full block is not repeated.
  The line names `.crew/.verify-gate.log`, which holds this run's full output. If that log
  cannot be written the gate never prints this line: it prints the full block instead.
  The turn is still blocked (exit 2). A new session, a changed failure, or deleting
  `.crew/.verify-gate.last-stop` prints the full block again.
- **`detail: unavailable`**: `.crew/.verify-gate.log` could not be written (a directory in its
  place, a read-only `.crew`). The full text is printed instead of a pointer to it.

## Verify gate says COULD NOT TELL

`verify-gate.sh` (T-0082). A rule counts as passed only when its wrapper ended with status 0
**and** left a completion record saying the rule exited 0. Anything else that is not a plain exit
status is FAILED as "could not tell": the gate prints `VERIFY FAILED: <cmd>`, then
`verify-gate: COULD NOT TELL (<reason>): <cmd>`, exits 2, and neither marker advances. The summary
adds `verify-gate: N rule command(s) COULD NOT BE JUDGED - counted as FAILED`. The reasons:

- **"exit status N, above 128 and not a signal number - the rule's own status"** (N from 193 to
  255; signals stop at 64): the rule itself exited that code - 255 is common from `ssh` or a shell
  error. It is still could-not-tell, because nothing distinguishes it from a crash code.
- **"exit status N: ended by signal N-128, or the rule's own status"** (N from 129 to 192): the rule was
  killed (137 is KILL, 143 is TERM) - an OOM kill, an outside `timeout -s KILL`, a CI step limit - or
  it really exited that code. Re-run the command by hand and see which.
- **"the rule's runner ended with status N before it recorded a result"**: the wrapper around the
  rule was itself killed before it could write the record, so the rule's own result is unknown.
- **"no completion record"**: the wrapper ended 0 but the record is missing, empty, not 1-3 digits or
  above 255 - the shape a native Windows kill that reports exit 0 leaves. Nothing about the rule can
  be told from that run.
- **"the rule's shell could not be started"** (the PowerShell gate, deleted in L-0869, only; no current message): the resolved bash vanished or would not
  launch for this rule. Before T-0082 this rule silently inherited the previous rule's pass.
- **"cannot create an output-capture file or a completion-record file"** or **"no usable bash
  resolved"**: the existing refusals, now named as could-not-tell.
- **"the gate received TERM while this command was running"** the gate itself was
  signalled mid-rule; it still exits 128+N.

The command log carries status `unknown` for such a rule; the record sync leaves that rule's entry as
it was and the tree-pass cache never stores it. The gate still waits as long as a rule runs - a hung
rule is not ended by the gate.

The CI receipt (`ci_receipt.py`, L-0673) lists such a command as `UNKNOWN`, and so a command the
gate named failed, skipped or could-not-tell but never finished (a gate killed mid-rule). A log
whose `verify-gate: <N>s total across` line does not come after its last per-rule line records
`log_complete: false`; when the gate also exited non-zero, the job summary says the list is
partial. The list is informative only: what the receipt accepts did not change.

## A diagram check fails in CI with no reason, or "Running as root without --no-sandbox"

Headless Chromium, which `mmdc` drives, refuses to start as root unless puppeteer passes
`--no-sandbox`, and CI containers run as root. A hand-written `_verify` case that calls `mmdc` bare
fails there, and an older `_verify/run-all.sh` or `_verify/smoke.sh` threw the check's output away, so all the
log said was `FAIL <name>`.

- **Use the ready case.** Copy `plugin/crew/skills/crew-setup/templates/cases/diagrams-render.py` into
  `_verify/cases/` (crew-setup does this itself in a repo that has `.mmd` files). It passes the same
  `--no-sandbox` puppeteer config as `plugin/crew/skills/crew-diagrams/scripts/render.sh` every time, renders to a temp directory,
  prints mmdc's own last lines under a failed source's `FAIL` line, and exits 77 (SKIP) where `mmdc`
  is not installed. `DIAGRAMS_DIR` points it at a directory other than `docs/diagrams`. An older
  `_verify/run-all.sh` runs `cases/*.sh` only and says nothing about this `.py` case, so add
  `run "diagrams-render" python3 _verify/cases/diagrams-render.py --env "$ENV"`
  to it.
- **See why a check failed.** The current template runners print the last 5 lines of a failing
  check's output under its `FAIL` line and report exit 77 as `SKIP`, not a failure; a run with no
  failure but such a skip exits 77 itself, so crew's verify gate records it skipped, not verified. A repo set up
  earlier keeps its old runners. For the regression suite, move to the template's `run-all.py`. In `smoke.sh`,
  replace the counter line, the `check()` function with the `CUR_OUT` / `cleanup` / `trap` lines above it,
  and the final count and exit lines from the template. Copying
  `check()` alone breaks the old `_verify/smoke.sh` on the first exit 77 (`SKIP` is unset under `set -u`).

## Autopilot in a worktree, and the refresh check

- **Symptom: autopilot stops with `cannot tell whether <id>'s direction is approved` in a
  worktree.** `crew_autopilot.py next` looks for the ticket's `.work/INDEX.md` row in the checkout
  it runs in, and — since crew 1.0.349 — in the main checkout (the first record of
  `git worktree list --porcelain`) when this one has none. `.work/` is git-ignored, so a lane
  worktree made from another branch starts with no INDEX at all.
  **Check:** the stop's reason names every INDEX.md it asked, or why the main checkout could not be
  read (a failed listing, a bare repository). `--json` names the file that answered as
  `index_source`:
  ```bash
  python3 "<crew>/hooks/scripts/crew_autopilot.py" next --root . --ticket <id> --json
  ```
  **Fix:** add `<id> | ready | <risk> | <repo> | <title>` to either INDEX once the direction is
  agreed. Two other stops come from the same read: `index-disagreement` (both INDEX files have a row
  and the status cells differ — make them agree), and `folder-elsewhere` (the ticket's folder is
  only in the main checkout). Copy the folder with the `cp -r` the reason prints; autopilot never
  reads a spec or plan from another checkout, because the scope guard reads Touch from this one.

- **Symptom: the refresh check says `fresh-uncommitted`.** Every artifact the ticket reaches is
  current, but a refreshed file is not committed — the map, a diagram source or render, anything
  under the graph dir, or any other path under the refresh-artifact dirs (`.claude/rules/`
  included). `fresh` means current **and** committed, so `/crew:done` check 4 refuses it.
  **Check:** the `uncommitted:` line lists the paths:
  ```bash
  python3 "<crew>/hooks/scripts/crew_refresh_check.py" --root . --ticket <id>
  ```
  **Fix:** commit exactly those paths and re-run until it says `fresh`; autopilot does it for you
  as its `commit-refresh` phase. The commit changes no byte of the working state the review bundle
  is built from, so a review receipt stays current and no new round is needed. A file graphify
  writes and git ignores (`manifest.json`, `cache/`) never counts.

## Wave refuses a cross-session dependency

A wave ticket may depend on a ticket another session works, written `<channel>:<id>` or
`<channel>:<repo>:<id>` in the set file's `deps` or the INDEX row's `(depends on ...)`. The wave
fetches `crew-coord/<channel>` from `coord.remote` (default `origin`) and counts the dependency
closed only when exactly one claim for that id reads `done`. Every line about the peer's claim is
peer-written data and ends `[peer-written]`.

| `crew_wave.py plan` says | Means | Do |
|---|---|---|
| `dependency <channel>:<id> is not closed: the peer claim reads working (...)` | the peer is still on it; `owner unknown` in the brackets means its heartbeat is past the TTL | wait for the peer's `done`, or take the ticket out of this wave |
| `... reads released (...); only done closes it` | the peer gave the ticket back unfinished | agree with the peer who finishes it; `released` never closes it |
| `dependency <channel>:<id> unknown: no claim for <id> on crew-coord/<channel>` | nobody on the channel has claimed that id | check the id and channel with `crew_coord.py status --channel <channel>` |
| `... unknown: 2 repositories on crew-coord/<channel> hold <id>; name one as <channel>:<repo>:<id>` | the short form is ambiguous | write the long form, with the repo key `status` prints |
| `... unknown: its claim ... is corrupt (...)` | the claim file does not parse | the claim's holder or the owner repairs it; the wave never guesses |
| `... unknown: crew-coord/<channel> does not exist on <remote>` or `could not fetch ...` | the channel is absent, or the remote cannot be reached | check the channel name and `coord.remote`, then plan again |
| `... unknown: '<remote>' (coord.remote) is not a configured remote` | `coord.remote` names no remote of this checkout | `git remote add <remote> <url>`, or fix `coord.remote` |
| `dependencies unknown: ...` | a dependency is not `<id>`, `<channel>:<id>` or `<channel>:<repo>:<id>` | fix the set file's `deps` or the INDEX row; `crew_wave.py set` refuses a malformed one |

## Wave refuses a ticket's contract

A ticket that built against a contract version (`crew_contract.py build-against`) keeps a binding
in `.work/tickets/<id>/contracts.json`, naming the git remote it was built on. The wave checks each
binding, on that remote, after the ticket's dependencies;
run the same check alone with `crew_contract.py verify --ticket <id>` (exit 0 current, 1 changed,
3 cannot tell).

| `crew_wave.py plan` says | Means | Do |
|---|---|---|
| `contract <n> v<N> changed since <id> built against it (...)` | the channel no longer shows that version with the bound hash, a matching body, status `built-against` and this ticket in `built_by`: someone rewrote it | do not rebind: agree a new version (`put --name <n> --new-version --ticket <new id>`) and a new ticket on each side, then build against it |
| `contract <n> v<N> unknown (...)` | the fetch failed, the binding's remote is no longer configured, the channel or the version's files are missing, or the record is corrupt | fix what the brackets name (remote, channel name), then plan again; nothing is assumed current |
| `contract bindings unknown (...)` | `contracts.json` cannot be checked, does not parse or holds no binding | restore the original file (its permissions, or a copy) if you have one; otherwise treat the contract as changed and agree a new version and a new ticket on each side. Do not delete it and run `build-against` again: that records whatever the channel holds now, a rewrite included. It is never read as "no bindings" |

A newer version on the channel is information only and never refuses. The check writes nothing.

## Promote gate blocks a worktree deploy

`promote-gate.sh` / `.ps1`, the `PreToolUse` hook on declared `deploy` commands. Since T-0505 it
judges **the tree the deploy runs from**: the Bash call's `cwd`, moved by a leading `cd <dir> &&`
and named by any `git -C <dir>`. That tree must be a worktree of the same repository, clean, and at
every literal sha the command names. `.crew/verify.json`, `.work/PROMOTIONS.md` and the
`.crew/.approved-<env>-<sha>` markers are still read from the session's project directory.

**It is one process (crew 1.3.41).** The gate used to start about forty-five (eight pythons, a dozen `git` probes), which on
Git Bash took 19-20 s best case and timed out at 20 s; now the shell starts one python and that python decides. It keeps one deadline
counted from its shell's start, `promote.deadlineSeconds` (null: the hook timeout less 4 s, 16 s of 20). If a deploy still ends in
"inside the gate's deadline" on a very loaded host, the deadline expired before the gate finished: that is a block, not a timeout.
A number above the hook timeout less 2 s is clamped; the hook timeout itself is not a setting.

- **"the tree this deploy runs from ('...') is dirty"** names the tree it judged. If that is the
  main checkout while you meant a worktree, run the command there: `cd <worktree> && <deploy>`, or
  enter the worktree first. A dirty main checkout no longer blocks a clean worktree.
- **"has rows for sha X ..., but the newest row is not all-pass"** (L-0665): the newest
  `.work/PROMOTIONS.md` row for that environment and sha is a failure, a `not-run` row from
  `crew_ghdeploy.py record`, or anything but three `pass` cells; an older pass no longer counts. Re-run
  `/crew:promote <upstream>` for that sha and let it append its row.
- **"DEPLOY NOT RECORDED" for a sha no deploy ran at**: before L-0689 a command that was a FRAGMENT
  of a declared deploy (`git rev-parse HEAD`, `development`) matched it, and the gate wrote
  `.crew/.deploy-in-flight` for a deploy that never ran. A command now matches only when it
  contains the declared text. A stale marker left by an older crew names that sha; check that no
  deploy ran, then delete `.crew/.deploy-in-flight` by hand. If a real deploy is now unmatched,
  its runs are shorter than the declared text: declare the shortest text every real run contains.
- **"no all-pass row for sha X"** where X is the worktree's sha: the upstream environment passed a
  different sha. Promote the worktree's sha upstream first; a row for the main checkout's sha does
  not carry over.
- **"PROMOTION BLOCKED (workflow dispatch): python could not be found ..."** (L-0664, PowerShell
  tool): the map declares a dispatch deploy, the command names `gh` with `workflow` or `dispatches`,
  and no python resolved to read it. Install Python 3 or put it on PATH; this is not a pass.
- **"PROMOTION BLOCKED (workflow dispatch): the gate could not tell ..."** (T-0062 on the Bash tool,
  L-0664 on the PowerShell tool):
  the command is a `gh workflow run` or `gh api .../dispatches` and the map declares a dispatch
  deploy, but crew cannot read the line with certainty (a variable, a substitution, double quotes,
  a pipe, `--json`, `--input`, `-F k=@file`, a workflow id or display name), or a declared workflow
  fits no single environment. Spell it as the declared deploy is - plain literal words, the
  workflow's file name, the declared inputs with their declared values.
- **"the command names commit '...', but the tree it runs from ... is at ..."**: a literal
  `ref=<sha>` that is not the tree's HEAD. Deploy from a tree at that sha, or drop the literal.
- **"changes directory after it starts"** (a later `cd`, `bash -c 'cd ...'`, `env -C`, `make -C`),
  **"names more than one tree"**, **"not a form the gate reads with certainty"** or **`--git-dir`**:
  the gate will not guess. Put a single literal `cd <dir> &&` first, or use `git -C <dir>` - and
  note the directory the command itself runs in must be clean too.
- **"index entries flagged skip-worktree or assume-unchanged"**: those flags hide edits from
  `git status`; clear them in the tree being deployed.
- **"has uncommitted changes: it ..."** also fires when the map is deleted or untracked, or edited
  under skip-worktree: the gate compares the file with HEAD's copy, not with `git status`.
- **".crew/verify.json in the project dir ... has uncommitted changes"**: commit or revert the map;
  an uncommitted map is not policy. Since crew L-0768 this fires only when the project dir's map is
  the policy: the deploy runs from the project dir, or the deployed sha carries no map ("carries no
  committed .crew/verify.json"). A worktree deploy reads the map committed in its own sha.
- **"the map committed in the deployed sha ... does not declare it"** (L-0768): the project dir's
  map matched the command to an environment the deployed sha's own map lacks. Deploy a sha whose
  committed map declares it.
- **A waiver on the release branch is ignored** (crew before L-0768): older gates read the main
  checkout's map for a worktree deploy. Update crew; the waiver must be committed in the sha deployed.
- **"records the short sha X"** (L-0703): a `requires` row counts only with the full 40-character
  sha. Re-run the upstream promotion, or rewrite the row with `git rev-parse HEAD` of the tree that
  passed, after checking it is that commit.
- **"requires an accepted review of the sha being deployed"** (L-0703): no ticket's accepted
  receipt was of a tree identical to the one being deployed. A merge commit whose tree differs from
  the reviewed head (main moved, or a bump landed after the review) is not covered: deploy the
  reviewed head, or review the merged tree. An environment that genuinely takes unreviewed builds
  sets `requireReview: false` plus a `reviewReason` in the committed map. "could not tell ... did
  not finish" means the receipt check ran past the gate's 16s deadline; "no usable python" means
  the gate cannot evaluate at all - install python 3.8+.
- Never route around a block by running the deploy yourself with `!`. `/crew:promote` fixes the
  precondition the message names and asks you only for a `requireHuman` yes or a genuinely
  interactive step.

## The run could not be identified

`crew_ghdeploy.py identify` (a `github` environment under `/crew:promote`, L-0645) ends with
`result=could-not-tell reason=<code>` and exit 3. It names a run only when exactly one new run fits;
it never picks among candidates.

- **`two-candidates`**: two new `workflow_dispatch` runs of that workflow, on that ref, by the same
  actor, appeared in the window - usually two dispatches at once. Set `correlationInput` on the entry
  and put that input in the workflow's `run-name`, so each run's title carries its id.
- **`none-in-timeout`**: no new run within `identifySeconds` (default 120). Check the dispatch
  really ran (its own Bash call, not blocked), then raise `identifySeconds` (10 to 900) if runs are
  slow to appear.
- **`correlation-not-found`**: new runs appeared but none had the correlation id in its title. The
  workflow's `run-name` must include the `correlationInput` input; there is no fallback to time.
- **`stale-prepare`**: `prepare` ran more than 600 seconds ago. Run `prepare` again, then dispatch.
- **`state-file-missing` / `state-file-unreadable`**: run `prepare` first; never edit
  `.crew/.ghdeploy/<env>-<N>.json` by hand.

Do not pick the run from the Actions tab and carry on: run `crew_ghdeploy.py record`, which writes
`could-not-tell` and a `not-run` row, and decide from there.

## Environment guard refusals

`env-guard.sh` / `env_guard.py`, a `PreToolUse` hook on `Bash` and `PowerShell` (L-0772). **Ships
off** (`guards.profile: off`); turn it on with `{"guards": {"overrides": {"envGuard": "report"}}}` and read
`.crew/guard.log` before enforcing with `"block"`. A refusal names labels only, never a value.

- **`env-dump:<form>`:** the command prints the whole environment. Read the one variable you need by
  name (`printenv PATH`, `echo "$HOME"`, `$env:PATH`).
- **`secret-read:<form>`:** it prints a credential-named variable. Use it without printing it
  (`curl -H "Authorization: Bearer $TOKEN"`), or test that it is set (`[ -n "$TOKEN" ]`).
- **`could-not-tell:<why>`:** it could not read the command well enough: an unbalanced quote,
  `eval "$X"`, `bash -c "$CMD"`, `eval "$(ssh-agent -s)"`, nesting deeper than 8, a globbed or
  brace-expanded program name (`/usr/bin/en?`, `e{n,}v`), a program from an expansion with a default
  (`${X:-env}`), inline code that reads a variable whose name is not a literal (`os.environ[name]`),
  a shell or interpreter left to read its code from stdin (`echo env | bash`, `bash < f`, a bare
  `python3`), a command substitution
  inside `(( ))`, or a non-literal path ending in `environ` (`cat $d/environ`). Write the command
  out literally. Under `report` these are logged, not refused.
- **Refused although the config says `off`, with no python:** the launcher refuses every call in a repo with a
  crew config then, whatever it says. When python runs but the guard's own file fails, the shell
  fallback reads the config
  file itself and arms the guard for a file it cannot judge: unreadable, under a directory it cannot
  enter, not one strict JSON object (a trailing comma, a comment, a bare word), holding a `\u`
  escape, or with `envGuard` set to anything but `off` anywhere
  in it, an explicit `null` included. Fix the file, or make python available to the hook.
- **A `/proc/*/environ` mention** outside a `git commit -m` message, a `grep` pattern or `echo` text
  (a `sed` script, a `find -name`) is refused too: a known false positive.

## Cloud guard false positives

`cloud-guard.sh` / `cloud_guard.py`, a `PreToolUse` hook on `Bash` and `PowerShell`. **Ships off**
(`guards.profile: off`); turn it on with `{"guards": {"overrides": {"cloudGuard": "report"}}}` first to see what
it *would* refuse before enforcing with `"block"`.

- **A production-labelled environment that is not live yet keeps being refused.** Do not turn the guard
  off for it: list it. In `.crew/config.json` (the repo file; the machine file cannot supply it)
  set `{"environments": {"preProduction": {"acme-new": {"reason": "stood up in November, no
  customer traffic yet", "targets": ["acme-new-web1", "acme-new-db1"]}}}}`. Names and `targets` are
  exact, the `reason` is 10+ characters, and a malformed entry makes every environment unknown (so
  the refusals get stricter, not looser: the deny message says which entry is wrong). A listed name
  is judged non-production for a non-destroying `terraform apply` or deploy dispatch, and
  `prodDatabase` / `prodServer` let a command through when every production target on it is the
  name or one of its `targets`. A destroy, an unlisted host on the same line and every other guard
  are unchanged. Each use prints `crew PRE-PRODUCTION EXEMPTION` on screen and stderr and logs
  `env:preProduction:<name>` to `.crew/guard.log`. Remove the entry when the environment goes live
  (`docs/crew/config-rationale.md`, "Pre-production environments").

- **A PowerShell command is refused for text that looks quoted or commented.** Where crew cannot be
  sure a string or a comment ends where PowerShell ends it, and would otherwise let the command
  through, the guard judges it once more with comments blanked and that quoting made plain; this only
  adds refusals and asks. Read the command for a guarded operation that the quoting may not keep
  inside a string.

- **SQL text that merely looks destructive is not blocked.** `DROP`/`TRUNCATE` inside a string
  literal or a comment does not count: the guard strips literals and comments before matching, read
  both as standard SQL and as MySQL, because the two dialects disagree about what `\'` and `--` mean
  — a payload is flagged only if **either** reading still shows the keyword outside a literal. So
  `psql -c "SELECT 'DROP TABLE x' AS s"` and `psql -c 'SELECT 1 -- DROP TABLE x'` are both allowed
  (`plugin/crew/tests/test_cloud_guard.py`, cases `sql-literal`/`sql-comment`/`sql-block-comment`).
  If a query like this is still blocked, the reason (`[sqlDestructive]` in the deny message) is worth
  reading closely — the keyword may genuinely sit outside every literal reading.

- **A PowerShell assignment or dot-sourced line is refused or asks (crew 2.0.121).** `$x = <command>`
  and `. <command>` run the command, so the guard judges a destructive one as it judges the command
  on its own. This covers `aws`, `az`, `Remove-Az*`, the listed AWS PowerShell removals, the SQL
  clients and `gh pr merge --admin`. A read-only call, a quoted value (`$x = 'az group delete'`), a
  comment, a dot-sourced script (`. .\build.ps1`) and each tool's own help and preview forms are
  not held:
  - `aws`: `--help`, `help` after the operation, `--generate-cli-skeleton`, `--dry-run` and
    `--dryrun`;
  - `az`: `--help` and `-h`;
  - `gh`: `--help`;
  - `Remove-Az*` and the listed AWS PowerShell removals: `-?` and `-WhatIf`.

- **A `sed` line is refused as text crew cannot read (crew 2.0.128).** The guard judges a command
  written after `sed`'s `e` as that command. It refuses an `e` with no command, an `s` with the `e`
  flag, and a script `sed` itself would not accept, because what would run cannot be read. Run the
  command directly (for example from a `while read` loop) instead of through `sed`, or correct the
  script. A script built from variables that does not read as `sed` can be refused when the same
  command names a tool or operation the guard judges: write the numbers in. A line that hands `sed`
  more text than crew reads, usually a long value repeated in a script, is refused.

- **An `awk` line is refused as text crew cannot read (crew 2.0.143).** The guard judges a command
  an `awk` program passes to `system` or to a pipe. It refuses one whose command is made while `awk`
  runs (`system($0)`), a shell that is handed text to run, a program that loads code or calls a
  function by a name made while it runs, and a program it cannot split that may start a command.
  Run the command directly, or write the program name into the `awk` program. A line that hands `awk`
  more than crew reads, or than it reads in the time it allows, is refused.

- **Some help and dry-run forms are allowed, and some are still classified as destructive.**
  Allowed:
  - terraform's `-help`, `--help` and `-h`, as in `terraform destroy --help`;
  - `aws ... --dry-run` and `--dryrun`, unless a later `--no-dry-run` or `--no-dryrun` cancels it;
  - `help`, `--help` and `--generate-cli-skeleton` on `batch-delete-*` and the other operations the
    configuration reference lists as added, as in `aws ec2 deregister-image help`;
  - `-WhatIf` on a `Remove-Az*` cmdlet or a listed AWS PowerShell removal cmdlet, as in
    `Remove-EC2Instance -WhatIf`, when it is written as a parameter. `-WhatIf:$false`, or a `-WhatIf`
    that could be another parameter's value, is judged;
  - `-?` on a listed AWS PowerShell removal cmdlet.

  Still judged: `help`, `--help` and `--generate-cli-skeleton` on the `delete*` and `terminate*`
  operations and on `aws s3 rm`/`rb`, as in `aws ec2 terminate-instances help`; `az group delete
  --help` or `--dry-run`; and `Remove-AzResourceGroup -?`. There is no key that special-cases these.
  If you need to run one unattended, use `report` mode while testing, or approve the one-shot marker
  the deny message names. A literal `gh workflow run ... --help` (or `-h`) prints help and dispatches
  nothing, so that line is not judged.

- **A `python3`/`node` line is refused as "a terraform-family line with python code that ...".**
  (L-0871, crew 1.2.63; before it the denial quoted an unrelated word such as `'^JIRA_'` or `'<<'`.)
  With `guards.overrides.terraformApply` armed, interpreter code is refused only when it names terraform,
  terragrunt or tofu (in the code or anywhere on the line), or reaches a process and builds the
  name: the denial says which, for example `python code that spells 'terraform' out of fragments`
  or `builds a name at run time ('chr(')`. `import os`, `import requests`, `os.environ.get(...)`
  and `node -e "console.log(process.env.X)"` alone are allowed. Since CLDDEV-178, Python that
  crew can show starts no process is allowed whatever it names or builds: quoted `-c` code, a
  quoted heredoc or here-string, importing only listed data modules (under `python -I`, except
  `sys`), with no `exec`, `eval`, `getattr` or underscore attributes and no import after a file
  write. A `pathlib` move or write counts as one under any name (`from pathlib import Path as P`,
  `import pathlib as pl`, `type(p)`), called off the class or an instance, with the destination
  given by position or as `target=`; a `pathlib` class or `type` that is passed on or rebound
  is not vouched for. `subprocess`, `importlib` and a module from the repo are judged as before. Code under a
  source codec comment other than UTF-8, ASCII, Latin-1 or cp1252, or with a name crew cannot
  resolve, is refused; under ASCII, Latin-1 or cp1252 the code must also be all ASCII. **Fix:** write the command plainly
  (`terraform apply` as its own command, where it is judged), or keep the name out of code that
  starts a process. Code that reads its command from the environment or a file and never names the
  tool is not caught (the credentials boundary is the control).

- **A `sed -n "${n},$((n+60))p" file` line is refused as "a terraform-family line with a word that is
  not a plain literal".** With `guards.overrides.terraformApply` armed, a sed script made at run time
  could hold sed's `e` command, which starts a program, so the line is could-not-tell. The word the
  refusal quotes is the first one that is not plain, not always the cause. A line made only of these
  parts is allowed (CLDDEV-247): `cd DIR`; `grep PATTERN FILE | head`; `echo "$n"`; a path in a
  one-letter variable (`S=/some/dir`, then `$S/file`); a line number; and the `sed -n` range, whose
  output may go to `head`, `tail` or `grep`. A line number is
  `n=$(grep -n PATTERN FILE | head -1 | cut -d: -f1)` (or `tail -1`, or `grep -n -m1` without
  `head`), `n=$(wc -l < FILE)`, `n=$(grep -c PATTERN FILE)` or `m=$((n+5))`, and the range may use
  only numbers set earlier on the same line. The end of the range may also be `\$`.
  Join the parts all with `;` or newlines, or all with `&&`, never both. The name is one letter, a
  lowercase letter and a letter or digit, or `start`, `end`, `line`, `first`, `last`, `total` or
  `count`. Each `grep` reads one file and takes only `-n -i -E -F -w`, and the pattern may not name
  terraform, terragrunt, tofu, `apply`, `destroy` or `workspace`. The same line inside `bash -c` is
  still refused. **Fix:** use that form, or run the `grep -n` first and write the numbers into
  `sed -n 120,180p file`.

- **A workflow dispatch is refused as "could not tell" although it looks fine.** With
  `environments.workflows` set, a `gh workflow run` or `gh api .../dispatches` line is judged only
  when every word on it is a plain literal (letters, digits, `_./:=@%+,-`) or one whole
  single-quoted word, joined only by `;`, `&&`, `||`, `&`, newlines, `>`/`>>`/`&>`/`&>>` to a plain
  word and `2>&1`. A pipe, any `<`, double quotes, `$`, a glob, `bash -c '...'`, `xargs`, a
  command word built at run time (`$X $Y run ...`, `Start-Process $x`, an alias to a variable), gh
  reading stdin or a file (`--json`, `--input`, `-F k=@f`), and a malformed `environments` block
  in either config layer make the line could-not-tell: it asks when you are there and is denied
  unattended at every setting. **Fix:** write the literal form —
  `-f environment=staging` instead of a `--json` body, `'Deploy Staging'` instead of
  `"Deploy Staging"`, `> log` instead of `| tee log`, the value instead of `$ENV` — or approve the
  one command with the marker the refusal names (it covers those exact bytes only). Other `gh`
  commands (`gh pr create --title "..."`) are never gated.

- **An "unpinned" repo makes an ordinary destructive command ask or deny, even when it is obviously
  fine.** With no `cloud.*` pins, a read-only command (`aws s3 ls`, `az group list`) runs unchecked
  — but *any* destructive command has an identity the guard cannot vouch for, which is **unknown**,
  and unknown is never allowed unattended: it **asks** when a person is there to answer and is
  **denied** when not (`CREW_UNATTENDED=1`, `CI`, or a non-interactive session). This is the rule
  most likely to surprise a first-time user, because it fires even in a repo that has never
  configured anything cloud-related.
  **Fix — pin the identity this repo may act as**, in `.crew/config.json` (repo-only; a
  machine-global `cloud` block is ignored):
  ```json
  { "cloud": {
      "awsProfiles": ["acme-dev", "acme-sandbox-*"],
      "awsRegions": ["eu-west-1"],
      "azureSubscriptions": ["00000000-0000-0000-0000-000000000000", "Acme Dev"] } }
  ```
  A profile/region/subscription outside the pins is denied outright (`[cloudIdentity]`). Static
  `AWS_ACCESS_KEY_ID` credentials, `Remove-Az*`'s saved PowerShell context and the AWS PowerShell
  remove cmdlets' session credentials are **always** unknown — the guard has no way to read them —
  so pinning does not silence those; only removing the static keys or using the CLI with
  `--profile`/`--subscription` does.

### Unattended launch refuses

`crew_unattended.py launch -- claude ...` starts an unattended session holding sealed, owner-named
cloud credentials, or refuses and starts nothing (plugin README, "Unattended runs: sealed cloud
credentials"). Run `python3 "<crew>/hooks/scripts/crew_unattended.py" check --root .` to see every
check without launching. Each line is `ready`, `refuse` or `unknown` (could not tell, which also
refuses).

- **`config: no read-only identity named`** (or `no unattendedCloud in the machine config`). The
  defaults name nothing. **Fix:** name the read-only role in `~/.claude/crew/config.json`, never in
  the repo (a repo copy is ignored and reported): set `unattendedCloud.aws.readOnly.profile` and
  `unattendedCloud.aws.readOnly.identity`, the assumed-role ARN prefix ending in `/`.
- **`config: environment X is not nonProd`** or **`no machine entry for nonProd environment X`.**
  `--environment` needs both the repo's `environments.nonProd` to match the name and a machine
  `unattendedCloud.aws.nonProd` entry for it. There is no production entry, by design.
- **`provider not implemented`.** Only `aws` is read; remove the other key.
- **`export: no SessionToken ...: these are static keys`.** The profile resolves to long-lived
  keys. **Fix:** point it at an SSO or assume-role profile; crew never runs `aws sso login` for you.
- **`export: credentials expire in under 15 minutes`** or `export ... exited`: refresh the
  profile's session yourself (`aws sso login`), then retry.
- **`identity: STS says ..., expected ...`.** The exported credentials are a different role than the
  one named; a `:user/` ARN is a long-lived IAM user and always refuses. Fix the profile, or the
  prefix if the role was renamed.
- **`sandbox: unavailable: apply-seccomp: write /proc/self/setgroups ...`.** Claude Code's sandbox
  starts but cannot run commands on this host (measured with
  `kernel.apparmor_restrict_unprivileged_userns = 1`). Every launch refuses until the host owner
  makes the sandbox usable or runs unattended work as a separate OS user or container.
- **`settings: <file> sets sandbox`** or **`allows Read(...)`.** The repo's `.claude/settings.json`
  or `.claude/settings.local.json` tries to shape the sandbox or widen reads. The sealed session
  never loads those files, but the launcher refuses rather than trust that. **Fix:** remove the key
  from the repo's file, or run that work attended.
- **`settings: ... sandbox.excludedCommands`**, **`allowRead entry ... could re-open a credential
  store`** or **`sandbox.filesystem.disabled`.** Your `~/.claude/settings.json` loads in the sealed
  session and would let a command run unsandboxed or re-open a store. **Fix:** move the entry out of
  your user settings (or narrow the `allowRead` away from the stores), then retry.
- **`sandbox: the session can read a store: OPEN <path>`.** The sealed settings did not hold for that
  path (a managed or user setting may be widening it). Nothing launches; find the setting.
- **`sandbox: store not reported`, `could not tell`, `no end marker`, or `probe made no tool
  call`.** The probe did not measure every store, or its output was cut short; retry, and treat a
  repeat as a host problem, not a pass.
- **`refuse command: ...`.** `launch` runs `claude` only (an executable file or a name on `PATH`),
  and supplies `--settings` and `--setting-sources` itself.

## Obsidian

See [Memory and Obsidian](memory-and-obsidian.md) for setup. What goes wrong day to day:

- **Symptom: nothing is being captured / gardened.**
  **Check:** is the *primary* vault reachable? Capture, import and the gardener write to the primary
  vault only, and **never** fall back to a recall vault. If the primary is unavailable — an
  unmounted drive, a renamed folder — they write nothing and say why on stderr; the session itself
  is never blocked. `$VO adopt` shows which vault is currently `primary`.

- **Symptom: recall never surfaces anything you know is in the vault.**
  **Check:**
  ```bash
  python3 "<crew plugin root>/hooks/scripts/crew_context.py" --stats
  ```
  Read the `miss reasons` line. `cli-missing` means `obsidian-vault` is not installed where crew can
  find it; `cli-exit-N`, `cli-timeout`, `cli-bad-json` mean the CLI ran and failed; `no-vaults` means
  no vault is currently `primary` or `recall`; `no-hits` means the search itself found nothing. Only
  `no-hits` means "the vault genuinely has nothing relevant" — every other reason is a setup problem.
  Also confirm `context.enabled` is not `false` — recall and code-map injection are always on since
  1.0.0 while the context hook runs, so "no recall ever appears" with the hook switched off is expected.
  **Fix:** `$VO recall --query "<words you expect>"` directly, to separate "the CLI can't find it"
  from "the hook isn't calling the CLI". An empty answer can be the CLI's relevance floor or its
  excluded folders, not a missing note: the obsidian-vault recall CLI drops stop words, needs
  more than one matching word for a longer query, matches whole words only, and never reads
  `wiki/sessions/archive/`. Re-run with `--min-terms 1`
  (the floor off) and `--include-excluded` (read the archive) and read `below_floor` and
  `excluded_dirs` in the `--json` output to see which one hid it.

- **Symptom: the gardener seems to be falling behind.**
  It runs in bounded passes on purpose, not continuously: **at most 5 items or 10 minutes per run**,
  whichever comes first, on **one designated host**, one run at a time. A session whose transcript
  lives on another machine is left queued for that machine and does not spend one of the five slots.
  **Check:** `$VO queue` (what is waiting) and `~/.claude/obsidian/gardener.log` for lines starting
  `left queued`. **Fix:** run a bounded pass by hand (`/obsidian-vault:garden` or `$VO garden-run`),
  or drain a large backlog in batches: `$VO drain --apply --batches 4`.

- **Symptom: two machines sharing one vault seem to be racing each other.**
  They are not writing the same file: each host appends to its own
  `inbox/pending-reflect.<host>.md` and acknowledges to its own `inbox/reflected.<host>.md`, so two
  machines syncing one vault never contend for the same queue file. An older
  `inbox/pending-reflect.md` (no host suffix) is still read if present, so an old backlog drains
  rather than being stranded — it is just never written again.

- **Symptom: `/crew:brainstorm` or `/crew:fix` stops because `create` refused a ticket id.**
  On the Obsidian ticket board, `crew_tracker.py create` refuses an id it cannot
  prove is yours, and prints one of four lines (paths and ids here are examples).
  The first three begin `id taken`, and brainstorm and fix then take the next
  free id on their own. For any other refusal they stop and show you the line.

    - **Another repo owns it.**
      `obsidian: could not update: id taken: T-0060 on Board.md belongs to another repo (https://example.invalid/team/app, per T-0060.md), not this one (https://example.invalid/other/app): give this repo its own obsidian.boardDir`
      **Fix:** two repos share one board. Give each repo its own `obsidian.boardDir`.
    - **An older crew wrote the note's id lowercased.**
      `obsidian: could not update: T-0042 on Board.md belongs to another repo (https://example.invalid/team/app, per T-0042.md), not this one (https://example.invalid/Team/App): give this repo its own obsidian.boardDir; the note may carry this repo's id as an older crew wrote it (lowercased): if the card is this repo's, change the line to 'repo-id: https://example.invalid/Team/App'`
      **Fix:** since T-0071 an origin keeps the case of its user and path. If the
      card is yours, change the note's `repo-id:` line to the id it names.
    - **Nobody can tell who owns it.**
      `obsidian: could not update: id taken: could not tell whose card T-0042 is (no T-0042.md note names its repo-id); if it is this repo's, put 'repo-id: https://example.invalid/other/app' in T-0042.md`
      **Fix:** if the card is yours, add the line it names to the note (see "The
      ticket board" in [Memory and Obsidian](memory-and-obsidian.md)). If it is not
      yours, let brainstorm take the next id.
    - **Another session in this repo holds it.**
      `files: could not update: id taken: T-0050 is already ready "Fix tests"`
      **Fix:** none needed; `.work/INDEX.md` already has that ticket. This check
      runs before the vault is opened, so it wins even when the vault is missing.
    - **Crew cannot tell which repo this is.**
      `obsidian: could not update: could not tell this repo's identity: git gave neither an origin URL nor a common dir for <repo path>`
      **Fix:** run crew inside a git checkout. `git rev-parse --git-common-dir`
      must answer there.

## Auto wrap-up, clear and resume

See [Auto wrap-up, clear and resume](auto-cycle.md) for the full cycle that lets a long session
finish itself cleanly, clear, and pick up where it stopped — what wrap-up, auto-clear and resume
each do, the machine-global keys that turn auto-clear on, and every reason a clear can refuse
(logged to `.crew/.autoclear.log`).

### "auto-clear did nothing on Windows"

**Symptom:** auto-clear is on, a handoff is written and verified, and nothing types the configured
command — no keystrokes appear at all.

- **Check `context.autoClear.method`** with `/crew:config --explain` or `crew_config.py --explain`.
  On native Windows with no tmux pane, `"auto"` (the default) resolves to `"notify"`, not to any
  keystroke method — **this is not a bug**, it is the owner decision: crew does not type into a
  window it found itself on Windows. `"notify"` types nothing at all; instead the `Stop` hook prints a
  `systemMessage` telling you the handoff is written and verified and it is safe to run the
  configured command yourself.
- **`sendkeys` is gone.** The Windows keystroke method was removed in crew 1.2.61 (L-0727): a
  config that names it is refused with "sendkeys was removed in crew 1.2.61 (L-0727); use notify or
  tmux", and `crew_autoclear_setup.py apply-method sendkeys` refuses by name.
- **Fix:** treat the `notify` message as the intended behaviour, or run the session inside tmux
  (Git Bash or WSL), where `auto` picks `tmux`. See `plugin/crew/docs/crew/config-rationale.md.

### "bare /crew:autopilot stopped on a goal"

**Symptom:** `/crew:autopilot` with no argument stops naming autopilot goals, or a `fell through:`
line names a stopped goal.

With no usable handoff, a bare run looks for a running goal in `.work/autopilot/` before the active
ticket (the order is argument, handoff, running goal, active ticket, INDEX; L-0659).

- **`several autopilot goals are running: a, b`:** pick one: `/crew:autopilot --goal <slug>`.
- **`could not tell whether an autopilot goal is running: .work/autopilot/<slug>.json ... could not be
  read`:** the file is not JSON, not an object, or its `run.state` is not `running`, `stopped` or
  `done`. Fix or remove it; until then the active ticket is not driven, because a goal might be
  running. Naming the work (`/crew:autopilot <ticket>` or `--goal <slug>`) still runs.
- **`goal <slug> stopped: <reason>`** as a `fell through:` line: a goal you or a cap stopped is never
  resumed by a bare run; `/crew:autopilot --goal <slug>` resumes it when you choose to.

### "Claude Code compacted by itself"

**Symptom:** the session cleared or summarised itself with no `/clear` or `/compact` typed, and no
message about auto-clear ran first.

That is Claude Code's own **built-in auto-compact**, not this plugin. Crew neither causes nor
tunes it — `context.autoClear` and `context-watch.sh` only ever act *after* a handoff is written
and verified, and nothing in this plugin can trigger a compaction on its own. There is no crew
setting that changes when Claude Code's auto-compact fires.

**The one thing crew does around either kind of reset:** on the next `SessionStart` after any
`/clear` or `/compact` — self-initiated or Claude Code's own auto-compact — `handoff-read.sh`
reloads `.work/HANDOFF.md` back into context automatically, so a compaction you did not ask for
still resumes from the last written handoff rather than from nothing.

## Autopilot refused a successor plan after an automatic reject

- **Symptom:** `/crew:autopilot` stops with `refused: successor plan lacks <n> of <m> finding
  line(s), first: <line>` after it rejected a review round itself (`autopilot.maxAutoReplans`).
- **Cause:** after an automatic reject, autopilot approves a successor plan only when `plan.md`
  holds every `BLOCK|` and `FIX|` line of the rejected round verbatim, each as a whole line, as many
  times as the round carries it (L-0670). NIT lines are not required. `could not tell: ...`
  means the ledger, the rejected round's row or `plan.md` could not be read.
- **Check:** `python3 plugin/crew/hooks/scripts/crew_autopilot.py replan-check --root . --ticket
  <id>` prints `applies= ok= missing=` and the reason, and writes nothing.
- **Fix:** quote the missing lines in the plan, or approve it yourself with `/crew:approve <id>`,
  which this check never blocks.

## Verify gate says rules declare no `reach`

- **Symptom:** on Stop, `verify-gate: N rule(s) matched this turn declare no `reach`, so Stop did NOT
  run them` once, then on every later Stop one line: `NOT VERIFIED ON THIS TREE - N rule(s) with no
  `reach` not run on Stop: rules[...]` (L-0733; before it, a line per rule per turn).
- **Cause:** `.crew/verify.json` predates `reach`. A rule with none that wraps a script, uses shell
  syntax or names a remote verb is never run unattended on Stop - it may reach a live host. The
  notice is shown once per map content; `.crew/.verify-gate.reach-notice` remembers which.
- **Fix:** `/crew:verify --stamp-reach` shows what each rule would get; `--apply` writes the `local`
  and `network` proposals, and `--set N=local|network|host` decides a wrapper or shell rule. Review
  the diff and commit it on its own. `/crew:verify --all` runs every rule meanwhile.
- **Symptom:** `N unverified obligation(s) belong to a rule that was edited or removed and that no
  rule on the same paths replaced; NOT advancing the marker [record: <path>]`. **Cause:** a rule was
  removed, or its `paths` changed, after its entry was recorded. A rule edited in place (same paths)
  supersedes its old entry instead, which is dropped with a `dropped the obligation of rules[N]`
  line. An undeclared-reach orphan no longer holds the marker (it is counted in the summary line);
  any other kind does. Entries recorded before L-0733 are never superseded. **Fix:**
  `/crew:verify --all` in the checkout the `[record: ...]` path names (it clears only that
  checkout's record, and `--ci` never prunes it), or, when that would reach `network`/`host`
  targets, run the `verify_record.py forget-orphans` command the line names, from the repo root: it
  drops the orphans by name and runs nothing.

## A Stop that should have blocked said the hook script was missing

- **Symptom:** a rule failed, but Claude Code said `Hook script appears to be missing ... Treating as
  non-blocking. Run /plugin to reinstall` and the turn ended anyway.
- **Cause:** Claude Code reads a Stop hook that exits 2 with empty stdout and a stderr containing
  `No such file` or `can't open` as a missing script. A rule like `bash _verify/check.sh` whose
  script is gone fails with exactly that stderr.
- **Fix:** since L-0733 crew writes `VERIFY GATE: BLOCKED (exit 2)` to stdout on every exit 2, in both
  flavours, so the block holds. On an older crew, update the plugin; fix or remove the rule either
  way.

## Verify gate says the matcher is unavailable or empty

- **Symptom:** every Stop is blocked with `VERIFY GATE: matcher unavailable or empty at
  <path>/verify_match.py`, and no rule ran.
- **Cause:** the file that picks which rules run is missing, empty or unreadable. A plugin update that
  stopped part-way can leave it like that.
- **Check:** `ls -l` the path the message names.
- **Fix:** update the crew plugin, or reinstall it if the version is already the latest.

## An agent named in verify.json is not installed

`.crew/verify.json` travels with the repo; the agents its rules name do not. A rule asking for an
agent this machine lacks reviews less, and nothing in the output says so.

- **Symptom:** `/crew:status` prints `agents   MISSING <name> (verify.json rule: <paths>)`, or
  `/crew:review` reports a requested agent as a gap.
  **Check:**
  ```bash
  python3 "<crew>/hooks/scripts/verify_agents.py" --root . --check
  ```
  Exit 1 lists each missing name with its rule's paths. Exit 2 (`unknown`) means a plugin registry,
  a settings file or `verify.json` itself would not parse, so it could not tell; it never reads that
  as installed. Managed-policy agents and `--agents` agents are not checked.
  **Fix:** install the plugin or agent, enable the plugin (`enabledPlugins`; a narrower settings
  scope's `false` wins), or change the rule to an agent this machine has.

## Hook processes that spin or hang for hours after their session ended

A hook or shell process whose parent died has no one to stop it. Measured on one Windows host:
a bash guard at 27,604 CPU-seconds, a `python -` reading a program from stdin at 43,165
CPU-seconds, and 18 crew python guards blocked 4.5 to 36.7 hours at zero CPU.

- **Symptom:** a fan that never stops, or `python3` / `bash` processes years of CPU old whose
  parent is gone.
  **Check** (read-only, ends nothing):
  ```bash
  python3 plugin/crew/hooks/scripts/crew_reaper.py
  ```
  It prints one line per candidate: `would-kill` (an orphan that spins or is blocked past the
  limits), `report` (it has a live parent, so it is never ended; the owner chain is in the log),
  `skip` (protected, or it has a protected child) and `leave` (an orphan under the limits). Every
  decision is also a JSON line in `~/.claude/crew/reaper.log`.
  **Fix:** crew's own guards now end themselves at their hook timeout less 2 s (exit 124, which
  the dispatcher reads as the same fail-closed UNKNOWN as a timeout). For the rest, run
  `crew_reaper.py --apply` once, or opt in to the schedule: set `reaper.enabled` true (and
  `reaper.dryRun` false to let it end processes) in `~/.claude/crew/config.json`, then
  `crew_reaper.py --install-task --yes` on Windows or `crew_reaper.py --print-schedule` for cron
  and systemd `--user` text. Nothing installs the schedule for you.

## The temp directory fills with crew files

Earlier crew releases' test suites and auto-clear sender could leave files in the
system temp directory: `crew-completion-audit.*` markers, `tmp.*` auto-clear sender scripts
(`tmux send-keys ...` / `xdotool ...` followed by `rm -f -- <itself>`) and `tmp.*` fixture
directories from crew's shell regression suite. Enough of them exhaust the inodes, and the
guard and the Stop verify-gate then fail closed. Now every crew test runs with its own
`TMPDIR`, the sender deletes itself before it sleeps, and the shell suite removes every fixture it
makes.

- **Symptom:** `df -i /tmp` near 100%, or hooks failing on `mktemp`.
  **Check** (read-only):
  ```bash
  cd "${TMPDIR:-/tmp}"
  ls -d crew-completion-audit.* 2>/dev/null | wc -l
  grep -l -e '^tmux send-keys -t' -e '^xdotool ' tmp.* 2>/dev/null | wc -l
  ```
  **Fix (an owner action; crew itself never runs it):** with no crew session or test run active,
  remove what the check counted:
  ```bash
  cd "${TMPDIR:-/tmp}"
  find . -maxdepth 1 -name 'crew-completion-audit.*' -mmin +60 -delete
  grep -l -e '^tmux send-keys -t' -e '^xdotool ' tmp.* 2>/dev/null | xargs -r rm -f --
  ```
  Old shell-suite fixture directories are ordinary `tmp.*` directories (a `.crew/` and a
  `.git/` inside); read each before removing it.

## A setting seems to do nothing

**Symptom:** you set a key in `.crew/config.json` or `~/.claude/crew/config.json` and crew behaves
as if it were absent.

- **Check:** the `Inert settings (crew <version> does not act on them): ...` line at session
  start, the `inert` line in `/crew:status`, or `python3 "<crew>/hooks/scripts/crew_config.py"
  --root . --inert`. Each names `key=value (why)`: a ticket id means the installed crew does not
  implement it yet; `unknown key` means a typo or a key from another crew version; `global,
  repo-only` means the machine file may not set it, so it takes effect nowhere.
  For one read-only report across both files (removed keys, unregistered keys that crew's registry does not list and may still read, wrong-layer keys,
  out-of-range values, an old or newer schema) run `python3 "<crew>/hooks/scripts/crew_config_doctor.py"
  --repo .`: it prints key names and kinds, never a value, writes nothing, and exits 0 (nothing
  found), 1 (findings) or 3 (a file could not be read, is nested too deeply, or has a
  non-integer `schema`).
  Add `--apply` to remove only the removed (tombstoned) keys that still hold their old default:
  each file is backed up first (`<file>.bak-<UTC>`), every other key is kept as written, and a
  repo schema newer than the plugin is left alone. On the machine file it also re-binds a confirmed
  `guards.git.allow` receipt to the rewritten file, so the switch stays on (it never creates one).
  Kept values are preserved but the file is re-serialised (`1e5` becomes `100000.0`, `1.10` becomes `1.1`, `\u00e9` becomes UTF-8, inline arrays are expanded, the indent is normalised, a trailing newline is added). The backup is owner-only on POSIX only (on Windows its mode reads back 0o666, like the config itself). Each write holds the config lock crew's writers take, and nothing is written while it is held (a `<file>.lock` left by a killed process must be removed by hand). A writer that does not take the lock, such as a hand edit, can still lose a write between the final re-read and the replace; the backup holds what was read.
  The first session in a crew repo per version also checks both layers. It removes safe obsolete keys after a backup; a repo rewrite makes the verify gate run again. A formatting change, pending confirmation or uncertain or enabled `guards.git.allow` holds the machine file. Unreadable files retry next session. Review held keys before manual `--apply`, then check whether the switch needs confirming again.
- **Fix:** move a repo-only key into the repo's `.crew/config.json`, correct a typo, or wait for
  (or install) the crew version that brings the ticket. Nothing is refused while a key is inert.

## Graph refresh refused: secrets-denylisted path

graphify reads every file its ignore rules do not exclude and records the symbols it finds in
`graph.json`. For a file git tracks, `.gitignore` does not stop it: only `.graphifyignore` does.
So crew checks, before it names or runs a graph build, that the root `.graphifyignore` excludes
every file the secrets denylist matches.

- **Symptom: `refresh-check` prints `graph graphify-out: unknown - graphify would read N
  secrets-denylisted path(s) .graphifyignore does not exclude: ...; stop - a refresh cannot settle
  this`,** or `/crew:status` prints `graph-ignore  UNCOVERED`.
  **Check:** which files, and from which source.
  ```bash
  python3 "<crew>/hooks/scripts/crew_graph_ignore.py" --root . --check --json
  ```
  The denylist is the built-in patterns (`.env`, `.env.*` but not `.env.example`, `*.pem`,
  `*.key`, `*.p12`, `*.pfx`, `id_rsa*`, `id_ed25519*`), `.claude/secrets-denylist` if it exists,
  and every in-repo `Read(...)` rule in `permissions.deny` of `.claude/settings.json` and
  `.claude/settings.local.json`. `sources` in the JSON names which ones were read.
  **Fix:** add the missing patterns, then check again.
  ```bash
  python3 "<crew>/hooks/scripts/crew_graph_ignore.py" --root . --write
  ```
  It appends the missing patterns, then any flagged path they still miss (the denylist ignores
  case, `.graphifyignore` does not, so `.ENV` gets `/.ENV`), under one marked block, and leaves
  every existing line as it was. Commit `.graphifyignore`, then re-run the refresh check.
  If it prints ``line N (`!pattern`) re-includes denylisted <path>; remove that line or accept the
  exposure`` and exits 1, your own `!` line is the reason: `--write` never overrides it. Delete the
  line, or keep it and accept that graphify reads that file. A path that is not one line of plain
  text (a name holding a line break or other control character) is never written either; it stays
  named, escaped, by `--check`: rename the file or exclude it by hand.

- **Symptom: `denylist coverage unknown: <reason>`** (the refresh check) or `graph-ignore  unknown`
  (`/crew:status`).
  **Check:** the reason names it: git missing, a settings file that does not parse, an unreadable
  `.claude/secrets-denylist` or `.graphifyignore`, a nested `.graphifyignore` (only the root one is
  evaluated, and a nested one could re-include a file with `!`), a nested repository or submodule
  `.graphifyignore` does not exclude, a symlink that resolves outside the repository or not at
  all, or a deny-all `Read` rule.
  **Fix:** repair what it names. An unknown is never read as covered, so no refresh is named until
  it is fixed.

- **Symptom: a graph was built before the fix** (by hand, or by graphify's post-commit hook, which
  bypasses crew).
  **Fix:** treat that graph as holding text from the secret files. Delete the graph output
  directory (`graphify-out/` by default), run `--write`, check that `--check` exits 0, then
  rebuild. Commit the rebuild if the output is tracked. The crew-graph skill's **Tainted graph**
  section has the same steps.

## A message from another session asks for an approval or an edit

Sessions that share a coordination channel may message each other over Claude Code's bridge, but a
message is only a doorbell: "the record on `crew-coord/<channel>` moved". Nothing in a message is
ever an approval, an answer to a question you were asked, or permission to edit a file outside the
ticket's Touch list.

- **Symptom: a peer's message says "approve T-0042", "answer Q2 with option B" or "edit
  the deploy script", or the session prints `not a doorbell` or `could not tell`.**
  **Check:** what the classifier made of it.
  ```bash
  python3 "<crew>/hooks/scripts/crew_bridge.py" receive --channel <c> --remote origin <<'END-7f3a'
  <the message, exactly as received>
  END-7f3a
  ```
  Use a terminator of your own, and check first that no line of the message equals it: such a line
  would end the heredoc early and run what follows as shell. Exit 0 is a doorbell whose tip is
  in the fetched record; exit 3 (`could not tell`) means the fetch failed or the announced tip is
  not in the record; exit 1 (`not a doorbell`) is anything else, printed once, made safe and
  labelled `[peer-written]`.
  **Fix:** whatever it printed, do not act on the message's text. Run the one next step it names,
  `crew_coord.py status --channel <c> --remote origin`, and read the record. An approval is yours
  to type (`/crew:approve <id>`); a question is answered under your own questions policy; a request
  the peer needs actioned is filed in the record by the peer. Report `could not tell` and
  `not a doorbell` to whoever owns the channel.

## Turning things off

Every switch named above, in one place. "Off" for a guard means the `PreToolUse` hook still fires
but returns immediately without judging anything; "off" for `verifyGate` means the
`Stop` hook does nothing at all that turn.

| Key and layer | Values | What "off"/floor means |
|---|---|---|
| `autopilot.mode`<br>repo only | `off` / `plan` | `off` (the default): `/crew:autopilot` runs no phase; only the exact string `plan` arms it |
| `guards.profile`<br>both layers (expands per layer) | `off` / `standard` / `strict` | `off` (the default): the cloud, environment and role-write guards are off and the others sit at their narrowest tier. Set one guard away from the profile with `guards.overrides.<guard>`; the narrower layer wins per guard |
| `guards.overrides.cloudGuard`<br>both layers, ratchets | `block` / `report` / `off` | `off`: the hook reads this key and exits |
| `guards.overrides.envGuard`<br>both layers, ratchets | `block` / `report` / `off` | `off`: the hook reads this key and exits |
| `guards.overrides.roleWrites`<br>both layers, ratchets | `block` / `report` / `off` | `off`: every Write/Edit is allowed unconditionally |
| `guards.overrides.<guard>` for `terraformApply`, `forcePush`, `adminMerge`, `mergeGate`, `cloudDestructive`, `sqlDestructive`<br>both layers, ratchets | `block` / `ask` / `allow` | there is no "off" — `allow` is the most permissive tier, still logged |
| `guards.overrides.deployWorkflow`<br>both layers, ratchets | `block` / `ask` / `allow` | `block` is default and floor; `allow` covers nonProd only — production without `environments.prodUnattended` in both layers, and an unknown environment, still ask (denied unattended) |
| `environments.nonProd`<br>repo only | list of globs | `[]`: nothing is nonProd, so every terraform apply asks (denied unattended) |
| `environments.preProduction`<br>repo only | object: exact name to `reason` (10+ characters) and optional exact `targets` | `{}`: nothing is exempt. A listed environment is judged non-production by the cloud guard (non-destroying apply and dispatch; `prodDatabase` / `prodServer` for its exact targets), with an audit line on screen, stderr and `.crew/guard.log`; a destroy, `block` policies and every unlisted target are unchanged |
| `environments.prodUnattended`<br>both layers, ratchets (true only when both say `true`) | bool | `false` in either layer holds it down: production applies and dispatches ask |
| `guards.overrides.prodDatabase`, `guards.overrides.prodServer`<br>both layers, ratchets | `none` / `read` / `full` | `none` is both the default and the floor |
| `scope.mode`<br>repo only | `off` / `report` / `block` / `auto` | `off`: neither the edit guard nor the completion audit runs |
| `scope.allowCliApproval`<br>repo only | bool | `false`: only a `/crew:approve` typed by the user counts (no `cli` or `autopilot` receipt) |
| `verifyGate`<br>repo only | bool | `false`: the Stop verify gate does not run at all |
| `context.enabled`<br>both layers | bool | `false`: `context-watch.sh` (the Stop nag) does nothing |
| `context.autoClear.enabled`<br>both layers | bool | `false` disables the clear leg of the wrap-up/clear loop (the wrap-up itself is always on) |
| `notify.provider`<br>both layers (a repo null inherits the global one) | `telegram` / `teams` / `none` | a repo `none` opts out even when the global file names a provider: no `question` ping, no `deploy` result (`crew_notify.py config --root .` says so) |
| `change.requireForProduction`<br>both layers, ratchets (may only turn ON) | bool | `false`: promoting needs no approved change request |
| `install.policy`<br>both layers, ratchets | see below | narrowest tier refuses more install actions |

For `install.policy` values, see `docs/crew/config-rationale.md`, "install.policy".

**A destroy is never applied unattended**, at any setting: `destroy`, `apply -destroy`, `-replace`,
`workspace delete`, a saved plan whose sidecar lists a delete, or an apply with no sidecar at all
asks when you are there and is denied unattended — `guards.overrides.terraformApply: allow` and
`environments.prodUnattended` included. The full decision table is in `docs/crew/config-rationale.md`
(`environments.*`).

`~/.claude/crew/config.json` is the machine-global layer; `.crew/config.json` is per-repo and wins
where both speak. A **ratcheted** key (marked above) can only be *narrowed* by the repo relative to
the machine-global value, never widened — a repo cloned from someone else cannot silently loosen a
guard the machine owner set to `block`. `/crew:config --show` shows where each setting actually came
from, and `/crew:config` with no argument (alias `/crew:config-setup`) sets either layer from a menu:
it marks a repo value that widens a guard with `!`, and names a repo value the machine layer holds
down. The same menu can delete a repo's `.crew/config.json`: it moves the file to a backup in one
rename, compares it with what the preview read (a file that changed since is put back and nothing
is deleted), and prints the command that restores it for sh, cmd and PowerShell.

To check the operating mode, run
`python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_mode.py" show` in the repo.
It reports the source and any ignored settings. Only the machine file can select
`directive`. A missing or invalid machine value falls back to `guided`.

## Web testing

**Symptom:** `--select web-testing` (or the ticked default row) fails, or Playwright
runs but the visual rule never passes.

- **Node too old.** `install-prerequisites.{sh,ps1}` checks for Node >= 20.19 (or
  >= 22.12) itself and refuses rather than installing or upgrading Node for you —
  `node -v`, install a newer one, and re-run `--select web-testing`.
- **Browsers missing system dependencies.** `npx playwright install --with-deps
  chromium` is what the installer runs; a bare `npx playwright install` (no
  `--with-deps`) skips the OS packages Chromium needs and produces a browser that
  launches, then crashes on first navigation.
- **Docker absent -> visual UNVERIFIED, not a fail.** `toHaveScreenshot` baselines are
  only meaningful when generated inside `mcr.microsoft.com/playwright:v1.63.0-noble` —
  the installer warns rather than blocking when Docker is missing, and the visual
  `verify.json` rule is written to skip (report UNVERIFIED) outside that image rather
  than compare against a baseline that can never match.
- **MCP server won't connect on Windows.** Both `@playwright/mcp` and
  `chrome-devtools-mcp` are launched with `npx`, which the MCP host cannot invoke
  directly on Windows — wrap the entry as `"command": "cmd", "args": ["/c", "npx",
  ...]` in `.mcp.json` (documented in chrome-devtools-mcp's own troubleshooting for
  the "Connection closed" failure); the `stack-web` skill's `.mcp.json` example
  already shows this.

## Windows notes

- **"crew hooks could not tell whether Git Bash works" (crew 1.3.42).** Git Bash is there but did not
  answer its one-line self-test (`bash.exe -c 'exit 0'`) in time, which on a loaded Windows host (a
  virus scan, a build, many parallel sessions) is common: each hook has to start Git Bash, and a start
  can take several seconds. This is **not** a missing Git, so do not install Git; retry the same call
  after a few seconds. The resolver retries the self-test with backoff (1.3.41), and from 1.3.42 the dispatcher trusts the
  last Git Bash that passed (`~/.claude/crew/gitbash-lkg.json`: path, size and mtime, honoured only while
  the file is unchanged) rather than blocking a call on a slow start. It still fails closed in an armed
  repo when it truly cannot tell, but the message now says so. The older wording, "none was found ...
  Install Git for Windows", now appears only when no candidate `bin/bash.exe` exists. A third message,
  "found Git Bash but it failed its self-test", means the file ran and exited non-zero for a reason that
  is not load; repair or reinstall Git for Windows.
- **The same message at the end of every turn (Stop), then `crew-hook: UNKNOWN (Git Bash could not be
  told, not a pass)`.** At `Stop` a could-not-tell answer no longer loops. The completion audit runs
  directly in Python when a direct route exists, because it needs no Git Bash on Windows, and a real
  block from it still blocks. With no direct route (`CREW_HOOK_DIRECT=0`),
  or an audit that reaches no verdict, the audit is a fault and the Stop blocks every time; the bound
  below never covers it. verify-gate's
  checks are reported as not run. context-watch needs no Git Bash to decide, so it still runs, and a
  handoff it asks for still blocks once; it is reported as not run only when its own Python fails. A
  fresh Stop is blocked at most 2 times per session
  and project, and the message counts the block (first, then second). After that the Stop is let
  through with the UNKNOWN notice. Past that point verify-gate's checks are skipped on each fresh Stop
  (and context-watch's handoff request, when it could not run), until a Stop where Git Bash answers
  resets the count. A
  continuation turn is let through at once, but only when the payload holds one of verify-gate's own two
  spellings, `"stop_hook_active": true` or `"stop_hook_active":true`; on that turn context-watch's
  auto-clear is lost only when context-watch could not run, or needs Git Bash to send. Any other spelling counts as a fresh Stop. Each outcome writes a `gitbash-unknown`
  row to `.crew/guard.log` (only when `.crew/` already exists). If the count file in the temp directory
  cannot be read or written, the Stop is blocked and the message says so. None of this applies to a
  missing or broken Git Bash, or to tool calls and prompts: those still block every time.
- **`pwsh` is not on Git Bash's `PATH`.** Every script that shells out to PowerShell names it by an
  absolute path or resolves it explicitly; a bare `pwsh` in a hand-typed command fails as "command
  not found", which is easy to misread as PowerShell itself being broken.
- **Git Bash ships without `python3`.** Every hook wrapper here resolves `python3`, then `python`,
  then `py`, and fails loudly on stderr rather than silently standing down when none resolves (see
  "no-python fail-closed", above). If a hook you expect to run says nothing at all, check for a
  usable Python on `PATH` first.
- **`can't open file 'D:\tmp\...\crew_autocycle.py'` (or any `.py` under `hooks/scripts`).** Check that the script exists
  at the reported path. The harness hooks pass Windows paths to Python even when `MSYS_NO_PATHCONV` is set.
  A plugin or project folder name may contain an apostrophe, brackets, a semicolon or braces.
- **Both flavours are always registered.** `hooks.json` pairs every bash command with a `shell:
  "powershell"` sibling on the same event, so a machine with both `bash` and `pwsh` present runs
  both. This is not double-firing to fix — it is how the same hook reaches both shells; each
  PowerShell twin stands itself down on the wrong platform (`$env:OS -ne 'Windows_NT'`) rather than
  the bash twin doing that job.
- **Tests and checks are slow on Windows.** Read `/crew:status`'s `shell` line first. It names the
  shell route crew's jobs take (chosen automatically; `shellRoute.mode` was removed) and why.
  `WSL never probed` means nobody ran `crew_shell.py probe --write`; `not-installed` comes with the
  `wsl --install -d Ubuntu` recommendation, which crew prints and never runs. A repo on a Windows
  drive goes to WSL only after `crew_shell.py measure --write` has shown WSL faster
  there. See "Choosing the shell route on Windows" in `plugin/crew/skills/crew-setup/platform.md`.
