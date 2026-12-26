#### Changed - crew: the notification hook's logic is in Python

- **Summary.** `notify.sh` is called the same way and sends the same messages, and its logic now lives in `crew_notify.py`, so on Windows less of the notification hook depends on Git Bash.
- `notify.sh` stays as the entry point: it finds the project and a Python and runs `crew_notify.py entry`, which takes the one-sender claim, sends, and reports the claim. Without a Python it still sends nothing and exits 0.
- **Looks different.** If the one-sender claim itself crashes, the hook still sends, and now prints one line about it instead of a Python traceback.
- The hook no longer needs a temporary file, so a machine where one cannot be created now gets its ping.
- A test runs the old script and the new one on the same events and compares exit code, output, the messages sent and the files written (CLDDEV-335).
