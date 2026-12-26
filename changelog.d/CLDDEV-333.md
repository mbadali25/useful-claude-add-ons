#### Changed - crew: the Python promotion gate can read a PowerShell command (CLDDEV-333)

- **Summary.** The one-process promotion gate can now judge a PowerShell command as well as a Bash one. Nothing uses the new mode yet: `promote-gate.ps1` still judges the PowerShell tool, and Bash commands are judged exactly as before.
- `_promote_gate.py` takes `--language bash|powershell` (`bash` when it is not given; anything else blocks). The PowerShell reading is in the new `_promote_ps.py`: `Set-Location` and its aliases, the backtick as the escape character, `-WorkingDirectory`, and the map wording of `promote-gate.ps1`.
- `tests/test_promote_gate_powershell_parity.py` runs both gates over one table of cases on PowerShell 7 and Windows PowerShell 5.1 and compares the exit status, the message, the in-flight marker and the incident rows. In ten cases the answers differ, and the Python gate blocks in all ten: twice where the PowerShell gate allows (a payload cut short, and `rollback: true`), and eight times where both block with other words. The suite records what each gate says and why.
- No option, config key or command changes.
