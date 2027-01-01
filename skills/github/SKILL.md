---
name: github
description: >
  Work with GitHub repositories through the `gh` CLI and the REST API: read and
  change branch protection and repository rulesets, export a repo's merge gate to
  a file before touching it, and restore it from that export. Use this skill
  whenever the user mentions GitHub branch protection, a protected branch, a
  ruleset or repository rules, required reviews or required status checks, "turn
  the merge gate off so this can merge", `gh api`, a merge blocked by "Required
  status check is expected" or "Changes must be made through a pull request", or
  a 403/404 from `repos/{owner}/{repo}/branches/{branch}/protection` — even if
  they only say "let me merge this" and the remote points at github.com.
---

# GitHub branch protection and rulesets

Everything here goes through `gh api`, so `gh` owns authentication — do not build
tokens or curl calls by hand. Confirm the CLI is usable first:

```bash
gh auth status
gh repo view --json nameWithOwner,defaultBranchRef
```

Every call below needs **admin on the repository**. There is no read-only scope
for branch protection or rulesets, so a token that lists PRs fine will still fail
here, and it fails in a way that looks like "nothing is configured" (see below).

## The one thing to get right: GitHub gates a branch two ways

A repository can carry **both** at once, and they are independent:

| | Classic branch protection | Rulesets |
|---|---|---|
| Endpoint | `repos/{o}/{r}/branches/{b}/protection` | `repos/{o}/{r}/rulesets` |
| Scope | one branch, named in the URL | `conditions.ref_name` patterns |
| Owned by | the repository | the repository, **or the org or enterprise** |
| Turned off by | `DELETE` (there is no "disabled" state) | `DELETE` per ruleset |
| Turned back on by | `PUT` with the whole document | `POST` a fresh object |
| Can be several | no — one document per branch | yes — many, all enforced together |

**Reading one and not the other reports a gate as off while it is on.** The UI
shows them in two different places, so a repo migrated to rulesets often still
has a classic document nobody remembers.

### Settled: the export captures both, always

This was the open question in `docs/guard-overrides.md`. The answer is **both, in
one document, with a per-surface state** — not "whichever the repo uses", and not
"rulesets because they are newer". `scripts/merge_gate.sh` records:

```json
{ "classic":  { "state": "present|absent|unreadable", "detail": "...",
                "protection": {...}, "required_signatures": {...} },
  "rulesets": { "state": "read|unreadable", "detail": "...",
                "values": [...], "unreadable": [...] } }
```

`unreadable` stops `disable` before anything is deleted (exit 3) and makes
`enable --from-export` refuse the file. A missing HTTP status, an incomplete
list, a detail with the wrong id or missing rules, and a signed-commits
response without a boolean `enabled` all count as failed reads.

A classic 200 response must be one object with a boolean
`enforce_admins.enabled`. The script also checks the other toggles, status
checks, review settings and actor lists. If a check fails, the export records
`unreadable`, the reason and a null protection document. The script skips the
signed-commits read in that case.

**Why that distinction is load-bearing, with the evidence:** reading a protected
branch you do not own answers

```
404 {"message":"Not Found"}
```

and reading an *unprotected* branch answers

```
404 {"message":"Branch not protected"}
```

Same status code. `repos/cli/cli/branches/trunk/protection` gives the first from
a token without admin, and that branch is protected. Only the exact
`Branch not protected` body means the surface is empty. Anything else — another
404, a 403, a 5xx — is `unreadable`.

The second trap is in the ruleset list. `GET repos/{o}/{r}/rulesets` returns rows
with **no `rules` and no `conditions`** (verified against
`repos/facebook/react/rulesets`). An export built from the list looks complete,
restores a ruleset with the right name and no protection in it, and nothing in
the file says so. Every ruleset is fetched by id.

## `scripts/merge_gate.sh`

```bash
scripts/merge_gate.sh status  myorg my-repo
scripts/merge_gate.sh export  myorg my-repo gate-snapshot.json --branch main
scripts/merge_gate.sh disable myorg my-repo --branch main --export-to gate-backup.json --dry-run
scripts/merge_gate.sh disable myorg my-repo --branch main --export-to gate-backup.json
scripts/merge_gate.sh enable  myorg my-repo --from-export gate-backup.json
```

With no `--branch`, the target is resolved from the repo's `.default_branch`.
An unreadable default branch stops the run even with an explicit target,
because a ruleset can refer to `~DEFAULT_BRANCH`.

| Exit | Meaning |
|---|---|
| 0 | did what was asked |
| 1 | destination already exists, API or IO failure, invalid backup, or failed restore preflight |
| 2 | usage |
| 3 | a read, scope decision or delete plan was incomplete, or an inherited gate blocked removal. **Nothing was deleted** |
| 4 | a write, response read, body conversion or live name lookup failed, or fewer deletes ran than planned. Some writes may have succeeded |

Both `status` and `disable` exit 3 when a surface cannot be read in full or a
ruleset's scope is undetermined. This includes missing target, enforcement or
source information and unknown targets. An active branch ruleset needs a
`conditions.ref_name.include` array. Missing, null or empty conditions leave
its scope unknown. An empty `include` array matches no branch. A missing
`exclude` means no exclusions. A null `exclude` is invalid. Both lists accept
only strings without control characters.

### How branch patterns match

The script matches the whole `refs/heads/<branch>` using GitHub's documented
path rules. `*` stays within one path segment. `?` matches one character
other than `/`. A whole `**/` segment matches zero or more directories.
For example, `qa/*` covers `qa/x` only one level down. `qa/**/*` also covers
`qa/foo/bar`. Other runs of stars are tried both with and without crossing
`/`. If the answers differ, the match is undetermined.

`~ALL` matches every branch. `~DEFAULT_BRANCH` uses the resolved default.
Tag refs never match. Unknown selectors, brackets, braces and backslashes
leave a match undetermined. One definite include suffices. A matching
exclude wins. An unresolved exclusion blocks removal.

### Checks before deleting or restoring

`disable` also exits 3 in these cases.

1. The plan cannot account for the classic entry and every listed ruleset,
   or its delete count differs from the number of queued deletes.
2. A ruleset gates the branch and its `source_type` is `Organization` or
   `Enterprise`. `DELETE` on the repo endpoint cannot remove it, so disabling
   everything else would leave the gate partly on while reporting success.
   Turn it off where it is defined, or pass `--allow-inherited` to remove what
   the repo does own and accept that the rest stays. **`--allow-inherited` turns
   that refusal into exit 0 on a branch that is still gated**, so the run also
   prints a `WARNING:` on stderr naming how many stand. Never report such a run
   as "the gate is off" on the exit code alone.
3. The written backup fails the same checks that `enable` runs before its first
   request. This check runs after planning and before the first delete.

`export` and `disable` require a new destination. Even `disable --dry-run`
exits 1 before any request if the path exists, including a dangling symlink.
Keep the original backup and choose another output path (`--export-to` for
`disable`). After a partial delete, only the original may still contain the
protection you need to restore with `enable --from-export`.

Both commands check the recorded classic state and account for every listed
ruleset before publishing the backup with `link`. The destination filesystem
must support hard links. If validation fails or another file appears there
during the reads, the command exits 1 without replacing it or sending a
delete. A new backup still records unreadable surfaces as evidence (exit 3).

`enable` checks the whole export before even a GET. It checks the branch,
surface states, declared count, classic document and signed-commits flag.
It checks every ruleset's name, source, target, enforcement, rules, bypass
actors and conditions, including inherited entries. Active repository branch
rulesets need a readable include list. Other entries can omit conditions or
record null or `{}`. If `ref_name` is present, its lists must be valid.
An invalid entry stops the run with exit 1 and identifies the index, field
and name when readable. The script then needs every page of live ruleset
names and sources before it can write.

### There is no preset — `enable` restores or does nothing

This is the deliberate divergence from `skills/bitbucket/scripts/merge_gate.sh`,
whose `enable` with no `--from-export` applies a four-check preset. Here
`enable` without `--from-export` **exits 2 and changes nothing**. A preset would
invent a gate rather than put back the one that was removed, and
`docs/guard-overrides.md` settled that `preset` binds to nothing on the GitHub
side. Keep the export: it is the only way back.

### `--dry-run` sends nothing at all

Bitbucket's `disable --dry-run` exports first and then prints a per-object plan.
This one **makes no request and writes no file** — not even the export — so it
cannot enumerate live objects. If the backup path is free, it prints the resolved target and the exact call
sequence instead. That is less information on purpose; do not "fix" it into
reading the API first.

### What a restore does and does not put back

- Classic protection goes back as one `PUT`. The script converts actors to
  logins and slugs and flattens toggles. It preserves `false`. All four required
  keys are sent, with null for absent settings.
- Restore adds no defaults for missing optional fields. A ruleset POST omits
  absent or null conditions. It preserves recorded conditions as written.
  Missing `exclude` and `bypass_mode` stay missing.
- **"Require signed commits" has its own endpoint** and is not part of the
  protection document. `DELETE .../protection` takes it down and
  `PUT .../protection` does not put it back; the script restores it separately.
- Rulesets are **POSTed fresh, so every restored ruleset gets a new id.**
  Anything that referenced the old id has to be re-pointed. A ruleset of the same
  name that is already there is reported as `already-present` and not duplicated.
- An inherited (org or enterprise) ruleset in the export is `nothing-to-do`: it
  was never removed here, so there is nothing to restore.

## Safety rails

- **Never run `disable` or `enable` against a repository the user did not name.**
  Confirm the owner/repo and the branch back to them first.
- `disable` deletes live protection. Show `--dry-run` output if the user is
  unsure, and tell them where the export landed before reporting the run done.
- Never claim a run turned *the* merge gate off. Say which surfaces it removed
  and name anything left standing — an inherited ruleset, a push ruleset, an
  `evaluate`-mode ruleset.
- `disable` skips `push`, `tag` and inherited `repository` targets. Review the
  plan for the exact branch gates selected for deletion.
- Never force-push or delete a branch without explicit confirmation.

Offline checks for the script: `scripts/_test/merge_gate.sh` — no network, no
credentials, a stubbed `gh` via `GH_CMD`.
