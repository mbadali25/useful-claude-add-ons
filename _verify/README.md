# `_verify/` — the check harness

This repo is a Claude Code **marketplace**. There is no service to curl and no
environment to deploy to, so "smoke" here means *the registration invariants hold
and every executable artifact still parses* — the class of breakage that is
invisible in this working tree and real on someone else's machine.

Neither script reimplements `scripts/check-marketplace.py`. They import it and
call the same functions its `main()` does. Two homes for the same logic is how the
copies drift.

## Layout

| Script | Covers | Budget | Run it when |
|---|---|---|---|
| `smoke.sh` | 14 checks: registration, skill manifests, plugin-version agreement, catalog rows, install-script menu parity, hook command quoting, every `.ps1` parsing (**tracked and untracked**), the audit's `label()`/`canon()` contract and its placeholder count, the localgpu console script on the persistent PATH, every copy of a plugin's version agreeing, `claude plugin validate --strict`, and the language server and web testing installer suites (Linux and macOS only; CI's `installer-suites-windows` job runs them on Windows) | target 90s; **not met**, see Timing | every change; this is the Stop-gate default |
| `run-all.sh` | everything in smoke **plus** the version-drift walk, the full install-script menu contract, and localgpu's 87 engine tests | not measured | before pushing; before a promotion |
| `run-all.sh --with-hooks` | additionally forces crew's blocking-guard suite, which **hangs** here | +240s to hang | only when debugging that hang |
| `ci-status.sh [sha]` | asserts the `marketplace.yml` workflow run for a sha (default HEAD) concluded `success`; no run, a non-success run, or a missing `gh` all fail. Not part of smoke or run-all | network call, not measured | before promoting, to prove CI is green for the exact sha |

There is no `_verify/cases/` directory. Every check builds its own throwaway state.

`smoke.sh` deliberately omits the version-drift check (`check_versions`), which walks the
history of `marketplace.json` and runs a `git diff` per entry. The earlier figures here
(58 revisions, ~163s) are **not measured**: at commit bdde58724,
`git log -- .claude-plugin/marketplace.json` lists 918 commits (357 with `--first-parent`),
and the drift check was not timed in the 2026-10-26 pass. It lives in `run-all.sh`.

## Timing (measured 2026-10-26)

Commit bdde58724, Git Bash on Windows Server 2019, in a git worktree. Each check was run once
on its own with `time`; single runs, not averages.

| Check | Wall time |
|---|---|
| checks 1-6 (the six marketplace groups, one python process) | 1.6s |
| 7 powershell (`check-powershell.ps1`, CI mode only; the untracked pass was not run) | 17.9s |
| 8 crew-setup round-trip | 6.1s |
| 8b crew-setup placeholders | **209s** (3m29s) |
| 11 `claude plugin validate --strict`, marketplace root alone | 2.2s |
| 11 same, `plugin/crew` alone | 3.2s |
| 9 localgpu CLI, 10 versions, 11 over all 14 targets, `smoke.sh` end to end, `run-all.sh` | not measured |

An earlier full `smoke.sh` run at the same commit passed 12/12 and took over 300s (no per-check
timing was kept). The measured parts sum to about 237s with checks 9, 10 and most of 11
unmeasured, so check 8b alone is most of the runtime.

### Known gaps against the targets

- **Check count: 12, target 5-9.** Exceeds the target. No fix attempted.
- **Runtime: over 300s, target 90s.** Exceeds the target, driven mainly by check 8b. No fix attempted.
- `smoke.sh`'s own header comment still says "under 90 seconds", "58 revisions" and "~160s",
  and `run-all.sh`'s header cites ~163s and ~171s. Those are unverified; the scripts were left
  alone because this pass edited documentation only.

## pwsh runs on a private cache

Every pwsh these scripts start (the `.ps1` checks and the Windows registry probe) goes through
`scripts/pwsh_isolated.py`, which gives that one run a throwaway `XDG_CACHE_HOME`. PowerShell keeps
its startup profile there, and two pwsh processes writing the shared `~/.cache/powershell` copy at
once can corrupt it so that every later pwsh dies (L-0557). A line starting `TOOL BROKEN: pwsh`
means pwsh itself died on a signal while running on that private, empty cache: the tool broke, no
`.ps1` failed its check, and the shared profile is ruled out. The exit status is pwsh's own, and
nothing is retried. `TOOL MISSING: pwsh` (exit 77) means no pwsh was found. On Windows the variable
is set and changes nothing (the profile lives under `LOCALAPPDATA`). Git Bash `timeout` ends a
Windows process without a signal it can handle, so there a small watcher process ends pwsh and
removes the directory.

## Sabotage status

A check nobody has broken on purpose is a check nobody knows works. Each row: the
defect reintroduced, and whether the suite went red.

The date column is when the row was last sabotage-tested. No row was re-run in the 2026-10-26
pass: the 2026-09-05 rows are about seven weeks old and the 2026-10-12 row (check 8b) is two
weeks old, and none was re-confirmed against bdde58724.

| Check | Sabotage | Went red | Last sabotage-tested (not re-run in this pass) |
|---|---|---|---|
| registration | removed `localgpu` from `marketplace.json` while the directory remained | yes | 2026-09-05 |
| skill manifests | set `skills/cloudflare/SKILL.md` frontmatter `name:` to `wrong-name-here` | yes | 2026-09-05 |
| plugin manifests | set `plugin/localgpu/.claude-plugin/plugin.json` to `9.9.9` | yes | 2026-09-05 |
| catalogs | deleted the `localgpu` row from `plugin/README.md` | yes | 2026-09-05 |
| menu parity (top level) | renamed `$script:Catalog` key `repo-plugins` → `repo-pluginsX` | yes | 2026-09-05 |
| menu parity (sub-catalog) | renamed `$script:PluginCatalog` key `localgpu` → `localgpu-TYPO` | yes | 2026-09-05 |
| hook commands | dropped `; exit $LASTEXITCODE` from a PowerShell hook | yes | 2026-09-05 |
| hook commands | single-quoted `${CLAUDE_PLUGIN_ROOT}` in a PowerShell hook | yes | 2026-09-05 |
| powershell | appended `Invoke-TotallyMadeUpCmdlet` to the **untracked** `plugin/localgpu/bootstrap.ps1` | yes — **only after a fix**, see below | 2026-09-05 |
| crew-setup round-trip | reverted `canon()`'s `commands*` wildcard | yes | 2026-09-05 |
| crew-setup placeholder count (check 8b) | replace the template scan in `claude_md_audit.py` with the old whole-file regex | original shell implementation only — 27 of 50 checks red in a container (the repo check skips in the copy). Python sabotage unverified | 2026-10-12 |
| ruff (`**/*.py`) | added an unused `import xml.etree.ElementTree` (F401 — not in the ignore list) | yes | 2026-09-05 |
| mcp-servers (`npm test`) | changed one assertion in `packages/core/test/jwt.test.ts` from `DeviceManagementManagedDevices.Read.All` to `SABOTAGE.Wrong.Role` | yes | 2026-09-05 |
| versions (check 10) | set `pyproject.toml` back to `0.1.0` against `0.1.2` in both manifests | yes | 2026-09-05 |
| localgpu CLI (check 9) | planted a second install root with a venv; then removed the persisted PATH entry | yes | 2026-09-05 |
| `claude plugin validate --strict` (check 11) | none | not sabotage-tested | never |

### One sabotage that was wrong, not a hole

Renaming a `Name =` display string in `install-prerequisites.ps1` left menu parity
green. That was correct then: `check_menu_parity` compared `MENU_KEYS` against `$script:Catalog`
**keys** only. Since CLDDEV-336 it compares the labels too, so the same edit now goes red. Re-aimed at the actual keys, both
levels went red. Worth recording because a sabotage that misses looks identical to a
coverage hole in the output.

### The one that mattered

The `powershell` sabotage **passed** on its first run — the check was vacuous for
exactly the file it claimed to cover. Two compounding reasons:

1. `check-powershell.ps1`'s CI mode enumerates via `git ls-files`, so an
   uncommitted `.ps1` is invisible to it. `plugin/localgpu/bootstrap.ps1` had
   already cleared a green gate that never opened it.
2. The obvious fix — pass every file to `-Path` — is *also* vacuous, because the
   script declares `param([string]$Path)`. One string. Passing a list binds the
   first path and silently drops the rest.

`smoke.sh` now runs CI mode once, then one invocation per untracked file. The
sabotage goes red. **The underlying script still has both limitations** — anything
else calling it inherits them.

### `mcp-servers` — the failure propagates through the exit code, not the visible tail

The sabotage changed one assertion in `packages/core/test/jwt.test.ts` — the
expected role claim from `DeviceManagementManagedDevices.Read.All` to
`SABOTAGE.Wrong.Role` — and ran `npm --prefix mcp-servers test`. This is a
workspace script that runs each package's `node --test` in turn; `packages/core`
fails early, but the last package printed (`mcp-o365-user`, 6/6 passing) is what
lands in the visible output tail. Reading only that tail would misreport the run
as green. The command's own exit code is non-zero regardless of what printed
last, which is what any caller — `_verify/README.md`'s own precondition note,
`run-all.sh`, or a human running it by hand — needs to check, not the tail.
Restored immediately after confirming red; `git diff` on `mcp-servers/` is clean.

## Known gaps

`.work/SMOKE-GAPS.md` is the full list. The one worth knowing here: crew's
blocking-guard regression suite hangs on Windows + Git Bash, so nothing currently
proves `guard.sh` still blocks on the platform this repo is developed on. It is
quarantined rather than absent, because a hanging check stalls every run instead
of failing one.

## Preconditions

`npm --prefix mcp-servers test` needs `npm --prefix mcp-servers install` run once. Without
it the rule fails with `'tsc' is not recognized` — which reads as a broken check rather
than a missing dependency. It was in exactly that state when the rule was written.

## Why check 10 exists

`check-marketplace.py` enforces `plugin.json == marketplace.json` and knows nothing about
`pyproject.toml`. A plugin that also ships a Python package therefore carries a THIRD
version that nothing compared - and `localgpu` drifted to `0.1.0` against `0.1.2` in both
manifests within a day of being created. `localgpu --version` would have reported one
number while `claude plugin update` decided on another: the same class of failure as a
missed bump, correct locally and wrong on the installed machine. The check is generic over
`plugin/*/pyproject.toml`, so the next plugin to grow one is covered without an edit.
