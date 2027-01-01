# 9. One dispatcher behind sixteen hook registrations

**Status:** accepted, 2026-10-20 (L-0727 slice 2, landed as L-0850)
**Decided by:** the owner's Phase 4 ruling of 2026-10-08 and the approval of the L-0727 spec (re-approved 2026-10-19)

## Context

crew registered every hook twice: `bash "<script>.sh"` and a `shell: "powershell"` entry for the `.ps1`
twin, 18 hooks over 8 events, 36 entries in `hooks/hooks.json`. The pair existed because
`hooks.json` cannot say which shell a machine has: the `.sh` side exits 127 when Git's `usr/bin/bash.exe`
resolves first, and a `.ps1` twin exits on its first line off Windows. On Windows both flavours ran, the
scripts were written so exactly one of them acted on an event, and 15 `.ps1` files (10,718 lines) were
kept in step with the `.sh` they mirrored. A `Bash` call matched seven registrations; a `PowerShell` call
matched seven others.

## Decision

1. **Sixteen registrations.** Per event, one `bash "${CLAUDE_PLUGIN_ROOT}/hooks/scripts/crew-hook.sh"
   <Event>` and one `shell: "powershell"` entry for `crew-hook.ps1 <Event>`. CLAUDE.md's "register each
   event once per flavour" still holds: it is one launcher per flavour. The PreToolUse and PostToolUse
   matchers are the union of the rows' tool names. Each event's timeout is its largest hook's plus 10 s
   (Stop 610). `crew_instructions.claude_hooks()` renders `hooks.json` from `crew_hook.TABLE`; a test
   holds the file equal to it. `codex_hooks()` renders the same launcher with `--harness codex`.
2. **One dispatcher, `crew_hook.py <Event>`.** `TABLE` has one row per logical hook (event, matcher,
   `.sh` script, argument, timeout, whether it can block, the PowerShell twin, the Codex matcher). The
   dispatcher reads stdin as bytes (bounded at 8 MiB and the deadline), parses it only for `tool_name`,
   selects the rows (a payload that does not parse runs every row of the event), runs them concurrently
   with the raw bytes, and kills each child with its tree at the earlier of its own timeout and the
   whole-dispatch deadline. It ports no hook logic: every script is still the program that decides.
3. **The merge (spec U2).** Exit 2 from any child wins, with each blocker's stderr in registration order.
   `permissionDecision` is deny over ask over allow, the winners' reasons joined. `decision: "block"`
   and `continue: false` from any child win. `additionalContext` and `systemMessage` are concatenated in
   registration order. A child's plain stdout is folded into `additionalContext` when another child
   emitted JSON and passed through as plain text otherwise. `suppressOutput` holds only when every child
   set it. Stdout that starts with `{` and does not parse is plain text, never dropped. Where Claude Code's
   documentation says nothing about combining hook results this is the rule, and it is accepted risk: the
   platform text was last read on 2026-10-08 and not re-fetched.
4. **Fail closed in an armed repo (B8).** The launchers supervise `crew_hook.py` instead of handing the
   process over. Exit 0 and 2 pass through. Anything else (an import or syntax error before `main`, a
   signal, the deadline) is exit 2 naming the cause on PreToolUse, UserPromptSubmit and Stop, where a
   child may block, and exit 0 elsewhere and in an unarmed repo. Inside the dispatcher a guard row that
   times out, a missing script or an exception is the same. "Armed" means a repo config is found (own,
   or the main checkout's for a linked worktree), or the machine-global config exists, or either cannot be
   told; only two positive "none" answers make a repo unarmed. The launchers' own check is a superset of
   `crew_hook.armed`, and a test holds them to it.
5. **One deadline.** The launcher takes it once, as `CREW_HOOK_DEADLINE` (epoch ms): the registration
   timeout minus 5 s. It covers the python probe, the stdin read, the Git Bash resolution, the children
   and the cleanup. A watchdog kills a dispatcher that cannot run its own handling 2 s after the deadline,
   so the dispatcher's own message wins the race and the outer timeout is still 3 s away.
6. **Windows (B4, B7, B9, B10).** `crew-hook.ps1` is the single path; `crew-hook.sh` exits 0 on
   `uname -s` MINGW*/MSYS*/CYGWIN*, and on `OS=Windows_NT` only when uname names no POSIX kernel (an
   environment variable cannot stand the guards down on Linux or macOS), while `crew-hook.ps1` tells a real
   Windows host by the platform and not by `$env:OS`. The dispatcher runs `.sh` children through
   `crew_shell.resolve_gitbash(strict=True)` and never a `usr/bin/bash.exe` or a PATH `bash`. On Windows the dispatcher
   double-quotes every argument for `.sh` rows so Git Bash preserves names such as `O'Brien` (CLDDEV-418).
   A `PowerShell`
   tool call goes to a row's PowerShell twin when the file exists (cloud-guard, env-guard, promote-gate;
   `cloud_guard.py` and `env_guard.py` stand down for exactly that call), and to the `.sh` otherwise, so no
   slice leaves PowerShell cloud or environment-dump commands unjudged. With no strict Git Bash an armed
   repo is refused on PreToolUse, UserPromptSubmit and Stop, SessionStart prints one `systemMessage`, and
   the other events exit 0 (`SessionStart` and `PreCompact` rows that have a direct route still run). With no python on Windows an armed repo is refused on the same three events;
   an unarmed one exits 0, except a PreToolUse write by a restricted or unreadable role, which keeps
   `role-write-guard.ps1`'s config-independent fallback.
7. **No python on POSIX.** `crew-hook.sh` runs the event's `.sh` scripts itself from a static list that a
   test holds equal to `TABLE`, in parallel, any exit 2 winning and stdout concatenated. Each script's own
   no-python fallback then decides, as it did when registered alone. (Superseded 2026-12-31, CLDDEV-338: the
   launcher answers by itself and starts no script. See the outcome below.)

## Parity evidence

`record_golden_hooks.py` recorded, from the real scripts at the base, what every `.sh` hook does for a
matrix of 107 cases in armed and unarmed repos: every event, the tool names of every matcher including
`PowerShell` and an MCP vault tool, a must-block and a must-allow payload per guard, stdin with a UTF-8 BOM,
non-ASCII, CRLF and malformed JSON, Codex payloads, and the same matrix with no python. The suites replay it
through the real launcher and hold it to an oracle that does not call the code under test. Sabotage entries
(a dropped row, a swallowed exit 2, a dropped deny, stdin minus its first bytes, a launcher that reads a crash
as an allow, a guard timeout read as an allow, an armed check that fails open, a forgotten no-python script)
each go red.

## Latency (A6)

Median of 3 warm runs on dadeush-buntu-laptop (Linux, 20 CPUs, load average 5.5), all of an event's
matching hooks started at once as Claude Code starts them, 25 interleaved runs for the figure behind them:

| Event | Before (registered scripts) | After (launcher + dispatcher) | Rise | Limit |
| --- | --- | --- | --- | --- |
| PreToolUse(`Bash`) | 117 ms | 146 ms | 29 ms | 60 ms |
| Stop (clean tree) | 124 ms | 159 ms | 35 ms | 100 ms |

The security pass (below) added a deadline to the no-python path, which does not touch these figures. Two
things made that number, and one first measurement was wrong. A `Popen.wait(timeout)` in the
dispatcher polls with sleeps that grow to 50 ms and added about 45 ms to every hook; a blocking wait in a
thread, joined with the timeout, does not. The launcher tries the first `python3` on PATH before the
`crew_py_strict` probe (about 17 ms) and falls back to the probe only on exit 1, 126 or 127, which
`crew_hook.py` never returns once it has started, so nothing runs twice. The first "before" figure fed
each hook its payload one process at a time and so serialised them; payloads now go to every process at
once. The files are `golden_hooks/latency-before.json` and `latency-after.json`.

## Security pass

The read-only pass (crew:security, 2026-10-20) found two BLOCKs, five FIXes and four NOTEs. Both BLOCKs and four
of the FIXes are fixed in this PR; the fifth is accepted below:

- `$OS` stood the bash launcher down on any host, so `OS=Windows_NT` in the hook environment switched every
  guard off on Linux (BLOCK). Now uname decides on a POSIX kernel; the PowerShell launcher uses
  `OSVersion.Platform`.
- A guard that crashed (exit 1, a signal) and left no other output came back from the merge as exit 1, which
  the launcher read as "the interpreter failed" and retried with the stdin it had already consumed, so every
  row ran on an empty payload and the fault became an allow (BLOCK). The merge now returns only 0 or 2, and a
  guard row that exits otherwise is a fault: exit 2 in an armed repo on PreToolUse, UserPromptSubmit and Stop,
  a note elsewhere.
- The no-python path had no deadline, stdin bound or size cap, and ignored a child that did not decide: it now
  reads stdin from a bounded file, runs the scripts under the watchdog, and treats an undecided guard as above.
- `CREW_HOOK_TRACE_FILE` is honoured only for a path ending `.crew-trace`, and a symlink is refused only where the platform has `O_NOFOLLOW` (POSIX; Windows has no such flag, so there only the suffix rule is enforced).
- `CREW_HOOK_TIMING_FILE` (crew 1.2.100) follows the same rules (suffix everywhere, no-symlink on POSIX only) and records `start_ms`, `end_ms`, `ms`, attempts and outcome per child.
- A guard row that times out is retried once (crew 1.2.100) only if it is one of the four stateless PreToolUse judges in `RETRY_SAFE` and the dispatch deadline leaves room for a second timeout's cleanup (`_retry_reserve`); approval-hook, promote-gate, verify-gate and completion-audit are never retried, and a retry can duplicate a `guard.log` row. A final timeout, a resource failure and a guard's own fixed "no usable python" refusal still fail closed in an armed repo, now led by an `UNKNOWN (..., not a policy deny)` line so they do not read as a rule's deny.
- The launchers export the interpreter they resolved as `CREW_PYTHON` beside `CREW_HOOK_DEADLINE`. Since crew 1.2.109 `crew_py`, `crew_py_strict` and role-write-guard's resolver take it first, after validating it (absolute, a regular executable file, interpreter-shaped name; a Windows path goes through `cygpath -u`), and fall back to the PATH walk otherwise.
- On Windows the dispatcher no longer uses a bare `taskkill` or `powershell` name (CreateProcess searches the
  repo directory first); an unresolved PowerShell is a row error.
- An unset `HOME` now counts as armed in the bash launcher's check.

A second read of the fixes (crew:security again, 0 BLOCK, 2 FIX, 6 NOTE) closed both BLOCKs and added two more fixes:
the PowerShell launcher now wraps everything after its functions in one try/catch that exits 2 for an armed blocking
event (without it a terminating error ended the script with no exit code, and the registration's
`exit $LASTEXITCODE` said 0). The bash watchdog originally used a TERM trap to stop its sleeper.
On bash 3.2 TERM could arrive as the watchdog entered `wait`, delaying the trap for the whole sleep.
The watchdog now uses `read -t` on a pipe. The launcher writes `done` to stop it (CLDDEV-289).
An unconditional `echo` to `/dev/null` flushes any `done` left in stdout's buffer after EPIPE on macOS bash 3.2.
If the launcher dies, the watchdog sleeps the time left so the dispatcher can end its children.
Where the pipe cannot open (no `/dev/fd`), a watchdog that looks once a second does the same job with the same limit.
The launcher starts with `set +e`: with errexit inherited it ended at its own `wait`, before it could refuse.

Noted, not fixed: a watchdog can signal a pid its script has already reaped, only at the deadline; the
no-python path counts a non-guard script that crashes as a fault on blocking events (it over-blocks, never under-blocks; gone since CLDDEV-338 P2);
a PATH-planted `uname` or `python3` is the same trust as before.

Accepted, not fixed: the fast path trusts the first `python3` on PATH to run `crew_hook.py` when it exits 0.
Whoever controls PATH for the hook already controls the interpreter every guard script runs under, as before.
A payload over 8 MiB (a `Write` of a very large file) is a fault and is refused when armed.

## Rejected options

- **Keep the dual registration.** It is the 36-entry, 15-twin design this replaces.
- **`exec` the dispatcher.** An import or syntax error before `main` could then only be read as the
  hook's own exit code, which Claude Code treats as non-blocking for anything but 2.
- **Port the hook scripts to Python now.** Excluded by the ticket: a later one may, once the dispatcher is
  proven.

## Consequences

B1 (36 to 16 registrations; a hook override naming a script path stops matching), B4 (Windows needs a
strictly resolved Git Bash), B7 (a `PowerShell` call on Windows reaches `scope-guard.sh`, not its twin),
B8 (fail closed), B9 (the scripts no longer run twice on Windows), B10 (no python on Windows). Slices 3 and 4
delete the fourteen twins this PR leaves in place, and slice 3 updates the commands, skills and
`INSTALLATION.md` text that still describes them.

**Outcome (slice 3, L-0867, crew 1.2.61):** the ten non-harness twins (`cloud-guard`, `env-guard`,
`role-write-guard`, `crew-context`, `handoff-read`, `handoff-write`, `notify`, `platform-sync`,
`context-watch`, `auto-clear`) are deleted. `crew_hook.select` uses a row's `twin` only when the file exists, so
the `cloud-guard.ps1` and `env-guard.ps1` rows in `TABLE` now route a Windows `PowerShell` call to the `.sh`
with no dispatcher edit; those two `twin=` entries are dead and are removed by a later harness PR together with
the four harness twins of slice 4. `promote-gate.ps1` stays.

Comments that still say both flavours are registered, left for that follow-up because the files are outside
this PR: `cloud-guard.sh`, `env-guard.sh`, `handoff-write.sh`, `context-watch.sh`, `verify-gate.sh`,
`cloud_guard.py`, `crew_context.py`, `hook_once.py`, `event_claim.py` and the `.ps1` twins' own headers.

**Outcome (CLDDEV-334, crew 2.0.107):** the two dead `twin=` values (`cloud-guard.ps1`, `env-guard.ps1`) are
removed from `TABLE` and from the Rust copy. The field and the branch in `select` stay; no row names a twin.

**Outcome (slice 4, L-0869):** the four harness twins (`verify-gate.ps1`, `completion-audit.ps1`,
`scope-guard.ps1`, `approval-hook.ps1`) are deleted. Two hook `.ps1` files remain: `crew-hook.ps1` and
`promote-gate.ps1`. Windows behaviour is unchanged, since `hooks.json` already named none of the four. A direct
`pwsh verify-gate.ps1 -Ci` (`-Price`, `-All`) no longer works; use `bash verify-gate.sh --ci` / `--price` / `--all`.

Left for a harness-only follow-up, because each touches the review/gate harness or a test outside this PR:

- (a) the four now-dead `HARNESS` entries in `scripts/check-tooling-pr.py`;
- (b) the now-dead stdin-JSON CLI subcommands in `plugin/crew/hooks/scripts/verify_record.py` (around lines 392
  (cover-plan), 407, 764 and 949 (reach_notice)), which existed only so `verify-gate.ps1` could reach that code
  without importing Python;
- (c) the stale comment at `plugin/crew/hooks/scripts/_test/test_flavour_guard.py:358`, which names
  `completion-audit.ps1`'s marker file.
- (d) the comments that still name a deleted twin, all inside `plugin/crew/hooks/scripts/`: `verify-gate.sh`
  (lines 437, 807, 1264, 1553, 2594), `completion_audit.py:94`, `scope_guard.py:5`, `scope_report.py:4` and
  `:121`, `crew-hook.ps1` (52, 77, 88) and `promote-gate.ps1` (51, 60, 71, 597). The edits
  would touch hook scripts that the harness rule watches, so they wait for the same harness-only follow-up
  (L-0884).

**Outcome (CLDDEV-334):** the promotion row has no `twin` and matches `Bash|PowerShell`. A `PowerShell` call
reaches the Python promote gate with `--language powershell`, run directly by the dispatcher on every system. `promote-gate.ps1` stayed in the tree as the Windows fallback.

**Outcome (CLDDEV-334, crew 2.0.302):** `promote-gate.ps1` is deleted. `promote-gate.sh`, still the fallback behind the
direct run, judges a `PowerShell` call itself on Windows too, so `crew-hook.ps1` is the only hook `.ps1` file left. The
unused `twin` field is a later harness change.

**Outcome (CLDDEV-338, 2026-12-30):** Python is required. Decisions 6 and 7 stand: with no Python that works an armed
repo is refused. The one exception is a Bash or PowerShell call whose whole command is one of the listed commands that
install Python (`crew_py_install_listed` in `crew-hook.sh`, `$crewPyInstall` in `crew-hook.ps1`). Both launchers let it
through, add the command for the system to every other refusal, and answer `SessionStart` with it. A payload that cannot
be read plainly without Python is not such a call. What a launcher fault does to a `Stop` is unchanged: in an armed repo
it is refused each time, a `Stop` that is already a continuation included, until the fault is gone.

**Outcome (CLDDEV-338 P2, 2026-12-31):** decision 7 is superseded. With no Python that works `crew-hook.sh` starts no
hook script. It gives one answer per event, on every system:

- **PreToolUse.** The listed install commands pass, before anything else is read and with no temporary folder. An
  armed repo is refused everything else. In an unarmed one a write by a restricted role, a Bash or PowerShell call
  where a deployment map is committed, and a call that cannot be read are refused; the rest passes.
- **UserPromptSubmit.** A prompt that names `crew:approve`, `crew:confirm-config` or `crew:allow-run` is refused, so
  nobody takes it for recorded. Any other prompt passes.
- **Stop.** Refused in an armed repo, except a `Stop` that already continues a refused one. That is not a launcher
  fault, which still refuses both.
- **PreCompact.** The old pre-compact record is removed, or marked when it stays. No transcript is copied and no
  skeleton handoff is written.
- **Every other event** passes with the install message.

Why: about ten shell fallbacks each had to stay equal to a Python guard, and one that drifted could let a call
through. The cost is that an armed repo's `scope.mode: off` or `cloudGuard: off` no longer lets a call through
without Python. `python3` that exits 2 or 3 without reading its input counts as no Python; on PreToolUse its 2 stays
a refusal. A `python3` that exits 0 without running anything still counts as an allow, as before.
`test_crew_hook_no_python.py` is the table of answers.

## Trigger to re-evaluate

A Claude Code per-OS hook registration, or a single hook command that runs on every shell. Re-check then
whether the launcher pair can become one.

## Amendment, 2026-11-11 (crew 1.3.60): one registration, and no Git Bash per guard

Decision 1 above (sixteen registrations) is superseded; the rest stands. Measured on Windows, a
`shell: "powershell"` hook costs about 0.4 s of PowerShell start-up plus a python probe before the
dispatcher runs (0.73-0.81 s for a `PreToolUse` call that selects no row), and a Bash tool call fanned out
to about thirty processes (18 bash, 6 python3, 3 git) because every `.sh` row started its own Git Bash. So:

1. **Eight registrations**, the bash launcher only. `crew-hook.sh` no longer stands down on Windows (the
   build-triple stand-down of 1.3.46 is gone) and `crew-hook.ps1` is only Codex's `commandWindows` (until
   CLDDEV-338: Codex's command now starts Python itself and nothing registers the `.ps1`). Claude
   Code needs Git Bash on Windows, so the registration can start there; if it cannot, the hook is a
   non-blocking error where the PowerShell entry used to refuse the call. (Corrected 2026-12-25, CLDDEV-331:
   Claude Code has not needed Git for Windows since 2.1.120, crew still does. Since 2.1.299 a `PreToolUse` hook
   that cannot start without it blocks the call, so crew needs 2.1.299 or later on Windows.)
2. **A direct route** (`DIRECT` in `crew_hook.py`, Windows by default until CLDDEV-338 and every system since,
   `CREW_HOOK_DIRECT=0` to turn off):
   the dispatcher runs the Python file behind the hot `.sh` rows and believes the run only for an exit the
   wrapper passes through unchanged; any other exit, a failed launch or a missing file runs the wrapper.
   Rows with no direct route still resolve Git Bash up front and are refused without it, as before.
   `SessionStart` and `PreCompact` resolve it too although their rows run directly: without it the rows still
   run and the warning is added (a `systemMessage`, a stderr note).
   (CLDDEV-335 added `notify` and `platform-sync`, which decide nothing: they are rerun through the wrapper only
   when the launch itself fails, so a ping is not sent twice. It then added `handoff-read` and `handoff-write`,
   believed only on exit 0, so their wrappers' no-Python route stays reachable. See the last two amendments
   for Linux and macOS, and for `context-watch`.)

The golden corpus is still the oracle; `test_crew_hook_direct.py` holds zero `.sh` starts on the hot path,
the fallback, the one-registration shape, and the same exit, stdout and stderr by either route.

## Amendment, 2026-11-14 (crew 1.3.99): the Stop completion audit goes direct

The Stop row `completion-audit.sh` was left out of `DIRECT` in 1.3.60 because its wrapper keeps a blocked-once
marker. Measured on a loaded Windows host it cost 40-49 s through Git Bash (15-20 forks at 1.3-3 s each) against
0.2-0.6 s for `completion_audit.py` run natively, which put a 60 s row limit within reach and read as
`UNKNOWN (guard timeout)`. It now has a direct route (`accept` is `(0, 2)`) and the dispatcher reproduces the
wrapper's bookkeeping (`_audit_marker`, `_audit_marker_clear`, a POSIX `cksum` in Python): the same marker file,
cleared on a `stop_hook_active` continuation (python is not started) and on a verdict, untouched on a timeout.
Where the marker cannot be named from the environment (`CLAUDE_PROJECT_DIR` unset or empty, or `TMPDIR` set to a
missing directory, or unset or empty with no usable launcher `/tmp`: see the correction below) the wrapper keeps the whole sequence, so the two routes never split the blocked-once count.
Fail-closed is unchanged: any other exit, a failed launch or a missing file runs the wrapper, a timeout is never
rerun and stays `UNKNOWN`, and Linux and macOS keep the wrapper. `test_crew_hook_stop_native.py` holds the
must-block and must-allow cases through the native route, the marker name against the real `cksum` and the real
wrapper, the timing, and a hung child; its mutations are in `sabotage_crew_hook.py`. `verify-gate.sh` and
`context-watch.sh` are the Stop rows that still start Git Bash, and are not changed here. (`context-watch.sh`
no longer does: see the amendment on the session hooks below.)

### Correction, 2026-11-17 (crew 1.3.147): `TMPDIR` is unset on the ordinary path

As first written the direct route deferred to the wrapper whenever `TMPDIR` was unset or empty, and the
non-login Git Bash that runs the Stop hook never sets it (measured: `TMPDIR=[]`; a launcher run with the Stop
table cut to this row took the wrapper branch). So the route was not taken on an ordinary Windows Stop. Python
cannot derive bash's `/tmp`: Git Bash mounts it from a mount table its running processes share, fixed by
whichever started first. It stayed at one directory while `TMP` and `TEMP` were pointed at two others, and on CI
(bashes in parallel, each test with its own `TEMP`) a launcher and a wrapper started one after the other named
two directories; a wrapper started under the launcher, as the dispatcher's is, shares the launcher's table.
So `tempfile.gettempdir()` is a different answer. Only bash can
say, so `crew-hook.sh` now starts the dispatcher with `CREW_HOOK_POSIX_TMP=/tmp`: the MSYS runtime rewrites the
value to the Windows directory on the way into a native python, with no fork, and it stays `/tmp` on POSIX.
`_audit_tmp` uses it only when `TMPDIR` is unset or empty, and only when it is an absolute directory with a
drive on Windows; a missing value (another launcher), an unconverted one (`MSYS_NO_PATHCONV=1`,
`MSYS2_ENV_CONV_EXCL`) or a `TMPDIR` that is not a directory still leaves the whole sequence to the wrapper.
Rejected: setting `TMPDIR` in the launcher (it would change every hook's temp directory), and asking
`cygpath` (a fork per Stop, the cost this amendment removes). Not distinguished: a wrapper run by a second MSYS
install whose `/tmp` differs from the launcher's. The variable reaches every hook the dispatcher starts; none
but the dispatcher reads it.

## Amendment, 2026-12-30 (CLDDEV-335): the session hooks go direct on every system

`handoff-read`, `platform-sync`, `handoff-write`, `notify` and `context-watch` start their Python file without the shell
wrapper on Linux and macOS as well as on Windows (`SESSION_DIRECT` in `crew_hook.py`). None of them is a guard, and the
dispatcher checks that at run time: a guard put in the set by mistake keeps its own rule. Guards and `crew-context` still
go direct on Windows only. `CREW_HOOK_DIRECT=0` turns all of it off, and a dispatcher running on a Python older than 3.8
leaves the five to their wrappers.

`context-watch` is new to the route on Windows too. Its module's exit 0 and exit 2 are believed; anything else, a failed
launch, or a module that cannot be opened runs the wrapper. Exit 2 asks for a handoff and blocks a fresh Stop once. It
never blocks a Stop that is already continuing: a direct exit 2 goes to the wrapper there, and an exit 2 from the wrapper
is a note. The `Stop` event still resolves Git Bash first on Windows, because `verify-gate.sh` needs it.

`context-watch` writes its "already asked" marker only when the request's text is ready, and removes it when the request
could not be said (CLDDEV-338). Before, a run that failed or was killed after the marker lost that handoff request: the
next run found the marker and did not ask. A kill in the instant between the marker and the exit can still lose it.

## Amendment, 2026-12-31 (CLDDEV-338, P4): the guard tests start the modules

The suites of the cloud, env, role-write and promote guards start each guard's Python file as `DIRECT` does
(`crew_fixtures.guard_command`), not its `.sh`. A test stays on the `.sh` while it is about what the shell does:
no python, a killed or slow shell, the framing of the gate's statuses, or a mutation row that breaks the `.sh`.
Those go with the wrappers. A pass of a moved test no longer says anything about the `.sh` route
(`CREW_HOOK_DIRECT=0`); `test_promote_gate_as_wrapper.py` still compares the two for the promote gate.

## Amendment, 2026-12-31 (CLDDEV-338): every row but the verify gate goes direct on every system

The guards, `crew-context` and the completion audit start their Python file without the wrapper on Linux and macOS too.
There is one switch: every row in `DIRECT`, unless `CREW_HOOK_DIRECT=0`. `SESSION_DIRECT` and its rule for a guard put in
it by mistake are gone. `verify-gate.sh` is not in `DIRECT` and keeps its wrapper.

- **An old Python.** The dispatcher starts every module with its own interpreter, so it returns 1 on a Python older than
  3.8 before it reads stdin. `crew-hook.sh` reads that as a failed interpreter and tries the next one with the call intact.
- **No decision.** A run that ends any other way than the wrapper would have passed through still runs the wrapper, except
  where a wrapper started that late could not answer: the promotion gate at its own time limit (exit 124), its
  `--as-wrapper`, and the role guard. The dispatcher answers those itself: a refusal for the gate, armed or not, and the
  wrapper's own answer for the role guard. A gate whose wrapper gives no answer either is refused as well.
- **Maps the gate could not read before.** A map that is a link, a folder or deleted but committed goes to
  `--as-wrapper` for a Bash call and to `--language powershell` for a PowerShell call.
- **Looser, on purpose.** Because of that, a PowerShell call with a map that is a link or deleted but committed is read
  as PowerShell only. On a system with no PowerShell on `PATH` the wrapper read it as Bash too, so a command that only
  the Bash reading refused now passes. A declared deploy is still refused, and a regular map was already read this way.
- **An error from git.** With no map in the checkout and an error from git, the call passes as before; only the note that
  it was not checked is new. A git that is missing or too slow still goes to the wrapper.
- **The audit's marker.** Where it cannot be named the audit runs without it and without the wrapper behind it.

`test_crew_hook_direct_table.py` holds the route of every row and every way a run can end; `test_crew_hook_direct_states.py`
holds the project, map, git and interpreter states. Their mutations are in `sabotage_crew_hook.py`.

## Amendment, 2026-12-31 (CLDDEV-417): crew starts its Python files the same way everywhere

Some starts passed `-I` and some passed nothing, so what a hook did could depend on the caller's `PYTHON*` variables.

- **Flags.** The launchers, the generated Codex command for Windows, every `DIRECT` row, the wrappers of the scope guard,
  the approval hook and the completion audit, the scope guard's two children and the verify gate's record calls pass
  `-E -s -X utf8` (`OWN_FLAGS` in `crew_hook.py`), or already passed `-I`. Not `-I` everywhere: it also drops the script's
  own folder, where most of these files find their neighbours.
- **Environment.** Flags do not reach what a child starts, so the dispatcher also gives every row but `verify-gate.sh` an
  environment without the caller's `PYTHON*` variables (`python_env`). `PYTHONDONTWRITEBYTECODE` is kept and passed on as
  `-B`.
- **Verify rules keep the caller's environment.** They are commands the owner approved, and one may need `PYTHONPATH`. An
  `externalReview` command in the verify map runs under the promotion gate, so it no longer gets `PYTHONPATH`; one that
  needs it fails, and the deploy is refused.
- **No switch.** A repository's settings could set it.
- **Rust.** A native dispatcher has to pass the same flags and environment.

`test_crew_hook_launch.py` and `test_crew_hook_launch_gate.py` hold this, with a list of the starts that are left as they are and
why; the mutations are in `sabotage_python_launch.py`.
