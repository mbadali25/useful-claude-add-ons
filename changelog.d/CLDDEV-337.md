#### Added - crew: the verify gate's output as a Python module, not in use yet (CLDDEV-337)

- **Summary.** Nothing changes for users: the gate that runs is still `verify-gate.sh`. This adds the first module of its Python version, and nothing uses it yet.
- `verify_gate_output.py` holds what the gate prints: the notices that go to the detail log, the verdict line and its counts, and the one line for a failure that has not changed since the last Stop. Its tests compare it with the same functions of the live shell gate.
- The gate comparison keeps the undeclared changes it already found when something else could not be read, leaves Python's cache files in the private copy of the gate out and says so, prints which paths a case may touch, and covers `--price --force`.
