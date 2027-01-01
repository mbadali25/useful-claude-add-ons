# Configuring crew

How to fill in crew's two configuration files, for an owner setting crew up by hand and for an AI
model doing it for them. Hand-written. The generated files beside it hold the facts per key:
[`keys.json`](keys.json) (default, allowed values, layer, one line, the version it arrived in),
[`template.annotated.md`](template.annotated.md) (the blank template with that beside each key),
and the two copy-safe blanks [`config.blank.json`](config.blank.json) and
[`global.blank.json`](global.blank.json). The full reference is [`reference.md`](reference.md); [`CONFIG.md`](../../CONFIG.md) is the key index.

Every example file named here is checked in CI by `tests/test_config_examples.py`, and so is every
command, flag and key this guide names. If a line here and a generated file disagree, the
generated file is right; report the line.

## 1. Two files, one effective config

crew reads two JSON files and merges them into one effective config:

| File | Called here | Who writes it |
|---|---|---|
| `.crew/config.json` in the repository | the repo file | `/crew:init`, then `crew_config.py --set ... --repo` |
| `~/.claude/crew/config.json` on your machine | the machine file | `/crew:config`, or `crew_config.py --set ... --global` |

For most keys the repo value wins over the machine value. Each key has a **layer class** that says
which file may set it and how the two combine. The classes are defined in the `layers` object at
the top of `keys.json`; each key's `layer` field names its class. In short:

- `repo`: only the repo file may set it (for example `tracker`, `production.hosts`).
- `machine-only`: read from the machine file alone (for example `notify.tokenEnv`).
- `both`: either file; the repo value wins (for example `qa.order`).
- `both, ratchet`: either file; the narrower value wins, so a repo can only tighten (`tiers`).
- `both, stricter wins`: personal keys; where both files set one, the stricter value wins.
- `both, widening warned`: either file, the repo wins, and a widening write is flagged
  (`pm.authority`).
- `machine-arms`: only the machine file can turn it on with `true`; a repo may only veto it with
  `false` (for example `resume.auto`, `context.autoClear.enabled`, `dev.codex.fastMode`).
- `human-only opt-out`: the protected keys of section 4.

A **blank** is a complete file for one layer with every key at its default. Copying a blank into a
layer that has no file changes no effective value. Keys whose value would override the other layer
are left out of the blank, each with its reason; `template.annotated.md` shows which and why.

## 2. Set-up for an owner

1. In the repository, run `/crew:init`. Its config phase writes the repo file.
2. Run `/crew:config` for the guided menu that writes the machine file. It shows each choice, the
   current value and where that value came from.
3. See what is in force:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_config.py" --explain --all
   ```

   Each row shows the effective value and which layer set it.
4. Check both files. All three print findings and exit 0, so read the output:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_config.py" --check
   python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_config.py" --check-global
   python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_config.py" --inert
   ```

   `--check` warns about the repo file (and about a `relay.transport` or `pm.authority` value crew does not accept, in either file), `--check-global` about the machine file, and `--inert`
   lists settings crew does not act on: a misspelt key, or a key in the wrong file.
   To see everything stale in both files at once, run the read-only doctor:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_config_doctor.py" --repo .
   ```

   It names obsolete (removed), unregistered, wrong-layer and out-of-range keys and an old or newer
   schema, never prints a value, writes nothing, and exits 0 (none), 1 (findings) or 3 (a file
   could not be read). Keys under humanOnly, trust-root and protected roots are only reported.
   To remove the removed (tombstoned) keys that still hold their old default, add `--apply`: each
   file is backed up first as `<file>.bak-<UTC>`, only those keys go, every other key stays as
   written, and a repo schema newer than the plugin is warned about and left alone. Kept values are preserved but the file is re-serialised (`1e5` becomes `100000.0`, `1.10` becomes `1.1`, `\u00e9` becomes UTF-8, inline arrays are expanded, the indent is normalised, a trailing newline is added). The backup is owner-only on POSIX only (on Windows its mode reads back 0o666, like the config itself). Each write holds the config lock crew's writers take, and nothing is written while it is held (a `<file>.lock` left by a killed process must be removed by hand). A writer that does not take the lock, such as a hand edit, can still lose a write between the final re-read and the replace; the backup holds what was read.
5. An older repository set up by crew 0.20 needs `/crew:migrate` first. After a plugin update, run
   step 4 again: `--check-global` lists keys the machine file does not set. `/crew:help` lists more.

## 3. How an AI model should configure crew

Follow these steps in order. Do not ask the owner anything this guide or `keys.json` answers.

1. Read this guide and `keys.json`, both in `${CLAUDE_PLUGIN_ROOT}/docs/configuration/`.
   `crew_config.py --guide` prints the absolute path of this guide.
2. See what is set now, and which layer set it:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_config.py" --explain --all
   ```

3. Ask the owner only these questions, and only for values not already set the way they want:
   - Which `tracker` to use (`files`, `obsidian`, `jira` or `sdp`) and, for Jira, which
     `jira.project`. Repo file. Skip `jira.cloudId` because `/crew:jira-sync` caches it.
   - Which reviewers to try and in what order (`qa.provider`, usually `auto`, and `qa.order`), and
     any model pin (`qa.codex.model`, `qa.kimi.model`). Machine file, unless this one repo differs.
   - Which targets are dev, qa or prod (`tiers`, entries `<kind>:<name>`). Machine file.
   - Which hosts and databases are production (`production.hosts`, `production.databases`) and
     which Terraform targets are not (`environments.nonProd`). Repo file.
   - How much the PM may do on its own (`pm.authority`: `report-only`, `act` or `autonomous`).
   - Ask the owner for protected business hours and the time zone. Set `production.hours`
     and `production.windows` only in the machine file, never from a repo file. Both are
     protected. Confirmed windows override business hours. Until R-45 nothing acts on the report.
4. Skip service accounts (`accounts`, R-A1) until they land.
5. Write a repo key with a dry run first, show it to the owner, then apply it with both digests
   the dry run printed: `digest:` goes to `--expect` and `machine digest:` to `--expect-global`, so
   the write refuses if either file changed since the dry run:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_config.py" --set tracker='"jira"' --repo
   python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_config.py" --set tracker='"jira"' --repo --apply --expect DIGEST --expect-global MACHINE_DIGEST
   ```

6. Write a machine key only through `/crew:config`, or as a `--set ... --global` dry run that you
   show the owner and apply only on the owner's yes:

   ```
   python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_config.py" --set qa.order='["kimi","codex","claude"]' --global
   ```

7. Never hand-edit either file. Never write a `machine-only` key into the repo file. Never write a
   key from section 4 at all: route it to the owner as section 4 says.
8. Never put a secret in either file. Store a reference instead: `notify.tokenEnv` holds the name
   of an environment variable, never the token itself.
9. Finish with `--check` and `--check-global` (step 4 of section 2) and read every finding.
10. Report to the owner what you set, in which file, and what you left at its default.

## 4. Keys only the owner can confirm

Three keys are never written by a model or by `--set`. Each is proposed, and the owner confirms it
by typing a command twice, in two prompts:

- `humanOnly.approve`: opting out of human-only approval (only ever proposed as `false`).
- `humanOnly.promoteMarker`: opting out of the human-only promotion marker (only `false`).
- `guards.git.allow`: letting git commands past the command guards (`"all"` or a list of git
  subcommand names), machine file only.

The route, the same for all three:

1. The model runs `crew_confirm_config.py propose --layer machine --key <key>` (`python3`, script
   in `${CLAUDE_PLUGIN_ROOT}/hooks/scripts/`), adding `--value '"all"'` (or a JSON list) for the
   git key. For a protected key in an untracked repo file, the layer is `repo` with `--root`.
2. The model relays what `propose` prints to the owner word for word. For a `humanOnly` key that
   is the two indented lines after "Relay the next two lines"; for the git key it is all three
   lines, the last of which says what the guards stop doing once it applies.
3. The owner types `/crew:confirm-config <change_id>` twice, in two separate prompts.

The model never confirms, never writes the confirmation store, and never sets these keys any other
way: a value written without the two confirmations reads as not set. Turning the git key off needs
no confirmation; [`reference.md`](reference.md), "Git commands", says how.

## 5. Worked examples

Each checked example covers one layer, named by its `repo-` or `machine-` prefix.
Copy it into an empty layer or apply individual keys with `--set` as in section 3.
Only `/crew:init` sets `schema`. The repo writer refuses it.

- [`examples/repo-minimal.json`](examples/repo-minimal.json): the schema version and a tracker.
- [`examples/repo-production.json`](examples/repo-production.json): production hosts and
  databases as globs, and the Terraform targets that are not production.
- [`examples/machine-reviewers-kimi-first.json`](examples/machine-reviewers-kimi-first.json):
  reviewers chosen automatically, Kimi tried first.
- [`examples/machine-reviewers-codex-first.json`](examples/machine-reviewers-codex-first.json):
  Codex first, Claude last, and the Codex review model pinned.
- [`examples/machine-tiers.json`](examples/machine-tiers.json): a tier map with one dev, one qa
  and one prod target. The names are placeholders. Tiers are report-only until R-01 lands, and a
  target the map does not list resolves to `unknown`.

### Having Codex write the code

Pin the developer to Codex and name its model, then `/crew:implement` runs it through `crew_codex_dev.py`
(`workspace-write` sandbox in the ticket's worktree; see `skills/crew-providers/alternative-providers.md`,
"Codex dev run"):

```
python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_config.py" --set dev.provider=codex
python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_config.py" --set dev.codex.model=gpt-6.3-astra
```

A missing `codex` CLI or an unpinned or rejected model stops the run with `CODEX DEV UNAVAILABLE`; crew does not
quietly write the code on Claude instead. `dev.codex.reasoningEffort` sets the effort. Codex's sandbox is what
keeps the run in the worktree; crew's checks after the run are a best-effort tripwire with known limits, listed
under "Codex dev run" in that skill file.

To have those builds run in Codex's fast mode, set `dev.codex.fastMode` in the machine file:

```
python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_config.py" --set dev.codex.fastMode=true --global
```

- It is off by default because Codex describes it as faster with increased usage.
- Only the machine file can turn it on. `false` in a repo file turns it off for that repo; a repo `true` does nothing.
- If the installed Codex does not offer fast mode, the build runs at standard speed and the result says why.
- It applies to Codex developer builds only, never to reviews. A `service_tier` in your own Codex config still applies
  to both, whatever this key says.
- To turn it off again, set it to `false` or `null`.

**Operating mode** ([machine example](examples/machine-mode-guided.json)).
With your approval, `/crew:init` adds `mode: guided` to the machine file when the key is absent.
Only the machine owner can opt in to `directive`, a protected widening. A repo can set
`mode` to `guided` or inherit with `null`. A ticket header can request `mode: guided`, and a
run can request guided mode. The resolver reports and ignores `directive` in any of those
three places. Missing, unreadable or invalid machine settings default to `guided`.
Run `python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_mode.py" show` to see the source and
any ignored settings. The mode does not change crew's decisions yet.

## 6. Where each key family is explained

Every key belongs to one family; `keys.json` gives each key's `family`. For each family,
[`reference.md`](reference.md) has the reference table, `keys.json` the per-key facts and `template.annotated.md` the
key in its place in a blank file.

- `core`: the schema version and the few keys every repo has.
- `providers`: who reviews and who develops, their models and fallbacks.
- `guards`: the command guards, their profile and overrides, and the git switch of section 4.
- `cloud`: production hosts and databases, environments, tiers and unattended cloud access.
- `trackers`: where tickets live (files, Obsidian, Jira, SDP).
- `autopilot`: what an unattended run may do, its limits and its sleep schedule.
- `context`: the context-window warning and the auto-clear hand-off.
- `notify`: where crew sends notices, and the name of the variable holding the token.
- `memory`: where crew keeps its memory.
- `platform`: the operating system, WSL and shell crew runs on.

The generator of the reference files is `docs/guides/crew/src/config_reference.py` (repo-only tool,
not in an installed copy).
