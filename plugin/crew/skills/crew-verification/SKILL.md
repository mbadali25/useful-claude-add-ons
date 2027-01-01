---
name: crew-verification
description: Build the verification map, wire test credentials safely, and set up Playwright. Use when the user asks which tests should run after a change, says set up the test map, add browser tests, add visual testing, validate UI changes, or when tests need credentials from AWS Secrets Manager, Vault, Key Vault, or a .env file.
---

# Verification

Three pieces: a map from changed files to the checks they require, a safe path
for credentials, and browser coverage for what an API check cannot see.

---

## 1. The verification map

The goal is not for an agent to *remember* which tests matter. Agent judgment
about which tests to skip is exactly the judgment that skips the important one,
confidently, on the turn where it mattered. The goal is a **data file a hook
reads**, so the decision is deterministic and reviewable.

Write `.crew/verify.json`:

```json
{
  "version": 1,
  "anchor": "repo@a1b2c3d",
  "rules": [
    { "paths": ["src/Api/**", "src/Domain/**"],
      "run": ["dotnet test tests/Api --no-restore", "./_verify/smoke.sh"],
      "why": "Domain changes break API contracts; smoke catches boot failures" },

    { "paths": ["**/*.css", "**/*.scss", "src/components/**"],
      "run": ["npx playwright test --grep @visual"],
      "why": "Style changes are invisible to API tests" },

    { "paths": ["migrations/**", "**/*.sql"],
      "run": ["./_verify/cases/migrate-fresh.sh", "./_verify/smoke.sh"],
      "agents": ["dba"],
      "why": "Fresh-database apply is the only check that catches ordering bugs" },

    { "paths": ["terraform/**"],
      "run": ["terraform validate", "terraform plan -no-color"],
      "why": "Plan is the review artifact; apply is never automatic" }
  ],
  "always": ["npm run lint"],
  "default": ["./_verify/smoke.sh"],
  "unmapped": "fail"
}
```

### Find the repo's own conventions first

Before deriving anything, look for verification the team already built. Repos
often carry a convention the tooling knows nothing about:

```bash
find . -maxdepth 3 -type d \( -name '_verify' -o -name '_test*' -o -name 'tests' \
  -o -name 'spec' -o -name 'e2e' -o -name '__tests__' -o -name 'qa' \) \
  -not -path './node_modules/*' -not -path './.git/*'
```

A `_verify/` directory (or any local equivalent) is a deliberate signal from
whoever built it. **Nothing in crew discovers it automatically** — you have to
read it and map it, once.

When you find one, ask the user rather than guessing:

- What runs it? A script, a test runner, or is it read by a human?
- Which changes should trigger it?
- Does it need credentials or a running service?

Then give it a rule of its own in `verify.json`, naming the directory in `why`
so the mapping survives the person who explained it:

```json
{ "paths": ["src/loaders/**"],
  "run": ["bash _verify/run.sh loaders"],
  "why": "_verify/ holds the team's hand-written QA checks for loader changes" }
```

If a `_verify` directory exists but nothing runs it, say so. An unrun check
directory is worse than none: it reads like coverage to the next person.

### How to build the rest

Derive it from evidence, not from a naming convention:

1. `git log --format= --name-only -300 | sort | uniq -c | sort -rn | head -30`
   — what actually changes.
2. For each hot path, find the test that would have caught a break in it. Run
   that test, break the code deliberately, confirm it goes red. **An unverified
   mapping is a guess.** If the test stays green, the mapping is wrong and you
   have just learned something important about your coverage.
3. Record the pairing with a `why`. A rule nobody can justify gets deleted in six
   months by someone who assumes it was cargo cult.

### Which keys are executed, and which are for you

Not every key in `verify.json` is read by the gate, and it matters which is
which - a key that looks executable and is not is how a rule ends up trusted
without ever running.

| Key | Read by |
|---|---|
| `paths`, `run`, `always`, `default`, `unmapped` | the `Stop` hook. These execute. |
| `slices` | Nothing in the `Stop` hook yet. The repo tool `scripts/gate-runner.py --slice NAME` selects the rules hit by changed paths in the named slice. R-81 wires the gate to it. |
| `agents` | `/crew:review` - the hook cannot spawn a subagent, so specialist review is a review-time concern |
| `agents`, continued | any installed subagent, not only crew's own. See below. |
| `environments` and everything under it | `/crew:promote` |
| `id` | optional, a unique kebab-case name. `coveredBy` resolves against it under `--all`; it never changes what a rule runs or its key |
| `why`, `anchor`, `version` | **nothing.** They are notes for the next human. |

`why` is worth writing anyway: a rule whose reason nobody remembers gets deleted
the first time it is inconvenient. `anchor` records the sha the map was built
against, so you can tell how stale it is. Neither changes what runs.

In this repo every rule has an `id` and `why` is capped at 300 characters; the full
rationale for rule `<id>` is the `## <id>` section of `docs/crew/verify-rationale.md`.
Other repos keep `why` uncapped and need no rationale file.

### `agents` can name any installed subagent

Crew ships the roles in `crew_state.ROLE_TIERS` — read them there
rather than trusting a count written down here, which is wrong one release
after it is written. A machine usually has more: agents from other
marketplaces, and whatever the user wrote themselves. A rule may name any of
them, and the point is that a path match dispatches the right expert *from
evidence* instead of when somebody happens to remember it exists:

```json
{ "paths": ["**/*.ps1", "**/*.psm1"],
  "agents": ["powershell-security-hardening"],
  "why": "these run with real privilege on domain-joined hosts" },

{ "paths": ["iam/**", "**/policy*.json", "**/*iam*.tf"],
  "agents": ["security", "security-auditor"],
  "why": "crew's reviewer for the diff, the domain auditor for the model" }
```

Resolution order for a bare name: crew's own role first (`security` →
`crew:security`), then any other installed agent of that name. Namespace it
(`crew:security`, `voltagent:security-auditor`) when both exist and you mean the
other one.

**That order is why a crew release can change what an existing rule
dispatches.** 0.16.23 added twelve specialists under names that also exist in
other collections, and 1.0 removed them again, so a bare name like `python-pro`
now resolves to whichever other marketplace still ships one. Nothing errors,
and the finding style simply changes. Namespace the name if you mean a
particular agent.

**A named agent that is not installed is a reported gap, never a silent skip.**
<!-- crew-ignore-policy:list -->
This is the whole risk of the feature: the map **travels and the agent roster
does not**. `.gitignore` ignores `.crew/*` with a named un-ignore list —
`!.crew/codemap/`, `!.crew/endpoints.json`, `!.crew/verify.json`,
`!.crew/standards.md` — so the map is committed, while the agents a rule names are whatever happened to be installed on
the box that wrote it. On any other machine a rule can ask for an agent that does
not exist, quietly reviewing less while nothing about the output looks different. `/crew:review` therefore lists every agent a matched rule asked for
and could not find, and treats it exactly like a specialist that was skipped.
It need not wait for a review: `hooks/scripts/verify_agents.py --root . --check`
lists every named agent this machine cannot resolve (exit 1), or `unknown`
(exit 2) when a plugin registry or settings file will not parse, never
"installed". `/crew:status` shows the same check as its `agents` line, and
`/crew:verify` step 8 reports it.

(This paragraph has now been wrong in both directions. It first said
`.crew/verify.json` "is committed and shared" when nothing tracked it; that was
corrected, and `commands/review.md` — its neighbour, found by a review rather
than by the first fix — was corrected with it. On 2026-09-14 the policy changed
and the correction became the stale claim: the map is on the un-ignore list and
IS committed. The conclusion outlived both readings of the mechanism, which is
the argument for stating the conclusion separately from the reason.)

Two agents, one job, is the failure mode on the other side. Naming `security`,
`security-auditor` and `security-engineer` on the same rule buys three
overlapping passes and three sets of duplicated findings to reconcile. Pick the
one whose brief actually matches the change, and say in `why` why that one.

### The authoring contract

**Whoever writes a check writes its rule, in the same turn.** This applies to
the implementing session and to you when you add a check by hand.

The failure this prevents is subtle and common: a check exists, is committed, is
visible in the repo, and never runs. Nobody discovers that until the change it
was supposed to catch ships. An unmapped check is worse than a missing one,
because it reads as coverage.

Reconcile both directions with:

```bash
bash ${CLAUDE_PLUGIN_ROOT}/skills/crew-setup/scripts/map-audit.sh
```

It reports checks on disk that no rule invokes, and rules pointing at files that
no longer exist. Run it at the end of any session that touched tests, and in
`/crew:verify --sync`.

### Every check ships a demonstrated failing control

A check that has never failed has never been shown to be able to fail. Writing
one and watching it go green proves only that green is reachable — and a check
that can only be green is worse than no check, because it retires the question
it appears to answer.

So the check is not finished until you have broken the thing it watches and
seen it go **red with a message that names what is wrong**. Delete the line it
asserts on, invert the condition, drop a file it counts, hand it the bad input
— whichever mutation corresponds to the defect the check exists for. Then
restore, and record it: the `Last sabotage-tested` column in `_verify/README.md`
is that record.

The shapes that pass green forever, all of which have shipped:

| Shape | What it looks like | What it misses |
|---|---|---|
| Floor far below the real count | `assert count >= 2` where 33 exist | a regression dropping 31 of them |
| Stale expected data | the expected table still names the old host or column | goes red on a *correct* change, green on the broken one |
| Syntax standing in for behaviour | a parse check, a lint pass, a dry run reported as "it runs" | everything that only happens at runtime |
| A sample that cannot discriminate | two rows, so every sort ties; an empty scope, so a deny "passes" | the ordering or permission it claims to prove |
| An assertion on the wrong object | the workflow run, not the job; the exit code, not the artifact | a step that was skipped, a deploy that shipped nothing |
| One mutation, several assertions | a test with four asserts and one mutation against it | which assertion caught it — see below |

Three rules follow, and all three are cheap:

- **Assert against the real number, not a floor you know is safe.** If the
  count is derived, derive it in the check.
- **A negative proof needs a populated positive side.** "Access was denied"
  means nothing against an empty scope. State the setup that makes the denial
  discriminating, or the proof does not count.
- **A passing mutation proves the TEST failed. It never proves WHICH assertion
  failed.** So a multi-assertion test covered by a single mutation can hold a
  vacuous assertion indefinitely: the mutation trips an earlier line, the
  harness prints RED, and the label on the mutation claims coverage the suite
  does not have.

  The measured case. A test was meant to prove `docs.reportTheme` binds to the
  findings-report genre and so cannot degrade into a synonym for `docs.theme`.
  It selected the line containing `docs.reportTheme`, asserted the line was
  found, then asserted `"report"` appeared in it — and `"docs.reportTheme"`
  contains `"report"`, so the second assertion could not fail once the first
  had passed. Its mutation deleted the key from the sentence outright, which
  tripped the FIRST assertion. RED, every run, with the binding unchecked.

  This one is worth stating as a general gap rather than as one test's bug,
  because it is the exact blind spot of the technique. Four other vacuous
  assertions on the same branch were all caught by a mutation coming back
  green — that is the normal way this harness earns its keep. This one could
  not be, and it was the assertion that had been specifically requested.

  Two cheap defences: **write the mutation that leaves every earlier assertion
  satisfied** (here, keep the key in the sentence and only widen the genre),
  and when a test has several assertions, ask which mutation distinguishes
  each one rather than assuming the label on the entry is a claim about all
  of them.

The reviewer's half of this is in `/crew:review`: re-run the mutation rather
than reading a transcript of it.

### After database changes

Code-level rules do not cover schema. A migration needs three checks, and the
rule runs all three:

| Check | Catches |
|---|---|
| Fresh apply to an empty database | Ordering bugs invisible on an already-migrated dev box |
| Rollback apply | An untested down script, which is not a rollback |
| Round trip through the changed path | Shape errors that a successful migration hides |

The third is the one people skip. A migration that applies cleanly and leaves a
column nullable that the code assumes is populated will pass the first two.

All three run against a **real database** — ephemeral, containerised, or dev.
Parse-checking a migration is a lint pass, not an apply, and the defects that
only appear at apply time are the expensive ones: a string literal overflowing
its column's width, a lock taken on a table with rows in it, a changelog row
that rolls back while the DDL beside it commits. A migration whose first real
apply happens in production has no verification at all, however many people
read it.

### `"unmapped": "fail"`

If a changed file matches no rule, the gate fails and names the file. This is the
single most valuable line in the config: it converts "we forgot to test that
area" from a silent condition into a blocking one, and it makes the map improve
as a side effect of normal work.

Set it to `"warn"` only while first building the map.

### Cost discipline

The map exists to run *fewer* checks, not more. If every rule runs the full
suite, delete the map and just run the suite. Target under three minutes for a
typical change; put the slow, broad checks in CI on the pull request instead.
Before timing a rule's `seconds`, make the command itself fast: parallel test
runner, wall-clock tests kept serial, a linter with an explicit job count
(`crew-qa-standards`, H2-H5). Its audit checks the map's commands against CI.

---

## 2-3. Credentials, secrets and Playwright

Read `credentials-and-playwright.md` when a check needs a secret or a
browser. It carries the secret-store order, the test-database
password rules, and the Playwright setup and policy. Never print a secret to
check that it loaded: test for it (`[ -n "$X" ]`) instead. With
`guards.envGuard` on, `env`, `printenv`, `echo "$SOME_TOKEN"` and the like are
refused (README "Environment guard").

## 4. Promotion: development -> qa -> production

A merge is not a deploy, a deploy is not a working application, and a green
pipeline says only that the pipeline is green. Every environment gets its own
post-deploy proof, run against the environment that was just deployed to.

### The order is fixed

```
development  ->  qa  ->  production
```

No skipping. Code reaches production only by having passed the same artifact
through qa. A hotfix is not an exception - it is the same path, run faster.

**The one exception, and it is not really one.** `/crew:emergency` can stand the
gates down for a declared, time-boxed incident: the checks do not run, the
preconditions are recorded rather than enforced, and the deploy is allowed. That
does not make the path optional - it defers it. Every gate that did not run is
written to the incident's skip log, the lane expires on its own (default 120
minutes), and closing it produces a debt list to work through. The order above
still applies to everything after the environment is stable, and a repository
that must never do this sets `emergency.standDown: false`.

### The five gates, per environment

Each promotion runs these in order, and **stops at the first failure**:

| # | Gate | Answers |
|---|---|---|
| 1 | Pre-deploy | Is the source environment still green, is this the artifact it proved, and is the tree reconciled with what the target is running? |
| 2 | Deploy | Did the deploy *job* run, and is the artifact on the box the one we sent? |
| 3 | Smoke | Does the deployed thing respond at all, in this environment? |
| 4 | Regression | Does everything that worked yesterday still work? |
| 5 | Verify | Are the environment's own signals clean - error logs, alarms, queue depth? |

Gate 2 is the weakest evidence in the list and the one most often mistaken for
the whole set. A successful deploy proves bytes moved. Gates 3-5 are what prove
the application works.

Two ways gate 2 lies, and both are green:

- **A conditional deploy step.** Path filters, `if:` guards and changed-file
  checks make a workflow report success having deployed nothing. Read the
  status of the deploy job, not of the run that contains it.
- **The wrong ref.** A pipeline that resolved tooling from one ref and code
  from another is green and wrong. Hash or line-count the file that landed and
  compare it against the source; the log will not tell you.

And one way gate 1 lies: a branch that was never reconciled against the live
environment deploys *backwards*, silently reverting on-box hotfixes and config
changed during an incident. Classify every difference between the live artifact
and the source tree before deploying - roll-forward, on-box edit, or
unexplained - and stop on the last two.

### The mechanism: an `environments` block

Put it in `.crew/verify.json` alongside the path rules. Same file, same idea:
the checks are declared, not remembered.

```json
{
  "rules": [ /* ... path rules, as above ... */ ],
  "environments": {
    "development": {
      "deploy":     ["./scripts/deploy.sh dev"],
      "smoke":      ["./_verify/smoke.sh --env dev"],
      "regression": ["npm test"],
      "verify":     ["./scripts/check-logs.sh dev --since 10m"],
      "rollback":       "none",
      "rollbackReason": "dev is rebuilt on every push; there is nothing to roll back to",
      "promotesTo": "qa"
    },
    "qa": {
      "requires":   ["development"],
      "deploy":     ["./scripts/deploy.sh qa"],
      "smoke":      ["./_verify/smoke.sh --env qa"],
      "regression": ["npm test", "npx playwright test --grep @flow"],
      "verify":     ["./scripts/check-logs.sh qa --since 10m"],
      "soakMinutes": 10,
      "rollback":       "none",
      "rollbackReason": "qa is rebuilt from the latest development deploy; there is nothing to roll back to",
      "promotesTo": "production"
    },
    "production": {
      "requires":     ["qa"],
      "deploy":       ["./scripts/deploy.sh prod"],
      "smoke":        ["./_verify/smoke.sh --env prod"],
      "regression":   ["npx playwright test --grep @flow --project=prod"],
      "verify":       ["./scripts/check-logs.sh prod --since 15m",
                       "./scripts/check-alarms.sh prod"],
      "soakMinutes":  15,
      "rollback":     "docs/runbooks/rollback.md",
      "requireHuman": true
    }
  }
}
```

| Key | Meaning |
|---|---|
| `requires` | Environments that must have a green promotion record first |
| `deploy` | The deploy command. Never inferred |
| `smoke` | Does it respond - fast, shallow, this environment |
| `regression` | Does everything else still work - the slow, broad suite |
| `verify` | The environment's own signals: logs, alarms, queues, dashboards |
| `soakMinutes` | Wait this long after deploy before running `verify` |
| `rollback` | Path to the runbook, or the literal `"none"` plus a `rollbackReason`. Required - an absent key blocks the deploy |
| `rollbackReason` | Required alongside `rollback: "none"`. Why this environment does not need a rollback plan |
| `requireHuman` | Stop and get explicit approval before deploying |
| `requireReview` | Default `true`, and absent means `true`: the deploy needs an accepted review receipt whose reviewed head has the deployed commit's tree (L-0703). `false` opts out only with a `reviewReason` AND a `reviewWaiverSha` equal to the train base of the promotion (SRL-3312: the merge-base of the promoted sha with the base branch, or its first parent when it is on the base branch; a missing, different or unknowable value leaves review required, and later commits on the same base inherit the waiver); any other value blocks. `requireHuman` does not waive it. Read, like every requirement, from the map committed in the sha being deployed (L-0768) |
| `reviewReason` | Required alongside `requireReview: false`. A non-empty string: why this environment may take a build nobody reviewed |
| `reviewWaiverSha` | Required for the waiver to take effect (SRL-3312). The full sha of the train base the waiver covers: the merge-base of the promoted sha with the base branch (its first parent when the promoted sha is itself on the base branch). Missing or different, review stays required |
| `externalReview` | Optional, opt-in. The repository's OWN merge gate as review evidence, asked only when no crew review ledger covers the sha. An object: `command` (an argv list, never a shell string; placeholders `{sha}` = the reviewed head asked about, `{deployed}` = the sha being deployed, `{pr}` = the PR number from GitHub's `Merge pull request #N from <branch>` subject, second parent only), `match` (`"sha"`: only the deployed sha; `"tree"`: also each parent whose tree is the deployed tree), optional `expect` (a line stdout must start with) and `timeoutSeconds` (default 8, at most 60, and never past the gate's own deadline). Runs in the deploying tree, in its own process group, without your `PYTHONPATH`: a command that needs it fails, which is no cover, so let it find its modules itself (verify rules still get `PYTHONPATH`). Cover = exit 0, UTF-8 output, and the `expect` line when set; non-zero, timeout, not found, a Windows `.bat`/`.cmd`, or no `expect` line is no cover. Optional `variants`: up to 4 extra argv suffixes, tried in order only after the command did not cover (e.g. `["--single-pass"]`). Placeholder `{followups_url}` (command or variant) needs `followupsComment` = `{prefix, authors, repo?}`: the `html_url` of the newest PR comment by an `authors` login (case folded) whose body starts with `prefix`, read with `gh api --hostname github.com --paginate repos/<owner>/<repo>/issues/<pr>/comments` (`repo` defaults to the github.com `origin`); an edited comment (`updated_at` not equal to `created_at`) never counts, so post a fresh one; no such comment, or gh failing, timing out or answering unreadably, skips that try. Every try is bounded by `timeoutSeconds` and the gate's deadline; out of time is no cover. Any other key, or a malformed value, blocks. Honoured only for an environment named `development` or `dev` |
| `externalReviewOutsideDevelopment` | `true` lets `externalReview` count on an environment NOT named `development` or `dev` (production included). Absent or `false`, it is refused there and review stays required. Set without `externalReview`, it blocks |

**Limitation: this file is data, not enforcement by itself.** `promote-gate.sh`
reads `.crew/verify.json` and blocks a command that contains the declared
`deploy` text - verbatim, with arguments after it or wrapped; a fragment of it
is no deploy, so declare the shortest text every real run contains (L-0689) -
(on either tool also a `gh workflow run` or `gh api .../dispatches` of a declared deploy
workflow, read by T-0009's reader; one it cannot read blocks) - but that
hook only runs inside a Claude Code session that has the crew plugin active.
A fresh session without it (a teammate who never installed crew, a different
machine, any tool other than Claude Code) can run the same `deploy` command
straight through, `requires`/`rollback`/`requireHuman` and all, because none
of those checks live in this file - they live in the hook that reads it. This
`.crew/verify.json` is the same, unguarded JSON in every session; only the
plugin being active turns it into a gate.

**Which tree it judges.** The sha and the clean-tree check come from the tree
the deploy runs from - the Bash call's `cwd`, moved by a leading `cd <dir> &&`
and named by any `git -C <dir>` - which must be a worktree of the same
repository; a literal sha in the command must be that tree's HEAD. This file,
`.work/PROMOTIONS.md` and the `.crew/.approved-*` markers are read from the
session's project directory, because they are per-checkout gitignored state.
To deploy from a clean worktree, run the declared command there.

### A GitHub Actions deploy: the `github` entry

An environment whose deploy is a `workflow_dispatch` run describes it as data,
one object or a list of them, and lists each entry's canonical prefix in
`deploy` so the gate's match fires on the real dispatch:

```json
"staging": {
  "deploy": ["gh workflow run deploy.yml --ref main -f target=staging"],
  "github": {"workflow": "deploy.yml", "ref": "main",
             "inputs": {"target": "staging"}, "shaInput": "sha"},
  "rollback": "none", "rollbackReason": "staging is redeployed from main"
}
```

| Key | Meaning |
|---|---|
| `workflow` | Required. The workflow's `.yml`/`.yaml` filename - not its display name or id |
| `ref` | Required. A branch name: valid for `git check-ref-format --branch`, not starting `-` or `@`, not `HEAD`, no `refs/` path but `refs/heads/`. A bare tag name is not detected |
| `inputs` | Fixed `-f` inputs, dispatched in the order listed |
| `shaInput` | The input that receives the full HEAD sha |
| `correlationInput` | The input that receives `crew-<env>-<sha7>-<8 hex>`; useful only when the workflow's `run-name` shows it |
| `deployJob` | A glob naming the job whose result is the deploy's result |
| `watchMinutes` / `identifySeconds` | 1-360 (default 60) / 10-900 (default 120) |

Every value must fit `[A-Za-z0-9._/@:+-]`; one that does not is refused by
name, never quoted. There is no key for `-R/--repo`, and an unknown key is
refused. `python3 <crew>/hooks/scripts/crew_ghdeploy.py check --root . --env
<name>` validates the entries, checks `deploy` lists exactly their prefixes,
and applies both gates' one rule: every environment whose `deploy` string
matches the command literally, ignoring case, either way round (CRs and
trailing newlines stripped; `*`, `?`, `[` are text) applies, the union of
their `requires`, `rollback` and `requireHuman`. A map EITHER gate refuses
(twin keys, an empty key, a comma or control-character name, a null,
non-string or date-time `deploy`, a list or object `requireHuman`) is
refused as `gate-refuses-map`. Each printed dispatch carries `gated-as:
'<names>'`, the union of what the two gates apply (they differ only on 29
non-ASCII case pairs in another environment's deploy string).
It prints the literal dispatch for HEAD, writes nothing and runs no `gh`. Exit 0 is valid (or no `github` entry), 2 is refused with
`result=refused reason=<code>`, 3 is could-not-tell (map, environment or HEAD
unreadable).

**`prepare` (L-0644)** - `crew_ghdeploy.py prepare --root . --env <name>
[--index N]` - runs before the dispatch and refuses (exit 2, nothing written)
on the first of: an entry problem `check` refuses (or no `github` entry,
`github-none`), `deploy-prefix-mismatch`, `unmapped-workflow` (no
`environments.workflows` key in `.crew/config.json` matches the workflow; an
unlisted workflow is never nonProd), `unknown-environment` (T-0009's
classifier cannot name one), `class-mismatch` (the dispatch classifies prod
under a nonProd environment name, or the reverse), `actor-unreadable` (`gh
api user`), `sha-not-on-remote`, `branch-tip-not-head` (no `shaInput` and the
ref's tip is not HEAD) and `snapshot-unreadable` (`gh run list`); a classifier
that raises is `classifier-failed`, and an environment name that cannot name
a file under `.crew/.ghdeploy/` is `env-name-path`. Otherwise it writes
`.crew/.ghdeploy/<env>-<N>.json` atomically - the workflow, ref, sha, actor,
`t0`, the ids of this actor's existing `workflow_dispatch` runs on that ref,
the correlation id, the command, `identifySeconds`, `watchMinutes` and the
deadline - and prints the dispatch as its last line before `result=`. It
never dispatches: its only `gh` calls are `api user`, two GETs and `run
list`. Run the printed command as its own Bash call, so the cloud guard and
promote-gate judge it.

**`identify` (L-0645)** - `crew_ghdeploy.py identify --root . --env <name>
[--index N]` - names the one run the dispatch created. It polls `gh run list`
(the snapshot's filters) every 5 seconds for up to `identifySeconds`. A
candidate is a run not in the snapshot, with event `workflow_dispatch`, on
the ref, created no earlier than `t0` minus 30 seconds and, when a
correlation id was sent, whose display title holds it - with no fallback to
the time rule, so `correlationInput` only works for a workflow whose
`run-name` includes that input. Exactly one candidate is the run: its id and
URL go into the state file (exit 0). It never picks among candidates, and
**could-not-tell stops**: two or more (`two-candidates`), none by the timeout
(`none-in-timeout`, `correlation-not-found`, `run-list-fails`), an
unparseable `createdAt`, a state file that is missing, unreadable or older
than 600 seconds (`stale-prepare`) is exit 3 with no run id written; do not
watch or record a run by hand then. Its only `gh` call is `run list`.

**`watch` (L-0646)** - `crew_ghdeploy.py watch --root . --env <name> [--index
N] [--slice-seconds S]` - follows the identified run with `gh run watch <id>
--exit-status --interval 15` for one slice (default 540 seconds, at most 570,
inside the Bash tool's limit) or until the deadline (`t0` + `watchMinutes`),
polling `gh run view` every 15 seconds instead when the watch cannot run.
**Exit 75** means the slice ended before the deadline with the run unfinished:
call it again. The watch's own exit code never decides; the verdict comes from
`gh run view --json status,conclusion,headSha,jobs,url`, is written into the
state file and printed as the last line:
- **pass (exit 0)** - conclusion `success`, every job matching `deployJob`
  succeeded (at least one matches; with no `deployJob` the reason says the
  deploy job was not checked) and, with no `shaInput`, the run's head sha is
  the one deployed;
- **fail (exit 1)** - any other conclusion (`cancelled` too), a deploy job
  skipped, failed or absent, or a head sha mismatch;
- **unknown (exit 3)** - the view is unreadable, or the run is still running
  at the deadline (it is named and left running); no run id in the state file
  is could-not-tell (exit 3).
It never cancels, re-runs or approves a run: its only `gh` calls are `run
watch` and `run view`.

**`record` (L-0647)** - `crew_ghdeploy.py record --root . --env <name>
[--index N]` - rebuilds `.work/PROMOTIONS.md` whole (temp file, `os.replace`)
with one detail line that holds no pipe character, so no gate reads it as a
row:
`- deploy <env> <full-sha> github <workflow>@<ref> run <id|none>
<pass|FAIL|unknown|could-not-tell> <url|-> at <UTC> - <reason>`. On anything
but pass it adds the previous all-pass sha, the last 40 lines of the
failed-step log (pipes shown as `/`) and a `| ... | not-run | not-run |
not-run | <actor> |` row, which records the deploy and never satisfies
`requires`. A run with no verdict is exit 3, nothing written. **The sequence
of the five steps, each exit code and what to do on it, and what is
hook-enforced versus prose, is in `github-deploy.md`.** promote-gate enforces
the sha input (L-0648): a dispatch of an entry with `shaInput` must give it
once, as the full lowercase sha of the HEAD it deploys, or it blocks.

### The promotion record

Every promotion appends one line to `.work/PROMOTIONS.md`:

```
| when (UTC) | env | sha | smoke | regression | verify | by |
|---|---|---|---|---|---|---|
| 2026-08-23T14:02Z | qa | a1b2c3d4e5f60718293a4b5c6d7e8f9012345678 | pass | pass | pass | mbadali |
| 2026-08-23T15:40Z | production | a1b2c3d4e5f60718293a4b5c6d7e8f9012345678 | pass | pass | FAIL | mbadali |
```

Write the **full** 40-character sha: `requires` counts a row only when its sha
is the deploying commit's full sha (L-0703); a short row never counts. This is what `requires` reads: the NEWEST row for the environment and sha
decides (file order is time order), so a re-run's pass clears an earlier
failure and a later failure revokes an earlier pass. It is also the only honest answer to "is prod
running the thing qa signed off on" - compare the shas, not the branch names.

Record failures too. A promotions log with no failures in it is a log nobody
is actually writing to.

### Rules that are not negotiable

- **The sha must match across environments.** A rebuild between qa and prod is
  a different artifact, and qa proved nothing about it.
- **Smoke and regression are separate gates.** Smoke that passes tells you the
  deploy landed; it says nothing about the feature that broke three modules over.
  A run that only smoke-tests has skipped the gate that catches regressions.
- **`verify` runs after the soak, not immediately.** Errors surface on the first
  real traffic, which arrives after the deploy finishes, not during it.
- **Every gated environment declares a rollback plan, or says explicitly why
  it does not need one.** A verified runbook inside 90 days, or
  `rollback: "none"` plus a `rollbackReason` - never a silently absent key.
  Production without a verified runbook is the one case with no override.
- **A failed gate is a stop, not a note.** Roll back or fix forward, then run the
  whole sequence again from gate 1. Do not resume mid-sequence.

### What to do when the repo has none of this

Most legacy repos have a deploy script and nothing else. Do not invent five
scripts. Build the sequence in the order it pays off:

1. `smoke` for the environment you deploy to most - one command, exit non-zero
   on failure. This is the whole of `crew-verification` section 1 applied to a
   running system rather than a working tree.
2. `verify` - even `grep -c ERROR` over the last ten minutes of log beats nothing,
   because it turns "looks fine" into a number.
3. `regression` last. It is the most expensive to build and the least useful
   until the first two are trustworthy.

An `environments` block with only `deploy` and `smoke` filled in is honest and
useful. One with five aspirational commands that nobody has run is worse than
an empty file, because it reads as coverage.
