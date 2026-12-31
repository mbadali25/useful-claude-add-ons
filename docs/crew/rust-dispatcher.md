# Rust hook dispatcher (CLDDEV-330)

`rust/crew-hook/` is the first step of moving crew's hook dispatcher to Rust, for speed and to need less from the
user's system. **No hook uses it.** `hooks.json` still runs `crew-hook.sh`, which runs `crew_hook.py`.

## What step 1 does (CLDDEV-357)

`crew-hook select <Event> --scripts <dir> [--harness codex]` reads a hook payload on stdin and prints the hooks
`crew_hook.select` would run, as JSON. `crew-hook table` prints its copy of the table. It starts no hook and reads no
config. It has no dependencies.

The payload is read with Python's rules, because a payload one side can read and the other cannot would pick
different guards: NaN and Infinity, lone surrogates, one BOM, the last duplicate key, integers up to 4300 digits.
One difference remains: at extreme nesting depth Python raises and the dispatcher reports a fault, while the Rust
reader reads on.

## Checks

- `python3 scripts/_test/rust-hook-parity.py` builds the crate and compares table and choice with `crew_hook.py`.
  Without cargo it exits 77: not run, not a pass. `.crew/verify.json`'s `rust-hook` rule runs it.
- A change to `crew_hook.TABLE` or `parse_payload` needs the same change in `rust/crew-hook/src/`.
- `.github/workflows/rust-hook.yml` builds, tests and compares on five targets on GitHub-hosted runners (Windows
  x64, Linux x64 and arm64 static, macOS x64 and arm64), builds twice, and reports size and SHA-256. The files are
  workflow artifacts kept seven days.
- Windows and macOS builds may not be byte-identical between two builds. The report says whether they are; it does not
  fail on it, because nothing is shipped and no check relies on a binary's hash (CLDDEV-404).

## Decided, not yet built

No binary is shipped: the owner decided that the toolchain is installed and the crate built on each machine. This
replaces the 2026-12-27 decision to commit CI-built binaries. Both installers now require Rust and install it
(CLDDEV-336); they do not build the crate yet.

The crate will move to `plugin/crew/hooks/native/crew-hook/`, so an installed plugin carries the source that matches its
version (CLDDEV-404). `scripts/_test/installer-requirements.py` already reads `rust-toolchain.toml` from either place,
and fails if it is in neither or both. It also checks that the notes about the crate in both installers and
`scripts/gate-runner.py` name both places. Built binaries will go in `plugin/crew/hooks/native/bin/`, which git ignores.

Before any hook runs the binary, `rust/crew-hook/**`, `plugin/crew/hooks/native/**` and the workflow have to be added
to `HARNESS` in `scripts/check-tooling-pr.py`, in a tooling-only PR. `src/table.rs` is there already (CLDDEV-334):
it mirrors `crew_hook.TABLE`, so a table change could not land without it.
