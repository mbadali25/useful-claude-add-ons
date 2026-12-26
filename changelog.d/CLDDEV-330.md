#### Changed - crew: setup's repo detection is a Python file

- **Summary.** `detect.sh` is run the same way and prints the same report, and its logic now lives in `detect.py` beside it, so it needs Python 3.6 or later.
- The shell file stays as the entry point: it finds a Python that starts, says so when there is none, and tells the report which tools bash would run.
- A test runs the old script and the new one in the same repos and compares exit code and output (CLDDEV-332).
