# 12. Cloud-guard `ask` in sessions it currently turns into `deny` (spec only)

**Status:** proposed (DRAFT, spec only, no code), 2026-12-11. Owner approved building a default-off key; the
build stopped at the harness question below, so this PR records the finding instead of faking a fix.
**Ticket:** no ticket yet.

Labels: **VERIFIED** (read in the repo, or run), **DOCUMENTED** (stated by Claude Code's docs, fetched
2026-12-11), **COULD NOT TELL** (looked, no evidence either way).

## Problem

The owner approves commands remotely and cannot approve guarded ones (`gh workflow run`, `gh api .../dispatches`,
script bodies, destructive SQL), which come back refused.

## What converts `ask` to `deny` today (VERIFIED)

- `plugin/crew/hooks/scripts/cloud_guard.py`, `unattended()` (line 3042): `CREW_UNATTENDED` decides when set
  (`0`/`false`/`no`/`off` force attended, anything else unattended). Else a truthy `CI` is unattended. Else
  `permission_mode` of `bypassPermissions` or `dontAsk` is unattended.
- `cloud_guard.py` `evaluate()` (line ~3258): `if decision == "ask" and alone:` the decision becomes `deny` with
  "and nobody is attending to answer", plus the one-shot marker hint when a marker exists. `alone` is
  `unattended(data)` (line 3225).
- The docstring says why: whether Claude Code surfaces a hook's `ask` in those modes "is not something this hook
  can observe".
- Not touched by this conversion: `default`, `acceptEdits`, `plan` and `auto` modes. There `ask` is emitted as a
  real `ask` today. Claude Code's Remote Control app can choose Manual, Accept edits, Plan and Auto only, and
  cannot choose Bypass permissions (DOCUMENTED, permission-modes page). A remote-approved session in those modes is
  therefore not converted by this code; check which mode and env vars the owner's refused sessions actually had
  before building anything (COULD NOT TELL from here).

## What the harness allows (the stop)

- `dontAsk`: DOCUMENTED "auto-denies every tool call that would otherwise prompt you" (explicit `ask` rules are
  denied). A hook `ask` cannot survive there; no hook-side key can change that. Only a `PermissionRequest` hook
  or an installed mod can approve such calls.
- `-p` runs with no prompt host: DOCUMENTED, a call that would prompt is denied unless a `PermissionRequest` hook
  approves it. `ask` cannot survive there either.
- `bypassPermissions`: DOCUMENTED that explicit `ask` rules still prompt there; the docs fetched say nothing about
  a hook's `ask`. A live probe (`claude -p --permission-mode bypassPermissions` with a PreToolUse hook returning
  `ask`) produced no output within 150 s and was killed; it proved nothing. COULD NOT TELL.

So for `dontAsk` and unattended `-p` there is no hook-side way to emit an `ask` that survives, and for
`bypassPermissions` it is unproven. Building the key before that is settled would ship a setting that reads as a
remote-approval switch and may do nothing.

## Proposed design, once bypass is proven (not built)

- One key, default off, `guards.askSurvivesUnattended` (name provisional): `true` makes `evaluate()` skip the
  ask-to-deny conversion only when the unattended signal is `permission_mode == bypassPermissions`. `dontAsk`,
  `CI` and `CREW_UNATTENDED` keep denying. Only findings whose decision is already `ask` are affected; `block`,
  production, IAM, security-group, delete, secret and write-gate paths stay deny.
- Class: loosens a guard, so it joins `guards.git.allow` and `humanOnly.*`: machine layer only, a repo file can
  never turn it on, written only through `crew_confirm_config.py` and the owner's double `/crew:confirm-config`,
  receipt-bound, any other write reads as off. Registered in `crew_keys.py` and `crew_protected.py`
  (`RECEIPT_BOUND`), mirrored in `crew_config.py`, `crew_config_files.py`, `crew_confirm_config.py`.
- Tests: key off keeps today's deny; key on + bypass emits `ask`; key on + `CI` / `CREW_UNATTENDED` / `dontAsk`
  still deny; an agent write of the key is refused; sabotage (convert `ask` to `deny` with the key on) turns the
  suite red.
- `cloud_guard.py` is not in `HARNESS` (`scripts/check-tooling-pr.py`); `crew_hook.py` is, so the change must not
  touch it.

## Open question for the owner

Run one interactive trial in a real `bypassPermissions` session with a stub PreToolUse hook returning `ask`, and
note whether a prompt appears (and whether the phone app can answer it). Build only if it does. If the refused
sessions were `dontAsk` or `-p`, the fix is a `PermissionRequest` hook, a different design.
