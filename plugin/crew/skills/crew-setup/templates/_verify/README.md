# _verify

Every check that proves this repository works. One directory, so that "is it
tested" has a place to be answered instead of being folk knowledge.

crew reads this directory. `.crew/verify.json` maps changed paths to the scripts
in here, the `Stop` hook runs whichever ones a change requires, and
`/crew:promote` runs them against a deployed environment. A check that lives
here and is named in `verify.json` is a check that actually runs; one that lives
here and is named nowhere is decoration, and the audit will say so.

## Layout

| Path | What it is | When it runs |
|---|---|---|
| `smoke.sh` | Fast, shallow: does the thing respond at all | Every change, every deploy |
| `run-all.py` | The full regression suite | Before promotion, nightly |
| `check-logs.sh` | Reads an environment's error log, exits non-zero on new errors | After a deploy soak |
| `check-alarms.sh` | Reads the monitoring/alarm state for an environment | After a deploy soak |
| `cases/` | Individual named checks, one `.sh` or `.py` file each | Called by the two runners |
| `fixtures/` | Test data. Never real customer data | Loaded by cases |

Call the suite as `python3 _verify/run-all.py --env <name>`. Where there is no
`python3` (Git Bash on Windows), use `python` or `py -3`. It needs Python 3.8 or
later, and bash for `run(...)` lines and `.sh` cases.

Delete the rows that do not apply. An empty file that pretends to be a check is
worse than a missing one.

## Per-tier smoke

Adapt these entries for the `rules` array in `.crew/verify.json`.

```json
[
  { "id": "smoke-fast", "paths": ["src/**"], "run": ["bash _verify/smoke.sh"],
    "seconds": 90, "why": "Fast tier target for every round, budget 90 seconds" },
  { "id": "smoke-heavy", "paths": ["src/**"], "run": ["bash _verify/smoke.sh --env qa"],
    "seconds": 110, "why": "Heavy tier target at Gate against deployed QA, budget 110 seconds" }
]
```

The IDs describe the intended tiers. Gate-runner assigns the fast tier only
when a measurement on this machine falls below `--fast-seconds` (default 120).
An unmeasured check starts in the heavy tier. Declared `seconds` record the
budget and do not set the tier. Keep the smoke itself within
[`smoke.sh`](smoke.sh)'s “under 90 seconds total” target. If a run takes
120 seconds or more, it has exceeded its budget. Split the check instead of
raising `seconds`.

## The contract every script here honours

1. **Exit 0 means pass. Exit 77 means skip** - a tool or environment the check
   needs is absent; the runners print `SKIP`, and a run with no failure but
   such a skip exits 77 itself (skipped, not verified). **Any other exit
   means stop.** No "warnings" that exit 0.
2. **Takes `--env <name>`**, defaulting to the local/development environment.
   Print the resolved target host or URL on the first line - a suite that passes
   against the wrong environment is the most convincing wrong answer available.
3. **Never touches production data.** Read-only against prod, or it does not run
   against prod at all. Under `run-all.py --read-only` a case runs **only** if it
   contains the line `# readonly: yes` - an allowlist, because the cost of
   guessing wrong is a write against production. Unmarked cases are skipped and
   reported as skipped, so the omission is visible rather than silent.
4. **Says what it checked**, one line per check, `PASS`/`FAIL` prefixed, and a
   final count. Silence on success is not acceptable - it is indistinguishable
   from a suite that ran nothing. Both runners print the last 5 lines of a
   failing check's output under its `FAIL` line, so the cause is in the log.
   Exit 77 means a tool or environment the check needs is absent: the runners
   print `SKIP` and count it; it is not a failure, and not a pass either.
5. **Cleans up after itself**, including on failure: a shell script through
   `trap`, `run-all.py` through its `cleanup()`. On Windows, `kill` and `timeout`
   end `run-all.py` at once and `cleanup()` does **not** run. Ctrl+C does run it,
   but Git Bash sometimes hangs on that key and holds the suite up. Put teardown
   that matters in the case's own `trap`, and let setup remove leftovers before it
   starts (for example `docker compose down -v` before `up`).

## Adding a check

1. Write it in `cases/` as one file, one concern, named for what it proves:
   `write-roundtrip.sh`, not `test3.sh`. `run-all.py` runs every `.sh` and `.py`
   file there in file-name order, except a `.py` whose name starts with `_`, which
   is a helper. Mermaid diagrams have a ready case:
   copy crew-setup's `templates/cases/diagrams-render.py`. Never call `mmdc`
   bare in a case - it fails as root (CI containers) without the `--no-sandbox`
   puppeteer config that case passes.
2. Call it from `smoke.sh` (if it is fast and shallow). A file in
   `cases/` needs no line in `run-all.py`; any other command gets one `run(...)`
   line in its `checks()`, one string per argument.
3. Add or extend the rule in `.crew/verify.json` so a change to the code it
   covers actually triggers it. **This step is the one that gets skipped**, and
   skipping it is how a repo ends up with a full `_verify/` directory and no
   coverage.
4. Add a row to the table in this file.
5. Sabotage-test it once: reintroduce the bug it is supposed to catch and
   confirm it goes red. A check that has never failed has never been proven to
   be able to fail.

## Git Bash changes values that look like paths

When Git Bash starts a Windows Python, it rewrites values that look like POSIX
paths: `API_BASE=/api/v1` reaches the cases as `C:/Program Files/Git/api/v1`, so a
case can test a wrong URL. Name such variables, separated by `;`, when you start
the suite: `MSYS2_ENV_CONV_EXCL='API_BASE' python _verify/run-all.py --env dev`.
For an argument such as `--env /qa`, set `MSYS_NO_PATHCONV=1`.

## What does not belong here

- Unit tests. Those live with the code and run from the language's own runner.
  `run-all.py` may call that runner; it does not replace it.
- Anything needing a credential in a file. Credentials come from the environment
  or a secrets manager at run time - see the `crew-verification` skill.
- Anything that takes longer than the gate can afford. Slow checks belong in
  `run-all.py` and the pull request, not in `smoke.sh`.

## Status

| Check | Covers | Last sabotage-tested |
|---|---|---|
| _(fill this in as you add checks)_ | | |
