# CI run times: history and baseline

For before-and-after comparisons of changes to CI. Collected 2026-12-29 and 2026-12-30 (repo dates).
Minutes unless said otherwise. The history figures are copied from the named source and were **not**
re-measured, except the baseline, which `scripts/ci-timings.py` measured.

## How to compare before and after

```sh
# before: already recorded (docs/ci-timings-baseline.json = push to main,
#         docs/ci-timings-baseline-pr.json = pull request)
# after: the same number of green commits, the same event, full 40-character shas
python3 scripts/ci-timings.py record --event push --commit <sha1> --commit <sha2> --commit <sha3> --out after.json
python3 scripts/ci-timings.py compare docs/ci-timings-baseline.json after.json          # job sets
python3 scripts/ci-timings.py compare docs/ci-timings-baseline.json after.json --jobs   # every job
```

Find green commits with `gh run list --workflow pytest-crew.yml --status success`. For each workflow
and event, `record --commit` takes only the newest run on that commit (older ones are ignored, green
or not) and refuses if that run is not completed and successful. `record --run <id>` takes one run.
`show <file>` prints a table. GitHub keeps run data for a limited time, so record early.

Read a comparison like this:

- Compare push with push and pull request with pull request. A pull request runs Python 3.12 only and
  skips the Windows crew jobs unless it touches `plugin/crew/**` or the workflow. A push runs 3.11,
  3.12 and 3.13.
- **wall** is run created to last job done, so it includes waiting for a runner. **runner** is the
  sum of job durations (not GitHub's billed figure). **longest** is the longest job. **wait** is the
  longest time a job sat before it started, including a workflow's own `max-parallel` cap.
- Waiting depends on what else is running. A change in **wall** with no change in **runner** or
  **longest** may be load, not the change.

## Baseline (measured with the script)

Medians. Push: main `e39220b6a`, `55643e83c`, `df26a2498` (2026-12-29 23:35 to 2026-12-30 00:29 UTC).
Pull request: heads `9757acda1`, `a89962e14`, `48f32a786`, `f4f68b44d`, `1989e8216` (2026-12-29 20:56
to 2026-12-30 01:23 UTC), all five with the Windows jobs.

| Workflow | Push: wall | runner | longest | Pull request: wall | runner | longest |
|---|---:|---:|---:|---:|---:|---:|
| Pytest (crew, gizmoduck, skills) | 77.1 | 340.3 | 14.7 | 15.6 | 236.1 | 14.6 |
| Marketplace | 10.1 | 18.9 | 10.0 | 10.1 | 18.0 | 9.9 |
| Pylint | 2.7 | 7.1 | 2.5 | 2.3 | 2.4 | 2.1 |
| Shell suites (skills) | 1.5 | 1.3 | 1.3 | 1.4 | 1.3 | 1.3 |
| MCP servers (Microsoft) | 1.0 | 1.3 | 0.8 | 2.1 | 1.3 | 0.8 |
| Instruction budgets | 0.8 | 1.9 | 0.7 | 0.7 | 0.7 | 0.6 |

Pytest job sets:

| Job set | Jobs (push / PR) | Push: runner | longest | PR: runner | longest |
|---|---|---:|---:|---:|---:|
| crew-windows-default | 12 / 12 | 146.5 | 14.7 | 136.6 | 14.3 |
| crew-windows-slow | 3 / 3 | 22.7 | 8.9 | 20.1 | 8.0 |
| crew-windows-wallclock | 3 / 3 | 19.4 | 11.1 | 18.9 | 11.1 |
| test-combined, per Python | 4 / 4 (3.12) | 33.8 to 35.4 | 9.9 to 10.8 | 38.3 | 10.9 |
| test-wallclock, per Python | 2 / 2 (3.12) | 14.1 to 14.6 | 7.4 to 7.5 | 13.8 | 7.2 |
| crew-shell-matrix (ubuntu-latest) | 1 / 1 | 9.2 | 9.2 | 10.6 | 10.6 |

A push Pytest run has 43 jobs and a longest wait of 63.6 (median); a pull request run has 31 jobs
and 1.3. A push to main is capped at 8 test jobs at once (PR #973, CLDDEV-258), so its wall time is
mostly that cap.

## The small PR and main set, from 2026-12-30

Owner decision, 2026-12-30: until the move to Python and Rust is done, pull requests and pushes to
main run `.github/workflows/pr-tests.yml` in place of `pytest-crew.yml`, which now runs nightly and by
manual dispatch only. "Before" is the baseline above.

| | Before: PR | Before: push | After: PR | After: push |
|---|---:|---:|---:|---:|
| Test workflow, wall | 15.6 | 77.1 | 11.9 | not measured yet (needs the merge) |
| Test workflow, runner | 236.1 | 340.3 | 52.7 | not measured yet (needs the merge) |
| Jobs in it | 31 | 43 | 12 | 12 |

"After: PR" is one run, 52817708737 (PR #1110, Windows jobs included, longest runner wait 0.3), not a
median. Its longest job was a Linux shard at 11.0; the two Windows shards took 8.9 and 6.4.

Estimate, made before the first run: about 13 wall for both events when runners are free, from the
longest Linux shard (10.9 above) plus select and fan-in. The Windows files kept add up to 2,615 test
seconds in run 52796255638, which on two four-worker machines is about 6 plus 2 to 3 of setup.

## History (measured by the named source)

### Sharding the Windows and Linux jobs, 2026-09-30 to 2026-10-07

| Date | Figure | Source |
|---|---|---|
| 09-30 to 10-01 | One Windows crew job: p50 37.1 (370 runs): default 27.4, slow 8.8, wall-clock 2.2 | comment in `.github/workflows/pytest-crew.yml` |
| 10-02 | PR #305 (L-0577): 3 default shards plus slow and wall-clock jobs, about 11 wall against 37 serial | vault board note L-0577 |
| 10-03 | Durations-file split, run 37127570976: shard total 28 to about 35, slowest 11.2 to 12.5; not adopted | workflow comment |
| about 10-04 | PR #491 (L-1506), 3 to 6 shards: shards 5.5-8.6 (were 11-16); decide to gate 14.3, about 6 of it queueing | `docs/handoff/cloud/cloud-handoff-notes-2026-10-08.md` |
| about 10-04 | PR #492 (L-1507), slow set in 3: slow shards 4.0-4.1 (was about 11); default 5.9-9.1; decide to gate 14.2, about 4.5 queueing | same |
| early 10 | Linux on self-hosted about 3.5 but queued up to 80; Windows shards about 14 | same |
| undated (L-0590) | Self-hosted Linux, p50 of 5 runs, default set: 260 s at 4 workers/load to 145 s at 8/worksteal; slow set: 154 s at 4 to 92 s at 8 | workflow comment (runs 37058615163, 37080675891) |
| about 10-07 | PR #568 self-hosted Windows trial: wall-clock 7.1 against 2.3 hosted; not merged | `docs/handoff/cloud/rush-1.2.0/cloud-handoff-rush-1.2.0.md` |

### December 2026: queueing, then CLDDEV-258 and CLDDEV-344

| Date | Figure | Source |
|---|---|---|
| 12-19 | `test (3.12)` on push: "about 30 runner-minutes per merge" (basis not recorded); removal declined | Jira CLDDEV-237 |
| 12-20 | One PR's checks: 31.6 (29 checks). Another: about 29. A main Pytest run still queued after about 33 | session workflow reports (local, untracked) |
| 12-21 | Runner waits of 28-63; run 50822329032: 3.12 waited 33.5, 3.13 waited 62.7 | Jira CLDDEV-258 |
| 12-25, before | PR Pytest median 46, range 35-60, queueing included (24 runs); `test (3.12)` 39-54; Windows default shards (6) 19-34 plus up to 27 queued; wall-clock 13-15; slow 5-9; about 252 job-minutes per crew PR; at most 20 jobs at once | CI notes (local, untracked) |
| 12-25, before | Main Pytest 126-148 before PR #964; 52 in the first run after it (51853274085) | same |
| 12-25 | Run 51846032916: `test (3.12)` 54 (40 combined set, 14 wall-clock) | workflow comment |
| 12-26, after PR #968 | Longest job 16.0-17.0; PR wall 31.6 and 37.8 (runs 51870292466, 51863915037); main wall 32.3 (51873949876); job-minutes PR 238, main 310; PR longest wait 19 and 24 | CI notes; wall and longest job re-read with gh 2026-12-30 (the notes had 15.5-17.0, and 32 and 36) |
| 12-26, after PR #968 | Run 51870292466: 216 of 238 job-minutes running tests, 10 collecting, 12 other; Windows default 140 | same |
| 12-23 to 12-26 | 195 Pytest runs in 57 hours: main 12,650 job-minutes, PRs 26,350; 13 of 25 red runs were unstable tests only | same |
| 12-26 | 13 runs: wall-clock job 13.6-17.1, slowest default shard about 15 | Jira CLDDEV-344, workflow comment |
| 12-26, after PR #986 | Slowest Windows job 13 min 16 s; wall-clock parts 10 min 41 s then 9 min 42 s; workflow 15 min 45 s and 24 min 41 s | Jira CLDDEV-344 |
| 12-29 | Last 15 green full runs (52494726128 to 52519997546): default 14.1 (13.4-15.0), 133 job-min (127-149); slow 9.1 (6.9-10.2), 23 (19-29); wall-clock 10.7 (9.0-11.4), 18 (17-20) | private dashboard "crew CI Windows speed-up" |
| 12-28 to 12-29 | Pytest median: PR 15.6 (11.0-36.8, n=42), main 76.8 (69.3-87.6, n=9); Marketplace 8.1 / 7.7; Pylint 2.6 / 2.8; Shell suites 1.5 / 1.5; MCP 1.3 / 1.2; budgets 0.8 / 0.9 | private dashboard "CI and process" |
| 12-28 to 12-29 | Runs with Windows jobs: PR median 20.4 (14.3-36.8), 235 job-min (223-255); main 73.9 and 87.6, 328 and 340 job-min, longest wait 59.1 and 68.6 | same |

### Estimates and unmeasured claims (not results)

| Claim | What happened |
|---|---|
| PR #968 would give 17-20 (27 in an earlier form) per PR run | Measured 31.6 and 37.8 by gh (local notes said 32 and 36); the difference was queueing |
| 10x faster (about 4.6) is out of reach: 238 job-minutes on 20 slots is at least 12 | Arithmetic, not tried |
| PR #975 saves about 3.5 job-minutes per run | Not measured |
| Skipping the repeated 3.12 and Windows jobs on main would take the next PR from about 37 to 25 | Not built |
| A simulation: 20 with all slots free, 37 just after a merge | Simulation |

## Not recorded

- No runner-minute figure before 2026-12-19, and no Windows job-minute total before PR #968.
- No billed minutes, and no per-step times in the baseline files.
- Runs of the path-filtered and manual workflows (`diagrams`, `plugin-evals`, `publish-*`,
  `rust-hook`, `runner-autostart`) are recorded only if the chosen commit triggered them; none of the
  baseline commits did.
