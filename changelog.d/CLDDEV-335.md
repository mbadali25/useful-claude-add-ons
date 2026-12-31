#### Changed - crew: the session hooks start without a shell script on every system

- **Summary.** The handoff, platform, notification and context-watch hooks now start their Python file directly on Linux and macOS as well as Windows, so each starts one shell fewer.
- `handoff-read`, `platform-sync`, `handoff-write` and `notify` already did this on Windows; `context-watch` now does it on every system. Guards and gates are not changed.
- When a hook's Python gives no usable answer, its `.sh` wrapper still runs, as before. `CREW_HOOK_DIRECT=0` puts every hook back on its wrapper.
- `context-watch` never blocks a turn that is already continuing, however the payload is spaced.
- On a busy Windows host where Git Bash does not answer in time, `context-watch` still runs at the end of a turn. The notice names it as skipped only when it did not run.
- Known gap, not new: if `context-watch` fails or times out just after it noted that it had asked for a handoff, that request is lost for the session (CLDDEV-338).
