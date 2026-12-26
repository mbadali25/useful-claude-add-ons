#### Fixed - crew: the Windows installer no longer reports an unknown option when there is none

- **Summary.** `install-prerequisites.ps1` printed `Unknown option: <redacted value>` at the start of every run, even when every option was valid; it now prints that only for an option it does not know.
- The Linux installer never had the fault. `scripts/_test/ps-install-keys.sh` checks the Windows one on PowerShell 7 and 5.1, and `scripts/_test/menu-groups.sh` checks the Linux one.
- Repository tooling only: nothing in the installed crew plugin changed (CLDDEV-336).
