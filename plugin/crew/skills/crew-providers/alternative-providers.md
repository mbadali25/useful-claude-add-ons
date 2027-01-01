# Alternative Providers

_Extracted from `SKILL.md` to keep the main file under the
500-line progressive-disclosure limit. Nothing was changed in the
move._

## Kimi through Codex (a fifth family, no new provider)

**Prefer the first-class route** when you have a Kimi Code plan: the Kimi Code
CLI is its own provider (SKILL.md "Kimi Code"); its review launch, which reads
the bundle files itself and keeps the review prompt byte-identical, lands as
L-0527. This Codex
recipe is still the right one with a pay-as-you-go `MOONSHOT_API_KEY` and no
Kimi Code plan.

Moonshot's API is OpenAI-compatible, and the Codex CLI reads custom providers from
its own `~/.codex/config.toml`. So Kimi reaches crew through the **existing** `codex`
provider — a config recipe, not a code path. Nothing in `/crew:review` changes.

```toml
# ~/.codex/config.toml
model_provider = "moonshot"          # SELECTS it - the block below only DEFINES it

[model_providers.moonshot]
name = "Moonshot"
base_url = "https://api.moonshot.ai/v1"
env_key = "MOONSHOT_API_KEY"
wire_api = "responses"
```

**The top-level `model_provider` line is not optional.** `[model_providers.moonshot]`
declares the provider; it does not make Codex use it. Omit the selector and
`/crew:review` sends a Kimi model name to OpenAI, which fails on a model nobody
recognises — after the diff has already been uploaded. `/crew:review` passes
`--model` but never `-c model_provider=`, deliberately: the provider is a property
of the machine's Codex install, not of the repo's crew config.

**`wire_api = "responses"` is load-bearing, and `"chat"` is not a fallback — it is a
hard parse error.** Codex deprecated the `chat/completions` protocol in December 2025
and removed it in early 2026; on 0.146.0 the string `wire_api = "chat"` fails config
loading outright, naming the line and telling you to use `responses`. That is the good
failure — it stops before the run rather than mid-review.

This is the one fact that decides whether the route exists at all, because Moonshot is
usually described as a *chat/completions* API. It serves both:

```
POST https://api.moonshot.ai/v1/responses        -> 401   (endpoint exists, needs auth)
POST https://api.moonshot.ai/v1/chat/completions -> 401   (endpoint exists, needs auth)
POST https://api.moonshot.ai/v1/models           -> 404   (control: a route that is absent)
```

The 404 control matters. Without it, a 401 on `/v1/responses` proves nothing — you
cannot tell "exists but unauthenticated" from a gateway that 401s everything.

```json
"qa": { "provider": "codex", "codex": { "model": "kimi-k2.7-code" } }
```

Verify with a real call before trusting it, the same as any other provider:

```bash
export MOONSHOT_API_KEY=...
codex exec --skip-git-repo-check -c model_provider=moonshot \
  --model kimi-k2.7-code "reply with exactly: PROBE_OK"
```

Expect `warning: Model metadata for <name> not found. Defaulting to fallback metadata`
on any model Codex does not ship a profile for. That is not an error and the call still
runs, but it does mean Codex is guessing context window and token limits — so confirm
the model name against Moonshot's current catalog rather than trusting that the command
returned. **Model names move; a wrong one warns rather than fails**, which is exactly
the shape of failure this skill exists to catch.

**Why bother.** Review independence is a function of model *family*, not leaderboard
rank. Moonshot is a lineage that is neither the author's nor Codex's default, and
`kimi-k2.7-code` runs about $0.95 per million input tokens — $0.19 cached — which
makes a per-diff review effectively free. A cheaper, slightly weaker reviewer from a
genuinely different lineage catches defects a stronger same-family one will not.

**What to be honest about.** Moonshot's published coding numbers come from its own
benchmark suites with no independent SWE-bench Verified or Terminal-Bench run behind
them. Treat them as vendor claims. That matters less here than it would for a
*writing* role — you are buying a different set of blind spots, not a higher score —
but do not repeat the figures as though someone neutral produced them.

---

## Local models (private second opinion)

If the code must stay on the machine but you still want an independent voice:

```bash
ollama pull qwen3-coder     # or devstral, or whatever is current
ollama run qwen3-coder "..." 
```

Weaker than a frontier model, but genuinely independent and nothing leaves the
box. This is the honest answer for a free *security* reviewer, where the payload
would otherwise be your diff plus a list of your exploitable weaknesses.

Kimi's coding model ships **open weights** (Modified MIT), so the same family that
option one reaches over the API can also run entirely on your own hardware — the
only listed route that is both a different family *and* keeps the diff on the box:

```bash
ollama pull kimi-k2.7-code   # confirm the current tag; names move
ollama run kimi-k2.7-code "..."
```

It is a 1T-parameter MoE with 32B active. Quantised community builds run on serious
consumer hardware; the full-precision weights do not. Check what your machine can
actually hold before planning a gate around it, and fall back to a smaller local
coder rather than letting the gate silently stop running.

---

## Kimi Code: the pins crew offers, never applies

Not shipped - the `roles` tables stay empty, and `/crew:model` writes a pin only
when asked. The owner's three ids:

| Slot | Provider | Model |
|---|---|---|
| `qa.roles.review` | kimi | `k3` |
| `qa.roles.phase1`, `qa.roles.gate` | kimi | `kimi-for-coding` |
| `qa.roles.smoke` | kimi | `kimi-for-coding-highspeed` |
| `dev.roles.planner` | kimi | `k3` (valid and family-guarded; no command reads it yet) |

`dev.provider: kimi` is recognised, validated, recorded and family-guarded, but
crew launches no automated Kimi dev run - dispatch is prose in `/crew:implement`. A Kimi-authored diff bars both `kimi` QA and
any Copilot `kimi-*` pin, and the reverse.

## Codex dev run (CLDDEV-198)

`dev.provider: codex` (or `dev.roles.developer` pinned to codex) is the one dev provider crew launches itself:
`/crew:implement` pipes the task and the dev checklist into
`python3 hooks/scripts/crew_codex_dev.py --root <worktree>`. The model is `dev.codex.model` (for example
`gpt-6.3-astra`) and the effort `dev.codex.reasoningEffort`, through `resolve_role`; an unpinned model is
`model-missing`, never a CLI default.

- **The call:** `codex exec --json --sandbox workspace-write --skip-git-repo-check -C <worktree>
  -c sandbox_workspace_write.network_access=false` (plus `exclude_slash_tmp` and `exclude_tmpdir_env_var`, so
  `/tmp` is not writable), `--model`, `-c model_reasoning_effort`, and the prompt. Never passed:
  `--dangerously-bypass-approvals-and-sandbox`, `--yolo`, `--full-auto`, `danger-full-access`, `--add-dir`,
  extra writable roots, the hook-trust bypass. `command_problem` checks the built command before every launch for the
  spellings it knows: also any `-s`, `--sandbox=`, a second `--sandbox`, and a `sandbox_mode` or `approval_policy`
  override. It is a best-effort check: it does not cover every spelling of a sandbox override.
- **Fast mode (`dev.codex.fastMode`, off by default, CLDDEV-421):** adds `-c service_tier=fast` to this call only.
  Codex lists it as "2x speed, increased usage", so only `true` in the machine file turns it on; a repo `false` turns it
  off there, and a repo `true` turns nothing on. Crew first asks `codex features list` (15 s limit). If Codex does not
  list `fast_mode` as on, or cannot say, the build runs at standard speed. The result says `speed: fast requested` or
  `speed: standard, fast mode not used: <why>`, in the body when the run is OK and at the end of the reason when it
  failed. "Requested" is all crew can know: Codex does not report the speed it used. A failed run is never retried
  without the flag. Any value but `null`, `true` or `false`, or `fastMode` inside a role pin, is exit 2 and nothing is
  launched. Reviews and the other dev roles never read the key. A `service_tier` in your own Codex config still applies
  to builds and reviews alike, whatever this key says.
- **Where it may run:** only the top of a linked git worktree on a named branch that is not main, master, develop,
  development or trunk. The main checkout, a subdirectory, a detached HEAD, a non-repo and a `.crew` that is not a plain
  directory are `CODEX DEV REFUSED` (exit 4) and nothing is launched.
- **The Touch allowlist (CLDDEV-200):** the run needs an active ticket whose spec has a valid `## Touch` list,
  read once before launch; without one it is `CODEX DEV REFUSED` (4). A file git sees as changed, added or deleted
  by the run and not covered by Touch is `CODEX DEV CHANGED FILES OUTSIDE TOUCH` (8). So is a change to the active
  ticket's `spec.md` or `plan.md`, or to an `assume-unchanged` / `skip-worktree` entry. The allowlist is added on
  top of the checks below and replaces none of them: a Touch entry does not permit writing a control file.
  Gitignored files are still reported, not refused.
- **Environment:** an allow-list (`ENV_ALLOW`), not the caller's whole environment. `OPENAI_API_KEY` passes when
  set; no value is printed or logged.
- **Collected:** stdout is Codex's JSON events; the final message is relayed with secrets redacted. Codex does
  not commit: a linked worktree commits into the shared `.git`, outside the write sandbox, and the prompt forbids it.
  A HEAD move on the branch is therefore exit 8 (`CODEX DEV WROTE THE SHARED .git`), never OK. The shared git
  dir's `hooks/` and `info/`, every key of its config except sibling lanes' `branch.*` and `remote.*.fetch`
  writes (an allow-list of what may change, so a code-running key git adds later fails closed), this worktree's own
  git dir (apart from HEAD, index, logs) and the worktree's `.crew/`, `.claude/`, `.githooks/`, `.gitattributes`,
  `.mcp.json`, `CLAUDE.local.md`, `.envrc`, `.vscode/` and `.codex/` (Codex's own project config, whose
  `[mcp_servers.*]` the next codex launch starts), gitignored or not, are
  fingerprinted before and after; a change is `CODEX DEV CHANGED CONTROL FILES` (8). crew's own session state
  there is not: the dispatcher's hooks keep writing the worktree's `.crew/` while Codex runs. `.crew/guard.log`
  and `.crew/.autoclear.log` may only grow (an edit or truncation of what was there at launch is 8); the Stop
  gate's `.crew/.verify-gate.log` and `.verify-gate.last-stop` and their temp files are set aside. A symlink at
  any of those paths still counts, and every other `.crew/` file (config, verify map, incident, verified marker,
  `/crew:init`'s `.crew/STATUS.md`, which no crew script writes mid-run, context-watch's `.handoff-requested*` / `.autoclear-sent*` markers, which a hook reads to decide)
  stays watched. The Stop gate's own records are not set aside either: the run takes the gate's lock,
  `.crew/.verify-gate.lock` (a `deadline` past `--timeout`, a `token` and an `owner` line the gate can ask the
  liveness of), before the first fingerprint and releases it after the last check, so a Stop that fires mid-run
  backs off with exit 0 and "NOTHING WAS VERIFIED this turn" instead of rewriting its fingerprint and verified
  marker. A lock another run holds is waited for briefly, then `gate-busy` (3, nothing launched); Codex removing or
  editing the lock is exit 8. Every other linked
  worktree's HEAD and `config.worktree` in the shared git dir are read too: a sibling HEAD that now names a
  protected branch it did not name at launch, a sibling detached from a branch, or a changed `config.worktree` is
  `CODEX DEV CHANGED A SIBLING WORKTREE` (8); a sibling switching to another feature branch is not.
  Every gitignored file in the worktree (outside those control paths) is hashed before and after too, and each one
  the run added, changed or removed is named on the OK body as `ignored-changed: <path>` (line 1 adds `; <k>
  ignored file(s) added, changed or removed`): a `__pycache__/*.pyc`, `node_modules/.bin/` or `.venv/` file is code
  a later gate runs outside the sandbox, and `git status` alone hides it. It is reported, not refused, because test
  runs write caches all the time; the dispatcher inspects or deletes each `ignored-changed:` path before running
  anything in the worktree.
  The dispatcher reviews the `changed:` files (`git status`, `git diff`, plus new files), commits with crew's trailers and records the dispatch with
  `crew_state.py --record-dispatch dev --role developer --provider codex --model <model>`, so QA's family guard
  sees a `gpt` author and the reviewer is never the author.
- **Contract (line 1, exit code):** `CODEX DEV OK` (0); `CODEX DEV UNAVAILABLE: <state>` (3: `not-routed`,
  `not-installed`, `model-missing`, `model-unavailable`, `timed-out`, `failed`, `too-large`, `gate-busy`; the worktree may hold
  partial edits); `CODEX DEV REFUSED` (4); `CODEX DEV MOVED A REF OUTSIDE THE BRANCH`, `CODEX DEV MOVED HEAD OFF THE BRANCH`, `CODEX DEV CHANGED CONTROL
  FILES`, `CODEX DEV CHANGED A SIBLING WORKTREE`, `CODEX DEV CHANGED THE MAIN CHECKOUT: <paths>` or `CODEX DEV TREE UNKNOWN` (8); `crew-codex-dev:` (2: no task, unreadable config). Exit 3 is
  could-not-tell: the dispatcher stops and reports it. It never falls back to Claude on its own; writing the code
  on Claude is the owner's decision (re-pin `dev.roles.developer`).
- **Timeout and reaping:** `--timeout` (default 1800 s). `review_run.launch` runs Codex in its own process
  group, or a job object on Windows, and ends the whole tree on timeout; `stop_survivors` ends what a finished run
  left behind; `crew_reaper.py` is the orphan sweep for anything that still escapes.
- **Limits, not claims:** the write sandbox is Codex's. Its Windows behaviour is not tested here and this script
  says nothing about it. A write outside the worktree is caught only where the script looks: the protected
  branches, local and remote-tracking (`main`, `master`, `develop`, `development`, `trunk`, and `<remote>/` each),
  and the content of the files tracked in the main checkout at launch, against that baseline: an edit another
  session made before launch and left alone is not an alarm, an edit during the run is. Not compared: other lanes'
  branches and tags, untracked and ignored files in the main checkout (the worktree's own ignored files are reported,
  see above), and the generated `graphify-out/`, which siblings and background
  rebuilds change during a long run. A main-checkout HEAD that moved with every tracked file unchanged is not an
  alarm; with a tracked file changed it is `CODEX DEV TREE UNKNOWN` (8). A local protected branch that moves
  is exit 8. A remote-tracking one (`origin/main`) that moves is checked against the remote itself: the
  dispatcher runs `git ls-remote <remote> refs/heads/<p>` (Codex has no network, the dispatcher does). It is not
  an alarm only when the new local value equals the live remote tip, which is what another session's `git fetch`
  leaves; a commit forged locally, a rewind or a deletion is `CODEX DEV MOVED A REF OUTSIDE THE BRANCH` (8), and
  a remote that cannot be asked (offline, no credentials, unknown remote) is `CODEX DEV TREE UNKNOWN` (8), never a
  pass. A fetch followed by a new push to the remote before the check is also exit 8: fail closed. The control
  files are compared before `ls-remote` runs, so it never runs on a git config Codex rewrote. The tests use a
  fake `codex`; one live probe of the real CLI is recorded under Known limits.
- **The sandbox is the control; the tripwire is best effort.** Codex's write sandbox is what keeps a run inside the
  worktree. Exit 8 is judged after the run: the Touch allowlist for the worktree's git-visible files, and a
  denylist of control paths and refs for the rest. It detects; it does not prevent, and it is not complete.

### Known limits

- The command-line flag check does not cover every spelling of a sandbox override.
- The ignored-file hash has no size cap: a worktree with large gitignored files makes every run read them twice.
- `git update-index --assume-unchanged` can hide an edit from the main checkout's tracked-file compare.
- The tests use a fake `codex`. One supervised live probe on Windows (codex-cli 0.179.0, 2026-12-24) gave exit 0
  for an edit inside Touch and exit 8 for one outside. Whether the Windows sandbox blocks a write outside the
  worktree was not probed.
- A context-watch marker written mid-run gives exit 8. That fails safe: the run stops and reports.
- Outside the worktree's git-visible files the checks are still a denylist. Gitignored files are not held to Touch.

## Crew's agents on Kimi (L-0777)

A `dev.roles.explorer` or `dev.roles.researcher` pin to kimi `k3`, or a
`dev.roles.security` pin to kimi (`k3.1-pro` unless a model is set), makes that agent dispatch to `hooks/scripts/crew_kimi_agent.py`, which reuses
`kimi_probe`'s probe, a read-only agent file per role and the review's tree
fingerprint, and answers `KIMI OK`, `KIMI UNAVAILABLE: <state>` (the agent falls
back to Claude and says so) or `KIMI CHANGED THE TREE` (it stops). `security` is
family-guarded like a QA pin, and also answers `model-unconfirmed` when the session log does not show
the requested model (the server's own model cannot be detected). Kimi works in a filtered temporary
copy of the repository, never in it; `withheld`, `unverified-version` and `escaped` are the states that
adds (CLDDEV-403). See crew's README, "Agents on Kimi".
