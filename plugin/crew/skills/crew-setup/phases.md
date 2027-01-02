# Setup phases

Shared by the `crew-setup` skill and the `/crew:init` command. One source of truth.

Walk this repository through crew setup, one phase at a time.

## How this works

Read `.crew/STATUS.md`. If it does not exist, start at Phase 0. If it does,
resume at the first phase not marked `done`.

**The run order is 0, 1, 2, 3, 4, 5, 6, 8, 7** — the order the sections appear
in below. Phase 7 is last: it is the acceptance test of everything set up
before it. The table below is sorted by number, so a resume must follow the
section order rather than the table's, and take Phase 8 before Phase 7.

**Run one phase, then stop and report.** Do not chain phases without me saying
go. Each phase ends with something I can verify myself, and the whole point is
that I see each result before the next thing is built on top of it.

With `--status`: print the phase table and stop.
With `--phase N`: run that phase only, even if earlier ones are incomplete —
and warn me about what is missing.

**Change config and ignore files with the file editor, never the shell.** In every
phase, when you add to or change `.gitignore`, `.graphifyignore`, `.gitattributes`,
`.claude/secrets-denylist`, `CLAUDE.md` or anything under `.crew/` yourself, use
Read, then Edit (Write for a new file). Never use a redirect (`>`, `>>`), a
heredoc, `sed -i`, `tee`, or an inline script. The scope guard judges a shell
command by its text and can refuse a harmless one as a change to its trust
settings. A crew script a step names (`crew_gitignore.py apply`,
`crew_graph_ignore.py --write`) still runs as written.
If a guard refuses the editor too, report that and stop; do not try the shell.

After every phase, rewrite `.crew/STATUS.md`:

```
# crew setup status
repo: <name>
updated: <date>

| # | Phase | State | Notes |
|---|-------|-------|-------|
| 0 | Platform          | done    | wsl2/Ubuntu, repo on native fs |
| 1 | Config+context    | done    | files tracker, verifyGate on, warnAt 0.8 |
| 2 | Providers+notify  | partial | codex ok; gemini key not set |
| 3 | Smoke harness     | blocked | 4/7 checks passing |
| 4 | Code map          | todo    | |
| 5 | Verification map  | todo    | |
| 6 | Browser tests     | n/a     | no UI in this repo |
| 7 | First ticket      | todo    | |
| 8 | Promotion gates   | todo    | |
```

States: `todo`, `in progress`, `partial`, `blocked`, `done`, `n/a`.
Be honest with `partial` and `blocked`. A status file that says `done` when a
thing half works is how the whole system quietly stops meaning anything.

**Limitation: this file records phases, not a durable guarantee.** Every gate
crew enforces - `guard.sh`, `verify-gate.sh`, `promote-gate.sh` - is enforced by
hooks that live in whichever Claude Code session has the crew **plugin**
active, not by anything this phase table or `.crew/verify.json` writes into the
repo. A phase marked `done` here says the setup work happened once; it says
nothing about whether the session running right now actually has the plugin
enabled. A fresh session without it - a teammate who never installed crew, a
different machine, Claude Code pointed at this repo through a different
config - gets no `guard.sh`, no `verify-gate.sh`, no `promote-gate.sh`, even
though this file, `CLAUDE.md`, and `.crew/verify.json` are all sitting right
there looking fully set up. There is nothing in this repo that makes
enforcement durable across that boundary; only the plugin being active does.

---

## Phase 0 — Platform

**Ignore `.crew/` first, before writing anything under it**, so that no
`git add -A` between phases can stage crew state.

<!-- crew-ignore-policy:list -->
Write the gitignore block from `SKILL.md` §3c — `.crew/*` ignored, the named
un-ignore list `!.crew/codemap/`, `!.crew/endpoints.json`, `!.crew/verify.json`,
`!.crew/standards.md`, then `.crew/.approved-*` and the rest. Add it to
`.gitignore` with Read then Edit (Write if the file is absent), keeping the lines already there. Copy §3c's order for readability; only one
ordering is load-bearing, and it is that `.crew/*` comes BEFORE the negations —
written after them it suppresses all four. `.crew/transcripts/` is inside that
block and is the one nobody may drop: raw transcripts contain everything the
session saw, including any secret that reached it.

Run `platform.sh` (or `platform.ps1` on native Windows). Record the `platform`
block in `.crew/config.json`; in a file this phase creates, that block is the
only key, which is how Phase 1 tells it from an existing config. Act on `windows-mount` and `crlfDetected` per
`crew-setup/platform.md`, and ask before re-cloning anything.

**Then resolve the toolchain**, which is the half that actually blocks work:

```
bash ${CLAUDE_PLUGIN_ROOT}/skills/crew-setup/scripts/resolve-tools.sh <tools>
```

Knowing you are on WSL2 is not useful on its own. Knowing that `terraform` is
not on this shell's PATH but does exist inside WSL is, because a bare
`terraform validate` in a rule then fails with "command not found" and the gate
reports that as a **failed check** rather than a missing tool - and someone
spends an afternoon on a config bug that does not exist.

Write the resolved form into config (inside the `platform` block), and later into `.crew/verify.json`:
`terraform` if native, `wsl.exe -e terraform` if it only lives in WSL. Resolve
once here; never branch at runtime. If a tool is WSL-only, say the two things
that bite - `/mnt/c` is dramatically slower than the WSL filesystem, and
credentials do not cross the boundary (a Windows `aws` is not the WSL `aws`) -
and offer moving the clone inside WSL, which removes the problem rather than
wrapping it.

**On native Windows, pick the shell route.** Run
`crew_shell.py probe --write`. When the state is `usable`, also run
`crew_shell.py measure --write`. Report the state and the numbers (the route is automatic), then ask
whether I want the in-WSL clone it offers. On `not-installed`, print the
recommendation it gives and never run it. See "Choosing the shell route on
Windows" in `crew-setup/platform.md`.

**Done when:** the §3c block is in `.gitignore`, platform recorded, every tool the repo needs resolved to a form
that runs on this machine, any CRLF or filesystem issue either fixed or
explicitly accepted by me, and on native Windows the shell route probed,
measured when WSL is usable, and its mode chosen.

## Phase 1 — Config and structure

Run `detect.sh`. If it reports a global `~/.claude/skills/find-skills`, say so:
its trigger competes with `crew-setup` and `crew-verification` for ordinary
requests, and offer to remove it. Never delete it yourself — it is the user's
own global configuration.

Ask the three questions (reviewer, tracker, memory). The tracker choice is
files, Jira, ServiceDesk Plus, or an Obsidian Kanban board - offer Jira and
ServiceDesk Plus only when their MCP tools are actually reachable, since a repo
configured for an API nobody can call stops every later command on the same
missing precondition. Obsidian's gate is a vault directory that exists on this
machine rather than a connector, so ask for the path and check it before
offering the option.

**Then offer the machine-global config, once.** Run:

```
python3 ${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_config.py --root <repo> --explain
```

and show the table. It names, per setting, the layer that decided it - `repo`,
`global`, or `default`. If anything the user just chose is already coming from
a global file, say so now rather than letting them find out when crew behaves
differently from what they set up.

Then offer `/crew:config` in one line: its menu (also `/crew:config-setup`)
sets the machine-global file at `~/.claude/crew/config.json`, which sets
defaults for every crew repo here, or this repo's own file, from a list of
values. Offer it; do not run it as part of this phase and never write
`~/.claude` without being asked. `config-menu.md` beside this file has the
menu and `global-config.md` the walkthrough it cites.

Create
`.crew/`, `.work/`, `docs/adr/`, `_verify/` from template (README.md, smoke.sh,
run-all.py, cases/), gitignore
entries for secrets, and a `CLAUDE.md` if absent. Write `.crew/config.json` from
`${CLAUDE_PLUGIN_ROOT}/templates/config.template.json`: Read the template, then
Write its content with the answers above filled in — do not hand-write the JSON; that file (and the heal path
that recreates it if it ever goes missing) both come from the same
`crew_config.py`, and a hand-typed copy is a fourth place for it to drift.

**A config is new when `.crew/config.json` is absent, or holds nothing but the
`platform` block** — that second file is what Phase 0 writes, not a config
someone chose. Fill in the template around it and keep its `platform` values.

**Then set `scope.mode` to `"auto"` in that new file** — the one value you
change from the template unasked. A new crew repo gets the ticket contract:
the scope guard and the completion audit *report* for the first ten tickets,
then *block*. The template and the shipped default stay `off`, so a repo whose
`.crew/config.json` already exists (any key besides `platform`) keeps whatever
`scope` it has (none means `off`); never add or change `scope` on an existing
file. Tell the user in one line, and that `"off"` turns it back off.

**The CLAUDE.md, whether or not one already exists.** Run:

```
bash ${CLAUDE_PLUGIN_ROOT}/skills/crew-setup/scripts/claude-md-audit.sh
```

The script runs `claude_md_audit.py` to compare CLAUDE.md with the template and
prints what is missing, what is extra, the line count against the 60-line
ceiling, and how many template placeholders are still unfilled.

A placeholder is one of the template's own blanks, read from
`repo-claude-template.md` on each run: an angle-bracket token standing where a
value goes, outside a code span (`# <repo-name>`) or alone inside one. A token
that shares its code span or fenced line with other text is a command's
metavariable (`/crew:promote <env>`, `git checkout -- <path>`) and is not
counted, so a CLAUDE.md may document its commands. A blank that was edited but
not replaced (`<linux | windows>`) is no longer the template's text and is not
counted either: read the header lines yourself. `Placeholder check NOT RUN`
means the scan failed or the template was unreadable or had no blanks.
Keep the phase open until the count is known.

- **No CLAUDE.md:** create it from `repo-claude-template.md` and fill it in with
  me.
- **One already exists:** **append the missing sections, never regenerate.** Most
  legacy repos already have a CLAUDE.md, and the repo's own sections are the
  valuable part - the template only supplies headings the repo has not thought
  about yet. Show me the audit output and ask which missing sections to add.
  Silently skipping this is how a repo ends up crew-managed with no promotion
  discipline and no stop-and-ask list.
- **Over 60 lines:** say so and propose what to move into `.crew/verify.json`.
  Every line loads into every subagent on every delegation.

Read `examples/terraform-CLAUDE.md` and `examples/verify-terraform.json` first —
they show the split between judgment (CLAUDE.md) and mechanism (verify.json),
which is the decision that matters most here. Adapt the shape; never copy the
specifics. Ask for the build command, the run command, the do-not-touch paths,
and the landmine that breaks every time. Forty lines, no more.

**Context handling.** Write the `context` block into config and explain the cycle
in one breath, per the `crew-context` skill:

- Near the limit, the `Stop` hook asks for a handoff note — once per session.
- `PreCompact` snapshots the transcript and writes a skeleton if none exists.
- After `/clear` or `/compact`, `SessionStart` injects the note automatically.

Say plainly that **you cannot clear the session yourself** — a hook runs as a
child process and cannot reset its parent. The `/clear` stays manual, which is
the right place for it to stay.

**Auto-clear.** `crew_autoclear_setup.py` (`${CLAUDE_PLUGIN_ROOT}/hooks/scripts/`)
is the one place this decision lives; run its `plan-windows-default` command and
relay what it prints rather than restating the logic here:

```
python3 ${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_autoclear_setup.py \
  --root <repo> plan-windows-default
```

A `status: unreadable` result means the machine-global file exists but does not
parse — read its `message` back, say the file needs fixing or removing by
hand, and stop; write nothing (`apply-method`/`apply-enabled` refuse the same
way if run anyway). A `status: already-configured` result means the
machine-global file already has an opinion — read its `message` back and stop;
write nothing. A pre-1.0 `method: "windows"` is NOT already-configured; it is
reported as `proposed` with a note that it is being converted to `notify`. On a
`status: proposed` result, on **native Windows** (`platform.os == "windows"`),
show the plan (`method: "notify"` — nothing typed, a message saying it is safe
to run the configured command yourself, never that anything was cleared or
compacted) and write it, `apply-method notify --yes`, only after they say yes.
On **Linux, macOS, WSL or Git Bash**, describe the tmux path instead
(`describe_tmux_path()` in the same module) and write nothing — there is no
method to propose there, `auto` already resolves to it. Either way, **enabling**
auto-clear (`context.autoClear.enabled: true`) is a separate question with its
own yes: never bundle it into the method question. `sendkeys` was removed in
crew 1.2.61 (L-0727) and is never offered (`apply-method sendkeys` refuses by
name, whatever `--yes` says).

Tell them the threshold is read from the transcript's own usage records, not
estimated, and that the window is derived from the model (Claude 5 family 1M,
Haiku and 4.x 200k) and corrected by the session's peak. There is no budget
setting to pin; the window is always derived.

The warning fires at the **later** of `warnAt` and `reserveTokens` of remaining
headroom (default 100k), so a 1M session is not asked to wrap up with 200k still
free while a 200k one still fires at 80%. Leave both at their defaults unless
they have a reason.

Mention `/crew:emergency` once, briefly: when an environment is broken it
declares a time-boxed incident, the verify and promote gates stand down and
record what they skipped, and it expires on its own. Set
`emergency.standDown: false` if this repository must never skip a gate.

Check that `.gitignore` carries the `SKILL.md` §3c block Phase 0 writes, and add
it as Phase 0 describes if it does not (`--phase 1` alone, or a repo set up
before that step existed).

Then the language patterns, without asking (owner decision, T-0039): run
`python3 ${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_gitignore.py apply --root .` and show its diff and
report verbatim. It detects the languages from the files git lists, and adds what is missing only inside
its own `# crew:gitignore:managed` block at the top of `.gitignore` - never a line of §3c's block, never a
human line. `tracked` lines name files the new pattern cannot untrack; `needs-owner` (exit 3) is a
committed secret - report it to me, never untrack or rewrite history; exit 4 is "could not tell".

**Done when:** `.crew/config.json` is complete, `claude-md-audit.sh` reports no
missing sections and no remaining placeholders (no placeholder line at all; `NOT RUN` is not that),
and `.gitignore` covers secrets and transcripts, and the managed language block is current
(`crew_gitignore.py check` exits 0, or 3 with the owner told).

## Phase 2 — Providers and notifications

Run `providers.sh`. Then, per the `crew-providers` skill:

- **QA:** if `codex` is present, make one real call to prove auth works. If it is
  absent, tell me what the fallback costs and let me decide whether to install it.
- **QA, second rung:** if `copilot` is present, make one real call too. A
  `Access denied by policy settings` error means CLI policy is off at the org or
  enterprise, not that I lack a seat — say so, rather than reporting it as absent.
  If I want it, set `qa.copilot.model` to a non-`claude-*` model and explain that
  leaving it unset makes crew skip Copilot on purpose.
- **Design:** offer Gemini. Walk me through getting a key from AI Studio if I
  want it, and confirm the CLI's non-interactive flag rather than assuming.
  Write `secondOpinion` into config (second opinions never send code; that is fixed).
- **Dev:** leave `dev.provider` on `claude` unless I ask otherwise. If I do want
  Codex writing code, set it and tell me plainly that Codex is then barred from
  reviewing its own diff, so QA drops to the next family in `qa.order`.
- If I decline them all: leave `qa.provider` on `auto` and `dev.provider` on
  `claude`, and set `secondOpinion` to `none`. Do **not** write `none` into
  `qa.provider` or `dev.provider` - `/crew:model` rejects it, and `/crew:review`
  would find no rung by that name. Say what declining means for the loop: review
  falls to the same-family `reviewer`, announced as such every run.

**Notifications.** Offer them, do not assume them. Per the `crew-notify` skill:

- Ask whether they want Teams, Telegram, or neither.
- **Teams:** walk them through the Workflows (Power Automate) webhook. The old
  Connectors path was permanently disabled in May 2026, so any tutorial they
  find describing "channel → Connectors → Incoming Webhook" is dead. Have them
  export the URL to an env var — it is the credential for that channel.
- **Telegram:** BotFather → token → they message the bot first (a bot cannot
  open a conversation) → read the chat id from `getUpdates`. Group ids are
  negative; that is normal.
- Write the `notify` block with a **short** `events` list. Push back on
  selecting everything: a channel that pings constantly gets muted within a
  week, and a muted channel is worse than none because they believe they are
  covered.
- Send one real test message and confirm they saw it.

**Cloud MCP (optional).** If this repo deploys to AWS or Azure, offer the
official servers per the `crew-cloud` skill. Start with the AWS documentation and
pricing servers, which touch no account. Only add account-reaching servers once a
task needs one, and only after confirming the credential is a scoped read-only
profile — not the daily driver, never production. The credential is the boundary;
there is no read-only flag that substitutes for it.

Notifications are outbound only. If they ask about driving crew from chat, read
them the two-way section of `crew-notify` before agreeing to anything.

**Done when:** every configured provider has completed one real round trip, and
if notifications are on, a test message has actually arrived. Not when something
is found on PATH or a URL is pasted — those are different things, and the
difference shows up later as a gate that never fires.

## Phase 3 — Smoke harness in `_verify/`

Checks live in `_verify/`. Look for it first, along with `qa/`, `spec/` and
`_test*/`. If the repo already has one of those, adopt it — do not build a
second home for checks beside an existing one.

If none exists, create `_verify/` from `templates/_verify/`: `README.md`,
`smoke.sh`, `run-all.py`, and an empty `cases/`. Then fill it, in this
session. Nothing else happens in this repo until
`bash _verify/smoke.sh` runs green from a clean checkout.

If the repo has Mermaid sources (`.mmd` files, usually `docs/diagrams/`), copy
`templates/cases/diagrams-render.py` into `_verify/cases/` (set `DIAGRAMS_DIR`
when they live elsewhere); with an adopted harness, put it beside that
harness's own checks and call it from its runner - it needs only Python, bash
and `mmdc`. An older `_verify/run-all.sh` runs `cases/*.sh` only and says nothing
about a `.py` case: add
`run "diagrams-render" python3 _verify/cases/diagrams-render.py --env "$ENV"`
to it, or the same with `check` to `smoke.sh`. Never write a case that calls
`mmdc` bare: headless Chromium refuses to start as root, which is how CI
containers run, and fails with "Running as root without --no-sandbox is not
supported". The ready case passes the `--no-sandbox` config every time, prints
mmdc's own last lines when a render fails, and exits 77 (SKIP) where mmdc is not
installed. A repo with no diagrams does not get it.

`_verify/README.md` is part of the deliverable, not an afterthought. Its layout
table lists what each script covers and its status table records when each check
was last sabotage-tested. Update both as checks are added; a check with no row is
a check nobody knows about.

`scripts/smoke.sh` is still honoured if a repo already has one — the gate checks
`_verify/smoke.sh` first and falls back. Do not migrate a working harness just
to move it.

If it cannot reach green — missing fixtures, prod-only dependencies — mark the
phase `blocked`, write the reasons into `.work/SMOKE-GAPS.md`, and bring them to
me. Do not proceed to Phase 4 with a red or vacuous harness. A gate that passes
because it checks nothing is worse than no gate.

**Done when:** `_verify/` exists with a current `README.md`, and
`bash _verify/smoke.sh` is green from a clean checkout, under ~90 seconds, 5–9
real checks.

## Phase 4 — Code map

`/crew:onboard`. One `explorer` per subsystem, capped at six per run. Every claim
anchored to a file path and a sha.

**Done when:** `.crew/codemap/INDEX.md` exists and every subsystem file carries
an anchor. Report which areas are still unmapped rather than implying full coverage.

## Phase 5 — Verification map

`/crew:verify`. Build `.crew/verify.json` from git history, and **verify each
pairing by breaking the code and confirming the mapped check goes red.**

Report every pairing that stayed green — those are coverage holes, and finding
them is half the value of this phase.

**Also in this phase:**

- **Repo conventions.** Map every script in `_verify/` (and any `qa/`, `spec/`
  equivalent) to a rule. A script in `_verify/` that no rule names never runs,
  which is the exact failure this directory was meant to prevent. Cross-check
  against `_verify/README.md`: anything in the layout table with no rule, or any
  rule pointing at a script the README does not list, is drift — fix both.
- **Linters.** Per the `crew-lint` skill, add path-scoped rules for the languages
  actually present. Baseline existing findings so the gate starts green — a gate
  that starts red never becomes a gate.
- **QA and harness standards.** Run the `crew-qa-standards` audit (report-only):
  `python3 ${CLAUDE_PLUGIN_ROOT}/skills/crew-qa-standards/scripts/qa_audit.py --root .`.
  For each GAP, apply the rule it names (measure first, per H1). A GAP left open
  makes this phase `partial`, with the GAP named in `.crew/STATUS.md`, never `done`. Report UNKNOWN rows as unknown. A new repo also gets
  a steward skill from that skill's `references/steward-template.md`.
- **Terraform.** If there are `.tf` files, set up terraform-docs and tflint per
  `crew-terraform`. Put the **`--output-check`** form in the gate, never the
  writing form: `terraform-docs markdown table . --output-file README.md
  --output-check` fails when the README is stale instead of rewriting it. The
  writing form mutates the tree mid-gate, which makes `README.md` a changed file
  on the next run and trips `unmapped: fail` in a loop. Run the writing form by
  hand, or from `/crew:docs`.
- **CI job (opt-in).** Once the map exists, offer the pull-request workflow,
  `.github/workflows/crew-verify.yml`, and install it only on a yes - the steps
  (declare `reach` on the map's rules first, or `--ci` checks nothing; pin
  `__CREW_SHA__` to the installed crew's commit, never a branch) are in
  `SKILL.md` §3.

**Re-run the resolver once the map exists**, because now it can read the map
rather than being told:

```
bash ${CLAUDE_PLUGIN_ROOT}/skills/crew-setup/scripts/resolve-tools.sh
```

With no arguments it extracts the first word of every command in every `run`,
`always`, `default` and environment list, and reports each as native, WSL-only,
missing, or `UNKNOWN` (not a plain tool name, so WSL was not asked). Any `MISSING` row is a rule that will fail at the gate on the turn
someone needed it. Fix them now, or delete the rule and record in
`.crew/STATUS.md` that you did.

**Done when:** rules cover the hot paths, each is verified, `"unmapped": "fail"`,
`resolve-tools.sh` reports no MISSING tool, linters run green on the current
tree, and `qa_audit.py` reports no GAP. Any GAP still open: mark the phase `partial`
and name it in `.crew/STATUS.md`. The audit never adds a hook; this is the only block.

## Phase 6 — Browser tests

Skip with `n/a` if there is no UI. Otherwise **install Playwright first** and
confirm it runs:

```
npm init playwright@latest
npx playwright install --with-deps chromium
npx playwright test --list
```

For a web project, `/crew:init`'s web phase (`webtest_scaffold.py`) does the
scaffolding in one confirmed step; run it instead of hand-writing the config.

Chromium alone unless there is evidence of a browser-specific bug. Then write specs
for the two or three flows where breakage is expensive, plus visual baselines
for the pages that matter. Tag `@visual` and `@flow`, then add the rules to
`verify.json`.

**Done when:** `npx playwright test` passes with no agent attached.

## Phase 8 — Promotion gates

Read `crew-verification` section 4 first. Add the `environments` block to
`.crew/verify.json` so `development -> qa -> production` is declared rather than
remembered.

Ask me, per environment, and do not guess any of it:

- What actually deploys it? The command, not the concept.
- What proves it responded — the `smoke` command against **that** environment.
- What proves nothing else broke — the `regression` command. This is a separate
  gate from smoke and it is the one that catches the module three directories
  over. A setup with only smoke has skipped it.
- What signals do we read afterwards — error logs, alarms, queue depth — and how
  long do we wait first (`soakMinutes`).
- Where is the rollback runbook, and when was it last verified?

Fill in only what exists. An `environments` block with `deploy` and `smoke` and
nothing else is honest. One with five aspirational commands nobody has run is
worse than an empty file, because it reads as coverage.

Set `requireHuman: true` on production. Create `.work/PROMOTIONS.md` with its
header row. Then run `/crew:promote development --dry-run` and read the sequence
back to me before anything real is deployed.

**Two of these are enforced by a hook, not by good intentions.** `promote-gate.sh`
runs on `PreToolUse` and refuses a command that contains a declared `deploy` entry
unless, for the sha at HEAD:

- every environment in `requires` has an **all-pass** row in `.work/PROMOTIONS.md`, written with the full sha
- the `rollback` runbook exists and carries `last verified: YYYY-MM-DD` inside 90 days
- `requireHuman` has an approval marker at `.crew/.approved-<env>-<sha>`
- an accepted review receipt covers the deployed tree - ask whether any
  environment (a development box fed from branches, say) deploys unreviewed
  builds, and if so set `requireReview: false` plus a `reviewReason` and a `reviewWaiverSha` (the train base) on it
- the working tree is clean

And `verify-gate.sh` will not let the turn end after a deploy that wrote no
`.work/PROMOTIONS.md` row. So the log is not paperwork - it is the thing the next
promotion reads.

**Two consequences to set up now.** `.gitignore` must carry the §3c block —
`.crew/*` (not `.crew/`, which stops git descending and kills every negation),
the named un-ignore list, then `.crew/.approved-*` and `.work/`. If the approval
marker is trackable, creating it dirties the tree and the gate then blocks on the
very file it asked for — note that **you** create `.crew/.approved-<env>-<sha>`,
not the gate, which only looks for it. And the rollback runbook
needs a literal `last verified: YYYY-MM-DD` line, because that is what the hook
greps for.

**Then audit what you declared.** `qa_audit.py --root .` (see Phase 5) now answers its E items
against this block: data provenance per non-production environment, a rehearsed rollback on every
rung, no deploy of `$(git rev-parse HEAD)`, deploy workflows that fail loudly, the credential
inventory's reaches and live columns. Ask me about each GAP rather than filling the key yourself.
Then `qa_doc.py --root . --write` documents the process under `docs/qa/` with its diagrams, and
`qa_audit.py --root . --stamp` records the audit.

**Done when:** the `environments` block matches how this repo genuinely ships,
`.work/PROMOTIONS.md` exists with its header, production has a `rollback` path
pointing at a runbook that carries a fresh `last verified` line, `.gitignore`
carries the §3c block (`.crew/*`, the un-ignore list, `.crew/.approved-*` and
`.work/` below it), `--dry-run` prints a sequence I recognise, and no E-item GAP is open. An open
one makes the phase `partial`, named in `.crew/STATUS.md`, never `done`.

## Phase 7 — First real ticket

Run one small, real piece of work end to end: `/crew:brainstorm` → `/crew:spec`
→ `/crew:plan` → `/crew:implement` → `/crew:review` → `/crew:done`.

Pick something genuinely small. The purpose is to test the loop, not the code.

Afterwards, tell me what was awkward. The prompts in this plugin are written, not
proven — the first ticket is where that shows, and the fix is usually editing a
command file rather than working around it.

**Done when:** one ticket has been through the full loop and the metrics line
exists. If notifications are on, confirm the `review` and `done` messages
actually arrived.

---

## After Phase 7

Say this plainly:

- Repeat Phases 0–5 for the next repo when this one has earned it — not before.
- Run `/crew:survey` now that there is a safety net worth acting on.
- Write the first runbook for whatever this repo's deploy or rollback actually
  is, then `/crew:runbook --verify` it. An unverified runbook is a guess
  formatted as instructions.
- Run `/crew:status` after about ten tickets, and believe the numbers over the
  ambition.
