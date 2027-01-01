#### Fixed - crew: the audit's kill test no longer signals in the middle of an exec

- **Summary.** A test that could fail on Windows by chance now waits for the right moment. Nothing a user runs changes.
- `test_killing_shell_entry_leaves_no_python` kills the CLAUDE.md audit by its shell pid and expects Python to end with it. On Git Bash, a kill sent while bash is still handing over to Python is accepted and then lost, so Python ran on and the test failed. The test now waits, for at most 3 seconds, until `/proc/<pid>/exename` names the new program. Its assertions and timeouts are the same, and it still fails when `exec` is taken out of the script (CLDDEV-400).
- Not explained: the one CI failure on record, where the test's own bash ended with status 2304 (signal 9). It did not happen again in more than 13,000 local runs.
