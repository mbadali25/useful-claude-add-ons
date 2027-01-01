# Verifying a change

How to prove a change in this repository works, for people and for any AI agent (Claude Code, Codex,
or anything else that can run a shell). Every command runs from the repository root.

`AGENTS.md`'s "How to verify a change" has the deeper detail on the pytest sets and the CI jobs;
`CLAUDE.md` has the rules these commands enforce. This page is the map.

## Which layers do I need?

| You are about to... | Run layers |
|---|---|
| have committed anything | 1, 2, then the rules layer 3 maps your paths to |
| ask for review, or land | 1-3, with layer 3 as `--all` (or a CI receipt, layer 7) |
| push a lane branch | 1-5 |
| promote | 1-5, then `/crew:promote` |

## The minimum, for every change

```bash
git commit ...                          # first: the version-drift check compares COMMITS
python3 scripts/check-marketplace.py    # layer 1; exit 0 = pass
bash _verify/smoke.sh                   # layer 2; exit 0 = safe to merge
```

A plugin change with no `version` bump fails layer 1 after you commit, and that failure is real:
`claude plugin update` compares versions, so an unbumped change never reaches anyone who already
installed the plugin. `AGENTS.md` lists the full local sequence, which adds
`scripts/_test/self-claims.py`, the `crew` default pytest set and pylint.

## The layers

| # | Layer | Command | When | Cost |
|---|---|---|---|---|
| 1 | Marketplace gate | `python3 scripts/check-marketplace.py` | every commit, after committing | seconds |
| 2 | Smoke | `bash _verify/smoke.sh` | every change | about 15 s, capped at 90 s |
| 3 | Verify gate | `bash plugin/crew/hooks/scripts/verify-gate.sh --all < /dev/null` | before review or landing | 17-20 min for the whole map |
| 4 | Local CI suite | `python3 scripts/gate-runner.py` | before pushing a lane | the longest local run; `--list` shows the steps |
| 5 | Regression | `bash _verify/run-all.sh` | before pushing; before a promotion | minutes |
| 6 | CI | `.github/workflows/` | every pull request, and every push to `main` | runs on GitHub |
| 7 | CI receipt | `python3 plugin/crew/hooks/scripts/ci_receipt.py check --root .` | to reuse a CI gate run for HEAD | needs `gh` |

Layer 4 runs what CI runs on a pull request; layer 5 is `_verify/`'s own deeper suite (smoke's
registration checks plus the version-drift walk and the full install-script contracts). They
overlap; neither replaces the other.

### 1-2. Marketplace gate and smoke

Both are fast enough to run on every change. `_verify/README.md` lists what smoke covers and the
sabotage that proved each check can fail.

### 3. The verify gate

`.crew/verify.json` maps path globs to the commands a change to those paths requires. Each rule has
`paths`, `run`, a measured `seconds`, a `reach` (`local`, `network` or `host`) and a `why`.

| How it runs | What it checks |
|---|---|
| Automatically at the end of every Claude Code turn, with the `crew` plugin enabled | only the rules your changed paths match, within a 60 s budget |
| `/crew:verify --all` inside Claude Code | the whole map, no budget |
| `bash plugin/crew/hooks/scripts/verify-gate.sh --all < /dev/null` anywhere else | the same |
| `bash plugin/crew/hooks/scripts/verify-gate.sh --all < /dev/null`, under Git Bash on native Windows | the same |

- Exit 2 means the work is not done.
- `NOT VERIFIED ON THIS TREE` or `deferred` is not a pass, even with exit 0.
- Run it by hand with `--all`. Without it, the gate behaves as the Stop hook does: it runs the
  cheapest matched rules first, defers whatever does not fit the 60 s budget, and skips `network`
  and `host` rules.
- **An agent must run `--all` in the background.** It takes longer than a foreground tool call is
  allowed to, and on a shared box with a 6G memory cap it can be killed. Read its output when it
  ends, or use a CI receipt (layer 7) instead.

### 4. The local CI suite

`python3 scripts/gate-runner.py --list` prints what it would run; without `--list` it runs it and
writes one status file (the path is printed). States are PASS, FAIL, SKIP (exit 77 or a missing
tool, which is NOT VERIFIED) and COULD-NOT-TELL. `--check-ci` reports whether its table still
matches `.github/workflows/`. `--map .crew/verify.json --changed-file F --tier fast|heavy` or
`--slice <K>/<N>` (add `--plan` to only print the selection) selects the rules a diff requires
and runs one tier or one slice of them; it is opt-in and not yet wired into the verify gate (R-81).

### Before a push: preflight

`python3 scripts/preflight.py` runs the quick CI checks, pylint and ruff, and the test files that are
changed or named after a changed file, on HEAD merged with a freshly fetched main. It works in a
throwaway checkout and leaves the branch alone. On Windows it also runs the tests on Linux through WSL.

- `--full` adds every test the repository's maps connect to the change. It is slow (20 minutes or more).
  Without it, each test it would add is listed as `NOT RUN` and a green run says `QUICK PASS`.
- A test step is a pass only when every selected test ran and passed, or is a skip CI has too: one listed in
  `scripts/baselines/windows-skips.json` (crew tests on Windows) or `linux-skips.json` (Linux). Any other skip makes
  the result `INCOMPLETE`; an unlisted crew skip on Windows fails, as in CI. If the skip is right, add it to the list
  in the same change. Script suites have no list, so a skipped case there is always `INCOMPLETE`.
- A `slow`, `wallclock` or `quarantine` test in a selected file is never run here, `--full` included, and makes the
  result `INCOMPLETE`. A step or a platform on which no test ran is `NOT RUN`, whatever its exit code.
- A failing test step is run again on main alone. If it fails there too, the report says `main also fails here`
  beside it. That is a note only: the step stays `FAIL` and the exit code 1. It says that the same test or suite
  fails on main, not that it fails for the same reason. The quick checks are not run on main.
- A Linux run that is stopped or times out is still a `FAIL` when a step had already failed.
- `tar-round-trip` unpacks an archive in the scratch folder by its full path, as `tar --force-local -xf G:/...`. Git
  Bash's tar takes `G:` for a remote host without that flag. It runs on this machine only, not in the WSL part.
- A script suite may take four times the `seconds` of its `.crew/verify.json` rule, and at least 15 minutes.
- `--stage build` is for a draft whose version bump comes at landing; `--plan` only lists the steps.
- Exit 0: everything selected ran and passed on both platforms. Exit 1: a failure. Exit 3: nothing failed, but
  something is `NOT RUN`, which is not a pass.
- It runs part of what CI runs. A green preflight does not replace layers 3 to 6.

### 5. Regression

`bash _verify/run-all.sh`: the same registration checks as smoke, plus the checks too slow for it.
`claude plugin validate --strict` runs in smoke only.

### 6-7. CI and receipts

- Pull requests and pushes to `main` run most workflows under `.github/workflows/` (some only when
  their paths change). The `crew` suite is `.github/workflows/pytest-crew.yml`.
- A push to an `L-*`, `T-*` or `W-*` branch also runs the whole verify gate on the self-hosted
  runners (`.github/workflows/verify-gate.yml`) and uploads a receipt. That job runs only in this
  repository and only while the repo variable `CREW_RUNNER` is `self-hosted`.
- `ci_receipt.py check` accepts a receipt only when it matches HEAD's commit, tree and `verify.json`
  exactly, and never for a branch that changed the gate or the receipt code itself (it would vouch
  for itself).
- `/crew:review` and `/crew:done` accept a receipt in place of a local `--all`.

## Test suites, directly

| Set | Command |
|---|---|
| `crew` default set | `python3 -m pytest plugin/crew/tests/ -q` |
| `crew` per-shell matrix | `python3 -m pytest plugin/crew/tests -m slow` |
| `crew` wall-clock tests, serially (no `-n`) | `python3 -m pytest plugin/crew/tests -m wallclock` |
| `crew` quarantined timing flakes (deselected everywhere else; each names its owner and fixing ticket) | `python3 -m pytest plugin/crew/tests -m quarantine` |
| Mutation (sabotage) suite | `python3 plugin/crew/tests/sabotage.py` |
| Marketplace checker suites | `python3 scripts/_test/<name>.py` |

The sabotage suite edits real source files in place and restores them. Run it on a clean tree with
nothing else running.

## What no automated layer runs

| Gap | What to do |
|---|---|
| `scripts/_test/drift-detection.sh` drives the real `claude` CLI | run it by hand before pushing a change to the plugin update path |
| README install URLs are pinned to a commit | after merging a change to `scripts/install-prerequisites.sh` or `scripts/install-prerequisites.ps1`, re-pin both to the new SHA |
| `.ps1` test cases skip where `pwsh` is not installed, and some run only on native Windows | say which were skipped; CI's Windows jobs run them |
| A live review round, a real `/crew:promote` | not reproducible in CI; say they did not run |
| The crew outcome eval (L-0728): `evals/crew-outcome/container/canary.sh` in the real container behind the real proxy, then billed runs through `scripts/crew-outcome-eval.py` | local only, never in CI (no secret, and the crew arm needs Codex); CI runs only `scripts/_test/crew-outcome-eval.py` against stubs. Method, commands and the budget are in `evals/crew-outcome/README.md`; say the canary and the runs did not run. First results: `docs/evals/crew-outcome-results.md` |

## Reporting a result

- Quote a failure verbatim. Never summarise a stack trace.
- Name what ran and what did not. A SKIP, a deferred rule and a skipped test are not passes.
- Attach the ref: which commit, and whether the tree was clean.

<!-- Every repository path named in this file must exist: scripts/check-marketplace.py
     (check_verifying_doc) fails otherwise. -->
