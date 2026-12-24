---
description: One-time move of a 0.20 crew setup to the 1.0 layout - preview, backup, atomic apply, rollback
argument-hint: "[--global] [--preview | --apply | --rollback <backup-dir>] [--accept-dropped <key>]..."
allowed-tools: Bash, Read
---

Move this repo's crew data onto the 1.0 layout, once, and only where `/crew:status` says `run /crew:migrate` (a 0.20 setup;
an `/crew:init` repo has nothing to move). `.crew/config.json` stays the config crew reads; `crew.json` is a record of it.<!-- claim: crew-config-file:config.json -->
A read-only list of the stale keys in both config files, before any migration: `crew_config_doctor.py --repo .` (exit 0 none, 1 findings, 3 could not tell; writes nothing). `--apply` removes only removed keys still at their old default, after a `<file>.bak-<UTC>` backup; it never moves a key between files and never touches humanOnly or trust-root keys.

On the first session in a crew repo per version, platform-sync checks both config layers, backs up, and removes safe obsolete keys at their old defaults. It leaves security settings and receipts alone, and only reports the machine file while `guards.git.allow` is set. This check never migrates a schema.

## Step 1 - preview (always first)

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_migrate.py" --root . --preview
```

On Git Bash without `python3`, use `python` or `py -3`; if none resolves, say so and stop. Preview writes nothing. Show me its
output verbatim and point out:

- every `CONFLICT` line - apply refuses while any exist; an unmigrated-block one is fixed by hand;
- every `upgrade` line - a config below the current schema (no `schema`, or 1-7) is brought to schema 8 in
  the same apply; read `${CLAUDE_PLUGIN_ROOT}/skills/crew-setup/upgrade-report.md` and relay each line as it says;
- every `unknown` line (a key crew does not read, carried untouched), `unmapped` key (carried into `crew.json`, never dropped)
  and `skip` line (a file not imported, and why);
- every `retireable` line - an original left in place; `.crew/config.json` is still read: never remove it;
- every `note` line - notably `pm.authority: autonomous` (arms nothing; `/crew:autopilot` is its successor, off until
  `autopilot.mode: plan`) and an `autopilot` block, which lands in `crew.json` and is never read.

Then list the rules apply will generate from the code map:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_instructions.py" rules --root . --check
```

It writes nothing: `missing:`/`stale:` lines are `.claude/rules/` files apply will write, `orphan:` ones it will remove,
`hand-written` ones it leaves alone. Exit 1 only means there is something to generate.

Then ask whether to apply. Do not apply in the same turn as the preview.

## Step 2 - apply (only after I say yes)

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_migrate.py" --root . --apply
```

What apply does, in order:

1. Copies the sources (`config.json`, `metrics.md`, the PM journal) into a new `.crew/backups/migrate-<UTC timestamp>/`
   and writes a manifest naming every file it will create, with the sha256 of what it will write.
2. Stages each new file beside its target, then moves it into place with `os.replace`. If anything raises, what landed
   is undone (a file edited since is left and named). A hard kill leaves the manifest unfinished; later runs report it
   until you roll back.
3. Never deletes, and overwrites exactly one file: a below-current `.crew/config.json` (original in the backup, restored
   byte-identical by rollback). Any other existing target with different bytes is a conflict, found in preview.

| From | To |
|---|---|
| `.crew/config.json` (schema 8) | copied to `.crew/crew.json` (schema 1); the original stays in use by every gate, guard and `/crew:config`; the context hook and resume read `.crew/crew.json` first when it exists, so after a migrate change a `memory` or `context` setting in both files |
| `.crew/config.json` (no schema, or 1-7) | upgraded in place, then as above |
| `.work/tickets/<ID>.md` | `.work/tickets/<ID>/ticket.md` + `provenance.json` |
| `.work/cache/<ID>.md` (Jira, SDP, Obsidian) | the same, with `source` naming the tracker |
| `.crew/metrics.md` | `.crew/metrics.jsonl`, one object per row, missing values `UNKNOWN` |
| `.crew/pm-journal.md`, `pm-standing.md` | copied to `.crew/archive/` | <!-- deliberate -->

The key-by-key table for `crew.json` is the docstring of `hooks/scripts/crew_migrate.py`; a test holds it to the code.

Print the `backup:` line apply ends with. That path is the only way to undo it.

Then convert `context.autoClear` (the helper `/crew:init` and `/crew:onboard` also call; relay its output). Run it **once**: a
second run cannot see this repo's pre-migration opt-in. First ask which directories hold the user's other crew repos and add
`--scan-root <dir>` for each.

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_autoclear_setup.py" --root . apply-migrate
```

It rewrites `context.autoClear` in **both** `.crew/config.json` and `.crew/crew.json`, whichever exist, with a `notes` line per
conversion: pre-1.0 `"windows"` becomes `"notify"` (`sendkeys` was removed in crew 1.2.61, L-0727); a duplicated repo
`enabled: true` is dropped (`enabled: false` opt-outs are kept); repo-copied `onlyRepos`/`onlySessions` are dropped, being
global-only. `alreadyConfigured: true` means nothing to convert; a non-zero exit means nothing was written: show stderr, stop.

A `widening: true` means the global file arms every crew repo on this machine (`enabled: true`, `onlyRepos: null`) -
show `proposedOnlyRepos` and ask. `--scan-root <dir>` (repeatable; `--scan-depth <n>`, default 3) is a read-only walk whose
finds join the proposal; an unreadable repo or an empty proposal makes `--yes-widen` refuse. On yes, apply with
`crew_config.py --set 'context.autoClear.onlyRepos=<the list>' --apply` (this write precedes either repo write), never by
re-running the command above. Without a yes, say the widening is still in effect.

Then generate the rules the preview listed, and show the output verbatim:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_instructions.py" rules --root .
```

A `hand-written, left alone` line is a collision to report, never to overwrite. These files derive from `.crew/codemap/`,
so they are outside the backup manifest and rollback leaves them; `/crew:onboard` regenerates them.

If apply printed `upgrade` lines, finish with `upgrade-report.md`'s QA audit re-run (report only).

## Schema 8, and the machine file (L-0725)

Apply also rewrites `guards.*` into `guards.profile` plus `guards.overrides` and removes the 60 keys that became constants;
a removed key holding a non-default value is a `CONFLICT` that writes nothing until it is deleted or passed as
`--accept-dropped <key>`. The machine file has its own `--global --preview | --apply | --rollback <backup-dir>`: it changes
every repo on the machine, so preview first, ask, once per machine. Read `upgrade-report.md`, "Schema 8", for both.

## Rollback

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_migrate.py" --root . --rollback <backup-dir>
```

Removes exactly the files apply created and restores an upgraded `config.json`, after checking each
still holds the bytes apply wrote; a file you edited since makes it refuse and change nothing. An
autoClear conversion edits `config.json` after apply, so rollback then refuses that file by name. The
backup directory is kept as the record.

## After

The originals marked `retireable` still exist. Removing the PM journal is the owner's separate decision, never part of this
command. Never remove `.crew/config.json`. Run `/crew:status` to confirm the repo reads as `.crew/crew.json schema 1`.
