#### Fixed - crew: the Windows installer no longer reports an unknown option when there is none

- **Summary.** `install-prerequisites.ps1` printed `Unknown option: <redacted value>` at the start of every run, even when every option was valid; it now prints that only for an option it does not know.
- The Linux installer never had the fault. `scripts/_test/ps-install-keys.sh` checks the Windows one on PowerShell 7 and 5.1, and `scripts/_test/menu-groups.sh` checks the Linux one.
- Repository tooling only: nothing in the installed crew plugin changed (CLDDEV-336).

#### Added - crew: one Python reading of what the two installers select, not in use yet

- **Summary.** Nothing changes for a user: `scripts/installer_selection.py` works out the same selection as `install-prerequisites.sh` and `.ps1`, and neither installer calls it yet.
- It reads the catalogue from the installer itself, so there is no third list to keep in step.
- `scripts/_test/installer-selection.py` gives the same choices to the shipped installers and to the module and compares every printed line, on Linux and on Windows with PowerShell 7 and 5.1.
- Repository tooling only: nothing in the installed crew plugin changed (CLDDEV-336).
