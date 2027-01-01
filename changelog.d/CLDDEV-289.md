#### Fixed - crew: a working Python check no longer prints "child setpgid" on macOS

- **Summary.** On macOS, crew's hooks no longer now and then print `child setpgid (N to N): Operation not permitted`.
- macOS's bash 3.2 writes that line itself while starting the Python check, before the check's own output is silenced. The check still found Python. `crew_py`, `crew_py_strict` and the copy in `role-write-guard.sh` now silence the start as well.
- Anything else bash says at that one moment, such as a failed fork, is silenced too, on every system. The check's answer and its time limit are unchanged.
- It had failed the macOS hook tests twice, each time in a different test.
