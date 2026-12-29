# Plugin updates

New capability added under `plugin/`, newest first. Each entry names the version
it landed in, so a reader can tell what their installed copy actually has. For
fixes and internal changes, see [`CHANGELOG.md`](../CHANGELOG.md); this file is
only what is newly *possible*.

Mirrored into [`plugin/README.md`](README.md) by `scripts/sync-updates.py`. Edit here,
then run it. The root [`README.md`](../README.md) shows the newest
[`CHANGELOG.md`](../CHANGELOG.md) entries instead.

## crew 0.17.0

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

## localgpu 0.1.7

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

## crew 0.16.10

**Two independent sets of fail-open guard fixes, in one release.** 0.16.7 fixed
four guard defects in the Python hook modules upstream; 0.16.8 and 0.16.9 fixed
three more in the shell wrappers on this branch, found separately. They are
different defects in different files, so both sets are here rather than one
replacing the other. See the entries below for each.

The renumber to 0.16.10 is not cosmetic: `claude plugin update` compares the
declared version, and merged content shipped under a number set before that
content arrived would leave every installed copy reporting "already at the
latest version" while holding the old code.

## crew 0.16.8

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

**The config upgrade, now run by `/crew:migrate`, migrates the whole config.** It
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
being marked done with a block nobody migrated. The upgrade also reports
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

## obsidian-vault 0.3.0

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

## obsidian-vault 0.2.0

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

## crew 0.16.7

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
leaves `tier` alone: the crew has specialised, not grown. The config upgrade no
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

## crew 0.15.1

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
