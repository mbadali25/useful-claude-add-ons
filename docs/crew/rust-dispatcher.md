# Rust hook dispatcher (CLDDEV-330)

`plugin/crew/hooks/native/crew-hook/` is the first step of moving crew's hook dispatcher to Rust, for speed and to need
less from the user's system. **No hook uses it.** `hooks.json` still runs `crew-hook.sh`, which runs `crew_hook.py`.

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
  It builds in `CARGO_TARGET_DIR`, or else in `target/crew-hook/` at the repo root. Without cargo it exits 77: not run,
  not a pass. `.crew/verify.json`'s `rust-hook` rule runs it.
- A change to `crew_hook.TABLE` or `parse_payload` needs the same change in the crate's `src/`.
- `.github/workflows/rust-hook.yml` builds, tests and compares on five targets on GitHub-hosted runners (Windows
  x64, Linux x64 and arm64 static, macOS x64 and arm64), builds twice, and reports size and SHA-256. The files are
  workflow artifacts kept seven days.
- Windows and macOS builds may not be byte-identical between two builds. The report says whether they are; it does not
  fail on it, because nothing is shipped and no check relies on a binary's hash (CLDDEV-404).

## Decided, not yet built

No binary is shipped: the owner decided that the toolchain is installed and the crate built on each machine. This
replaces the 2026-12-27 decision to commit CI-built binaries. Both installers now require Rust and install it
(CLDDEV-336); they do not build the crate yet.

Built binaries will go in `plugin/crew/hooks/native/bin/`, which git ignores.

## Where the crate is, and why

The crate moved from `rust/crew-hook/` into the plugin (CLDDEV-404), so an installed plugin carries the source that
matches its version. `plugin/crew/tests/test_rust_crate_place.py` fails if git tracks files at neither place or both, or
if the workflow, the verify map or the parity suite names another place. `scripts/_test/installer-requirements.py` reads
`rust-toolchain.toml` from either place, and checks that the notes about the crate in both installers and
`scripts/gate-runner.py` name both.

The crate, its workflow and the parity suite are in `HARNESS` in `scripts/check-tooling-pr.py`: a change to them lands
alone, like a change to `crew_hook.py`. `rust/crew-hook/**` is listed too, because a rename counts on both sides. It
stays until crew builds the crate on a user's machine; the first harness PR after that removes it.

To undo the move, prefer a fix forward. A plain `git revert` fails the check above, because it also takes the new place
out of `HARNESS`. Move the ten files back, restore the paths in the workflow, the parity suite and the `rust-hook` and
`installer-requirements` verify rules, keep `HARNESS` and the `tooling-pr-harness` rule as they are, and raise crew's version.
