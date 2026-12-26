#### Changed - crew: the plugin eval runner's logic is one Python file

- **Summary.** `scripts/run-plugin-evals.sh` and `.ps1` are run the same way and give the same verdicts, and their shared logic now lives in `scripts/run_plugin_evals.py`, so there is one copy to change instead of two.
- **Needs Python 3.6 or later up front.** Without one, both scripts say so and exit 1 before any billed call. The `.ps1` did not need Python before, and the `.sh` found out only after the first case had been billed.
- **Fixed.** The `.ps1` read `[` and `]` in a result file's path as a wildcard, so a scored case under such a path was reported as unscored.
- **Looks different.** The `.ps1` prints its errors and warnings as plain text, without PowerShell's script position and colour.
- Repository tooling only: nothing in the installed crew plugin changed. The suite runs the old scripts and the new ones on the same fixtures and compares exit code, output, the arguments `claude` got and the files written (CLDDEV-332).
