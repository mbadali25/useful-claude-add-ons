---
description: Install or refresh the owner's working rules - a crew-managed CLAUDE.md block and the review-evidence README
argument-hint: "[--check]"
allowed-tools: Bash, Read
---

Bring this repo's crew-managed instructions up to the installed crew. Run it after every crew update.
It is not a config migration: a pre-0.20 `.crew/config.json` still goes through `/crew:migrate`.

## What it writes

- **`CLAUDE.md`, between `<!-- crew:owner-rules:begin ... -->` and `<!-- crew:owner-rules:end -->`.**
  The owner's working rules: fresh agent per task and decisions in a selector, approved commands may run,
  verify and approve run by Claude when CLI approval is on, tidy up after a merge, and committed review
  evidence. The first run appends the block at the end; later runs replace only the lines between the
  markers. Text outside them, the BOM and the line endings are never changed. A missing `CLAUDE.md` is
  created with the block alone.
- **`docs/tickets/reviews/README.md`**: the format of the committed review evidence (model, reviewed sha,
  findings, disposition). Written when absent and refreshed while its first line keeps the
  `crew:owner-rules:generated` marker. A hand-written one is left alone.

Edit the rules in crew (`crew_owner_rules.py`), not in the block: an edit inside the markers is replaced
on the next run.

## Step 1 - check (with `--check`, stop after this)

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_owner_rules.py" check --root .
```

Exit 0 is current, 1 lists what is `missing:` or `stale:`, 4 is `unknown:`. Relay the lines verbatim.

## Step 2 - apply

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew_owner_rules.py" apply --root .
```

- `wrote <path>`: show `git diff -- <path>` and tell the owner the change is theirs to commit. Do not commit it.
- `owner rules: up to date`: nothing changed.
- `hand-written, left alone: <path>`: report it. It is not a failure.
- `unknown: CLAUDE.md - ...` (exit 4): two begin or end markers, one without the other, or the end above
  the begin. Nothing was written. Quote the line and ask the owner to fix the markers by hand. Do not
  repair them yourself.

Rule 3 is in force only where the owner turned it on: `scope.allowCliApproval: true` in the repo's
`.crew/config.json`, and `approvals.run.classes` holding `"verify-trust"` in `~/.claude/crew/config.json`.
Say which of the two are set. Do not set either one.
