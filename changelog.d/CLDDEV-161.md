#### Changed - crew: the docs check accepts a `changelog.d` fragment from a lane that sets no version (CLDDEV-161)

- **Summary.** Several lanes can land under one version without editing the same changelog lines: each adds `changelog.d/<TICKET>.md`, and the docs check accepts it.
- **The check.** `crew_docs_check.py` reads a `#### <Kind> - <name>: <title>` heading the ticket added to its fragment as that plugin's changelog line, only while the plugin's version is unchanged. A ticket that sets the version still owes the `CHANGELOG.md` line.
- **In this repository.** `scripts/sync-updates.py --assemble`, run in the landing commit, turns the fragments into one entry per plugin and deletes them. `scripts/check-changelog.py` fails on a malformed fragment and on one left behind for a plugin whose version the branch set.
