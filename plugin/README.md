# Plugins

Each subdirectory here is a self-contained [Claude Code plugin](https://docs.claude.com/en/docs/claude-code/plugins) — a `.claude-plugin/plugin.json` manifest plus any `agents/`, `commands/`, `hooks/`, or `skills/` it bundles. Every one is registered in [`../.claude-plugin/marketplace.json`](../.claude-plugin/marketplace.json) and installs the same way a skill from [`../skills/`](../skills/) does.

**A plugin is not a bigger skill.** A skill is a document Claude reads when the conversation matches its `description`. A plugin can also register **subagents** (their own context window and tool set), **slash commands** (you type them), and **hooks** (shell scripts the harness runs on tool use, on stop, on compact, on session start — they execute whether or not Claude agrees with them). That last part is why plugins here are opt-in in the install scripts and skills are not: a hook can block a command you ran on purpose.

See [`PLUGINS.md`](PLUGINS.md) for what each plugin actually contains — every command, agent, skill, and hook, and what starts running the moment it is enabled. See [`../Skill-Authoring-Standard.md`](../Skill-Authoring-Standard.md) for the style bundled skills must follow, and [`../Skill-Pipeline.md`](../Skill-Pipeline.md) for how a change gets from a draft to something the team can install.

## What's new

Generated from [`UPDATE.md`](UPDATE.md) by `scripts/sync-updates.py`. Edit that file, not this block.

<!-- BEGIN plugin/UPDATE.md -->

### crew 0.17.0

A third PM authority tier, and a setting for how many tickets a session's work
becomes.

| Added | What it does |
|---|---|
| `pm.authority: "autonomous"` | Everything `act` does, plus one thing: where the PM would stop and put a choice to you, it takes the option it would have recommended and says which it took. It still composes the options first - a decision made without them worked out is a guess, not autonomy |
| `pm.ticketGranularity` | `session`, `system` (default) or `change`. `system` files one ticket per session and opens a second only when the work reaches another system - in a marketplace repo, a registered `skills/<name>/` or `plugin/<name>/` entry |
| `/crew:pm authority autonomous` | Reads and sets the new tier, and names the direction of the change rather than only the new value |

The three tiers are **ordered**, and every gate now reads the setting as a floor
rather than as a label - anything `act` may do, `autonomous` may do. That
ordering is what the release is really about, because the two-tier code tested
`== "act"` in two places and both were wrong once a third tier existed:

- The global-config writer marked a widening as `after == "act" and before !=
  "act"`. With three tiers that is wrong in **both** directions at once.
  `act -> autonomous` came out as no widening, so the widest grant crew offers
  would have shipped unannounced; and `autonomous -> act` came out as a
  widening when it is a *narrowing*. The second is the more corrosive, because
  a warning that fires on the safe direction is one people learn to click past,
  which costs the first case its only defence.
- The capability gate named a rung instead of a floor, which would have made
  `autonomous` unable to act at all - the wider tier, less capable than the one
  below it.

Four things need an explicit yes at **every** tier, `autonomous` included:
offboarding a role, deleting a codemap or diagram, rewriting `.crew/metrics.md`,
and destroying git history or tracked work. They are enumerated in
`crew_state.AUTONOMOUS_STOPS` rather than written out in prose, because a stop
in a skill file is advice the model weighs against the task in front of it while
a stop in code is a list a reader can diff and a test can assert on.

An unrecognised authority still resolves to `report-only` - the least permissive
tier, never the most. That direction matters more with three tiers than it did
with two, since `autonomous` is now one typo away from `act`.

A repo with no marketplace declares no system boundary, so `system` granularity
behaves as `session` there - one ticket - and says so rather than guessing a
boundary from the directory tree. A tree-shaped guess would file an ordinary
change touching `src/` and `tests/` as two tickets, which is one piece of work
torn in half.

### localgpu 0.1.7

A new plugin: the GPU in this machine, as a sidecar for one repository. Two
halves - a semantic index the session you are already in can search, and a
separate session that runs entirely on the local model.

| Added | What it does |
|---|---|
| `/localgpu:setup` | Six detect-then-act steps - resolve the install root, verify Ollama is installed *and* serving, pull the two models, run the bootstrap (venv, dependencies, the `localgpu` CLI), write the config, register the MCP server. Asks before writing anything, and will not install Ollama silently |
| `/localgpu:doctor` | Seven checks - Ollama, model tags, venv, config provenance, index freshness, MCP registration, VRAM - each reported whether or not it passes, ending in exactly one next step |
| `/localgpu:index` | Build or refresh the vector index. Incremental by default; a changed embedding model forces a full rebuild, because vectors from two models are not comparable |
| `/localgpu:search` | Semantic search of the repo - `file:line` plus a three-line excerpt, via the `search_code` MCP tool |
| `/localgpu:ask` | Retrieve first, then put the question and the excerpts to the local chat model. Always labelled `qwen2.5-coder:7b (local)`, always with its sources |
| `/localgpu:crew` | Report-only: which crew roles a local 7B could take over and which it must not, ending in the one supported route - `localgpu shell`. Writes nothing |
| `localgpu shell` | A **separate** Claude Code session on the local model. Starts the bundled proxy on a loopback port, launches a second `claude` against it, and leaves your current session and crew's config exactly as they were |
| `localgpu proxy` | The same proxy in the foreground, for debugging it or for pointing something other than Claude Code at the local model |
| `localgpu` skill | The paths, the two config layers and their precedence, the model tags, the VRAM rules, and the `mcp.json` template the commands render |

`localgpu shell` and `localgpu proxy` are a console script, not slash commands:
the bootstrap installs it into `$LOCALGPU_HOME/venv`, and you type it in a
terminal. What makes them possible is `cli/anthropic_proxy.py`, which speaks the
**Anthropic Messages API** on the front and Ollama's `/api/chat` on the back.
That translation is the feature, not plumbing: `ANTHROPIC_BASE_URL` makes a
client POST `/v1/messages`, while Ollama's OpenAI-compatible surface is
`/v1/chat/completions` with a different body, so pointing one straight at the
other 404s on every request.

- **What crosses intact**: system prompts, multi-turn text, tool definitions,
  tool calls, tool results, stop sequences, sampling options, and both reply
  modes - non-streaming and Anthropic's SSE event order.
- **What does not, and is reported rather than faked**: images (replaced with a
  visible placeholder, because a 7B coder model has no vision), thinking blocks,
  prompt caching (`cache_control` accepted and ignored, cache usage reported as
  zero), and token counts, which are Ollama's own and will not match Anthropic's
  tokenizer.
- **Tool calls the model writes as prose are recovered.** The shipped
  `qwen2.5-coder:7b-instruct-q4_K_M` answers a tools request by putting the call
  into `content` as JSON and leaving `tool_calls` empty. Claude Code reads that as
  prose: the tool never runs and nothing errors. The proxy promotes it to a real
  `tool_use` block under four narrow conditions, each with a must-not-fire test,
  so it cannot invent a call the user never asked for. Without it the shell could
  not drive a single tool.
- **The catch, printed on every launch because nothing enforces it**: everything
  in that session is the 7B, including any `/crew:*` command run inside it. Use it
  for exploring and drafting, not for gates - a 7B review is labelled exactly like
  a real one. The child process also has `ANTHROPIC_AUTH_TOKEN` and
  `ANTHROPIC_PROFILE` stripped, since either would outrank the API key and send the
  session back to the real API without saying so.

Also worth knowing before enabling it:

- **No hooks, so nothing starts running when it is enabled.** There is no
  background indexer and no watcher - the index goes stale until someone runs
  `/localgpu:index`. That is deliberate: GPU work firing on somebody else's
  schedule evicts whatever model was resident, which on an 8 GB card is the
  difference between a fast index run and a slow one.
- **Installing the plugin downloads nothing.** Ollama, the virtualenv and roughly
  5 GB of model weights come from `/localgpu:setup`, per repository, after it has
  shown the plan and asked.
- **Nothing leaves the machine.** No prompt, no file and no embedding reaches a
  vendor, which is the point - code that is not permitted to reach an API still
  gets search by meaning and a fast first-pass answer.
- **The local model is a triage tier, not a second opinion.** A 7B model at 4-bit
  quantization sits several tiers below the model reading these commands, so
  every command that reaches for it attributes the answer and prints the excerpts
  it was given.

### crew 0.16.10

**Two independent sets of fail-open guard fixes, in one release.** 0.16.7 fixed
four guard defects in the Python hook modules upstream; 0.16.8 and 0.16.9 fixed
three more in the shell wrappers on this branch, found separately. They are
different defects in different files, so both sets are here rather than one
replacing the other. See the entries below for each.

The renumber to 0.16.10 is not cosmetic: `claude plugin update` compares the
declared version, and merged content shipped under a number set before that
content arrived would leave every installed copy reporting "already at the
latest version" while holding the old code.

### crew 0.16.8

**`/crew:config` — see where every setting comes from, and set the ones that
belong to the machine.** The machine-global config at
`~/.claude/crew/config.json` sets defaults for every crew repo you have, and
until now nothing in crew wrote it, asked about it, or mentioned it existed.
Writing it by hand meant knowing the file existed, where it lived, which keys
it took and how it layered. `templates/global.template.json` is now the shape,
and `/crew:config` is the guided walkthrough.

The point of the command is the **source** column. `--explain` prints every
globally-settable key with its effective value and the layer that decided it —
`repo`, `global`, or `default`. That is the question the failure behind this
work could not answer: a global file that carried `tier`, `roles`, `qa` and
`sdp` but **no `pm` block** silently resolved every repo on the machine to
`pm.authority: report-only`, while the user believed the PM was autonomous.
Every file was valid. The behaviour was a default nobody chose, and nothing
surfaced it.

The global template is deliberately **not** a copy of the repo one. `tracker`,
`jira.project`, `obsidian.boardDir`, `graph.out` and `platform.*` are facts
about one checkout; shipping them globally invites a vault path set once that
every repo then inherits. What is left is what is genuinely a property of the
machine or the person: `pm.authority`, the `qa` and `dev` provider tables,
`secondOpinion`, `notify` and `memory.vaultPath`. It carries no `schema` at
all — that value is read from the repo file alone, so a global one can never
make an unmigrated repo look current.

Four rules the writer enforces in code rather than in prose. It **merges**, so
a key in an existing global file that the walkthrough never asked about
survives. It **refuses**, by name and with exit 2, any key that describes a
repository — which is also what makes `graph.obsidian.confirmed` un-grantable
from a guided flow, since that flag is consent to write into your own notes
outside the repo, not a capability. It is a **dry run by default**; `--apply`
is a second, deliberate call. And it **marks a widening of `pm.authority`** on
both the plan and the write, because that is the one value you cannot recover
from by noticing.

**`/crew:upgrade` migrates the whole config, and says what it changed.** It
brought `pm` and `graph` forward and stamped `schema` current regardless, so a
config predating 0.14.4 came out marked up to date while still missing
`qa.order` and the entire `dev` block — and an absent `qa.order` made
`/crew:model` report zero candidates and "no independent reviewer" for a setup
that reviews fine. `qa` and `dev` now migrate too.

So does `roles`: an upgrade **adds** the roles a later release put at a tier
the config already declares, rather than reporting them and leaving you to
re-derive the change. It cannot grow a crew past its own declared tier —
moving up is still `/crew:scale`, with evidence — and it never removes
anything, because `/crew:pm offboard` keeps its explicit-yes gate. The run
states the roles it added and the tier it moved from and to, at the CLI and in
`.crew/codemap/UPGRADE.md`, every time, including when the answer is none.

`schema` is now stamped only when every block actually migrated. A `pm`,
`graph`, `qa`, `dev` or `roles` value that arrived as the wrong type is left
exactly as you wrote it, named in the report, and the status is `upgraded with
unmigrated blocks` — so the repo still reports an upgrade as needed instead of
being marked done with a block nobody migrated. `/crew:upgrade` also reports
what is wrong with the machine-global file, and fixes none of it: that is
`/crew:config`'s job, and it asks first.

**The three agents added in 0.15.x joined the tier ladder**, at tier 2 beside
`dba` and `docs-writer`. `infrastructure-architect`, `scribe` and `researcher`
shipped as definitions with no tier row, so `/crew:scale` would not propose
them and `/crew:pm` would not onboard them from evidence. The ladder itself now
lives in `crew_state.ROLE_TIERS`, because computing a tier from a role list is
arithmetic and a heading in a skill file should not decide what an upgrade
writes; the two markdown tables that describe it are checked against that dict
by a committed test instead.

### obsidian-vault 0.3.0

**Vault profiles.** A vault is either authored, where a person reads it, or
generated, where only Claude greps it, and the right plugin set differs. One
definition in `hooks/scripts/vault_profiles.py` now decides both what to
install and what to strip — two lists would have drifted. `vault_ops.py
profile` reports the detected kind **with the evidence behind it**, never a
config flag you have to set, and always overridable.

The sets, read off working vaults rather than invented: `bridge` is
`obsidian-local-rest-api` alone, the floor for any vault Claude must reach at
all. `graph` adds `code-graph` and nothing else — omnisearch, dataview,
backlinks and text-extractor are the index-building cost, and nothing reads
their output in a vault only Claude greps. `authored` is the fuller human set,
with omnisearch and text-extractor only below 50,000 notes.

Two rules the profile work does not bend. A plugin is confirmed **one at a
time**, because any of them can be load-bearing for hundreds of notes through
a Dataview query, a Templater template or a Breadcrumbs edge — so a bare
`enable-plugin --apply` writes only the bridge floor and every other plugin
needs naming. And **splitting a vault is the last resort, not the first**: the
real limit is index-building plugins rather than note count, a split
permanently breaks every wikilink crossing it, and where one is genuinely
warranted the seam is provenance, not size. The report names the seam and
counts the wikilinks that would break; nothing moves without a yes.

**Note templates, because the contract was enforced but not served.**
`vault_guard.py` blocks a write that violates the six-key frontmatter
contract, and it is right to. But the plugin shipped no templates, so every
conforming note was written by hand and fixed afterwards — a wall with no
door. `templates/` now holds `memory`, `concept`, `decision`, `session`,
`source` and `design`, each verified to pass the guard on the first write, and
`/obsidian-vault:note` creates one. `design` ships as a `type: concept`
variant rather than a new type: the guard has no type enum, so a new type
would have passed while being invisible to the contract's own type keys and to
any Dataview query keyed on them.

**The bridge status tells four states apart.** A dead Obsidian window and a
misconfigured server both produce a silent port, and until now both rendered
as one line: down. They are now `NOT OPEN`, `NO SERVER`, `NOT ANSWERING YET`
and `UP`, plus an explicit `DOWN, CAUSE NOT DETERMINED`. The third matters
most on a large vault, where a socket that accepts but does not answer means
indexing is still running — not a fault to chase.

That last verdict is the point of the change. The previous diagnostic named a
cause with confidence and was wrong, which sent its reader to a file that was
already correct. Guidance is now derived only from evidence the script
actually checked, and where two causes cannot be separated it says so and
names the check that would separate them. Process attribution is honest about
its limits: window titles name a vault on Windows, and on macOS and Linux the
script reports presence and says attribution is undetermined rather than
guessing.

### obsidian-vault 0.2.0

The plugin can now **repair a vault bridge**, where before it could only
describe how. `hooks/scripts/vault_ops.py` is the action layer, dry-run by
default and writing only under `--apply`:

| Subcommand | Does |
|---|---|
| `scan` | Every vault on the machine — path, real ports, whether the REST plugin is installed, whether it is registered |
| `diagnose` | Health verdict per vault, port collisions named first |
| `fix-ports` | Assigns non-colliding ports and writes `data.json` |
| `reload` | `app:reload` over the REST API, so a `data.json` edit actually takes effect |
| `register` | Adds or refreshes each vault's MCP server registration |
| `enable-plugin` | Enables a plugin whose files are already on disk. It does not download one, and no longer claims to |
| `add-vault` | Names a vault in config so `--vault <name>` resolves - the first step of setting one up, not a record of it afterwards |
| `graph-health` | The codegraphs vault's `<org>/<repo>` layout, coverage and staleness |

Two new commands drive it: `/obsidian-vault:repair` acts, and
`/obsidian-vault:install` sets up a vault that has no REST plugin at all.
`/obsidian-vault:doctor` stays read-only and now enforces that with its tool
list rather than asserting it in prose.

**The diagnostic was wrong, and the fix is the point of this release.** Two
vaults declaring the same HTTPS port is not a partial failure: the loser's
plugin fails to start its server at all, which takes its HTTP listener down
with it. That produced three symptoms with one cause — the HTTP port never
listened, the HTTPS port answered with the *other* vault's API key, and it
served the *other* vault's files. The shipped hook blamed
`enableInsecureServer`, which was already on. It now compares ports across
every vault before it blames any flag, and reports a vault with no plugin and
a wrong-vault-answering server as distinct verdicts.

The hook also stopped deriving the HTTPS port as the HTTP port plus one. That
assumption is false in practice — one vault on this machine runs HTTPS *below*
its HTTP port. Both ports are read from the vault's own `data.json`, where
`port` is HTTPS and `insecurePort` is HTTP. The same correction was applied to
`init`, the setup skill and the README, which all taught the plus-one rule.

Two facts worth knowing before touching any of it: `curl -k` reaches the HTTPS
port where Claude Code's Node MCP client rejects the self-signed certificate,
and the plugin reads `data.json` only at load, so a stale instance disagrees
with disk on both the port and the API key until the window is reloaded.

### crew 0.16.7

**Three domain specialists you can onboard per repo.**
`sharepoint-developer`, `power-automate-specialist` and `node-developer` are
full agents with their own refusal boundaries — a SharePoint change never
breaks permission inheritance to make something work, and a Power Automate
flow that already has a trigger is already live, so neither touches a
production tenant unasked.

They sit **off the tier ladder**, and no amount of scaling grants one. Every
ladder role closes a defect class any repo can have, so `roles_for_tier` hands
out every rung up to the declared tier — which is exactly how a repo with no
database ends up holding `dba`. "This repo does SharePoint" is not a defect
class; it is a fact about one checkout, knowable on day one. On the ladder,
every tier-2 repo on the machine would get a SharePoint developer it will
never dispatch.

So you ask for one:

```
/crew:pm onboard node-developer
```

and it is justified from what is actually in the repo — a `package.json` with
a server entry point, an SPFx `config/package-solution.json`, an exported flow
definition — rather than from a pattern in `.crew/metrics.md`. Onboarding one
leaves `tier` alone: the crew has specialised, not grown. `/crew:upgrade` no
longer reports a deliberately-onboarded specialist as an unrecognised name.

**The self-review guard stopped losing dispatches.** The guard's job is to
know which model family wrote the diff, so that family cannot be handed its
own work to review. It read `.work/dispatch.json` — one file that every
dispatch read, modified and rewrote. Two dispatches doing that at once erased
each other, and the PM dispatches up to three roles at a time. If the erased
one was the family that wrote the code, it was cleared to review itself: the
guard reported a pass, having lost the fact it was checking.

Four review rounds went into trying to make that file safe, through an atomic
write, then a lock, then a lock plus a self-verifying write. None of them
close it. A lock has to be reclaimable or one killed dispatch wedges the repo
forever, and reclaiming it is two calls against a pathname a rival can replace
in between. A self-verifying write holds only for the writer that lands last.

There is no shared file left to race. **Each dispatch now writes its own file
under `.work/dispatch.d/`, and nothing ever rewrites one.** The reader merges
the directory. Concurrency stopped being a correctness question, a malformed
file costs one entry rather than the whole record, and a bookkeeping write
that fails can no longer abort the dispatch it was recording.

If you gitignore crew's working files by hand, **add `.work/dispatch.d/`** —
ignoring `dispatch.json` alone now commits the actual record. `/crew:init`
does both.

**`/crew:model` and `/crew:review` stopped calling an unknown author proven.**
An unpinned `copilot` has no determinable family: Copilot hosts several, and
an unset model does not say which. A dispatch by one was reported as
`recorded at dispatch` — "the guard is judging what actually ran" — with an
empty author family, so nothing was struck and every reviewer read as
eligible. It is now reported as `UNKNOWN`, and no review under it is
certified independent. Pin `dev.copilot.model` and it resolves; nothing is
barred on the unknown itself, because taking a real reviewer off a diff on a
value nobody established is the same mistake pointing the other way.

### crew 0.15.1

Three new agents and a skill, taking crew to 14 agents and 17 bundled skills.

| Added | What it does |
|---|---|
| `infrastructure-architect` | Designs and reviews AWS network and account architecture — VPCs, routing, connectivity, DNS, ingress, landing zones. Returns the design with its tradeoffs. Never applies anything to a live account. |
| `scribe` | Keeps the durable record: ADRs, CHANGELOG entries, handoff notes, and what was tried and rejected. ADRs are append-only — a correction is a new ADR, never an edit to the old one. |
| `researcher` | External research only — library and SDK docs at the version actually pinned, API behaviour, vendor limits, standards. Every claim carries its source; it refuses to answer a version, a limit, or an API surface from memory. |
| `crew-house-style` skill | House style for documents a human will read: format choice, headings, capitalization, palette. Routes to the office and diagram skills rather than reimplementing generation. |

Also in 0.15.0:

- **`docs-writer` exports for humans.** Documentation a person will consume ships
  as HTML, DOCX or PDF, not raw markdown. The markdown under `docs/` stays the
  source of truth — the export is an additional artifact, so anything reading
  those paths keeps working. Repo-native files (`CHANGELOG.md`, `README.md`,
  `CLAUDE.md`, ADRs) stay markdown, because exporting one breaks the tool that
  reads it. `docs-writer` also gained the return contract it never had.
- **`dba` covers DynamoDB as its own model**, not as a row in a relational
  checklist — access-pattern-first, single-table design, partition-key
  cardinality, GSI backfill cost, the creation-time-only nature of LSIs, and the
  400KB item limit. Relational review is now split by engine, because lock
  behaviour under `ALTER TABLE` differs across Postgres, MySQL/InnoDB and SQL
  Server, and the old text applied Postgres vocabulary to all three.
- **`planner` asks what a decision forecloses** — whether it is one-way, what
  undoing it costs later, and the cheapest experiment that would settle it before
  committing.
- **Agents can now load the skills they cite.** Eight agents referenced a crew
  skill without declaring `skills:` frontmatter, so the reference was decoration:
  naming a skill does not load it. `browser-tester`, `docs-writer`,
  `infrastructure-architect`, `planner`, `pm`, `qa-reviewer`, `scribe` and
  `smoke-author` now declare what they cite.
- **`explorer` no longer orders a write it cannot perform.** It held
  `Read, Grep, Glob` and was told to append findings to memory; it now returns a
  `**Durable:**` block for its caller to persist.
- **The PM's guards apply on every path.** Removal needing an explicit yes was
  previously gated to `authority: act`, which switched it off exactly when a user
  told a `report-only` PM to go ahead.

<!-- END plugin/UPDATE.md -->

## Overview

| Plugin | Category | What it does | Use cases | Provides |
|---|---|---|---|---|
| [`ai-connect`](ai-connect) | Agent messaging | Lets Claude Code sessions on different machines message each other through a small self-hosted WebSocket bridge on your own network or VPN. Each session joins as `Host:Project` through a STDIO MCP client (`peer_send`, `peer_read`, `peer_list`, `peer_history`, ...), and hooks publish its state (busy, idle, waiting on a permission prompt) and run a watcher that wakes an idle session when a message arrives. A hardened fork of [Peuqui/AI-Connect](https://github.com/Peuqui/AI-Connect) (MIT): per-peer tokens stored as SHA-256, no name takeover, a read-only observer role, message size and rate limits, peer text framed as untrusted data, file sharing confined to the project, a loopback default listener with a VPN-scoped firewall rule, and exact dependency pins. Its own `install.sh` / `install.cmd` creates the venv, writes the config and registers the MCP server; the plugin brings the hooks. | Two or more Claude Code sessions, on one machine or several, that need to hand each other questions, context or results without a person copying text between terminals; a reviewer session that should be told when the implementing session goes idle; a small team that wants agent-to-agent messaging without a cloud relay or a shared subscription. | Hooks (state + watcher, `.sh`/`.ps1`), an MCP server its installer registers, a bridge service — no agents, no commands |
| [`angular-lsp`](angular-lsp) | Language server | Angular template intelligence through the Angular team's own language server, [`@angular/language-server`](https://www.npmjs.com/package/@angular/language-server). Registers one LSP server for `.html` and ships a small Node launcher, because `ngserver` exits at once unless it is told where `typescript` and `@angular/language-service` live and that path differs on every machine. `.ts` is left to `typescript-lsp`. Needs Node.js and `npm install -g @angular/language-server`; the plugin installs neither. No hooks. | Editing Angular component templates and wanting template type errors, go-to-definition from a template into its component, and hover on bindings without leaving Claude Code; working in an Angular repository where the official marketplace has no Angular plugin to install. | 1 LSP server |
| [`bash-lsp`](bash-lsp) | Language server | Bash code intelligence through [`bash-language-server`](https://www.npmjs.com/package/bash-language-server). Registers one LSP server for `.sh` and `.bash` (both `shellscript`), started with `start`. The server runs `shellcheck` for diagnostics when it is on `PATH` and works without it. `.zsh` and `.ksh` are not mapped. Needs Node.js 20 or newer and `npm install -g bash-language-server`; the plugin installs neither. No hooks. | Seeing shellcheck findings after an edit to a shell script; finding where a function or variable is defined and used instead of grepping; working in a repository whose install or CI scripts are Bash. | 1 LSP server |
| [`crew`](crew) | Workflow / QA | A virtual dev team for multi-repo legacy work — file-backed tickets, one implementation session, an independent reviewer, and deterministic gates that block on failure instead of offering an opinion. Hooks enforce unverified turns and unearned production deploys. The old PreToolUse command guard was removed in 0.19.52; since 0.20.22 an opt-in cloud/destructive guard (`guards.cloudGuard`, off by default) inspects Bash and PowerShell commands before they run. Roles exist only where they buy an isolated context window, a restricted tool set, or genuinely independent eyes — four agents in 1.0, with stack knowledge as on-demand skills — and BA/architecture stay files and commands. Codex QA, Jira or ServiceDesk Plus, an Obsidian Kanban board for tickets, Obsidian memory, a code graph, and Teams/Telegram notifications are all optional. | Several repositories, mixed stacks, legacy code, and almost no test coverage; a change that needs review by something that did not write it; a turn that should fail when the checks its changed paths map to go red; a production deploy that should be refused unless qa signed off on **that exact sha** and the rollback runbook is still verified; wanting to know what every endpoint and scheduled job actually does; losing the thread across a `/clear` or an auto-compact; wanting a plan approved before any edit and a scope audit before a ticket closes — bounded so it fixes only what blocks the job and tickets the rest. | 4 agents, 41 commands<!-- claim: plugin-commands:crew -->, 33 skills<!-- claim: plugin-skills:crew -->, 8 hook entries<!-- claim: plugin-hooks:crew --> |
| [`css-lsp`](css-lsp) | Language server | CSS, SCSS and Less code intelligence through `vscode-css-language-server`, the CSS server from Visual Studio Code as repackaged in the npm package [`vscode-langservers-extracted`](https://www.npmjs.com/package/vscode-langservers-extracted). Registers one LSP server for `.css` (`css`), `.scss` (`scss`) and `.less` (`less`), started with `--stdio`. `.sass` is not mapped. Needs Node.js and `npm install -g vscode-langservers-extracted`; the plugin installs neither. No hooks. | Seeing stylesheet diagnostics after an edit; finding where a selector, custom property or SCSS variable is defined and used instead of grepping; formatting a stylesheet. | 1 LSP server |
| [`gizmoduck`](gizmoduck) | Security | Runs [Nuclei](https://github.com/projectdiscovery/nuclei) vulnerability scans against hosts and websites you are authorised to test, or the whole scanner routine (checkov, trivy, dependency-check, semgrep, ZAP, testssl, nmap, nikto) from one manifest, then does the part that usually gets skipped: diffs the run against a previous baseline so you see what is genuinely new, renders a triaged report as Markdown, HTML or PDF, and opens or syncs ServiceDesk Plus tickets for Critical and High findings once you have confirmed the previewed list. Nuclei is MIT-licensed and self-hosted, so the whole loop runs locally with no export step and no API quota. Bootstrap scripts for WSL/Linux and Windows fetch the engine and the community template set; `/gizmoduck:doctor` tells you which half of the toolchain is missing rather than failing mid-scan. Registers no hooks and no agents — it is six commands over one Python CLI. | Wanting a scheduled external scan whose findings land in the ticket queue instead of a PDF nobody opens; needing to show an auditor what changed between this quarter's scan and last quarter's; a scan whose Critical and High findings should become tickets on one confirmation while the Mediums stay in the report; re-rendering a report at a different severity floor without paying for another scan; a scanner that stops working on a new machine and you want to know whether it is `nuclei`, the templates, `python`, or `wkhtmltopdf`. | 6 commands, 1 skill |
| [`localgpu`](localgpu) | Local models | Runs models on your own GPU through [Ollama](https://ollama.com) and puts a repository or folder behind them: `bootstrap.sh` / `bootstrap.ps1` install Ollama, a private virtualenv, the chat and embedding models, and a `localgpu` CLI, then an MCP server indexes a tree into a vector store on disk and exposes search and ask over it. Nothing is a service call — no prompt, no file, and no embedding leaves the machine, which is what makes it usable on code that is not allowed to reach a vendor API. `localgpu shell` goes further and runs a *whole separate* Claude Code session on the local model, through a bundled proxy that translates the Anthropic Messages API into Ollama's `/api/chat` — the two do not otherwise speak, and a client pointed straight at Ollama 404s on every request. `/localgpu:doctor` tells you which half of the toolchain is missing (Ollama, the venv, a pulled model, a built index) rather than failing mid-answer, and `/localgpu:crew` reports which `crew` roles a local 7B could take over and refuses, in writing, to point crew's gates at one. Registers no hooks and no agents — six commands, one bundled skill, an MCP server you register yourself in `/localgpu:setup`, and a `localgpu` CLI its bootstrap installs into the venv. | Code or documents that are not permitted to leave the network but still need a model over them; wanting to ask "where is this handled" against a repo too large to read into a context window; a laptop or workstation with a GPU sitting idle while every query bills a vendor; wanting a throwaway session that runs entirely on the local model for exploring and drafting; wanting an honest account of which `crew` work a local 7B could take over and which it must not; an offline machine, a flight, or an outage at the provider; a first-run failure where you want to know whether it is Ollama, the venv, the model pull, or the index. | 6 commands, 1 skill, 1 CLI — no agents, no hooks, plus one local MCP server `/localgpu:setup` registers |
| [`obsidian-vault`](obsidian-vault) | Memory | Makes one or more Obsidian vaults Claude Code's durable, token-efficient memory. Cross-platform, multi-vault setup for the Local REST API bridge and MCP registration (one server per vault, never one juggling two), a vault-contract guard hook whose frontmatter and ASCII rules ship off until a target vault's own `CLAUDE.md` says to turn them on, with only the canvas shape check on by default, gardening and reflection agents with no fabricated citations, canvas and Map-of-Content generation, and `graphify` wiring into a separate, dedicated codegraphs vault. No vault path is hardcoded — it detects from Obsidian's own vault registry or a config file. Named `obsidian-vault`, not `obsidian`, so it cannot collide with a third-party plugin of that name. | Wanting Claude Code sessions to remember architecture decisions and patterns across `/clear` without re-explaining them; a second machine-generated vault (a code graph running past 100k notes) that needs different defaults than a hand-curated one; an Obsidian Git plugin auto-committing on a timer into a directory that turns out not to be a git repo; a vault whose own `CLAUDE.md` has drifted from what the filesystem actually shows; wanting a canvas or Map of Content that stays a spatial/structural aid rather than a second, driftable copy of facts already in notes. | 11 commands, 2 agents, 3 skills, 8 hook entries |
| [`powershell-lsp`](powershell-lsp) | Language server | PowerShell code intelligence through [PowerShell Editor Services](https://github.com/PowerShell/PowerShellEditorServices) hosted in **Windows PowerShell 5.1** (`powershell.exe`), for Windows machines without PowerShell 7. Windows only, and upstream supports 5.1 on a best-effort basis. Registers one LSP server for `.ps1`, `.psm1` and `.psd1` and ships the same launcher as `pwsh-lsp`. It maps the same extensions as `pwsh-lsp`, so install one of the two, never both; the install scripts pick. Needs an unzipped Editor Services release; the plugin does not install it. Not run on Windows by anyone yet. No hooks. | A Windows machine that has only Windows PowerShell 5.1 and cannot install PowerShell 7, where `.ps1` edits should still get PSScriptAnalyzer diagnostics. | 1 LSP server |
| [`pwsh-lsp`](pwsh-lsp) | Language server | PowerShell code intelligence through [PowerShell Editor Services](https://github.com/PowerShell/PowerShellEditorServices) hosted in **PowerShell 7** (`pwsh`), on Windows, Linux and macOS. Registers one LSP server for `.ps1`, `.psm1` and `.psd1` (`powershell`) and ships a small launcher, because Editor Services is an unzipped release rather than a command on `PATH` and it writes a session file into the project unless told where else to put it. It maps the same extensions as `powershell-lsp`, so install one of the two, never both. Needs `pwsh` and an unzipped Editor Services release; the plugin installs neither. No hooks. | Seeing PSScriptAnalyzer diagnostics after an edit to a script or module; finding where a function is defined and used across `.ps1` and `.psm1` files; working on PowerShell from Linux or macOS. | 1 LSP server |
| [`rule-of-two`](rule-of-two) | Review | Runs two adversarial reviewers from different model families — a Claude agent on Fable and a Codex agent on `gpt-6-astra` — over the same Claude Code agent, skill or plugin, against one shared rubric, with neither seeing the other's findings. Returns a viability verdict, strengths, weaknesses, cited defects and the edits worth making. Its headline reports coverage rather than assuming it: only one reviewer running, or two models that will not resolve to different families, is stated in the report rather than hidden behind the name. | Wanting a genuinely adversarial second opinion on a skill or plugin before shipping it; checking whether a new agent's description will actually trigger; deciding whether an artifact duplicates something that already exists. | 2 commands, 1 agent |
| [`sql-lsp`](sql-lsp) | Language server | SQL support through [`sqls`](https://github.com/sqls-server/sqls). Registers one LSP server for `.sql`. With no database it gives keyword completion and formatting; table and column completion, hover and go-to-definition need a connection config you write yourself. **Ships no connection, DSN or credential**, and which database you point it at is your decision. Needs the `sqls` binary on `PATH`; the plugin does not install it. No hooks. | Formatting and completing SQL files in a repository; schema-aware completion against a development database you have chosen to connect, with a read-only account. | 1 LSP server |
| [`terraform-lsp`](terraform-lsp) | Language server | Terraform code intelligence through HashiCorp's [`terraform-ls`](https://github.com/hashicorp/terraform-ls). Registers one LSP server for `.tf` (`terraform`) and `.tfvars` (`terraform-vars`), started as `terraform-ls serve`. Needs the `terraform-ls` binary on `PATH`; the plugin does not install it. No hooks. | Navigating a Terraform module by definition and reference instead of grep; seeing validation diagnostics after an edit; provider-aware hover once `terraform init` has run. | 1 LSP server |

**Provides** counts what the plugin registers with Claude Code. The per-item breakdown is in [`PLUGINS.md`](PLUGINS.md); the authoritative upstream guide is [`crew/README.md`](crew/README.md).

## Install

The plugins here come from this repo's own marketplace, so they install exactly like the skills do:

```bash
claude plugin marketplace add mbadali25/useful-claude-add-ons
claude plugin install crew@useful-claude-add-ons
```

Or pick **item 21, `This repo's plugins`**, in either bootstrap script — it is off by default:

```bash
./scripts/install-prerequisites.sh --select repo-plugins
```

```powershell
.\scripts\install-prerequisites.ps1 -Select repo-plugins
```

Both are also slash commands inside a session: `/plugin marketplace add mbadali25/useful-claude-add-ons`, then `/plugin install crew@useful-claude-add-ons`.

### Hooks only run where hooks run

Bundled **skills** work in Claude Code, Claude chat, Claude Desktop's Chat tab, and Cowork. Bundled **hooks and subagents** run only in Claude Code and Cowork — they are greyed out in chat. Installing a plugin on claude.ai does not install it in your terminal, and vice versa; the file format is shared, the installation is not. Since `crew` is mostly hooks, subagents, and slash commands operating on a local git repository, installing it on the web gives you the bundled skills' written guidance and nothing that executes.

## Adding a new plugin

1. Create `plugin/<plugin-name>/.claude-plugin/plugin.json` — kebab-case directory name matching the `name` field exactly, plus `version`, `description`, and an `author` block. Do **not** commit a `marketplace.json` inside the plugin directory; the repo root's is the only marketplace here.
2. Put its parts in the conventional subdirectories: `agents/`, `commands/`, `hooks/`, `skills/`. Any bundled `SKILL.md` still follows [`../Skill-Authoring-Standard.md`](../Skill-Authoring-Standard.md).
3. Think about the shell before you register a hook. A `hooks.json` entry's `shell` field (`"bash"` or `"powershell"`) is documented and Claude Code does read it — setting `"powershell"` runs that entry via PowerShell on Windows without needing `CLAUDE_CODE_USE_POWERSHELL_TOOL`, since hooks spawn the interpreter directly. What is not configurable is the shell form's default: a bare `command` string (no `args`) goes to `sh -c` on macOS/Linux and to **Git Bash** on Windows — or to PowerShell only when Git Bash isn't installed. So a `bash` resolved from some non-MSYS parent process is not what actually runs a plain `command`. A hook that judges a *command* branches on `tool_name`, not on OS (a `Bash` tool call is bash syntax even on Windows); a hook that judges no command can be registered once per shell it needs, each with the matching `shell` field, or handed off from inside one script to its twin — assume nothing about which interpreter is running you. Any hook that can **block** also needs a committed regression suite with must-block and must-allow cases, sabotage-tested so you know it can go red — see `plugin/crew/hooks/scripts/_test/`.
4. Register it in all four places, the same rule skills follow:
   1. [`../.claude-plugin/marketplace.json`](../.claude-plugin/marketplace.json) — `name`, `source` (`./plugin/<name>`), `description`, `version`.
   2. The table above — all five columns. **Use cases** should be concrete situations that would send someone looking for it, not a restatement of *What it does*.
   3. [`PLUGINS.md`](PLUGINS.md) — a section with the full component breakdown.
   4. [`../README.md`](../README.md), inside the `<!-- BEGIN plugin/README.md -->` block, plus the plugin count wherever it appears as a number.
   5. Both install scripts — `PLUGIN_KEYS` / `PLUGIN_NAME` in the `.sh`, `$script:PluginCatalog` in the `.ps1`. Keep the two in the same order, with the same text.
5. Default the menu item to **off** if the plugin registers hooks. A hook is not advisory, and a bootstrap run should not add one to someone's machine without them ticking a box.
