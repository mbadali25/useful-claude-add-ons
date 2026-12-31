---
name: crew-graph
description: Build and query a code graph of this repository with graphify, keeping it on the filesystem as graph.json and fresh on commit. Use when the user asks to build or refresh the code graph, asks what calls what or what connects to what, or asks how a subsystem is wired. The graph lives on the filesystem only; there is no vault or notes-app export and no config for one.
---

# Crew Graph

Wraps `graphify`, an external CLI that builds a static code graph and answers
questions against it. This skill detects it, builds keyless, and queries it
instead of loading the raw graph into context.

**The filesystem is the home of the graph, and its only home.**
`graphify-out/graph.json` is one file, greppable, refreshed by a post-commit
hook, and queried without loading it. Everything this skill does stays inside
the repo. It writes nothing to a vault, a notes app, or anywhere else — see
**Why there is no Obsidian export** below, which is a closed question, not a
default someone can turn back on.

## Detect — never auto-install

```
command -v graphify
```

Absent means report it and stop; do not install anything without asking.
Offer:

```
uv tool install graphifyy
```

The package on PyPI is `graphifyy` — double-y — while the CLI it installs is
`graphify`. Every other `graphify*` name on PyPI is unaffiliated. Installing
the wrong one fails silently: `pip`/`uv` succeeds, and the command you get is
not this tool. Say the package name out loud when offering the install; don't
just say "install graphify."

The same install adds a second executable, `graphify-mcp` — see MCP server
below. Confirm with `graphify --version`.

## Build

Check the secrets denylist first, every time:

```
python3 ${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_graph_ignore.py --root . --check
```

Exit 0 means graphify will read no secrets-denylisted file. On exit 1, stop:
name the paths it printed and offer `--write`, which adds the missing
patterns to `.graphifyignore`. On exit 2, stop and report its reason. Never
build around either, and never build first and check after — a graph built
over a secret already holds it (**Tainted graph** below). To add any other
exclusion to `.graphifyignore`, or a path to `.claude/secrets-denylist`, use the
file editor (Read, then Edit or Write), never a shell redirect, heredoc or
`sed`: the scope guard can refuse the shell form. Then:

```
graphify . --no-viz --code-only
```

On native Windows, run it as
`python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_shell.py" run -- "graphify . --no-viz --code-only"`
and quote the `crew-shell:` route line (see `crew-setup/platform.md`). On Git
Bash without `python3`, use `python` or `py -3` with the same arguments.

This is the default, always. Both flags matter and neither is optional:

- **`--code-only`** skips docs, papers, and images. Without it, graphify
  errors on any repo that has documentation at all — which is nearly every
  real repo, this one included — with `no LLM API key found (N doc/paper/
  image file(s) need semantic extraction)`. Code-only needs no API key.
  `--code-only` dropped from a command in this skill is a bug, not a
  simplification.
- **`--no-viz`** skips the HTML visualization. It's unopenable past roughly
  5000 nodes, and an agent reads `graph.json` through the CLI, not the HTML,
  so building it is wasted work.

Output lands in `graphify-out/`: `graph.json`, `manifest.json`, `cache/`.
Measured on this repo (106 code files): 1478 nodes, 3170 edges, 1.8 MB.

**Docs, PDFs, and images are opt-in.** Extracting them needs an LLM call, so
before offering to run graphify without `--code-only`, tell the user which
API key env var graphify needs and confirm it's set — don't let them discover
the key requirement from an error after the fact.

## Refresh

Prefer `/crew:graph --refresh` over a raw graphify line. It runs the
denylist check above, then the repo's sanctioned command (`graphify update .`
where `GRAPH_REPORT.md` is tracked beside the graph, which keeps the pair
consistent; the **Build** line where it is not), then proves the report's
`## Summary` counts equal `graph.json`'s `nodes` and `links`. It never
commits: whoever ran it commits what the repo tracks of the pair. `/crew:graph --status` says in one
line whether the graph is current. **Build** above stays the first build.

## Secrets denylist

graphify reads every file its ignore rules do not exclude, and puts the
symbols it finds into `graph.json`. `crew_graph_ignore.py` builds the repo's
denylist from three sources, in this order:

- **built-in**: `.env`, `.env.*` (but not `.env.example`), `*.pem`, `*.key`,
  `*.p12`, `*.pfx`, `id_rsa*`, `id_ed25519*`;
- **`.claude/secrets-denylist`**: optional, tracked, gitignore syntax. This
  is where repo-specific paths go (`config/`, `/init.php`). A repo's own
  secrets guard can read the same file;
- **`Read(...)` deny rules** in `.claude/settings.json` and
  `.claude/settings.local.json`, translated to root-anchored patterns. A rule
  outside the repo (`~/…`, `//…`) is skipped by name, and a deny-all `Read`
  is `unknown`.

**`.gitignore` never protects a tracked file from graphify.** graphify 0.9.65
(`detect.py`, `_is_scan_ignored`) skips `.gitignore` rules for any path in
`git ls-files --cached`. Only `.graphifyignore` and `--exclude` can exclude
a tracked file. So the check is on the root `.graphifyignore` only. A nested
`.graphifyignore` could re-include a path with `!`, so its presence makes
the answer `unknown`, never covered. The matching is git's own
(`check-ignore --no-index`). Where git and graphify parse an edge pattern
differently, that disagreement is an accepted risk, and the real-graphify
fixture test (`test_graph_ignore_graphify.py`) covers the directory,
anchored, extension and nested forms.

The same check runs in `crew_refresh_check.py`, which will not name a graph
refresh while it fails, and on `/crew:status`'s `graph-ignore` line.

## Tainted graph

A graph built before the denylist was covered may already hold text from a
secret file. Treat it as holding secret-derived text until it is rebuilt:

1. Delete the `graph.out` directory (`graphify-out/` by default).
2. Run `crew_graph_ignore.py --root . --write`, then `--check`, which must
   exit 0.
3. Rebuild (**Build** above). If the output is tracked, commit the rebuild.
   A secret already in git history stays there: rotating it is the owner's
   call, not this skill's.

## Query

Prefer the CLI over reading `graph.json` directly — the file is large and the
CLI already summarizes:

```
graphify query "what connects the install scripts to the skills catalog?"
```

`graphify path` and `graphify explain` are also available for tracing a
specific route or explaining a specific node; run `graphify path --help` /
`graphify explain --help` for their exact arguments rather than guessing —
this skill has only measured `graphify query`.

## Freshness

```
graphify hook install
```

installs a Git hook that rebuilds the graph on every commit, plus a union
merge driver for `graph.json`. That hook runs graphify directly and bypasses
crew, so it never runs the denylist check. `/crew:status`'s `graph-ignore`
line is the warning that the next hook build would read a denylisted file.

Whether `graph.json` is committed is the repo's choice. Tracked, it travels
with a clone and the merge driver merges it, but it is rewritten on every build
and grows with the code (54.5 MB in crew's own repo, which stopped tracking it).
Ignored, each clone and worktree builds its own; until it does, `--status` says
`graph=absent`. `GRAPH_REPORT.md` can stay tracked either way: that alone picks
`graphify update .`, and the refresh check then reads `stale` until the graph is
built once a ticket changed code (with no tracked report, `not applicable`).

**No stamping step, and none should be added.** graphify writes a top-level
`built_at_commit` field into `graph.json` — the full commit sha it built
from, written atomically with the graph. `crew_state._built_at_commit` reads
that field from a bounded tail of the file (measured 0.12 ms, against 10.34
ms for a full parse of a 1.8 MB graph) because it runs on every session
start. That field is the only source of truth for "what commit does this
graph describe."

Do not reintroduce a `.crew-graph-sha` sidecar. An earlier design had crew
write its own — it was strictly worse: forgettable by a build that doesn't
know to update it, driftable from the graph it sits beside, and vulnerable to
the pre-commit-hook trap where `git rev-parse HEAD` still returns the parent
commit at hook time. graphify's own record is authoritative about what
graphify built; a second copy can only be redundant or wrong. Whether
`graphify hook install` rebuilds pre-commit or post-commit doesn't matter for
the same reason — freshness never reads `git rev-parse HEAD` at hook time, it
reads what graphify stamped into the file it just wrote.

**Freshness is commit-based, not working-tree-based.** `built_at_commit`
matching HEAD means the graph describes the last *commit* — it says nothing
about uncommitted edits to tracked files. A graph can report itself current
while being stale against what's actually on disk. State this plainly when
reporting graph freshness; "graph current" is a claim about HEAD, not about
what the user is looking at right now.

## Why there is no Obsidian export

**Removed in 0.16.13. Do not re-add it, and do not offer it.**

It wrote one note per node and one wikilink per edge. Obsidian builds a
metadata cache over every file and resolves every wikilink at load, so the cost
scales with graph density — exactly where a code graph is worst. Four vaults
built this way, measured 2026-09-05:

| Vault | Notes | Size |
|---|---|---|
| `claude-anew-codegraph` | 23,464 | 64M |
| `claude-memories-codegraphs` | 5,406 | 16M |
| `claude-personal-codegraph` | 5,388 | 23M |
| `claude-anew-ai-software-codegraph` | 2,759 | 11M |

~37,000 notes holding what one 7 MB `graph.json` holds. Obsidian slowed
dramatically and no setting tunes it away.

The failure was conceptual, not a tuning problem: the export **inverted the
storage model.** A code graph is one dense structure; a vault is many sparse
documents. Fanning one into the other multiplies file count by node count and
buys nothing — `graph.json` is already greppable, already refreshed by the
commit hook, and already queried without loading it.

So when someone asks to see the code graph in Obsidian, the answer is this
measurement, not a setup. If they want to *read* the structure, query the graph
(`## Query` above) or write a codemap note in `.crew/codemap/` — prose about a
subsystem is what a vault is genuinely good at holding.

`graph.obsidian.*` no longer exists in the config schema. `crew_upgrade.py`
drops it from an older config and says it did.

## MCP server — optional, off by default

`graphify-mcp` (or `python -m graphify.serve`) runs graphify as an MCP
server. It is not started automatically by anything in this skill. It's
another always-on network-adjacent surface, and starting one should be a
choice the user makes, not a side effect of building a graph.

## Config keys

`.crew/config.json`'s `graph` block holds one key:

| Key | Meaning |
|---|---|
| `graph.out` | Output directory; defaults to `graphify-out`. |

The rest is fixed in code (`crew_state.GRAPH_*`, L-0725): crew always treats the
repo as graph-capable, the tool is always `"graphify"`, the mode is always
`"code-only"`, and crew does not track whether the commit hook is installed
(`graph.commitHook` is `false`). A config still carrying `graph.enabled`,
`graph.tool`, `graph.mode` or `graph.commitHook` is not misconfigured, just
old: the value has no effect, and `/crew:migrate` removes it.
`graph.obsidian.*` was removed in 0.16.13 the same way, and `crew_upgrade.py`
drops that key and says so.

## Refreshing an existing codemap

`/crew:onboard --refresh` is the one caller that folds graph facts into
`.crew/codemap/*.md` (the config upgrade has no command of its own). Read
`reconcile.md` before running it — it's the one place the KEEP/DERIVE split,
the conflict rule, and the anchor rule are defined.

## The community field

`graph.json` nodes carry a `community` key — 106 distinct values, measured on
this repo's graph. It's a node-level field, not top-level.
