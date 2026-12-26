#### Changed - crew: the verify-map audit is a Python file

- **Summary.** `map-audit.sh` prints the same report as before, and its logic now lives in `map_audit.py` beside it.
- The shell file stays as the entry point: it finds the repo and a Python, and still says so when there is no Python.
- A test runs the old script and the new one on the same repos and compares exit code, output and files (CLDDEV-332).
