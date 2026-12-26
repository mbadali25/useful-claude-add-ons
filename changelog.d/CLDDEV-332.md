#### Changed - crew: the test-pollution bisector is a Python file

- **Summary.** `find-polluter.sh` is run the same way and prints the same verdicts, and its logic now lives in `find_polluter.py` beside it, so it needs a Python 3.
- The shell file stays as the entry point: it finds a Python that starts, and says so when there is none.
- A test runs the old script and the new one on the same repos and compares exit code, output and files (CLDDEV-332).
